"""End-to-end analysis orchestration."""

from __future__ import annotations

import json
import logging
import statistics
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Mapping

from workflow.checkpoint import CheckpointStore
from workflow.errors import ValidationError
from workflow.file_identity import with_strong_file_identity_scope
from workflow.resume import RecoveryReport
from workflow.runner import CommandRunner
from workflow.quality_control import append_analysis_quality
from workflow.simulation import production_files
from workflow.system_builder import (
    parse_gro, primary_ligand_id, read_index_atom_groups, read_index_groups,
)
from version import __version__

from .artifact_manifest import (
    PUBLICATION_CONTROL_PATHS, atomic_write_bytes, atomic_write_json,
    publish_manifest_revision, _replace_with_retry,
)
from .publication_transaction import (
    PublicationTransaction, verify_publication_candidate, publication_gate_before, _diagnostic,
)
from .legacy_result_adapter import adapt_current_analysis, load_snapshot_or_legacy, outcome_was_produced
from .provenance import (
    analysis_definition_digest, build_run_provenance, digest_json,
    execution_digest, hash_file_sha256, planned_analysis_definition_digest,
    presentation_digest, realized_analysis_definition_digest,
)
from .scientific_validation import validate_scientific_evidence
from .result_model import AnalysisStatus
from .runtime_metadata import normalize_runtime_metadata
from .metadata_references import (
    MetadataReferenceError, compact_repeated_metadata, resolve_metadata_references,
)
from .result_registry import write_frozen_registry
from .scientific_identity import ANALYSIS_IMPLEMENTATION_GENERATION
from .trajectory_capability import (
    apply_capability_to_standard_outcomes,
    build_trajectory_capability_profile,
)

from .free_energy import run_mmpbsa
from .capabilities import probe_analysis_features, scientific_backend_fingerprint
from .multimer import inspect_tpr_multimer
from .plan import (
    build_analysis_plan, build_planned_analysis_definition,
    build_realized_analysis_definition, planned_metric_definitions,
    write_analysis_plan,
)
from .plotting import (
    derive_figure_insight,
    free_energy_landscape,
    plot_distribution,
    plot_pca_projection,
    plot_xvg,
    write_figure_insight,
)
from .scientific_report import build_figure_metadata, generate_scientific_report
from .frame_sources import build_frame_sources
from .report_evidence import build_bound_report_evidence
from .reuse_context import write_reuse_summary
from .standard import legacy_ligand_group_names, run_standard_analyses
from .trajectory import (
    MONOMER_PBC_PIPELINE,
    MULTIMER_PBC_PIPELINE,
    prepare_heavy_analysis_trajectory,
    validate_heavy_sampling_cap,
    multichain_geometry_anchor_evidence,
    preprocess_trajectory,
    prepare_v10_spatial_analysis_trajectories,
    read_actual_sampling_evidence,
    actual_sampling_from_role_evidence,
)
from .ensemble import (
    ENSEMBLE_LEGACY_NOTICE, compatibility_report_transaction,
    write_compatibility_report, run_ensemble_analysis,
)

LOG = logging.getLogger("autogmx.analysis")


@contextmanager
def _publication_transaction(root: Path, provenance=None, *, control_paths=()):
    """Open the shared commit-last publication transaction.

    All coordinator callers pass the run provenance so the pending marker is
    bound to the exact execution.  ``control_paths`` is reserved for the
    workflow's external final-report pair and is captured before callbacks
    mutate it.
    """
    if provenance is None:
        raise ValueError("Publication provenance is required")
    transaction = PublicationTransaction(
        root, provenance, control_paths=tuple(control_paths),
    )
    with transaction:
        yield transaction


def _configured_multimer_mode(config: Mapping[str, Any]) -> bool:
    analysis = config.get("analysis", {})
    raw = analysis.get("multimer_mode", False) if isinstance(analysis, Mapping) else False
    if type(raw) is not bool:
        raise ValidationError("analysis.multimer_mode must be true or false")
    return raw


def _configured_system_type(config: Mapping[str, Any]) -> str:
    environment = config.get("environment")
    environment = environment if isinstance(environment, Mapping) else {}
    return str(environment.get("system_type") or "protein-ligand")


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


def configured_rmsd_reference_mode(config: Mapping[str, Any]) -> str:
    """Return the validated RMSD reference policy for this analysis run.

    Unset configurations use the new execution default: the first frame of the
    final effective analysis trajectory. This is an execution behaviour only;
    historical XVG results never inherit it and are classified from their own
    recorded evidence instead.
    """
    analysis = config.get("analysis", {})
    analysis = analysis if isinstance(analysis, Mapping) else {}
    mode = str(analysis.get("rmsd_reference_mode") or "first_analyzed_frame").strip().lower()
    if mode not in {"tpr", "first_analyzed_frame"}:
        raise ValueError(
            f"Unsupported analysis.rmsd_reference_mode: {mode!r}; "
            "expected 'tpr' or 'first_analyzed_frame'"
        )
    return mode


_PRESENTATION_ANALYSIS_KEYS = frozenset({
    "language", "dpi", "figure_dpi", "plot_format", "figure_format",
    "animation_fps", "font", "font_family", "report_style",
    "report_format", "report_language", "figure_style",
})
_EXECUTION_ANALYSIS_KEYS = frozenset({"analysis_cpu_threads", "cpu_threads"})


def _planned_analysis_definition(
    *,
    config: Mapping[str, Any],
    tpr: Path,
    xtc: Path,
    edr: Path,
    index: Path,
    groups: Mapping[str, Any],
    selected_analyses: list[str],
    start_ns: float,
    end_ns: float | None,
    multimer_mode: bool,
    backend_fingerprint: Mapping[str, Any],
    capabilities: Mapping[str, Any] | None = None,
    coordinates: Path | None = None,
) -> tuple[dict[str, Any], str]:
    """Build the scientific request before any integrated-resume decision.

    Input content hashes are part of the planned identity.  Presentation-only
    options are intentionally removed so a language/DPI/report-style change
    can reuse compatible numeric results.
    """

    analysis = config.get("analysis", {})
    raw_options = dict(analysis) if isinstance(analysis, Mapping) else {}
    scientific_options = {
        str(key): value
        for key, value in raw_options.items()
        if str(key) not in _PRESENTATION_ANALYSIS_KEYS
        and str(key) not in _EXECUTION_ANALYSIS_KEYS
        and not str(key).startswith("presentation_")
    }
    # Normalize defaults that are scientific even when omitted from a legacy
    # config.  Keeping these in the planned payload makes default changes a
    # deliberate cache boundary instead of an accidental reuse.
    heavy_groups_available = bool(
        groups.get("Receptor_Heavy") is not None
        and all(
            groups.get(f"{name}_Heavy") is not None
            for name in legacy_ligand_group_names(groups)
        )
    )
    scientific_options.update({
        "rmsd_reference_mode": configured_rmsd_reference_mode(config),
        "pbc_policy": (
            MULTIMER_PBC_PIPELINE if multimer_mode else MONOMER_PBC_PIPELINE
        ),
        # The planned identity must already reflect the executable fallback
        # selected from the current index.  Otherwise a missing heavy group
        # could reuse a heavy-atom result while the command actually ran on
        # all atoms.
        "contact_atom_basis": (
            "heavy-atom" if heavy_groups_available else "all_atom_fallback"
        ),
        "contact_cutoff_nm": float(
            scientific_options.get("contact_cutoff_nm", 0.45) or 0.45
        ),
        "contact_heavy_groups_available": heavy_groups_available,
        "pca_mass_weighting": bool(
            scientific_options.get("pca_mass_weighting", False)
        ),
        "pca_fit_policy": str(
            scientific_options.get("pca_fit_policy", "AutoGMX preprocessing")
        ),
        "pca_pbc_policy": str(
            scientific_options.get("pca_pbc_policy", "AutoGMX preprocessing")
        ),
        "pca_selection": str(
            scientific_options.get("pca_selection", "Backbone")
        ),
        "cluster_method": str(
            scientific_options.get("cluster_method", "gromos")
        ),
        "cluster_cutoff_nm": float(
            scientific_options.get("cluster_cutoff_nm", 0.2) or 0.2
        ),
        "heavy_analysis_sampling_mode": str(
            scientific_options.get("heavy_analysis_sampling_mode", "auto")
        ),
        "heavy_analysis_max_frames": int(
            scientific_options.get("max_analysis_frames", 5000) or 0
        ),
        "sasa_mode": str(
            scientific_options.get("sasa_mode", "complex-context-plus-isolated")
        ),
        "sasa_assembly_policy": str(
            scientific_options.get("sasa_assembly_policy", "auto")
        ),
        "sasa_probe_radius_nm": (
            scientific_options.get("sasa_probe_radius_nm")
            if scientific_options.get("sasa_probe_radius_nm") is not None
            else "gromacs_default"
        ),
        "sasa_ndots": (
            scientific_options.get("sasa_ndots")
            if scientific_options.get("sasa_ndots") is not None
            else "gromacs_default"
        ),
        "hbond_backend": str(
            scientific_options.get("hbond_backend", "capability-resolved")
        ),
        "hbond_definition": str(
            scientific_options.get("hbond_definition", "backend-default-geometry")
        ),
        "analysis_implementation_generation": ANALYSIS_IMPLEMENTATION_GENERATION,
        "pca_split_half_overlap_method": (
            "covar-trr-canonical-subspace-svd-v1"
        ),
        "resolved_command_provenance_contract": "exact-argv-v1",
        "fel_coordinates": str(
            scientific_options.get("fel_coordinates", "PC1/PC2")
        ),
        "fel_temperature_K": scientific_options.get("temperature_K"),
        "dccm_definition": str(
            scientific_options.get("dccm_definition", "C-alpha covariance")
        ),
        "multimer_analysis_policy": (
            MULTIMER_PBC_PIPELINE if multimer_mode else MONOMER_PBC_PIPELINE
        ),
        "scientific_backend_fingerprint": dict(backend_fingerprint),
    })
    scientific_options.update(planned_metric_definitions(
        selected_analyses, index=index,
        ligand_groups=(
            legacy_ligand_group_names(groups)
            or (["Ligand"] if groups.get("Ligand") is not None else [])
        ),
        capabilities=capabilities or {"features": {"gromacs_version": backend_fingerprint.get("gromacs_version")}},
        contact_cutoff_nm=float(scientific_options["contact_cutoff_nm"]),
        contact_atom_basis=str(scientific_options["contact_atom_basis"]),
        receptor_group="Protein" if groups.get("Protein") is not None else "Nucleic",
        p450_mode=bool(config.get("p450")),
        system_type=_configured_system_type(config),
        sasa_assembly_policy=str(scientific_options.get("sasa_assembly_policy") or "auto"),
        probe_radius_nm=(
            float(scientific_options["sasa_probe_radius_nm"])
            if scientific_options["sasa_probe_radius_nm"] != "gromacs_default" else None
        ),
        ndots=(
            int(scientific_options["sasa_ndots"])
            if scientific_options["sasa_ndots"] != "gromacs_default" else None
        ),
    ))
    inputs = {
        "tpr": {"sha256": hash_file_sha256(tpr), "format": tpr.suffix.casefold()},
        "trajectory": {"sha256": hash_file_sha256(xtc), "format": xtc.suffix.casefold()},
        "energy": {"sha256": hash_file_sha256(edr), "format": edr.suffix.casefold()},
        "index": {"sha256": hash_file_sha256(index), "format": index.suffix.casefold()},
    }
    if coordinates is not None:
        inputs["coordinates"] = {"sha256": hash_file_sha256(coordinates),
                                 "format": coordinates.suffix.casefold()}
    planned = build_planned_analysis_definition(
        inputs=inputs,
        selected_analyses=selected_analyses,
        time_range_ns={"start": start_ns, "end": end_ns},
        scientific_options=scientific_options,
        groups={
            key: value for key, value in groups.items()
            if key in {
                "System", "Complex", "Protein", "Nucleic", "Backbone",
                "Solute", "C-alpha", "Receptor_Heavy", "Multimer_Aggregate",
            } or str(key).startswith("Ligand")
        },
        multimer_mode=multimer_mode,
    )
    return planned, planned_analysis_definition_digest(planned)


