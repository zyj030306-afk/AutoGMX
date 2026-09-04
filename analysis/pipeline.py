"""End-to-end analysis orchestration."""

from __future__ import annotations

import json
import logging
import statistics
import time
from pathlib import Path
from typing import Any, Mapping

from workflow.checkpoint import CheckpointStore
from workflow.errors import ValidationError
from workflow.resume import RecoveryReport
from workflow.runner import CommandRunner
from workflow.quality_control import append_analysis_quality
from workflow.simulation import production_files
from workflow.system_builder import read_index_atom_groups, read_index_groups

from .free_energy import run_mmpbsa
from .capabilities import probe_analysis_features
from .multimer import inspect_tpr_multimer
from .plan import build_analysis_plan, write_analysis_plan
from .plotting import (
    derive_figure_insight,
    free_energy_landscape,
    plot_distribution,
    plot_pca_projection,
    plot_xvg,
    write_figure_insight,
)
from .scientific_report import build_figure_metadata, generate_scientific_report
from .standard import legacy_ligand_group_names, run_standard_analyses
from .trajectory import (
    MULTIMER_PBC_PIPELINE,
    prepare_heavy_analysis_trajectory,
    preprocess_trajectory,
)
from .ensemble import run_ensemble_analysis

LOG = logging.getLogger("autogmx.analysis")


def _configured_multimer_mode(config: Mapping[str, Any]) -> bool:
    analysis = config.get("analysis", {})
    raw = analysis.get("multimer_mode", False) if isinstance(analysis, Mapping) else False
    if type(raw) is not bool:
        raise ValidationError("analysis.multimer_mode must be true or false")
    return raw


def _configured_ligand_resnames(config: Mapping[str, Any]) -> tuple[str, ...]:
    """Return stable selected-ligand residue names from project configuration."""

    names: list[str] = []
    configured = config.get("ligands", {})
    if isinstance(configured, Mapping):
        selected = config.get("components", {})
        selected_ids = (
            selected.get("ligands", ()) if isinstance(selected, Mapping) else ()
        )
        ordered_ids = tuple(str(item) for item in selected_ids or ())
        values = (
            (configured.get(identifier) for identifier in ordered_ids)
            if ordered_ids
            else configured.values()
        )
        for value in values:
            if isinstance(value, Mapping) and value.get("residue_name"):
                names.append(str(value["residue_name"]).strip().upper())
    legacy = config.get("ligand", {})
    if not names and isinstance(legacy, Mapping) and legacy.get("residue_name"):
        names.append(str(legacy["residue_name"]).strip().upper())
    return tuple(dict.fromkeys(name for name in names if name))


def _validated_project_multimer_fingerprint(
    index: Path,
    topology_contract: Any,
) -> str:
    """Require the project NDX aggregate to match the TPR-derived union exactly."""

    try:
        topology_contract.validate_for_multimer()
    except ValueError as exc:
        raise ValueError(
            "多聚体分析无法验证 Multimer_Aggregate：" + str(exc)
        ) from exc
    expected_membership = tuple(sorted(topology_contract.aggregate_indices))
    written_membership = tuple(sorted(
        read_index_atom_groups(index).get("Multimer_Aggregate", ())
    ))
    if written_membership != expected_membership:
        raise ValueError(
            "index.ndx 的 Multimer_Aggregate 与当前 TPR 推导成员不一致；"
            "不会使用不完整或陈旧的多聚体索引。"
        )
    return str(topology_contract.aggregate_fingerprint)


def _figure_reporting_context(
    config: Mapping[str, Any],
    groups: Mapping[str, int | None],
    ligand_groups: list[str],
    *,
    topology: Path,
    start_ns: float,
    end_ns: float | None,
) -> dict[str, Any]:
    """Map configured component IDs to the exact analysis index groups."""
    components = dict(config.get("components", {}))
    receptor_ids = list(components.get("proteins") or [])
    if not receptor_ids and components.get("protein"):
        receptor_ids = [str(components["protein"])]
    ligand_ids = list(components.get("ligands") or [])
    identities = components.get("ligand_identities", {})
    identities = dict(identities) if isinstance(identities, Mapping) else {}
    ligand_component_ids: dict[str, str] = {}
    ligand_names: dict[str, str] = {}
    for group in ligand_groups:
        residue = group.removeprefix("Ligand_").upper()
        match_id = next(
            (
                str(component_id)
                for component_id, identity in identities.items()
                if residue in {
                    str(item).upper()
                    for item in (
                        identity.get("residue_names", [])
                        if isinstance(identity, Mapping) else []
                    )
                }
            ),
            None,
        )
        if match_id is None and len(ligand_ids) == len(ligand_groups):
            match_id = str(ligand_ids[ligand_groups.index(group)])
        if match_id:
            ligand_component_ids[group] = match_id
            identity = identities.get(match_id, {})
            if isinstance(identity, Mapping):
                ligand_names[group] = str(
                    identity.get("component_label") or residue
                )
        ligand_names.setdefault(group, residue)
    receptor_group = (
        "Protein" if groups.get("Protein") is not None else "Nucleic"
    )
    return {
        "topology": str(topology),
        "receptor_group": receptor_group,
        "receptor_component_ids": receptor_ids,
        "receptor_name": (
            "蛋白受体" if receptor_group == "Protein" else "核酸受体"
        ),
        "ligand_groups": ligand_groups,
        "ligand_component_ids": ligand_component_ids,
        "ligand_names": ligand_names,
        "trajectory_fit_selection": (
            "Backbone" if groups.get("Backbone") is not None else "Solute"
        ),
        "time_range": {"start_ns": start_ns, "end_ns": end_ns},
    }


def _production_checkpoint_valid(
    project_root: Path,
    checkpoints: CheckpointStore,
    *,
    replica: int,
    tpr: Path,
) -> bool:
    stage_dir = tpr.parent
    outputs = [stage_dir / f"md.{suffix}" for suffix in ("gro", "edr", "log", "cpt", "xtc")]
    outputs.append(stage_dir / "md_summary.xvg")
    return checkpoints.is_complete(
        f"md_r{replica:03d}", outputs, inputs=[tpr],
    )


def _validate_analysis_summary(
    summary_path: Path,
    *,
    replica: int,
    analysis_inputs: list[Path],
    multimer_mode: bool,
) -> tuple[dict[str, Any] | None, str]:
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"analysis summary is unreadable: {exc}"
    if not isinstance(summary, dict) or int(summary.get("replica_analyzed", 0)) != replica:
        return None, "analysis summary replica identity does not match"
    plan_path = Path(str(summary.get("analysis_plan") or ""))
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"analysis plan is unreadable: {exc}"
    summary_mode = summary.get("multimer_mode")
    plan_mode = plan.get("multimer_mode")
    legacy_monomer = (
        not multimer_mode and summary_mode is None and plan_mode is None
    )
    if not legacy_monomer and (
        type(summary_mode) is not bool
        or summary_mode != multimer_mode
        or type(plan_mode) is not bool
        or plan_mode != multimer_mode
    ):
        return None, "analysis multimer mode does not match current configuration"
    planned = plan.get("inputs") or plan.get("input_files")
    expected = {
        "topology": analysis_inputs[0],
        "trajectory": analysis_inputs[1],
        "energy": analysis_inputs[2],
        "index": analysis_inputs[3],
    }
    if not isinstance(planned, Mapping) or any(
        Path(str(planned.get(key) or "")).expanduser().resolve() != path.resolve()
        for key, path in expected.items()
    ):
        return None, "analysis plan inputs do not match current production files"
    referenced: list[Path] = []
    processed = summary.get("processed")
    if isinstance(processed, Mapping):
        referenced.extend(Path(str(path)) for path in processed.values())
    standard = summary.get("standard")
    if isinstance(standard, Mapping) and isinstance(standard.get("produced"), list):
        referenced.extend(Path(str(path)) for path in standard["produced"])
    missing = [path for path in referenced if not path.is_file() or path.stat().st_size <= 0]
    if missing:
        return None, "referenced analysis outputs are missing/empty: " + ", ".join(
            str(path) for path in missing[:8]
        )
    return summary, "summary, plan inputs and referenced outputs are valid"


def _load_resumable_replica_summary(
    project_root: Path,
    config: Mapping[str, Any],
    checkpoints: CheckpointStore,
    *,
    replica: int,
    summary_path: Path,
    analysis_inputs: list[Path],
    recovery: RecoveryReport,
) -> dict[str, Any] | None:
    """Load or safely adopt a completed replica; preserve conflicting results."""
    marker_name = f"analysis_r{replica:03d}"
    multimer_mode = _configured_multimer_mode(config)
    if checkpoints.is_complete(
        marker_name, [summary_path], inputs=analysis_inputs,
    ):
        summary, reason = _validate_analysis_summary(
            summary_path, replica=replica, analysis_inputs=analysis_inputs,
            multimer_mode=multimer_mode,
        )
        if summary is None:
            raise ValidationError(reason)
        recovery.record(marker_name, "reused", reason, files=[summary_path])
        return summary

    marker = checkpoints.marker(marker_name)
    marker_payload: dict[str, Any] = {}
    if marker.is_file():
        try:
            marker_payload = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            marker_payload = {}
    summary, reason = _validate_analysis_summary(
        summary_path, replica=replica, analysis_inputs=analysis_inputs,
        multimer_mode=multimer_mode,
    ) if summary_path.is_file() else (None, "analysis summary is absent")
    tpr = analysis_inputs[0]
    production_valid = _production_checkpoint_valid(
        project_root, checkpoints, replica=replica, tpr=tpr,
    )
    legacy_marker_valid = bool(
        marker_payload
        and "inputs" not in marker_payload
        and checkpoints.is_complete(marker_name, [summary_path])
    )
    summary_is_newer = bool(
        summary_path.is_file()
        and all(path.is_file() for path in analysis_inputs)
        and summary_path.stat().st_mtime_ns
        >= max(path.stat().st_mtime_ns for path in analysis_inputs)
    )
    if summary is not None and production_valid and (legacy_marker_valid or summary_is_newer):
        validation = (
            "legacy analysis marker plus validated production checkpoint"
            if legacy_marker_valid else
            "validated production checkpoint, matching plan and output chronology"
        )
        checkpoints.adopt_existing(
            marker_name, [summary_path], inputs=analysis_inputs,
            validated_by=validation,
            evidence={"replica": replica, "summary_validation": reason},
        )
        recovery.record(
            marker_name, "recovered", validation, files=[summary_path, *analysis_inputs],
        )
        return summary
    if marker.is_file() or summary_path.is_file():
        detail = (
            f"cannot safely adopt existing analysis: {reason}; "
            f"production_checkpoint_valid={production_valid}"
        )
        recovery.record(
            marker_name, "blocked", detail, files=[summary_path, *analysis_inputs],
        )
        raise ValidationError(
            detail + ". Existing analysis files were preserved; use a new analysis output directory "
            "if the production inputs intentionally changed."
        )
    return None