def _input_content_identity(paths: list[Path]) -> dict[str, dict[str, str]]:
    roles = ("tpr", "trajectory", "energy", "index")
    return {
        role: {"sha256": hash_file_sha256(path), "format": path.suffix.casefold()}
        for role, path in zip(roles, paths, strict=True)
    }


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
    component_ligand_groups = sorted(
        (str(name) for name in groups
         if str(name).startswith("Ligand_Component_")
         and str(name).removeprefix("Ligand_Component_").isdigit()),
        key=lambda name: int(name.removeprefix("Ligand_Component_")),
    )
    component_group_ids = {
        group: str(ligand_ids[position - 1])
        for position, group in enumerate(component_ligand_groups, 1)
        if position <= len(ligand_ids)
    }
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
    primary_id = primary_ligand_id(config)
    primary_group = next(
        (group for group, component_id in ligand_component_ids.items()
         if component_id == primary_id),
        next(iter(legacy_ligand_group_names(groups)), "") if primary_id else "",
    )
    if primary_id and not primary_group:
        ligand_data = config.get("ligands", {})
        primary_definition = ligand_data.get(primary_id, {}) if isinstance(ligand_data, Mapping) else {}
        primary_resname = str(primary_definition.get("residue_name") or "") if isinstance(primary_definition, Mapping) else ""
        primary_group = "Ligand_" + re.sub(r"[^A-Za-z0-9_.-]+", "_", primary_resname) if primary_resname else ""
    return {
        "topology": str(topology),
        "receptor_group": receptor_group,
        "receptor_component_ids": receptor_ids,
        "receptor_name": (
            "蛋白受体" if receptor_group == "Protein" else "核酸受体"
        ),
        "ligand_groups": ligand_groups,
        "ligand_component_ids": ligand_component_ids,
        "component_group_ids": component_group_ids,
        "ligand_names": ligand_names,
        "primary_ligand_group": primary_group,
        "primary_ligand_component_id": primary_id,
        "trajectory_fit_selection": (
            "Backbone" if groups.get("Backbone") is not None else "Solute"
        ),
        "rmsd_reference_mode": configured_rmsd_reference_mode(config),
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
    planned_definition_digest: str | None = None,
    backend_fingerprint: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    # Validate root-bound ownership before historical relocation can write a
    # published plan. Schema-2 controls are never rebound outside a publisher.
    generation = publication_gate_before(summary_path.parent)
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"analysis summary is unreadable: {exc}"
    if not isinstance(summary, dict) or int(summary.get("replica_analyzed", 0)) != replica:
        return None, "analysis summary replica identity does not match"
    stored_root = Path(str(summary.get("output_root") or summary_path.parent)).expanduser()
    current_root = summary_path.parent.resolve()
    if summary.get("project_root"):
        stored_project_root = Path(str(summary["project_root"])).expanduser()
    elif summary_path.parent.name.startswith("replica_"):
        stored_project_root = summary_path.parent.parent.parent
    else:
        stored_project_root = summary_path.parent.parent
    if summary_path.parent.name.startswith("replica_"):
        current_project_root = summary_path.parent.parent.parent.resolve()
    else:
        current_project_root = summary_path.parent.parent.resolve()

    def relocated_path(raw: Any) -> Path:
        recorded = Path(str(raw)).expanduser()
        try:
            relative = recorded.relative_to(stored_root)
        except ValueError:
            return recorded.resolve() if recorded.is_file() else recorded
        relocated = current_root / relative
        if current_root != stored_root and relocated.is_file():
            return relocated.resolve()
        return recorded.resolve() if recorded.is_file() else relocated

    def relocate_value(value: Any) -> Any:
        if isinstance(value, str):
            recorded = Path(value).expanduser()
            if recorded.is_absolute():
                try:
                    project_relative = recorded.relative_to(stored_project_root)
                except ValueError:
                    project_relative = None
                if project_relative is not None:
                    project_candidate = current_project_root / project_relative
                    if project_candidate.exists():
                        return str(project_candidate.resolve())
                relocated_output = relocated_path(recorded)
                if relocated_output != recorded:
                    return str(relocated_output)
            return value
        if isinstance(value, Mapping):
            return {key: relocate_value(item) for key, item in value.items()}
        if isinstance(value, list):
            return [relocate_value(item) for item in value]
        if isinstance(value, tuple):
            return tuple(relocate_value(item) for item in value)
        return value

    summary = relocate_value(summary)
    summary["relocation_revalidated"] = stored_root.resolve() != current_root
    if backend_fingerprint is not None:
        if backend_fingerprint.get("resolved") is not True:
            return None, (
                "SCIENTIFIC_BACKEND_CACHE_MISS: current GROMACS scientific backend "
                "fingerprint is unresolved"
            )
        stored_backend = summary.get("scientific_backend_fingerprint")
        if not isinstance(stored_backend, Mapping):
            try:
                old_plan = json.loads(
                    relocated_path(summary.get("analysis_plan") or "").read_text(
                        encoding="utf-8"
                    )
                )
                stored_backend = old_plan.get("scientific_backend_fingerprint")
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                stored_backend = None
        if not isinstance(stored_backend, Mapping) or dict(stored_backend) != dict(
            backend_fingerprint
        ):
            return None, (
                "SCIENTIFIC_BACKEND_CACHE_MISS: current scientific backend fingerprint "
                "differs from or is absent in the stored analysis"
            )
    if planned_definition_digest is not None:
        stored_planned = str(
            summary.get("planned_analysis_definition_digest")
            or summary.get("planned_definition_digest")
            or ""
        )
        if not stored_planned:
            plan_digest = ""
            try:
                plan_payload = json.loads(
                    relocated_path(summary.get("analysis_plan") or "").read_text(
                        encoding="utf-8"
                    )
                )
                plan_digest = str(
                    plan_payload.get("planned_analysis_definition_digest")
                    or plan_payload.get("planned_definition_digest")
                    or ""
                )
            except (OSError, ValueError, TypeError):
                plan_digest = ""
            stored_planned = plan_digest
        if stored_planned != planned_definition_digest:
            return None, (
                "SCIENTIFIC_CACHE_MISS: planned AnalysisDefinitionDigest differs "
                f"(stored={stored_planned or 'missing'}, current={planned_definition_digest})"
            )
        # New summaries also persist a realized definition.  Its embedded
        # planned payload is an independent lineage check: a hand-edited or
        # partially upgraded summary must not pass solely because its
        # top-level digest was copied forward.  Legacy summaries without this
        # field remain readable but are handled by the existing unverified
        # adoption/trust gate.
        realized = summary.get("realized_analysis_definition")
        if isinstance(realized, Mapping):
            try:
                realized = resolve_metadata_references(realized, summary)
            except MetadataReferenceError as exc:
                return None, f"SCIENTIFIC_CACHE_MISS: invalid realized definition reference: {exc}"
            realized_planned = realized.get("planned_definition")
            if isinstance(realized_planned, Mapping):
                try:
                    embedded_digest = planned_analysis_definition_digest(
                        realized_planned
                    )
                except (TypeError, ValueError):
                    embedded_digest = ""
                if embedded_digest != planned_definition_digest:
                    return None, (
                        "SCIENTIFIC_CACHE_MISS: realized definition embeds a "
                        "different PlannedAnalysisDefinitionDigest"
                    )
    plan_path = relocated_path(summary.get("analysis_plan") or "")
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
    stored_identity = plan.get("input_content_identity")
    try:
        current_identity = _input_content_identity(analysis_inputs)
    except OSError as exc:
        return None, f"analysis input content identity cannot be verified: {exc}"
    if stored_identity is None and planned_definition_digest is None and backend_fingerprint is None:
        legacy_inputs = plan.get("inputs") or plan.get("input_files")
        expected_paths = {
            "topology": analysis_inputs[0], "trajectory": analysis_inputs[1],
            "energy": analysis_inputs[2], "index": analysis_inputs[3],
        }
        if not isinstance(legacy_inputs, Mapping) or any(
            relocated_path(legacy_inputs.get(key) or "").resolve() != path.resolve()
            for key, path in expected_paths.items()
        ):
            return None, "legacy analysis plan inputs do not match current production files"
    elif not isinstance(stored_identity, Mapping) or dict(stored_identity) != current_identity:
        return None, (
            "SCIENTIFIC_CACHE_MISS: role-matched analysis input content identity "
            "differs or is missing"
        )
    current_locations = {
        role: str(path.resolve())
        for role, path in zip(
            ("tpr", "trajectory", "energy", "index"),
            analysis_inputs,
            strict=True,
        )
    }
    current_plan_inputs = {
        "topology": current_locations["tpr"],
        "trajectory": current_locations["trajectory"],
        "energy": current_locations["energy"],
        "index": current_locations["index"],
    }
    if (
        plan.get("input_locations") != current_locations
        or any((plan.get("inputs") or {}).get(role) != value for role, value in current_plan_inputs.items())
    ):
        if generation is not None:
            return None, "SCIENTIFIC_CACHE_MISS: schema-2 plan locations require owned republication"
        plan["input_locations"] = current_locations
        plan["inputs"] = {**(plan.get("inputs") or {}), **current_plan_inputs}
        atomic_write_json(plan_path, plan)
    summary["input_content_identity"] = current_identity
    summary["input_locations"] = current_locations
    input_summary = summary.get("inputs")
    if isinstance(input_summary, Mapping):
        input_summary = dict(input_summary)
        for role in ("topology", "trajectory", "energy", "index"):
            if role in current_locations:
                input_summary[role] = current_locations[role]
        summary["inputs"] = input_summary
    if planned_definition_digest is not None:
        roles = summary.get("trajectory_roles")
        try:
            roles = resolve_metadata_references(roles, summary)
        except MetadataReferenceError as exc:
            return None, f"SCIENTIFIC_CACHE_MISS: invalid trajectory role reference: {exc}"
        if not isinstance(roles, Mapping):
            return None, "SCIENTIFIC_CACHE_MISS: trajectory role evidence is absent"
        for role in ("geometry", "aligned", "SASAAnalysisTrajectory", "ReceptorRelativeLigandTrajectory"):
            evidence = roles.get(role)
            if evidence is None and role in {"SASAAnalysisTrajectory", "ReceptorRelativeLigandTrajectory"}:
                continue
            if not isinstance(evidence, Mapping) or not evidence.get("path") or not evidence.get("sha256"):
                return None, f"SCIENTIFIC_CACHE_MISS: {role} trajectory evidence is incomplete"
            path = relocated_path(evidence["path"])
            try:
                valid_hash = path.is_file() and hash_file_sha256(path) == evidence["sha256"]
            except OSError:
                valid_hash = False
            if not valid_hash:
                return None, f"SCIENTIFIC_CACHE_MISS: {role} trajectory content hash differs"
        planned_options = summary.get("planned_analysis_definition")
        planned_options = planned_options.get("scientific_options") if isinstance(planned_options, Mapping) else {}
        planned_options = planned_options if isinstance(planned_options, Mapping) else {}
        planned_roles = planned_options.get("metric_trajectory_role")
        planned_roles = planned_roles if isinstance(planned_roles, Mapping) else {}
        required_derived_roles = set()
        if "sasa" in planned_roles:
            required_derived_roles.add("SASAAnalysisTrajectory")
        if isinstance(planned_options.get("ligand_image_definition"), Mapping):
            required_derived_roles.add("ReceptorRelativeLigandTrajectory")
        if not required_derived_roles <= set(roles):
            return None, "SCIENTIFIC_CACHE_MISS: required V10 spatial trajectory evidence is absent"
        if roles["aligned"].get("parent_sha256") != roles["geometry"].get("sha256"):
            return None, "SCIENTIFIC_CACHE_MISS: aligned trajectory lineage differs"
    referenced: list[Path] = []
    processed = summary.get("processed")
    if isinstance(processed, Mapping):
        referenced.extend(relocated_path(path) for path in processed.values())
    standard = summary.get("standard")
    if isinstance(standard, Mapping) and isinstance(standard.get("produced"), list):
        referenced.extend(relocated_path(path) for path in standard["produced"])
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
    planned_definition_digest: str | None = None,
    backend_fingerprint: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Load or safely adopt a completed replica; preserve conflicting results."""
    publication_gate_before(summary_path.parent)
    marker_name = f"analysis_r{replica:03d}"
    multimer_mode = _configured_multimer_mode(config)

    def verified_summary(summary: dict[str, Any]) -> dict[str, Any]:
        loaded = load_snapshot_or_legacy(summary_path.parent)
        if loaded.status is AnalysisStatus.LEGACY_UNVERIFIED:
            # Adoption establishes file continuity, not scientific trust.
            summary["trust_status"] = AnalysisStatus.LEGACY_UNVERIFIED.value
            summary["requires_reanalysis"] = True
            return summary
        if loaded.status is not AnalysisStatus.SUCCESS or loaded.snapshot is None:
            raise ValidationError(
                f"Existing analysis trust snapshot is invalid: {loaded.failure}. "
                "Files were preserved; reanalysis is required before strict comparison."
            )
        summary["trust_status"] = AnalysisStatus.SUCCESS.value
        summary["requires_reanalysis"] = False
        return summary

    if checkpoints.is_complete(
        marker_name, [summary_path], inputs=analysis_inputs,
    ):
        summary, reason = _validate_analysis_summary(
            summary_path, replica=replica, analysis_inputs=analysis_inputs,
            multimer_mode=multimer_mode,
            planned_definition_digest=planned_definition_digest,
            backend_fingerprint=backend_fingerprint,
        )
        if summary is None:
            if reason.startswith(("SCIENTIFIC_CACHE_MISS:", "SCIENTIFIC_BACKEND_CACHE_MISS:")):
                recovery.record(marker_name, "cache-miss", reason, files=[summary_path])
                return None
            raise ValidationError(reason)
        summary = verified_summary(summary)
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
        planned_definition_digest=planned_definition_digest,
        backend_fingerprint=backend_fingerprint,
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
    current_identity = _input_content_identity(analysis_inputs) if summary is not None else None
    relocated_summary_valid = bool(
        summary is not None
        and marker.is_file()
        and summary.get("input_content_identity") == current_identity
        and summary.get("relocation_revalidated") is True
    )
    if summary is not None and (
        (production_valid and (legacy_marker_valid or summary_is_newer))
        or relocated_summary_valid
    ):
        summary = verified_summary(summary)
        validation = (
            "relocated project revalidated by role-matched input content hashes, "
            "planned/backend definition, outputs, and trust snapshot"
            if relocated_summary_valid else
            "legacy analysis marker plus validated production checkpoint"
            if legacy_marker_valid else
            "validated production checkpoint, matching plan and output chronology"
        )
        checkpoints.adopt_existing(
            marker_name, [summary_path], inputs=analysis_inputs,
            validated_by=validation,
            evidence={
                "replica": replica,
                "summary_validation": reason,
                "relocated_project_content_revalidation": relocated_summary_valid,
            },
        )
        recovery.record(
            marker_name, "recovered", validation, files=[summary_path, *analysis_inputs],
        )
        return summary
    if reason.startswith(("SCIENTIFIC_CACHE_MISS:", "SCIENTIFIC_BACKEND_CACHE_MISS:")):
        recovery.record(
            marker_name, "cache-miss", reason, files=[summary_path, *analysis_inputs],
        )
        return None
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


@with_strong_file_identity_scope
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
    publication_callback: Callable[[], None] | None = None,
    publication_control_paths: tuple[Path, ...] = (),
) -> dict[str, Any]:
    """Run the complete configured analysis for one independent replica."""
    runner.raise_if_cancelled()
    from .input_binding import (
        AnalysisExecutionBoundary, BoundAnalysisRunner, admit_preprocessed_trajectories,
        admit_heavy_trajectory, admit_spatial_trajectories,
    )
    tpr, xtc, edr = production_files(project_root, config, replica=replica)
    missing = [str(path) for path in (tpr, xtc, edr) if not path.is_file()]
    if missing:
        raise FileNotFoundError("Production outputs required for analysis are missing: " + ", ".join(missing))
    index = project_root / "config" / "index.ndx"
    coordinates = tpr.with_suffix(".gro")
    boundary = AnalysisExecutionBoundary(analysis_root, {
        "topology": tpr, "trajectory": xtc, "energy": edr,
        "index": index, "coordinates": coordinates,
    }, dataset_id=f"replica:{replica}")
    runner = BoundAnalysisRunner(runner, boundary)
    LOG.info("PROVENANCE_POLICY_PREFLIGHT: PASS; Dataset: replica %s; Source inputs: %s; Output directory: %s",
             replica, boundary.sources, boundary.root)
    boundary.source_identity()
    analysis_inputs = [tpr, xtc, edr, index]
    summary_path = analysis_root / "analysis_summary.json"
    groups = read_index_groups(index)
    analysis_options = dict(config.get("analysis", {}))
    # Scientific defaults are normalized before resume/cache validation so a
    # stored result can never be adopted before the current observable is
    # known.  Presentation fields remain outside this planned identity.
    analysis_options["contact_cutoff_nm"] = float(
        analysis_options.get("contact_cutoff_nm", 0.45) or 0.45
    )
    analysis_options["pca_mass_weighting"] = bool(
        analysis_options.get("pca_mass_weighting", False)
    )
    analysis_options["cluster_cutoff_nm"] = float(
        analysis_options.get("cluster_cutoff_nm", 0.2) or 0.2
    )
    analysis_options["rmsd_reference_mode"] = configured_rmsd_reference_mode(config)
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
    from .standalone import (
        ALL_ANALYSES,
        AnalysisInputs,
        choose_analysis_sampling,
        estimate_analysis_command_count,
    )
    capabilities_path = analysis_root / "logs" / "gromacs_analysis_capabilities.json"
    capabilities = probe_analysis_features(
        gmx,
        runner,
        capabilities_path,
        cwd=analysis_root / "logs",
    )
    backend_fingerprint = scientific_backend_fingerprint(capabilities)
    analysis_options["scientific_backend_fingerprint"] = backend_fingerprint
    analysis_options["p450_mode"] = bool(config.get("p450"))
    selected_analyses = [
        name for name in ALL_ANALYSES if bool(analysis_options.get(name))
    ]
    planned_definition, planned_definition_digest = _planned_analysis_definition(
        config=config, tpr=tpr, xtc=xtc, edr=edr, index=index, groups=groups,
        selected_analyses=selected_analyses, start_ns=start_ns, end_ns=end_ns,
        multimer_mode=multimer_mode,
        backend_fingerprint=backend_fingerprint,
        capabilities=capabilities,
        coordinates=coordinates,
    )
    recovered = _load_resumable_replica_summary(
        project_root, config, checkpoints, replica=replica,
        summary_path=summary_path, analysis_inputs=analysis_inputs,
        recovery=RecoveryReport(project_root),
        planned_definition_digest=planned_definition_digest,
        backend_fingerprint=backend_fingerprint,
    )
    if recovered is not None:
        boundary.source_identity()
        if publication_callback is not None:
            publication_callback()
        return recovered

    # A published generation must stay verifiable until its replacement commits.
    # Keep the stable publication root, but isolate new trajectories and measurements.
    data_root = analysis_root
    if (analysis_root / "manifest" / "artifact_manifest.json").exists():
        previous = load_snapshot_or_legacy(analysis_root)
        if previous.status is not AnalysisStatus.SUCCESS or previous.snapshot is None:
            raise ValidationError(f"Existing analysis trust snapshot is invalid: {previous.failure}")
        data_root = Path(tempfile.mkdtemp(prefix="reanalysis-", dir=analysis_root))
        plots_root = plots_root / data_root.name

    start_ps = max(0.0, start_ns * 1000.0)
    end_ps = None if end_ns is None else end_ns * 1000.0

    sampling = choose_analysis_sampling(
        tpr,
        xtc,
        (0 if analysis_options.get("heavy_analysis_sampling_mode", "auto") == "full"
         else int(analysis_options.get("max_analysis_frames", 5000) or 0)),
        start_ps=start_ps,
        end_ps=end_ps,
        cache_path=analysis_root / ".analysis_cache" / "sampling.json",
    )
    preflight_profile = build_trajectory_capability_profile(
        sampling.get("selected_interval_frames"), selected_analyses,
        reference_mode=str(analysis_options.get("rmsd_reference_mode") or "first_analyzed_frame"),
        selected_start_ps=start_ps, selected_end_ps=end_ps,
    )
    sampling["trajectory_capability_preflight"] = preflight_profile.as_dict()
    sampling_path = data_root / "analysis_sampling.json"
    sampling_path.parent.mkdir(parents=True, exist_ok=True)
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
    analysis_options["gromacs_analysis_features"] = dict(
        capabilities.get("features") or {}
    )
    analysis_options.setdefault("prefer_batch_distance", True)
    analysis_options.setdefault("prefer_batch_mindist", True)
    analysis_options["gromacs_capabilities_record"] = str(capabilities_path)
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
            else MONOMER_PBC_PIPELINE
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
                "dataset_id": f"replica:{replica}",
                "topology": str(tpr),
                "trajectory": str(xtc),
                "coordinates": str(coordinates),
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
            multimer_mode=multimer_mode,
            contact_cutoff_nm=float(analysis_options.get("contact_cutoff_nm", 0.45)),
            contact_atom_basis=str(
                planned_definition.get("scientific_options", {}).get(
                    "contact_atom_basis", "heavy-atom"
                )
            ),
            pca_mass_weighting=bool(analysis_options.get("pca_mass_weighting", False)),
            cluster_cutoff_nm=float(analysis_options.get("cluster_cutoff_nm", 0.2)),
        )
    analysis_plan.update({
        "execution_binding": boundary.as_dict(),
        "multimer_mode": multimer_mode,
        "aggregate_group": aggregate_group,
        "aggregate_fingerprint": aggregate_fingerprint,
        "pbc_pipeline": analysis_options["pbc_pipeline"],
        "planned_analysis_definition": planned_definition,
        "planned_analysis_definition_digest": planned_definition_digest,
        "planned_definition_digest": planned_definition_digest,
        "scientific_backend_fingerprint": backend_fingerprint,
        "input_locations": {
            role: str(path.resolve())
            for role, path in zip(
                ("tpr", "trajectory", "energy", "index"),
                analysis_inputs,
                strict=True,
            )
        },
    })
    analysis_plan["scientific_definition"].update({
        key: planned_definition["scientific_options"][key]
        for key in ("metric_trajectory_role", "metric_pbc_policy", "contact_definition", "sasa_surface", "sasa_spatial_definition", "sasa_observables", "sasa_observable_definition_digests", "ligand_image_definition", "ligand_positional_observable_definition_digests", "selection_identities")
        if key in planned_definition["scientific_options"]
    })
    analysis_plan["input_content_identity"] = _input_content_identity(analysis_inputs)
    plan_path = analysis_root / "analysis_plan.json"
    processed = preprocess_trajectory(
        gmx, tpr, xtc, index, data_root / "processed", groups, runner,  # type: ignore[arg-type]
        frame_stride=int(sampling.get("frame_stride", 1)),
        start_ps=start_ps,
        end_ps=end_ps,
        capture_effective_reference=(
            analysis_options["rmsd_reference_mode"] == "first_analyzed_frame"
            and (
                "rmsd" not in preflight_profile.decisions
                or preflight_profile.decisions["rmsd"].runnable
            )
        ),
        generate_complex_only=bool(
            analysis_options.get("generate_complex_only_trajectory", False)
        ),
        multimer_mode=multimer_mode,
    )
    admit_preprocessed_trajectories(boundary, processed)
    requested_max_frames = int(
        analysis_options.get("max_analysis_frames", 5000) or 0
    )
    heavy_sampling_mode = str(
        analysis_options.get("heavy_analysis_sampling_mode", "auto")
    )
    if heavy_sampling_mode not in {"auto", "full", "capped"}:
        raise ValueError("heavy_analysis_sampling_mode must be auto, full, or capped")
    heavy_limit = max(0, requested_max_frames)
    heavy_sampling = prepare_heavy_analysis_trajectory(
        gmx,
        tpr,
        processed["fitted"],
        index,
        data_root / "processed" / "heavy",
        groups,
        runner,
        estimated_frames=sampling.get("source_interval_frame_count", sampling.get("selected_interval_frames")),
        max_frames=heavy_limit,
        sampling_mode=heavy_sampling_mode,
        source_interval_frames=sampling.get("source_interval_frame_count", sampling.get("selected_interval_frames")),
        planned_stride=int(sampling.get("frame_stride", 1)),
    )
    admit_heavy_trajectory(boundary, heavy_sampling, Path(processed["fitted"]))
    sampling["heavy_analyses"] = {
        key: (str(value) if isinstance(value, Path) else value)
        for key, value in heavy_sampling.items()
    }
    try:
        sampling["actual_sampling"] = actual_sampling_from_role_evidence(
            Path(processed["fitted"]),
            (processed.get("trajectory_roles") or {}).get("aligned"),
            expected_stride=1,
        ).as_dict()
    except (ImportError, OSError, ValueError, TypeError, StopIteration) as exc:
        sampling["actual_sampling"] = {"status": "UNAVAILABLE", "reason": str(exc)}
    if Path(str(heavy_sampling["trajectory"])) != Path(str(processed["fitted"])):
        try:
            sampling["heavy_analyses"]["actual_sampling"] = read_actual_sampling_evidence(
                Path(str(heavy_sampling["trajectory"])),
                expected_stride=heavy_sampling.get("frame_stride", 1),
            ).as_dict()
        except (ImportError, OSError, ValueError, TypeError) as exc:
            sampling["heavy_analyses"]["actual_sampling"] = {
                "status": "UNAVAILABLE", "reason": str(exc),
            }
    else:
        sampling["heavy_analyses"]["actual_sampling"] = dict(
            sampling.get("actual_sampling") or {}
        )
    validate_heavy_sampling_cap(
        heavy_sampling, sampling["heavy_analyses"]["actual_sampling"],
    )
    analysis_plan["execution_binding"] = boundary.as_dict()
    analysis_plan["sampling"] = dict(sampling)
    analysis_plan["actual_sampling"] = dict(sampling.get("actual_sampling") or {})
    analysis_plan["heavy_analysis_sampling"] = dict(sampling.get("heavy_analyses") or {})
    analysis_plan["effective_trajectory"] = {
        key: str(value) for key, value in processed.items()
        if isinstance(value, (str, Path))
    }
    analysis_plan["reference_roles"] = dict(processed.get("reference_roles") or {})
    analysis_plan["trajectory_roles"] = dict(processed.get("trajectory_roles") or {})
    analysis_plan["scientific_definition"].update({
        "geometry_trajectory_hash": (processed.get("trajectory_roles") or {}).get("geometry", {}).get("sha256"),
        "aligned_trajectory_hash": (processed.get("trajectory_roles") or {}).get("aligned", {}).get("sha256"),
        "contact_cutoff_nm": float(analysis_options.get("contact_cutoff_nm", 0.45)),
        "pca_mass_weighting": bool(analysis_options.get("pca_mass_weighting", False)),
        "cluster_cutoff_nm": float(analysis_options.get("cluster_cutoff_nm", 0.2)),
        "rmsd_reference_mode": analysis_options.get("rmsd_reference_mode"),
        "actual_sampling_evidence": dict(sampling.get("actual_sampling") or {}),
        **{
            key: planned_definition["scientific_options"][key]
            for key in ("metric_trajectory_role", "metric_pbc_policy", "contact_definition", "sasa_surface", "sasa_spatial_definition", "sasa_observables", "sasa_observable_definition_digests", "ligand_image_definition", "ligand_positional_observable_definition_digests", "selection_identities")
            if key in planned_definition["scientific_options"]
        },
    })
    plan_path = analysis_root / "analysis_plan.json"
    analysis_options["trajectory_preprocessed_time_range"] = True
    analysis_options["analysis_reference_structure"] = str(
        processed["reference"]
    )
    analysis_options["geometry_analysis_trajectory"] = str(processed["geometry"])
    analysis_options["geometry_reference_structure"] = str(processed["geometry_reference"])
    analysis_options["trajectory_role_evidence"] = dict(
        processed.get("trajectory_roles") or {}
    )
    analysis_options["geometry_analysis_sampling"] = dict(sampling.get("actual_sampling") or {})
    analysis_options["trajectory_reference_roles"] = dict(
        processed.get("reference_roles") or {}
    )
    analysis_options["effective_pbc_reference"] = str(
        processed.get("pbc_reference", "")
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
    try:
        spatial_analysis = prepare_v10_spatial_analysis_trajectories(
            gmx, Path(processed["geometry_reference"]), Path(processed["geometry"]),
            Path(processed["geometry_reference"]), index,
            data_root / "processed" / "spatial", groups, runner,
            system_type=_configured_system_type(config),
            sasa_assembly_policy=str(analysis_options.get("sasa_assembly_policy") or "auto"),
            prepare_sasa="sasa" in selected_analyses,
            prepare_ligand_pose=(bool(ligand_groups) and bool({"rmsd", "rmsf"} & set(selected_analyses))),
            multichain_geometry_evidence=multichain_geometry_anchor_evidence(
                processed, multimer_mode=multimer_mode,
            ),
        )
    except (ImportError, OSError, ValueError, TypeError, StopIteration) as exc:
        spatial_analysis = {
            "trajectory_roles": {}, "analysis_commands": {},
            "sasa_spatial_definition": {
                "status": "INVALID", "code": "SASA_ASSEMBLY_INPUT_INVALID",
                "reason": str(exc), "geometry_validation_status": "INVALID",
            } if "sasa" in selected_analyses else None,
            "ligand_image_definition": {
                "status": "INVALID", "code": "LIGAND_RELATIVE_IMAGE_UNAVAILABLE",
                "reason": str(exc), "trajectory_role": "ReceptorRelativeLigandTrajectory",
                "image_anchor": "Receptor", "pocket_tether": False,
            } if bool({"rmsd", "rmsf"} & set(selected_analyses)) else None,
        }
        LOG.warning("V10 spatial trajectory preparation failed closed: %s", exc)
    admit_spatial_trajectories(boundary, spatial_analysis, Path(processed["geometry"]))
    processed["spatial_analysis"] = spatial_analysis
    processed["trajectory_roles"].update(spatial_analysis.get("trajectory_roles") or {})
    analysis_options["trajectory_role_evidence"] = dict(processed["trajectory_roles"])
    analysis_options["sasa_analysis_trajectory"] = str(spatial_analysis.get("sasa_analysis_trajectory") or "")
    analysis_options["receptor_relative_ligand_trajectory"] = str(
        spatial_analysis.get("receptor_relative_ligand_trajectory") or ""
    )
    analysis_options["sasa_spatial_definition"] = dict(spatial_analysis.get("sasa_spatial_definition") or {})
    analysis_options["ligand_image_definition"] = dict(spatial_analysis.get("ligand_image_definition") or {})
    analysis_plan["trajectory_roles"] = dict(processed["trajectory_roles"])
    analysis_plan["effective_trajectory"].update({
        key: str(value) for key, value in spatial_analysis.items()
        if isinstance(value, (str, Path))
    })
    analysis_plan["scientific_definition"].update({
        key: spatial_analysis[key] for key in (
            "sasa_spatial_definition", "ligand_image_definition",
        ) if isinstance(spatial_analysis.get(key), Mapping)
    })
    plan_path = analysis_root / "analysis_plan.json"
    role_counts: dict[str, int] = {}
    for role, record in (processed.get("trajectory_roles") or {}).items():
        if isinstance(record, Mapping) and isinstance(record.get("frame_count"), int):
            role_counts[str(role)] = int(record["frame_count"])
    heavy_actual_record = (sampling.get("heavy_analyses") or {}).get("actual_sampling") or {}
    if isinstance(heavy_actual_record.get("frame_count"), int):
        role_counts["heavy"] = int(heavy_actual_record["frame_count"])
    selected_count = (sampling.get("actual_sampling") or {}).get("frame_count")
    if not isinstance(selected_count, int):
        selected_count = sampling.get("selected_interval_frames")
    capability_profile = build_trajectory_capability_profile(
        selected_count, selected_analyses,
        reference_mode=str(analysis_options.get("rmsd_reference_mode") or "first_analyzed_frame"),
        selected_start_ps=start_ps, selected_end_ps=end_ps,
        role_frame_counts=role_counts, stage="realized",
    )
    realized_selection = capability_profile.realized_selection(selected_analyses)
    blocked_selection = {
        name: decision.as_dict() for name, decision in capability_profile.decisions.items()
        if not decision.runnable
    }
    for name in blocked_selection:
        analysis_options[name] = False
    analysis_options["trajectory_capability_profile"] = capability_profile.as_dict()
    analysis_plan["trajectory_capability"] = capability_profile.as_dict()
    analysis_plan["requested_analyses"] = list(selected_analyses)
    analysis_plan["realized_analyses"] = list(realized_selection)
    analysis_plan["not_applicable_analyses"] = blocked_selection
    plan_path = analysis_root / "analysis_plan.json"
    sampling["trajectory_capability_realized"] = capability_profile.as_dict()
    atomic_write_bytes(sampling_path, json.dumps(sampling, indent=2, ensure_ascii=False).encode("utf-8"))
    standard = run_standard_analyses(
        gmx, tpr, processed["fitted"], edr, index, data_root, groups,
        analysis_options, runner,  # type: ignore[arg-type]
    )
    apply_capability_to_standard_outcomes(standard, capability_profile)
    pbc_reference_path = Path(str(processed.get("pbc_reference", "")))
    try:
        pbc_reference_hash = hash_file_sha256(pbc_reference_path) if pbc_reference_path.is_file() else None
    except OSError:
        pbc_reference_hash = None
    standard["trajectory_validation"] = validate_scientific_evidence(
        "trajectory",
        {
            "pbc_pipeline": analysis_options.get("pbc_pipeline"),
            **(
                {
                    "effective_pbc_reference": str(pbc_reference_path),
                    "effective_pbc_reference_sha256": pbc_reference_hash,
                }
                if processed.get("pbc_reference") else {}
            ),
        },
    ).to_dict()
    standard["sampling_validation"] = validate_scientific_evidence(
        "sampling",
        {
            "actual_sampling": sampling.get("actual_sampling"),
            # The PBC-clean trajectory is reconstructed at native temporal
            # resolution. Compare evidence with the selected analysis
            # interval, not with a pre-reconstruction estimate or the later
            # optional heavy-analysis stride.
            "recorded_frame_count": sampling.get("selected_interval_frames"),
        },
    ).to_dict()
    pca_trace = next(
        (
            dict(trace)
            for trace in (standard.get("provenance") or {}).values()
            if isinstance(trace, Mapping) and trace.get("analysis") == "pca"
        ),
        None,
    )
    standard["pca_validation"] = validate_scientific_evidence(
        "pca",
        pca_trace or {
            "parameters": {
                "mass_weighted": bool(analysis_options.get("pca_mass_weighting", False)),
                "mwa_flag": "-mwa" if analysis_options.get("pca_mass_weighting") else None,
                "pbc_flag": None,
                "tool_fit_flag": [],
            },
            "actual_command": {
                "mass_weighted": bool(analysis_options.get("pca_mass_weighting", False)),
                "fit_flag": [],
                "pbc_flag": None,
            },
        },
    ).to_dict()
    pca_confidence_assessment = dict(
        (standard.get("pca_diagnostics") or {}).get("PCAConfidenceAssessment")
        or {}
    )
    standard["fel_validation"] = validate_scientific_evidence(
        "fel",
        {
            "low_confidence": standard["pca_validation"].get("status")
            in {AnalysisStatus.SUSPECT.value, AnalysisStatus.INVALID.value},
            "PCA_LOW_CONFIDENCE": standard["pca_validation"].get("code")
            == "PCA_LOW_CONFIDENCE",
            "PCAConfidenceAssessment": pca_confidence_assessment,
        },
    ).to_dict()
    for validation in (
        standard["trajectory_validation"], standard["sampling_validation"],
        standard["pca_validation"], standard["fel_validation"],
    ):
        if validation.get("status") not in {AnalysisStatus.SUCCESS.value, AnalysisStatus.WARNING.value}:
            standard.setdefault("warnings", []).append(
                f"{validation.get('code')}: {validation.get('message')}"
            )
    LOG.info(
        "Analysis execution modes: distance=%s, contacts=%s, warnings=%s",
        standard.get("distance_execution_mode"),
        standard.get("contact_execution_mode"),
        len(standard.get("warnings", [])),
    )
    animation: dict[str, Any] = {}
    run_animation = (bool(config.get("analysis", {}).get("trajectory_animation", False))
                     and "trajectory_animation" not in blocked_selection)
    if run_animation:
        runner.raise_if_cancelled()
        from .animation import generate_trajectory_animation

        animation = generate_trajectory_animation(
            tpr,
            processed["fitted"],
            data_root / "animation",
            max_frames=int(
                config.get("analysis", {}).get("animation_max_frames", 180)
            ),
            fps=int(config.get("analysis", {}).get("animation_fps", 20)),
            cancel_check=runner.raise_if_cancelled,
        )
    elif "trajectory_animation" in blocked_selection:
        decision = capability_profile.decisions["trajectory_animation"]
        animation = {"status": "NOT_APPLICABLE", "reason": decision.reason, "frame_count": decision.frame_count}
        standard.setdefault("analysis_outcomes", []).append({
            "id": "trajectory_animation:capability-gate", "analysis": "trajectory_animation",
            "target": "capability-gate", "status": "not-applicable",
            "outputs": [], "reason": decision.reason,
        })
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
        relative = path.relative_to(data_root).with_suffix("")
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
    pc12 = data_root / "pca" / "pc1_pc2.xvg"
    simulation_temperature = (config.get("simulation", {}) or {}).get("temperature_K")
    try:
        simulation_temperature = (
            None if simulation_temperature is None else float(simulation_temperature)
        )
    except (TypeError, ValueError):
        simulation_temperature = None
    pca_ok = outcome_was_produced(
        standard.get("analysis_outcomes", ()), "pca", "pc1-pc2-projection",
    )
    pca_usable = pca_ok and str(
        standard.get("pca_validation", {}).get("status") or ""
    ) != AnalysisStatus.INVALID.value

    def record_derived(analysis: str, outputs: list[str], reason: str | None = None) -> None:
        decision = capability_profile.decisions.get(analysis)
        status = (
            "not-applicable" if decision is not None and not decision.runnable else
            "upstream-missing" if not pca_usable else "failed" if reason else "produced"
        )
        outcome_id = f"{analysis}:pc1-pc2-projection"
        standard.setdefault("analysis_outcomes", []).append({
            "id": outcome_id, "analysis": analysis, "target": "pc1-pc2-projection",
            "status": status, "outputs": outputs,
            "reason": (
                decision.reason if status == "not-applicable" else
                "PCA projection was not produced or failed scientific validation"
                if not pca_usable else reason
            ),
            "capability_status": decision.status if decision else None,
            "frame_count": decision.frame_count if decision else None,
        })
        for output in outputs:
            standard.setdefault("provenance", {})[output] = {
                "analysis": analysis, "outcome_id": outcome_id, "status": status,
                "output": output, "source": str(pc12),
                "time_window_ns": {"start": start_ns, "end": end_ns},
                "temperature_K": simulation_temperature,
                "low_confidence": standard.get("pca_validation", {}).get("status") in {
                    AnalysisStatus.SUSPECT.value, AnalysisStatus.INVALID.value,
                },
                "PCA_LOW_CONFIDENCE": standard.get("pca_validation", {}).get(
                    "code"
                ) == "PCA_LOW_CONFIDENCE",
                "PCAConfidenceAssessment": pca_confidence_assessment,
            }

    if config.get("analysis", {}).get("free_energy_landscape", True) and pca_usable and "free_energy_landscape" not in blocked_selection:
        runner.raise_if_cancelled()
        try:
            landscape = [
                str(item) for item in free_energy_landscape(
                    pc12, data_root / "free_energy_landscape" / "pc1_pc2_fes",
                    simulation_temperature,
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
            record_derived("free_energy_landscape", landscape)
        except Exception as exc:
            plot_warnings.append(f"free-energy landscape: {exc}")
            record_derived("free_energy_landscape", [], str(exc))
    elif config.get("analysis", {}).get("free_energy_landscape", True):
        record_derived("free_energy_landscape", [])

    # Free-energy *basin* analysis (additive): reuse the same PC1/PC2 projection to
    # locate geometric FEL basins and map each to a representative frame. Purely
    # post-processing — it never alters the standard analysis flow above.
    basin_analysis: dict[str, Any] = {}
    if config.get("analysis", {}).get("free_energy_basins", True) and pca_usable and "free_energy_basins" not in blocked_selection:
        runner.raise_if_cancelled()
        try:
            from analysis.energy_landscape import analyze_energy_landscape
            basin_analysis = analyze_energy_landscape(
                pc12,
                data_root / "free_energy_landscape" / "pc1_pc2_basins",
                temperature_K=simulation_temperature,
                coordinate_names=("PC1", "PC2"),
                pca_confidence=pca_confidence_assessment,
            )
            record_derived("free_energy_basins", [
                *map(str, basin_analysis.get("outputs", [])),
                *([str(basin_analysis["summary_json"])] if basin_analysis.get("summary_json") else []),
            ])
        except Exception as exc:
            plot_warnings.append(f"free-energy basins: {exc}")
            record_derived("free_energy_basins", [], str(exc))
    elif config.get("analysis", {}).get("free_energy_basins", True):
        record_derived("free_energy_basins", [])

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
            groups, config, data_root / "free_energy", runner,  # type: ignore[arg-type]
        )
    qm_summary: dict[str, Any] | None = None
    qm_path = project_root / "analysis" / "qm" / "initial_substrate" / "qm_summary.json"
    if config.get("qm", {}).get("engine") == "gaussian":
        from workflow.gaussian_substrate import read_verified_gaussian_preparation
        qm_summary = read_verified_gaussian_preparation(project_root, config)
    elif config.get("qm", {}).get("enabled") and qm_path.is_file():
        qm_summary = json.loads(qm_path.read_text(encoding="utf-8"))
    runner.raise_if_cancelled()
    analysis_qc = append_analysis_quality(
        project_root, config, analysis_root=data_root,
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
    # Every independent replica owns its provenance and frozen numerical set.
    # Paths are normalized against the project, never used as run identity.
    coordinates = tpr.with_suffix(".gro")
    atoms, _box = parse_gro(coordinates)
    object_registry = {
        key: value for key, value in figure_context.items()
        if key not in {"topology", "time_range"}
    }
    object_registry.update({"multimer_mode": multimer_mode, "aggregate_group": aggregate_group})
    boundary.source_identity()
    provenance = build_run_provenance(
        root=analysis_root, project_id=project_root.name,
        workflow_version=__version__, analysis_version=__version__,
        tpr=tpr, source_trajectory=xtc, analysis_trajectory=Path(processed["fitted"]),
        input_structure=coordinates, system_atom_count=len(atoms),
        energy=edr, user_index=index,
        object_registry=object_registry, start_ps=start_ps, end_ps=end_ps,
        trajectory_frames=sampling.get("selected_interval_frames"),
        execution_id=(
            str(config.get("runtime", {}).get("execution_id"))
            if isinstance(config.get("runtime"), Mapping)
            and config.get("runtime", {}).get("execution_id")
            else None
        ),
    )
    if run_animation:
        from .animation import record_animation_outcome
        record_animation_outcome(standard, animation, provenance)
    realized_payload = {
        "input_identity": {
            "tpr_sha256": provenance.tpr.sha256,
            "source_trajectory_sha256": provenance.source_trajectory.sha256,
            "analysis_trajectory_sha256": provenance.analysis_trajectory.sha256,
            "energy_sha256": hash_file_sha256(edr),
            "index_sha256": hash_file_sha256(index),
        },
        "effective_trajectory": {
            "path": str(processed.get("fitted", "")),
            "sha256": provenance.analysis_trajectory.sha256,
        },
        "trajectory_roles": dict(processed.get("trajectory_roles") or {}),
        "spatial_analysis": dict(processed.get("spatial_analysis") or {}),
        "geometry_trajectory_hash": (processed.get("trajectory_roles") or {}).get("geometry", {}).get("sha256"),
        "aligned_trajectory_hash": (processed.get("trajectory_roles") or {}).get("aligned", {}).get("sha256"),
        "metric_definitions": {
            key: planned_definition["scientific_options"][key]
            for key in ("metric_trajectory_role", "metric_pbc_policy", "contact_definition", "sasa_surface", "sasa_spatial_definition", "sasa_observables", "sasa_observable_definition_digests", "ligand_image_definition", "ligand_positional_observable_definition_digests", "selection_identities")
            if key in planned_definition["scientific_options"]
        },
        "effective_reference": {
            "path": str(processed.get("reference", "")),
            "sha256": (
                hash_file_sha256(Path(str(processed["reference"])))
                if processed.get("reference") and Path(str(processed["reference"])).is_file()
                else None
            ),
        },
        "pbc_reference_roles": dict(processed.get("reference_roles") or {}),
        "actual_sampling": sampling,
        "actual_commands": {
            str(path): (
                trace.get("parameters", {}).get("actual_command")
                if isinstance(trace, Mapping) and isinstance(trace.get("parameters"), Mapping)
                else None
            )
            for path, trace in provenance_by_path.items()
        },
        "gromacs_capabilities": capabilities,
        "standard_provenance": provenance_by_path,
        "sasa_observable_definition_digests": {
            f"{(trace.get('parameters') or {}).get('observable_type')}::{trace.get('outcome_id')}":
                (trace.get("parameters") or {}).get("observable_definition_digest")
            for trace in provenance_by_path.values()
            if isinstance(trace, Mapping)
            and trace.get("analysis") == "sasa"
            and isinstance(trace.get("parameters"), Mapping)
            and (trace.get("parameters") or {}).get("observable_definition_digest")
        },
        "resolved_observable_policies": {
            "contact_atom_basis": sorted({
                str(
                    (trace.get("parameters") or {}).get("atom_basis")
                    or "not_recorded"
                )
                for trace in provenance_by_path.values()
                if isinstance(trace, Mapping) and trace.get("analysis") == "contacts"
            }),
            "thermodynamic_statistics_sources": sorted({
                str(trace.get("statistics_source") or "not_recorded")
                for trace in provenance_by_path.values()
                if isinstance(trace, Mapping) and trace.get("analysis") == "thermodynamics"
            }),
            "pca_confidence_assessment": dict(
                (standard.get("pca_diagnostics") or {}).get("PCAConfidenceAssessment")
                or {}
            ) if isinstance(standard.get("pca_diagnostics") or {}, Mapping) else {},
            "cluster_semantics": {
                "global_trajectory_alignment": "AutoGMX preprocessing",
                "pairwise_rmsd_fitting": "GROMOS metric semantics recorded in provenance",
                "pbc_behavior": "PBC-clean effective analysis trajectory",
            },
        },
    }
    standard["frame_sources"] = build_frame_sources(
        standard.get("analysis_outcomes", []),
        processed.get("trajectory_roles") or {},
        sampling.get("heavy_analyses") or {},
        projection_source=data_root / "pca" / "pc1_pc2.xvg",
    )
    report_evidence = build_bound_report_evidence(
        standard=standard,
        outcomes=standard.get("analysis_outcomes", []),
        trajectory_capability=capability_profile.as_dict(),
        frame_sources=standard.get("frame_sources", []),
        run_id=provenance.run_id,
        execution_id=provenance.execution_id,
        trajectory_roles=processed.get("trajectory_roles") or {},
        heavy_sampling=sampling.get("heavy_analyses") or {},
    )
    realized_definition = build_realized_analysis_definition(
        planned=planned_definition, realized=realized_payload,
    )
    analysis_definition = realized_analysis_definition_digest(realized_definition)
    execution_identity = execution_digest({
        "gromacs_capabilities": capabilities,
        "analysis_cpu_threads": analysis_options.get("analysis_cpu_threads", 0),
    })
    presentation_identity = presentation_digest({
        "language": config.get("analysis", {}).get("language", "zh"),
        "report_style": "scientific-report-v6",
    })
    analysis_plan.update({
        "realized_analysis_definition": realized_definition,
        "realized_analysis_definition_digest": analysis_definition,
        "analysis_definition_digest": analysis_definition,
        "planned_analysis_definition": planned_definition,
        "planned_analysis_definition_digest": planned_definition_digest,
        "execution_digest": execution_identity,
        "presentation_digest": presentation_identity,
    })
    plan_path = analysis_root / "analysis_plan.json"
    draft = adapt_current_analysis(
        analysis_root, selected_analyses, standard=standard,
        figure_records=figure_records, basins=basin_analysis, provenance=provenance,
        report_evidence=report_evidence,
    )
    result_snapshot = draft.freeze()
    with _publication_transaction(
        analysis_root, provenance,
        control_paths=(
            checkpoints.marker(f"analysis_r{replica:03d}"),
            *publication_control_paths,
        ),
    ) as transaction:
        # Publish the fully realized plan only after the pending marker is
        # durable. Progress planning above remains in memory until this point.
        write_analysis_plan(plan_path, analysis_plan)
        boundary.source_identity()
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
                "trajectory_capability": capability_profile.as_dict(),
                "requested_analyses": list(selected_analyses),
                "realized_analyses": list(realized_selection),
                "multimer_mode": multimer_mode,
                "aggregate_group": aggregate_group,
                "aggregate_fingerprint": aggregate_fingerprint,
                "pbc_pipeline": analysis_options["pbc_pipeline"],
            },
            figure_records,
            basins=basin_analysis,
            language=str(config.get("analysis", {}).get("language", "zh")),
            result_snapshot=result_snapshot,
        )
        expected_pdf = analysis_root / "report" / "MD_analysis_report.pdf"
        if (scientific_report.get("pdf") != str(expected_pdf)
                or not expected_pdf.is_file()):
            raise ValueError(
                "Trusted report PDF is unavailable or unreadable: "
                + "; ".join(scientific_report.get("warnings", []))
            )
        reuse_summary_path, reuse_counters = write_reuse_summary(
            analysis_root, runner, standard,
        )
        window_recommendation = _analysis_window_recommendation(
            analysis_root, replica=replica, data_root=data_root,
        )
        summary = {
            "execution_binding": boundary.as_dict(),
            "trust_status": AnalysisStatus.SUCCESS.value,
            "requires_reanalysis": False,
            "trust_snapshot": {key: getattr(result_snapshot, key) for key in (
                "run_id", "execution_id", "result_set_digest",
            )},
            "result_set_digest": result_snapshot.result_set_digest,
            "trust_snapshot_path": str(analysis_root / "results" / "analysis_results.json"),
            "trust_manifest": str(analysis_root / "manifest" / "artifact_manifest.json"),
            "replica_analyzed": replica,
            "project_root": str(project_root.resolve()),
            "output_root": str(analysis_root.resolve()),
            "input_content_identity": _input_content_identity(analysis_inputs),
            "input_locations": {
                role: str(path.resolve())
                for role, path in zip(
                    ("tpr", "trajectory", "energy", "index"),
                    analysis_inputs,
                    strict=True,
                )
            },
            "replica_note": f"Independent replica {replica}; see ensemble_summary.json for cross-replica statistics.",
            "processed": {
                key: str(value) for key, value in processed.items()
                if isinstance(value, Path)
            },
            "trajectory_roles": dict(processed.get("trajectory_roles") or {}),
            "spatial_analysis": dict(processed.get("spatial_analysis") or {}),
            "sampling": sampling,
            "trajectory_capability": capability_profile.as_dict(),
            "requested_analyses": list(selected_analyses),
            "realized_analyses": list(realized_selection),
            "not_applicable_analyses": blocked_selection,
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
            "analysis_definition_digest": analysis_definition,
            "planned_analysis_definition": planned_definition,
            "planned_analysis_definition_digest": planned_definition_digest,
            "scientific_backend_fingerprint": backend_fingerprint,
            "realized_analysis_definition": realized_definition,
            "realized_analysis_definition_digest": analysis_definition,
            "execution_digest": execution_identity,
            "presentation_digest": presentation_identity,
            "analysis_window_recommendation": window_recommendation,
            "scientific_report": scientific_report,
            "frame_sources": standard.get("frame_sources", []),
            "analysis_reuse_summary": str(reuse_summary_path),
            "analysis_reuse_counters": reuse_counters,
            "interpretation": {
                "landscape": "Relative conformational free energy from probability, not absolute binding free energy.",
                "basins": "Free-energy minima are geometric FEL basins (ΔG relative to the deepest sampled well, not absolute binding energy or kinetic metastability); populations use nearest-minimum partitioning, and each basin's representative frame/time can be extracted with gmx trjconv -dump.",
                "endpoint": "MM/PBSA or MM/GBSA is an endpoint approximation for cautious relative comparison.",
                "quantum": "Substrate QM is reported separately from the classical MD trajectory.",
                "dccm": "DCCM shows correlated (+1) and anti-correlated (-1) Cα motions from the sampled covariance; interpret with convergence and replicas.",
                "residue_distance_matrix": "Mean smallest inter-residue distance (nm) averaged over the trajectory; a contact/interface map, not an energy.",
            },
        }
        output = summary_path
        summary = compact_repeated_metadata(normalize_runtime_metadata(summary, copy=False))
        atomic_write_json(output, summary)
        for object_id, relative in PUBLICATION_CONTROL_PATHS.items():
            draft.artifacts.register_file(
                analysis_root / relative, analysis_id="publication_control", object_id=object_id,
                status=AnalysisStatus.NOT_APPLICABLE, method="publication control",
                method_version=__version__, analysis_definition_digest=digest_json(analysis_plan),
                source_hashes={"analysis_trajectory": provenance.analysis_trajectory.sha256},
            )
        boundary.source_identity()
        publish_manifest_revision(
            analysis_root, provenance, tuple(draft.artifacts._records.values()),
            results=result_snapshot.results, publication_state="analysis_complete",
            allow_new_execution=True, transaction=transaction,
        )
        write_frozen_registry(analysis_root / "results" / "analysis_results.json", result_snapshot)
        boundary.verify_sources()
        # Public loading is fail-closed while the marker is pending.  Verify
        # the exact candidate with the writer-only token, then commit last.
        verify_publication_candidate(analysis_root, transaction)
        checkpoints.complete(
            f"analysis_r{replica:03d}", [output], inputs=analysis_inputs,
        )
        if publication_callback is not None:
            publication_callback()
        boundary.source_identity()
        transaction.commit()
    return summary


def _analysis_window_recommendation(
    analysis_root: Path, *, replica: int, data_root: Path | None = None,
) -> dict[str, Any]:
    """Suggest, but never silently apply, a production-only RMSD window."""
    path = (data_root or analysis_root) / "rmsd" / "receptor_backbone.xvg"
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
        if relative.parts and relative.parts[0].startswith("reanalysis-"):
            relative = Path(*relative.parts[1:])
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
        _replace_with_retry(temporary, progress_path)

    if replicas == 1:
        write_progress(current_replica=1)
        try:
            summary = _analyze_replica(
                project_root, config, runner, gmx, checkpoints,
                replica=1, analysis_root=project_root / "analysis",
                plots_root=project_root / "plots",
                skip_free_energy=skip_free_energy,
                publication_control_paths=(progress_path,),
                publication_callback=lambda: write_progress(
                    status="complete", replicas_completed=1, current_replica=None,
                    estimated_remaining_seconds=0.0, eta_confidence="complete",
                ),
            )
        except BaseException as exc:
            try:
                write_progress(status="failed", current_replica=1, error=f"{type(exc).__name__}: {exc}")
            except BaseException as secondary:
                _diagnostic(exc, "Failed analysis-progress diagnostic", secondary=secondary)
            raise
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

    analysis_dir = project_root / "analysis"
    output = analysis_dir / "ensemble_summary.json"
    top_level = analysis_dir / "analysis_summary.json"
    ensemble_inputs = [Path(path) for path in summary_paths]
    snapshot_references = [
        {"replica": replica, "path": f"replica_{replica:03d}/results/analysis_results.json",
         **summary["trust_snapshot"]}
        for replica, summary in enumerate(summaries, 1)
        if summary.get("trust_status") == AnalysisStatus.SUCCESS.value and summary.get("trust_snapshot")
    ]
    compatibility = {
        "trust_status": AnalysisStatus.LEGACY_UNVERIFIED.value,
        "automatic_scientific_interpretation": False,
        "analysis_result_snapshots": snapshot_references,
    }
    cache_valid = checkpoints.is_complete(
        "analysis_ensemble", [output, top_level], inputs=ensemble_inputs,
    )
    ensemble_marker = checkpoints.marker("analysis_ensemble")
    if not cache_valid and ensemble_marker.is_file() and output.is_file() and top_level.is_file():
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
            cache_valid = True
    if not cache_valid and not ensemble_marker.exists() and output.is_file() and top_level.is_file():
        try:
            cached = json.loads(output.read_text(encoding="utf-8"))
            cache_valid = (
                isinstance(cached, dict)
                and cached == json.loads(top_level.read_text(encoding="utf-8"))
                and cached.get("replicas_requested") == replicas
                and cached.get("replicas_analyzed") == len(summaries)
                and cached.get("replica_summaries") == summary_paths
                and isinstance(cached.get("aggregate_scalar_metrics"), dict)
                and min(output.stat().st_mtime_ns, top_level.stat().st_mtime_ns)
                    >= max(path.stat().st_mtime_ns for path in ensemble_inputs)
            )
        except (OSError, json.JSONDecodeError):
            cache_valid = False
    if cache_valid:
        scalar_summary = {
            **json.loads(output.read_text(encoding="utf-8")), **compatibility,
            "interpretation": ENSEMBLE_LEGACY_NOTICE,
        }
        lines = [
            "# Multi-replica analysis summary", "",
            f"- Replicas analyzed: {len(summaries)} / {replicas}",
            f"- {ENSEMBLE_LEGACY_NOTICE}", "",
            "| Metric | Across-replica mean | Between-replica SD | Min | Max |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
        lines.extend(
            f"| `{name}` | {item['mean']:.6g} | {item['sample_standard_deviation']:.6g} | "
            f"{item['minimum']:.6g} | {item['maximum']:.6g} |"
            for name, item in scalar_summary["aggregate_scalar_metrics"].items()
        )
        ensemble_markdown = analysis_dir / "ensemble_summary.md"
        with compatibility_report_transaction([output, top_level, ensemble_markdown, ensemble_marker]):
            write_compatibility_report(output, scalar_summary)
            write_compatibility_report(top_level, scalar_summary)
            write_compatibility_report(ensemble_markdown, "\n".join(lines) + "\n")
            checkpoints.complete("analysis_ensemble", [output, top_level], inputs=ensemble_inputs)
        joint = run_ensemble_analysis(project_root, config, summaries, runner, checkpoints)
        write_progress(
            status="complete", phase="ensemble", replicas_completed=replicas,
            current_replica=None, estimated_remaining_seconds=0.0,
            eta_confidence="complete", completed_replica_seconds=replica_durations,
            percent=100.0, current_step="联合分析完成", replicas_processed=replicas,
        )
        return {**scalar_summary, "ensemble_analysis": joint}

    for replica, summary in enumerate(summaries, 1):
        analysis_root = analysis_dir / f"replica_{replica:03d}"
        for name, value in _replica_scalar_metrics(summary, analysis_root).items():
            metrics_by_name.setdefault(name, []).append({"replica": replica, "mean": value})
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
        **compatibility,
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
        "interpretation": ENSEMBLE_LEGACY_NOTICE,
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