def _analyze_replica(
    project_root: Path,
    config: Mapping[str, Any],
    runner: CommandRunner,
    gmx: str,
    checkpoints: CheckpointStore,
    *,
    replica: int,
    analysis_root: Path,
    plots_root: Path,
    skip_free_energy: bool = False,
) -> dict[str, Any]:
    """Run the complete configured analysis for one independent replica."""
    runner.raise_if_cancelled()
    tpr, xtc, edr = production_files(project_root, config, replica=replica)
    missing = [str(path) for path in (tpr, xtc, edr) if not path.is_file()]
    if missing:
        raise FileNotFoundError("Production outputs required for analysis are missing: " + ", ".join(missing))
    index = project_root / "config" / "index.ndx"
    analysis_inputs = [tpr, xtc, edr, index]
    summary_path = analysis_root / "analysis_summary.json"
    recovered = _load_resumable_replica_summary(
        project_root, config, checkpoints, replica=replica,
        summary_path=summary_path, analysis_inputs=analysis_inputs,
        recovery=RecoveryReport(project_root),
    )
    if recovered is not None:
        return recovered
    groups = read_index_groups(index)
    analysis_options = dict(config.get("analysis", {}))
    multimer_mode = _configured_multimer_mode(config)
    analysis_options["multimer_mode"] = multimer_mode
    start_ns = float(analysis_options.get("start_time_ns", 0) or 0)
    end_value = analysis_options.get("end_time_ns")
    end_ns = None if end_value is None else float(end_value)
    if end_ns is not None and start_ns >= end_ns:
        raise ValueError(
            f"Analysis start time {start_ns:g} ns must be earlier than "
            f"end time {end_ns:g} ns"
        )
    start_ps = max(0.0, start_ns * 1000.0)
    end_ps = None if end_ns is None else end_ns * 1000.0
    from .standalone import (
        ALL_ANALYSES,
        AnalysisInputs,
        choose_analysis_sampling,
        estimate_analysis_command_count,
    )

    sampling = choose_analysis_sampling(
        tpr,
        xtc,
        int(analysis_options.get("max_analysis_frames", 5000) or 0),
        start_ps=start_ps,
        end_ps=end_ps,
        cache_path=analysis_root / ".analysis_cache" / "sampling.json",
    )
    sampling_path = analysis_root / "analysis_sampling.json"
    sampling_path.parent.mkdir(parents=True, exist_ok=True)
    sampling_path.write_text(
        json.dumps(sampling, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    if sampling.get("warning"):
        LOG.warning("%s", sampling["warning"])
    elif int(sampling.get("frame_stride", 1)) > 1:
        LOG.info(
            "Post-MD analysis sampling: %s original frames, every %s frame, "
            "about %s frames analyzed across the full time range.",
            sampling.get("selected_interval_frames"),
            sampling.get("frame_stride"),
            sampling.get("estimated_analyzed_frames"),
        )
    else:
        LOG.info("Post-MD analysis sampling: all trajectory frames.")
    capabilities_path = (
        analysis_root / "logs" / "gromacs_analysis_capabilities.json"
    )
    capabilities = probe_analysis_features(
        gmx,
        runner,
        capabilities_path,
        cwd=analysis_root / "logs",
    )
    analysis_options["gromacs_analysis_features"] = dict(
        capabilities.get("features") or {}
    )
    analysis_options.setdefault("prefer_batch_distance", True)
    analysis_options.setdefault("prefer_batch_mindist", True)
    analysis_options["gromacs_capabilities_record"] = str(capabilities_path)
    selected_analyses = [
        name for name in ALL_ANALYSES if bool(analysis_options.get(name))
    ]
    ligand_groups = legacy_ligand_group_names(groups)
    aggregate_group = "Multimer_Aggregate" if multimer_mode else None
    aggregate_fingerprint: str | None = None
    ligand_resnames = _configured_ligand_resnames(config)
    if multimer_mode:
        if groups.get("Multimer_Aggregate") is None:
            raise ValueError(
                "多聚体分析需要 index.ndx 中存在 Multimer_Aggregate；"
                "不会回退到单体轨迹。"
            )
        topology_contract = inspect_tpr_multimer(
            tpr,
            ligand_resnames,
        )
        aggregate_fingerprint = _validated_project_multimer_fingerprint(
            index, topology_contract,
        )
    analysis_options.update({
        "aggregate_group": aggregate_group,
        "aggregate_fingerprint": aggregate_fingerprint,
        "pbc_pipeline": (
            MULTIMER_PBC_PIPELINE
            if multimer_mode
            else "whole-center -> nojump -> Backbone rot+trans fit"
        ),
    })
    estimate_inputs = AnalysisInputs(
        topology=tpr,
        trajectory=xtc,
        coordinates=tpr.with_suffix(".gro"),
        energy=edr,
        ligand_resnames=[
            *ligand_resnames
        ],
    )
    estimated_commands = estimate_analysis_command_count(
        estimate_inputs,
        selected_analyses,
        generate_complex_only=bool(
            analysis_options.get("generate_complex_only_trajectory", False)
        ),
        batch_distance=bool(
            analysis_options["gromacs_analysis_features"].get(
                "distance_selection_file"
            )
            and analysis_options["gromacs_analysis_features"].get(
                "distance_all_output"
            )
        ),
        batch_contacts=bool(
            analysis_options["gromacs_analysis_features"].get(
                "mindist_multiple_groups"
            )
            and analysis_options["gromacs_analysis_features"].get(
                "mindist_distance_output"
            )
            and analysis_options["gromacs_analysis_features"].get(
                "mindist_contact_output"
            )
        ),
        multimer_mode=multimer_mode,
    )
    analysis_plan = build_analysis_plan(
            inputs={
                "topology": str(tpr),
                "trajectory": str(xtc),
                "energy": str(edr),
                "index": str(index),
            },
            selected_analyses=selected_analyses,
            ligand_groups=ligand_groups,
            time_range_ns={"start": start_ns, "end": end_ns},
            sampling=sampling,
            capabilities=capabilities,
            estimated_command_count=estimated_commands,
            generate_complex_only=bool(
                analysis_options.get("generate_complex_only_trajectory", False)
            ),
        )
    analysis_plan.update({
        "multimer_mode": multimer_mode,
        "aggregate_group": aggregate_group,
        "aggregate_fingerprint": aggregate_fingerprint,
        "pbc_pipeline": analysis_options["pbc_pipeline"],
    })
    plan_path = write_analysis_plan(
        analysis_root / "analysis_plan.json", analysis_plan,
    )
    processed = preprocess_trajectory(
        gmx, tpr, xtc, index, analysis_root / "processed", groups, runner,  # type: ignore[arg-type]
        frame_stride=int(sampling.get("frame_stride", 1)),
        start_ps=start_ps,
        end_ps=end_ps,
        generate_complex_only=bool(
            analysis_options.get("generate_complex_only_trajectory", False)
        ),
        multimer_mode=multimer_mode,
    )
    requested_max_frames = int(
        analysis_options.get("max_analysis_frames", 5000) or 0
    )
    heavy_limit = 0 if requested_max_frames <= 0 else min(
        1000, requested_max_frames
    )
    heavy_sampling = prepare_heavy_analysis_trajectory(
        gmx,
        tpr,
        processed["fitted"],
        index,
        analysis_root / "processed" / "heavy",
        groups,
        runner,
        estimated_frames=sampling.get("estimated_analyzed_frames"),
        max_frames=heavy_limit,
    )
    sampling["heavy_analyses"] = {
        key: (str(value) if isinstance(value, Path) else value)
        for key, value in heavy_sampling.items()
    }
    sampling_path.write_text(
        json.dumps(sampling, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    analysis_options["trajectory_preprocessed_time_range"] = True
    analysis_options["analysis_reference_structure"] = str(
        processed["reference"]
    )
    analysis_options["heavy_analysis_trajectory"] = str(
        heavy_sampling["trajectory"]
    )
    analysis_options["heavy_analysis_sampling"] = dict(
        sampling["heavy_analyses"]
    )
    analysis_options["analysis_cpu_threads"] = int(
        analysis_options.get("cpu_threads", 0)
        or config.get("hardware", {}).get("openmp_threads", 0)
        or 0
    )
    standard = run_standard_analyses(
        gmx, tpr, processed["fitted"], edr, index, analysis_root, groups,
        analysis_options, runner,  # type: ignore[arg-type]
    )
    LOG.info(
        "Analysis execution modes: distance=%s, contacts=%s, warnings=%s",
        standard.get("distance_execution_mode"),
        standard.get("contact_execution_mode"),
        len(standard.get("warnings", [])),
    )
    animation: dict[str, Any] = {}
    if config.get("analysis", {}).get("trajectory_animation", False):
        runner.raise_if_cancelled()
        from .animation import generate_trajectory_animation

        animation = generate_trajectory_animation(
            tpr,
            processed["fitted"],
            analysis_root / "animation",
            max_frames=int(
                config.get("analysis", {}).get("animation_max_frames", 180)
            ),
            fps=int(config.get("analysis", {}).get("animation_fps", 20)),
            cancel_check=runner.raise_if_cancelled,
        )
    plots: list[str] = []
    figure_records: list[dict[str, Any]] = []
    if animation.get("preview"):
        animation_figures = list(
            animation.get("preview_files") or [animation["preview"]]
        )
        plots.extend(str(item) for item in animation_figures)
        figure_records.append({
            "source": str(processed["fitted"]),
            "kind": "trajectory_animation",
            "title": "覆盖完整轨迹时间范围的构象动画预览",
            "files": [str(item) for item in animation_figures],
            "animation": str(animation.get("mp4") or ""),
            "figure_contract": animation.get("figure_contract", {}),
        })
    plot_warnings: list[str] = []
    for raw_path in standard["produced"]:
        runner.raise_if_cancelled()
        path = Path(raw_path)
        if path.suffix.lower() != ".xvg":
            continue
        relative = path.relative_to(analysis_root).with_suffix("")
        base = plots_root / relative
        try:
            insight = derive_figure_insight(path)
            if path.name == "pc1_pc2.xvg":
                main_outputs = plot_pca_projection(path, base)
            else:
                main_outputs = plot_xvg(path, base)
            insight_files = write_figure_insight(
                path, base, insight=insight,
            )
            plots.extend(str(item) for item in main_outputs)
            figure_records.append({
                "source": str(path), "kind": "timeseries",
                "files": [str(item) for item in main_outputs],
                "key_result": insight["key_result"],
                "analysis_files": insight_files,
            })
            already_a_histogram = (
                path.parent.name == "hbond"
                and path.stem.endswith((
                    "_distance_distribution", "_angle_distribution",
                ))
            )
            if path.parent.name in {
                "rmsd", "gyration", "sasa", "hbond", "distance", "contacts", "thermodynamics",
            } and not already_a_histogram:
                distribution_outputs = plot_distribution(
                    path, base.with_name(base.name + "_distribution")
                )
                if distribution_outputs:
                    distribution_insight_files = write_figure_insight(
                        path,
                        base.with_name(base.name + "_distribution"),
                        insight=insight,
                    )
                    plots.extend(str(item) for item in distribution_outputs)
                    figure_records.append({
                        "source": str(path), "kind": "distribution",
                        "files": [str(item) for item in distribution_outputs],
                        "key_result": insight["key_result"],
                        "analysis_files": distribution_insight_files,
                    })
        except Exception as exc:  # Plotting should not erase valid numerical analysis.
            plot_warnings.append(f"{path}: {exc}")
    landscape: list[str] = []
    pc12 = analysis_root / "pca" / "pc1_pc2.xvg"
    if config.get("analysis", {}).get("free_energy_landscape", True) and pc12.is_file():
        runner.raise_if_cancelled()
        try:
            landscape = [
                str(item) for item in free_energy_landscape(
                    pc12, analysis_root / "free_energy_landscape" / "pc1_pc2_fes",
                    float(config.get("simulation", {}).get("temperature_K", 310)),
                )
            ]
            figure_records.append({
                "source": str(pc12), "kind": "free_energy_landscape",
                "title": "基于 PC1–PC2 概率的相对自由能景观",
                "files": [
                    item for item in landscape
                    if item.lower().endswith((".png", ".svg", ".pdf", ".tiff"))
                ],
            })
        except Exception as exc:
            plot_warnings.append(f"free-energy landscape: {exc}")

    # Free-energy *basin* analysis (additive): reuse the same PC1/PC2 projection to
    # locate metastable states and map each to a representative frame. Purely
    # post-processing — it never alters the standard analysis flow above.
    basin_analysis: dict[str, Any] = {}
    if config.get("analysis", {}).get("free_energy_basins", True) and pc12.is_file():
        runner.raise_if_cancelled()
        try:
            from analysis.energy_landscape import analyze_energy_landscape
            basin_analysis = analyze_energy_landscape(
                pc12,
                analysis_root / "free_energy_landscape" / "pc1_pc2_basins",
                temperature_K=float(config.get("simulation", {}).get("temperature_K", 310)),
                coordinate_names=("PC1", "PC2"),
            )
        except Exception as exc:
            plot_warnings.append(f"free-energy basins: {exc}")

    # Residue matrices (DCCM, residue distance/contact) rendered from raw gmx output.
    matrix_plots: list[str] = []
    matrix_summaries: dict[str, Any] = {}
    matrices = standard.get("matrices", {}) if isinstance(standard, Mapping) else {}
    dccm_source = matrices.get("dccm_covariance")
    if dccm_source and Path(dccm_source).is_file():
        runner.raise_if_cancelled()
        try:
            from analysis.matrices import (
                dccm_from_covariance, dccm_summary, plot_matrix, read_gmx_ascii_covariance,
            )
            dccm = dccm_from_covariance(read_gmx_ascii_covariance(Path(dccm_source)))
            matrix_plots.extend(
                str(item) for item in plot_matrix(
                    dccm, plots_root / "dccm" / "calpha_dccm",
                    title="C-alpha dynamic cross-correlation (DCCM)", cmap="bwr",
                    cbar_label="Cross-correlation", vmin=-1.0, vmax=1.0,
                )
            )
            figure_records.append({
                "source": str(dccm_source), "kind": "dccm",
                "files": [
                    item for item in matrix_plots[-5:]
                    if item.lower().endswith((".png", ".svg", ".pdf", ".tiff"))
                ],
            })
            matrix_summaries["dccm"] = dccm_summary(dccm)
        except Exception as exc:
            plot_warnings.append(f"DCCM matrix: {exc}")
    rdcm_source = matrices.get("residue_distance_xpm")
    if rdcm_source and Path(rdcm_source).is_file():
        runner.raise_if_cancelled()
        try:
            from analysis.matrices import parse_xpm_matrix, plot_matrix
            distance_matrix = parse_xpm_matrix(Path(rdcm_source))
            matrix_plots.extend(
                str(item) for item in plot_matrix(
                    distance_matrix, plots_root / "contacts" / "residue_distance_matrix",
                    title="Residue mean smallest distance", cmap="viridis_r",
                    cbar_label="Distance (nm)",
                )
            )
            figure_records.append({
                "source": str(rdcm_source), "kind": "residue_matrix",
                "files": [
                    item for item in matrix_plots[-5:]
                    if item.lower().endswith((".png", ".svg", ".pdf", ".tiff"))
                ],
            })
        except Exception as exc:
            plot_warnings.append(f"residue distance matrix: {exc}")

    endpoint: dict[str, Any] | None = None
    free_cfg = config.get("free_energy", {})
    if free_cfg.get("enabled", False) and not skip_free_energy:
        runner.raise_if_cancelled()
        endpoint = run_mmpbsa(
            gmx, tpr, processed["fitted"], project_root / "02_topology" / "topol.top", index,
            groups, config, analysis_root / "free_energy", runner,  # type: ignore[arg-type]
        )
    qm_summary: dict[str, Any] | None = None
    qm_path = project_root / "analysis" / "qm" / "initial_substrate" / "qm_summary.json"
    if qm_path.is_file():
        qm_summary = json.loads(qm_path.read_text(encoding="utf-8"))
    runner.raise_if_cancelled()
    analysis_qc = append_analysis_quality(
        project_root, config, analysis_root=analysis_root,
    )
    from .standalone import discover_inputs

    figure_context = _figure_reporting_context(
        config,
        groups,
        ligand_groups,
        topology=tpr,
        start_ns=start_ns,
        end_ns=end_ns,
    )
    provenance_by_path = (
        dict(standard.get("provenance", {}))
        if isinstance(standard.get("provenance"), Mapping) else {}
    )
    for record in figure_records:
        source_key = str(record.get("source") or "")
        if source_key in provenance_by_path:
            record["provenance"] = dict(provenance_by_path[source_key])
        record["figure_metadata"] = build_figure_metadata(
            record, figure_context
        )
    report_inputs = discover_inputs([project_root]).as_dict()
    report_inputs.update({
        key: value for key, value in figure_context.items()
        if key in {
            "receptor_group", "receptor_component_ids", "receptor_name",
            "ligand_component_ids", "ligand_names",
            "trajectory_fit_selection",
        }
    })
    runner.raise_if_cancelled()
    scientific_report = generate_scientific_report(
        analysis_root,
        report_inputs,
        [
            key for key, value in config.get("analysis", {}).items()
            if value is True
        ],
        {
            **standard,
            "warnings": standard.get("warnings", []) + plot_warnings,
            "sampling": sampling,
            "multimer_mode": multimer_mode,
            "aggregate_group": aggregate_group,
            "aggregate_fingerprint": aggregate_fingerprint,
            "pbc_pipeline": analysis_options["pbc_pipeline"],
        },
        figure_records,
        basins=basin_analysis,
        language=str(config.get("analysis", {}).get("language", "zh")),
    )
    window_recommendation = _analysis_window_recommendation(
        analysis_root, replica=replica,
    )
    summary = {
        "replica_analyzed": replica,
        "replica_note": f"Independent replica {replica}; see ensemble_summary.json for cross-replica statistics.",
        "processed": {key: str(value) for key, value in processed.items()},
        "sampling": sampling,
        "sampling_record": str(sampling_path),
        "analysis_plan": str(plan_path),
        "gromacs_capabilities": capabilities,
        "multimer_mode": multimer_mode,
        "aggregate_group": aggregate_group,
        "aggregate_fingerprint": aggregate_fingerprint,
        "pbc_pipeline": analysis_options["pbc_pipeline"],
        "analysis_cpu_threads": int(standard.get("analysis_cpu_threads", 1)),
        "requested_analysis_cpu_threads": analysis_options["analysis_cpu_threads"],
        "standard": standard,
        "plots": plots,
        "figure_records": figure_records,
        "plot_warnings": plot_warnings,
        "free_energy_landscape": landscape,
        "free_energy_basins": basin_analysis,
        "matrix_plots": matrix_plots,
        "matrix_analysis": matrix_summaries,
        "trajectory_animation": animation,
        "endpoint_free_energy": endpoint,
        "quantum_calculation": qm_summary,
        "analysis_quality_control": analysis_qc,
        "analysis_window_recommendation": window_recommendation,
        "scientific_report": scientific_report,
        "interpretation": {
            "landscape": "Relative conformational free energy from probability, not absolute binding free energy.",
            "basins": "Free-energy minima are metastable conformational states (ΔG relative to the deepest well, not absolute binding energy); use each basin's representative frame/time to extract the structure with gmx trjconv -dump.",
            "endpoint": "MM/PBSA or MM/GBSA is an endpoint approximation for cautious relative comparison.",
            "quantum": "xTB result is an isolated-substrate single point at the initial geometry, not coupled QM/MM dynamics.",
            "dccm": "DCCM shows correlated (+1) and anti-correlated (-1) Cα motions from the sampled covariance; interpret with convergence and replicas.",
            "residue_distance_matrix": "Mean smallest inter-residue distance (nm) averaged over the trajectory; a contact/interface map, not an energy.",
        },
    }
    output = summary_path
    output.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    checkpoints.complete(
        f"analysis_r{replica:03d}", [output], inputs=analysis_inputs,
    )
    return summary


def _analysis_window_recommendation(
    analysis_root: Path, *, replica: int,
) -> dict[str, Any]:
    """Suggest, but never silently apply, a production-only RMSD window."""
    path = analysis_root / "rmsd" / "receptor_backbone.xvg"
    times: list[float] = []
    values: list[float] = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip() or line.lstrip().startswith(("#", "@", "&")):
                continue
            fields = line.split()
            if len(fields) < 2:
                continue
            try:
                times.append(float(fields[0]))
                values.append(float(fields[1]))
            except ValueError:
                continue
    result: dict[str, Any] = {
        "schema_version": 1,
        "replica": replica,
        "source": str(path),
        "applied_automatically": False,
        "suggested_start_ns": 0.0,
        "assessable": False,
        "reason": "RMSD series is missing or too short; retain the full production interval.",
    }
    if len(values) >= 50:
        block_count = min(10, max(5, len(values) // 20))
        block_size = max(1, len(values) // block_count)
        blocks: list[dict[str, float]] = []
        for start in range(0, len(values), block_size):
            segment = values[start:start + block_size]
            if len(segment) < max(3, block_size // 2):
                continue
            blocks.append({
                "start_ps": times[start],
                "end_ps": times[min(len(times) - 1, start + len(segment) - 1)],
                "mean_nm": statistics.fmean(segment),
                "sd_nm": statistics.stdev(segment) if len(segment) > 1 else 0.0,
            })
        candidate = 0
        for index in range(max(1, len(blocks) - 2)):
            remaining = [item["mean_nm"] for item in blocks[index:]]
            tolerance = max(0.10, 0.20 * max(1e-12, statistics.fmean(remaining)))
            if max(remaining) - min(remaining) <= tolerance:
                candidate = index
                break
        suggested_ps = blocks[candidate]["start_ps"] if blocks else 0.0
        result.update({
            "assessable": bool(blocks),
            "suggested_start_ns": suggested_ps / 1000.0,
            "blocks": blocks,
            "criterion": (
                "Earliest remaining block sequence whose block-mean RMSD range is within "
                "max(0.10 nm, 20% of its mean)."
            ),
            "reason": (
                "No sustained block-mean RMSD shift was detected; use the full production interval."
                if candidate == 0 else
                "An initial block-mean RMSD shift was detected. Review structures and other observables "
                "before accepting the suggested later start."
            ),
        })
    output = analysis_root / "analysis_window_recommendation.json"
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    (analysis_root / "analysis_window_recommendation.md").write_text(
        "\n".join([
            f"# Analysis window recommendation · replica {replica}", "",
            f"- Suggested production start: {result['suggested_start_ns']} ns",
            f"- Assessable: {result['assessable']}",
            f"- Automatically applied: {result['applied_automatically']}",
            f"- Reason: {result['reason']}", "",
            "This is a diagnostic suggestion, not proof of equilibration. The current analysis retains "
            "the full production trajectory unless the user explicitly changes the project setting.",
        ]) + "\n",
        encoding="utf-8",
    )
    return result


def _replica_scalar_metrics(
    summary: Mapping[str, Any], analysis_root: Path,
) -> dict[str, float]:
    """Reduce comparable XVG time series to per-replica means."""
    accepted = {
        "rmsd", "gyration", "sasa", "hbond", "distance", "contacts",
        "thermodynamics",
    }
    metrics: dict[str, float] = {}
    produced = summary.get("standard", {}).get("produced", [])
    for raw in produced if isinstance(produced, list) else []:
        path = Path(str(raw))
        if path.suffix.lower() != ".xvg" or not path.is_file():
            continue
        try:
            relative = path.relative_to(analysis_root)
        except ValueError:
            continue
        if not relative.parts or relative.parts[0] not in accepted:
            continue
        values: list[float] = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip() or line.lstrip().startswith(("#", "@", "&")):
                continue
            fields = line.split()
            if len(fields) < 2:
                continue
            try:
                values.append(float(fields[1]))
            except ValueError:
                continue
        if values:
            metrics[relative.with_suffix("").as_posix()] = statistics.fmean(values)
    return metrics


def analyze_project(
    project_root: Path,
    config: Mapping[str, Any],
    runner: CommandRunner,
    gmx: str,
    checkpoints: CheckpointStore,
    *,
    skip_free_energy: bool = False,
) -> dict[str, Any]:
    """Analyze every independent production replica and aggregate uncertainty."""
    replicas = max(1, int(config.get("simulation", {}).get("replicas", 1)))
    progress_path = project_root / "analysis" / "ensemble_progress.json"
    progress_path.parent.mkdir(parents=True, exist_ok=True)
    started_epoch = time.time()

    def write_progress(**updates: Any) -> None:
        payload = {
            "schema_version": 1,
            "status": "running",
            "replicas_total": replicas,
            "replicas_completed": 0,
            "current_replica": None,
            "elapsed_seconds": max(0.0, time.time() - started_epoch),
            "estimated_remaining_seconds": None,
            "eta_confidence": "calibrating",
            **updates,
        }
        temporary = progress_path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8",
        )
        temporary.replace(progress_path)

    if replicas == 1:
        write_progress(current_replica=1)
        try:
            summary = _analyze_replica(
                project_root, config, runner, gmx, checkpoints,
                replica=1, analysis_root=project_root / "analysis",
                plots_root=project_root / "plots",
                skip_free_energy=skip_free_energy,
            )
        except Exception as exc:
            write_progress(status="failed", current_replica=1, error=f"{type(exc).__name__}: {exc}")
            raise
        write_progress(
            status="complete", replicas_completed=1, current_replica=None,
            estimated_remaining_seconds=0.0, eta_confidence="complete",
        )
        return summary

    summaries: list[dict[str, Any]] = []
    summary_paths: list[str] = []
    metrics_by_name: dict[str, list[dict[str, Any]]] = {}
    replica_durations: list[float] = []
    for replica in range(1, replicas + 1):
        runner.raise_if_cancelled()
        LOG.info("Multi-replica analysis %s/%s started", replica, replicas)
        average = statistics.fmean(replica_durations) if replica_durations else None
        write_progress(
            replicas_completed=replica - 1,
            current_replica=replica,
            estimated_remaining_seconds=(
                average * (replicas - replica + 1) if average is not None else None
            ),
            eta_confidence="medium" if len(replica_durations) >= 2 else "low" if replica_durations else "calibrating",
            completed_replica_seconds=replica_durations,
        )
        replica_started = time.monotonic()
        analysis_root = project_root / "analysis" / f"replica_{replica:03d}"
        plots_root = project_root / "plots" / f"replica_{replica:03d}"
        try:
            summary = _analyze_replica(
                project_root, config, runner, gmx, checkpoints,
                replica=replica, analysis_root=analysis_root, plots_root=plots_root,
                skip_free_energy=skip_free_energy,
            )
        except Exception as exc:
            write_progress(
                status="failed", replicas_completed=replica - 1,
                current_replica=replica, error=f"{type(exc).__name__}: {exc}",
                completed_replica_seconds=replica_durations,
            )
            raise
        replica_durations.append(max(0.0, time.monotonic() - replica_started))
        summaries.append(summary)
        LOG.info("Multi-replica analysis %s/%s completed", replica, replicas)
        summary_paths.append(str(analysis_root / "analysis_summary.json"))
        for name, value in _replica_scalar_metrics(summary, analysis_root).items():
            metrics_by_name.setdefault(name, []).append({
                "replica": replica, "mean": value,
            })

    analysis_dir = project_root / "analysis"
    output = analysis_dir / "ensemble_summary.json"
    top_level = analysis_dir / "analysis_summary.json"
    ensemble_inputs = [Path(path) for path in summary_paths]
    if checkpoints.is_complete(
        "analysis_ensemble", [output, top_level], inputs=ensemble_inputs,
    ):
        scalar_summary = json.loads(output.read_text(encoding="utf-8"))
        joint = run_ensemble_analysis(
            project_root, config, summaries, runner, checkpoints,
        )
        write_progress(
            status="complete", phase="ensemble", replicas_completed=replicas,
            current_replica=None, estimated_remaining_seconds=0.0,
            eta_confidence="complete", completed_replica_seconds=replica_durations,
            percent=100.0, current_step="联合分析完成",
            replicas_processed=replicas,
        )
        return {**scalar_summary, "ensemble_analysis": joint}
    ensemble_marker = checkpoints.marker("analysis_ensemble")
    if ensemble_marker.is_file() and output.is_file() and top_level.is_file():
        try:
            marker_payload = json.loads(ensemble_marker.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            marker_payload = {}
        if (
            "inputs" not in marker_payload
            and checkpoints.is_complete("analysis_ensemble", [output, top_level])
        ):
            checkpoints.adopt_existing(
                "analysis_ensemble", [output, top_level], inputs=ensemble_inputs,
                validated_by="legacy ensemble marker plus validated replica summaries",
                evidence={"replicas": replicas},
            )
            RecoveryReport(project_root).record(
                "analysis_ensemble", "recovered",
                "legacy ensemble marker and all replica summaries are valid",
                files=[output, top_level, *ensemble_inputs],
            )
            scalar_summary = json.loads(output.read_text(encoding="utf-8"))
            joint = run_ensemble_analysis(
                project_root, config, summaries, runner, checkpoints,
            )
            write_progress(
                status="complete", phase="ensemble", replicas_completed=replicas,
                current_replica=None, estimated_remaining_seconds=0.0,
                eta_confidence="complete", completed_replica_seconds=replica_durations,
                percent=100.0, current_step="联合分析完成",
                replicas_processed=replicas,
            )
            return {**scalar_summary, "ensemble_analysis": joint}

    aggregate_metrics: dict[str, Any] = {}
    for name, records in sorted(metrics_by_name.items()):
        values = [float(item["mean"]) for item in records]
        aggregate_metrics[name] = {
            "replica_values": records,
            "mean": statistics.fmean(values),
            "sample_standard_deviation": statistics.stdev(values) if len(values) > 1 else 0.0,
            "minimum": min(values),
            "maximum": max(values),
            "replicas": len(values),
        }
    window_recommendations = [
        item.get("analysis_window_recommendation", {}) for item in summaries
    ]
    assessable_windows = [
        float(item.get("suggested_start_ns", 0) or 0)
        for item in window_recommendations if item.get("assessable")
    ]
    ensemble = {
        "schema_version": 1,
        "replicas_requested": replicas,
        "replicas_analyzed": len(summaries),
        "replica_summaries": summary_paths,
        "aggregate_scalar_metrics": aggregate_metrics,
        "analysis_window_recommendations": window_recommendations,
        "conservative_common_suggested_start_ns": (
            max(assessable_windows) if assessable_windows else 0.0
        ),
        "analysis_window_applied_automatically": False,
        "interpretation": (
            "Each production replica was analyzed independently. Reported aggregate values are "
            "means across replica-level time-series means; the sample standard deviation reflects "
            "between-replica variability, not frame-level uncertainty or binding free energy."
        ),
    }
    existing_ensemble_matches = False
    if output.is_file() and top_level.is_file():
        try:
            existing_ensemble_matches = (
                json.loads(output.read_text(encoding="utf-8")) == ensemble
                and json.loads(top_level.read_text(encoding="utf-8")) == ensemble
            )
        except (OSError, json.JSONDecodeError):
            existing_ensemble_matches = False
    if (output.exists() or top_level.exists()) and not existing_ensemble_matches:
        raise ValidationError(
            "Untracked ensemble summary conflicts with the current validated replica summaries; "
            "existing files were preserved."
        )
    if not existing_ensemble_matches:
        output.write_text(json.dumps(ensemble, indent=2, ensure_ascii=False), encoding="utf-8")
        top_level.write_text(json.dumps(ensemble, indent=2, ensure_ascii=False), encoding="utf-8")
    lines = [
        "# Multi-replica analysis summary", "",
        f"- Replicas analyzed: {len(summaries)} / {replicas}",
        f"- {ensemble['interpretation']}", "",
        "| Metric | Across-replica mean | Between-replica SD | Min | Max |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    lines.extend(
        f"| `{name}` | {item['mean']:.6g} | {item['sample_standard_deviation']:.6g} | "
        f"{item['minimum']:.6g} | {item['maximum']:.6g} |"
        for name, item in aggregate_metrics.items()
    )
    ensemble_markdown = analysis_dir / "ensemble_summary.md"
    ensemble_markdown_text = "\n".join(lines) + "\n"
    if ensemble_markdown.is_file():
        if ensemble_markdown.read_text(encoding="utf-8", errors="replace") != ensemble_markdown_text:
            raise ValidationError(
                "Existing ensemble_summary.md differs from the current validated replica summaries; "
                "the file was preserved."
            )
    else:
        ensemble_markdown.write_text(ensemble_markdown_text, encoding="utf-8")
    if existing_ensemble_matches:
        checkpoints.adopt_existing(
            "analysis_ensemble", [output, top_level], inputs=ensemble_inputs,
            validated_by="deterministic ensemble recomputation matched existing JSON",
            evidence={"replicas": replicas},
        )
        RecoveryReport(project_root).record(
            "analysis_ensemble", "recovered",
            "deterministic ensemble recomputation matched existing JSON",
            files=[output, top_level],
        )
    else:
        checkpoints.complete(
            "analysis_ensemble", [output, top_level],
            metadata={"replicas": replicas},
            inputs=ensemble_inputs,
        )
    joint = run_ensemble_analysis(
        project_root, config, summaries, runner, checkpoints,
    )
    write_progress(
        status="complete", phase="ensemble", replicas_completed=replicas,
        current_replica=None, estimated_remaining_seconds=0.0,
        eta_confidence="complete", completed_replica_seconds=replica_durations,
        percent=100.0, current_step="联合分析完成",
        replicas_processed=replicas,
    )
    return {**ensemble, "ensemble_analysis": joint}
