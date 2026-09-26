"""Equal-weight analysis of independent production replicas.

Replica trajectories remain independent scientific observations.  The module
uses one common time window and the same number of frames from each replica,
but it never interprets a replica boundary as continuous dynamics.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import statistics
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from workflow.checkpoint import CheckpointStore, file_fingerprints, fingerprint
from workflow.errors import ValidationError, WorkflowCancelled
from workflow.simulation import production_files

from .plotting import COLORBLIND, _publication_style, _save_figure, read_xvg
from .artifact_manifest import atomic_write_bytes


ENSEMBLE_LEGACY_NOTICE = (
    "LEGACY_UNVERIFIED: aggregate replica statistics are compatibility content outside "
    "the P0 single-run trust contract. Automatic scientific interpretation is suppressed; "
    "strict comparison requires reanalysis under a reviewed multi-run provenance model."
)


def write_compatibility_report(path: Path, value: Mapping[str, Any] | str) -> None:
    """Replace presentation bytes only, retaining each previous version for recovery."""
    data = (value if isinstance(value, str) else
            json.dumps(dict(value), indent=2, ensure_ascii=False, default=str)).encode("utf-8")
    if path.is_file():
        previous = path.read_bytes()
        if previous == data:
            return
        backup = path.with_name(path.name + ".pre-v0614-" + hashlib.sha256(previous).hexdigest() + ".bak")
        if not backup.exists():
            atomic_write_bytes(backup, previous)
    atomic_write_bytes(path, data)


@contextmanager
def compatibility_report_transaction(paths: Sequence[Path]):
    """Restore validated presentation files and their marker on migration failure.

    Keep the writer's content-addressed backups; only the explicitly named
    visible files belong to this boundary, never numerical cache products.
    """
    before = {path: path.read_bytes() if path.is_file() else None for path in paths}
    try:
        yield
    except BaseException:
        for path, data in before.items():
            if data is None:
                if path.is_file():
                    path.unlink()
            elif not path.is_file() or path.read_bytes() != data:
                atomic_write_bytes(path, data)
        raise


@dataclass(frozen=True)
class ReplicaAnalysisInput:
    replica: int
    topology: Path
    trajectory: Path
    energy: Path
    analysis_root: Path
    summary: Path


@dataclass(frozen=True)
class FrameRecord:
    combined_frame: int
    replica: int
    replica_frame: int
    original_time_ps: float
    display_time_ps: float
    trajectory: str


@dataclass(frozen=True)
class EnsemblePlan:
    replicas: tuple[ReplicaAnalysisInput, ...]
    frame_indices: tuple[tuple[int, ...], ...]
    frame_times_ps: tuple[tuple[float, ...], ...]
    frames_per_replica: int
    reference_structure: Path
    fit_selection: str
    atom_identities: tuple[tuple[int, str, str], ...]
    common_start_ps: float
    common_end_ps: float
    display_step_ps: float
    config_fingerprint: str


ProgressCallback = Callable[[str, int, int, Mapping[str, Any]], None]


def ensemble_analysis_options(config: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize the backward-compatible production-ensemble switches."""
    simulation = config.get("simulation", {})
    simulation = simulation if isinstance(simulation, Mapping) else {}
    replicas = max(1, int(simulation.get("replicas", 1)))
    analysis = config.get("analysis", {})
    analysis = analysis if isinstance(analysis, Mapping) else {}
    weighting = str(analysis.get("replica_weighting", "equal")).lower()
    if weighting != "equal":
        raise ValidationError(
            "analysis.replica_weighting currently supports equal only"
        )
    enabled = bool(analysis.get("combine_replicates", replicas >= 2))
    return {
        "enabled": enabled and replicas >= 2,
        "generate_combined_trajectory": bool(
            analysis.get("generate_combined_replica_trajectory", True)
        ),
        "weighting": weighting,
    }


def equal_frame_indices(
    frame_counts: Sequence[int], max_frames: int,
) -> list[list[int]]:
    """Return deterministic endpoint-preserving indices with equal counts."""
    counts = [int(value) for value in frame_counts]
    if not counts or min(counts) < 2:
        raise ValidationError(
            "Each replica needs at least two valid frames in the common analysis window"
        )
    target = min(counts)
    cap = int(max_frames)
    if cap > 0:
        target = min(target, cap)
    if target < 2:
        raise ValidationError("Equal-weight analysis requires at least two frames")
    selected: list[list[int]] = []
    for count in counts:
        values = [round(i * (count - 1) / (target - 1)) for i in range(target)]
        if len(set(values)) != target:
            raise ValidationError(
                f"Could not select {target} unique frames from a {count}-frame replica"
            )
        selected.append(values)
    return selected


def validate_atom_identities(
    identities: Sequence[Sequence[tuple[int, str, str]]],
) -> tuple[tuple[int, str, str], ...]:
    """Require atom count, residue identity, atom name and ordering to match."""
    if not identities:
        raise ValidationError("No replica atom identities were supplied")
    reference = tuple(
        (int(resid), str(resname), str(name)) for resid, resname, name in identities[0]
    )
    for replica, raw in enumerate(identities[1:], 2):
        current = tuple(
            (int(resid), str(resname), str(name)) for resid, resname, name in raw
        )
        if len(current) != len(reference):
            raise ValidationError(
                "Replica atom identity/count mismatch: "
                f"replica 1 has {len(reference)} atoms, replica {replica} has {len(current)}"
            )
        difference = next(
            (index for index, pair in enumerate(zip(reference, current), 1)
             if pair[0] != pair[1]),
            None,
        )
        if difference is not None:
            raise ValidationError(
                "Replica atom identity/order mismatch at position "
                f"{difference}: {reference[difference - 1]} != {current[difference - 1]}"
            )
    return reference


def _finite_xy(path: Path) -> tuple[list[float], list[float]]:
    parsed = read_xvg(Path(path))
    if len(parsed["columns"]) < 2:
        raise ValidationError(f"XVG has no Y series: {path}")
    pairs = [
        (float(x), float(y))
        for x, y in zip(parsed["columns"][0], parsed["columns"][1])
        if math.isfinite(x) and math.isfinite(y)
    ]
    if not pairs:
        raise ValidationError(f"XVG contains no finite values: {path}")
    return [item[0] for item in pairs], [item[1] for item in pairs]


def write_raw_replica_curves(
    sources: Mapping[int, Path],
    output_base: Path,
    *,
    title: str,
    x_label: str,
    y_label: str,
    legend_loc: str = "best",
    time_axis: bool = False,
    require_same_x: bool = False,
) -> dict[str, str]:
    """Plot one unaveraged curve per independent replica and write long CSV."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    if len(sources) < 2:
        raise ValidationError("Replica overlay requires at least two source curves")
    output_base = Path(output_base)
    output_base.parent.mkdir(parents=True, exist_ok=True)
    series: list[tuple[int, list[float], list[float], Path]] = []
    expected_x: list[float] | None = None
    for replica, source in sorted(sources.items()):
        x, y = _finite_xy(Path(source))
        if require_same_x:
            if expected_x is None:
                expected_x = x
            elif len(x) != len(expected_x) or not np.allclose(
                x, expected_x, rtol=1e-8, atol=1e-8,
            ):
                raise ValidationError(
                    "Replica RMSF x-axis/residue identities do not match"
                )
        display_x = [value / 1000.0 for value in x] if time_axis else x
        series.append((int(replica), display_x, y, Path(source)))

    csv_path = output_base.with_suffix(".csv")
    temporary = csv_path.with_suffix(".csv.tmp")
    with temporary.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["replica", "x", "value", "source"])
        for replica, x, y, source in series:
            writer.writerows(
                (replica, f"{x_value:.12g}", f"{value:.12g}", str(source))
                for x_value, value in zip(x, y)
            )
    temporary.replace(csv_path)

    _publication_style()
    fig, ax = plt.subplots(figsize=(7.2047, 4.65), constrained_layout=True)
    for index, (replica, x, y, _source) in enumerate(series):
        ax.plot(
            x, y, linewidth=1.1, alpha=0.82,
            color=COLORBLIND[index % len(COLORBLIND)],
            label=f"Replica {replica}",
        )
    ax.set_xlabel(x_label)
    ax.set_ylabel(y_label)
    ax.set_title(title)
    ax.legend(frameon=False, ncol=min(3, len(series)), loc=legend_loc)
    outputs = _save_figure(fig, output_base)
    plt.close(fig)
    analysis_payload = {
        "schema_version": 1,
        "figure": str(output_base.with_suffix(".png")),
        "title": title,
        "curve_definition": "one unaveraged curve per independent production replica",
        "cross_replica_mean_drawn": False,
        "statistics_unit": "independent production replica",
        "series": [
            {
                "replica": replica,
                "points": len(y),
                "mean": statistics.fmean(y),
                "sample_standard_deviation": statistics.stdev(y) if len(y) > 1 else 0.0,
                "minimum": min(y),
                "maximum": max(y),
                "source": str(source),
            }
            for replica, _x, y, source in series
        ],
        "interpretation": (
            "Differences between colored curves show replica-to-replica sampling variability. "
            "Points within one curve are correlated trajectory frames/residue positions and are "
            "not counted as independent biological replicas."
        ),
    }
    analysis_json = output_base.with_suffix(".analysis.json")
    _atomic_json(analysis_json, analysis_payload)
    analysis_markdown = output_base.with_suffix(".analysis.md")
    analysis_markdown.write_text(
        "\n".join([
            f"# {title}：结果解读", "",
            "- 图中每条颜色曲线对应一个独立生产重复，未绘制跨重复平均线。",
            "- 曲线间差异反映重复间采样差异；同一曲线内的帧/残基点不是独立重复。",
            f"- {analysis_payload['interpretation']}", "",
            "| Replica | Points | Mean | SD | Min | Max |",
            "| ---: | ---: | ---: | ---: | ---: | ---: |",
            *[
                f"| {item['replica']} | {item['points']} | {item['mean']:.6g} | "
                f"{item['sample_standard_deviation']:.6g} | {item['minimum']:.6g} | "
                f"{item['maximum']:.6g} |"
                for item in analysis_payload["series"]
            ],
            "",
        ]),
        encoding="utf-8",
    )
    result = {path.suffix.lstrip("."): str(path) for path in outputs}
    result["csv"] = str(csv_path)
    result["analysis_json"] = str(analysis_json)
    result["analysis_markdown"] = str(analysis_markdown)
    return result


def write_raw_rmsd_rmsf(
    replica_roots: Mapping[int, Path], plots_dir: Path,
) -> dict[str, Any]:
    """Write the two mandatory raw, non-cross-replica-averaged figures."""
    rmsd_sources = {
        replica: Path(root) / "rmsd" / "receptor_backbone.xvg"
        for replica, root in replica_roots.items()
    }
    rmsf_sources = {
        replica: Path(root) / "rmsf" / "receptor_residue.xvg"
        for replica, root in replica_roots.items()
    }
    missing = [
        str(path) for path in [*rmsd_sources.values(), *rmsf_sources.values()]
        if not path.is_file()
    ]
    if missing:
        raise ValidationError(
            "Mandatory raw RMSD/RMSF input is missing: " + ", ".join(missing)
        )
    plots_dir = Path(plots_dir)
    raw = {
        "rmsd": write_raw_replica_curves(
            rmsd_sources, plots_dir / "rmsd_replicas_raw",
            title="RMSD", x_label="Time (ns)", y_label="RMSD (nm)",
            legend_loc="upper left", time_axis=True,
        ),
        "rmsf": write_raw_replica_curves(
            rmsf_sources, plots_dir / "rmsf_replicas_raw",
            title="Receptor residue RMSF by independent replica",
            x_label="Residue index", y_label="RMSF (nm)",
            require_same_x=True,
        ),
    }
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    rmsf_series = [_finite_xy(path) for _replica, path in sorted(rmsf_sources.items())]
    residue_axis = np.asarray(rmsf_series[0][0], dtype=float)
    values = np.asarray([item[1] for item in rmsf_series], dtype=float)
    mean = values.mean(axis=0)
    sd = values.std(axis=0, ddof=1) if values.shape[0] > 1 else np.zeros_like(mean)
    aggregate_csv = plots_dir / "rmsf_replica_mean_sd.csv"
    with aggregate_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "residue_index", "replica_mean_rmsf_nm",
            "between_replica_sd_nm", "n_replicas",
        ])
        writer.writerows(
            (f"{residue:.12g}", f"{center:.12g}", f"{spread:.12g}", values.shape[0])
            for residue, center, spread in zip(residue_axis, mean, sd)
        )
    _publication_style()
    fig, ax = plt.subplots(figsize=(7.2047, 4.65), constrained_layout=True)
    ax.plot(residue_axis, mean, color=COLORBLIND[0], linewidth=1.25, label="Replica mean")
    ax.fill_between(
        residue_axis, mean - sd, mean + sd, color=COLORBLIND[0], alpha=0.2,
        linewidth=0, label="Between-replica SD",
    )
    ax.set_xlabel("Residue index")
    ax.set_ylabel("RMSF (nm)")
    ax.set_title("Across-replica RMSF mean and between-replica SD")
    ax.legend(frameon=False)
    aggregate_plots = _save_figure(fig, plots_dir / "rmsf_replica_mean_sd")
    plt.close(fig)
    raw["rmsf_replica_mean_sd"] = {
        "csv": str(aggregate_csv),
        **{path.suffix.lstrip("."): str(path) for path in aggregate_plots},
        "n_replicas": int(values.shape[0]),
        "statistics_unit": "independent production replica",
    }
    return raw


def _replica_scalar_series(root: Path) -> dict[str, list[float]]:
    accepted = {
        "rmsd", "gyration", "sasa", "hbond", "distance", "contacts",
        "thermodynamics",
    }
    result: dict[str, list[float]] = {}
    for path in sorted(Path(root).rglob("*.xvg")):
        try:
            relative = path.relative_to(root)
        except ValueError:
            continue
        if not relative.parts or relative.parts[0] not in accepted:
            continue
        try:
            _x, values = _finite_xy(path)
        except (OSError, ValueError, ValidationError):
            continue
        result[relative.with_suffix("").as_posix()] = values
    return result


def aggregate_replica_metrics(
    replica_roots: Mapping[int, Path], output_csv: Path,
) -> dict[str, Any]:
    """Aggregate time series only after reducing each independent replica."""
    records: dict[str, list[tuple[int, float]]] = {}
    for replica, root in sorted(replica_roots.items()):
        for metric, values in _replica_scalar_series(Path(root)).items():
            records.setdefault(metric, []).append(
                (int(replica), statistics.fmean(values))
            )
    summary: dict[str, Any] = {}
    output_csv = Path(output_csv)
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_csv.with_suffix(output_csv.suffix + ".tmp")
    with temporary.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "metric", "n_replicas", "mean", "sample_standard_deviation",
            "minimum", "maximum", "t95_lower", "t95_upper",
        ])
        for metric, replica_values in sorted(records.items()):
            if len(replica_values) != len(replica_roots):
                # Cross-replica statistics require the same observable from
                # every requested independent run; partial metrics remain in
                # their per-replica reports instead of being silently pooled.
                continue
            values = [item[1] for item in replica_values]
            n = len(values)
            mean = statistics.fmean(values)
            sd = statistics.stdev(values) if n > 1 else 0.0
            interval: list[float] | None = None
            if n >= 3 and sd > 0:
                # Two-sided 95% Student-t critical values.  Three replicas
                # (df=2) is the standard AutoGMX template.  The compact table
                # keeps reporting available even if optional SciPy is damaged;
                # values above df=30 use the conservative df=30 value.
                critical = {
                    2: 4.30265273, 3: 3.18244631, 4: 2.77644511,
                    5: 2.57058184, 6: 2.44691185, 7: 2.36462425,
                    8: 2.30600414, 9: 2.26215716, 10: 2.22813885,
                    11: 2.20098516, 12: 2.17881283, 13: 2.16036866,
                    14: 2.14478669, 15: 2.13144955, 16: 2.11990530,
                    17: 2.10981558, 18: 2.10092204, 19: 2.09302405,
                    20: 2.08596345, 21: 2.07961384, 22: 2.07387307,
                    23: 2.06865761, 24: 2.06389856, 25: 2.05953855,
                    26: 2.05552944, 27: 2.05183052, 28: 2.04840714,
                    29: 2.04522964, 30: 2.04227246,
                }.get(n - 1, 2.04227246)
                half = critical * sd / math.sqrt(n)
                interval = [mean - half, mean + half]
            summary[metric] = {
                "n_replicas": n,
                "replica_means": [
                    {"replica": replica, "mean": value}
                    for replica, value in replica_values
                ],
                "mean": mean,
                "sample_standard_deviation": sd,
                "minimum": min(values),
                "maximum": max(values),
                "exploratory_t95": interval,
                "statistics_unit": "independent production replica",
            }
            writer.writerow([
                metric, n, f"{mean:.12g}", f"{sd:.12g}",
                f"{min(values):.12g}", f"{max(values):.12g}",
                "" if interval is None else f"{interval[0]:.12g}",
                "" if interval is None else f"{interval[1]:.12g}",
            ])
    temporary.replace(output_csv)
    return summary


def _trajectory_metadata(topology: Path, trajectory: Path) -> dict[str, Any]:
    import MDAnalysis as mda
    import numpy as np

    universe = mda.Universe(str(topology), str(trajectory))
    identities = tuple(
        (int(atom.resid), str(atom.resname), str(atom.name))
        for atom in universe.atoms
    )
    times: list[float] = []
    for frame in universe.trajectory:
        value = float(frame.time)
        if math.isfinite(value):
            times.append(value)
    if len(times) < 2 or any(right <= left for left, right in zip(times, times[1:])):
        raise ValidationError(
            f"Trajectory times must contain at least two strictly increasing frames: {trajectory}"
        )
    fit = universe.select_atoms("protein and backbone")
    selection = "protein and backbone"
    if fit.n_atoms == 0:
        fit = universe.select_atoms("name CA")
        selection = "name CA"
    if fit.n_atoms == 0:
        fit = universe.atoms
        selection = "all"
    return {
        "identities": identities,
        "times_ps": tuple(times),
        "fit_selection": selection,
        "fit_indices": tuple(int(value) for value in fit.indices),
        "atom_count": int(universe.atoms.n_atoms),
        "dimensions": np.asarray(universe.dimensions, dtype=float).tolist(),
    }


def _reference_matches(path: Path, identities: Sequence[tuple[int, str, str]]) -> bool:
    if not Path(path).is_file():
        return False
    try:
        import MDAnalysis as mda

        universe = mda.Universe(str(path))
        current = tuple(
            (int(atom.resid), str(atom.resname), str(atom.name))
            for atom in universe.atoms
        )
        return current == tuple(identities)
    except Exception:
        return False


def build_ensemble_plan(
    project_root: Path,
    config: Mapping[str, Any],
    summaries: Sequence[Mapping[str, Any]],
) -> EnsemblePlan:
    """Validate replica inputs and create one deterministic equal-frame plan."""
    project_root = Path(project_root).resolve()
    replicas_requested = max(
        1, int(config.get("simulation", {}).get("replicas", 1))
    )
    if len(summaries) != replicas_requested:
        raise ValidationError(
            f"Ensemble analysis requires {replicas_requested} validated replica summaries; "
            f"received {len(summaries)}"
        )
    inputs: list[ReplicaAnalysisInput] = []
    metadata: list[dict[str, Any]] = []
    for replica, summary in enumerate(summaries, 1):
        tpr, _raw_xtc, edr = production_files(
            project_root, config, replica=replica,
        )
        processed = summary.get("processed", {})
        processed = processed if isinstance(processed, Mapping) else {}
        fitted = Path(str(processed.get("fitted") or ""))
        analysis_root = project_root / "analysis" / f"replica_{replica:03d}"
        summary_path = analysis_root / "analysis_summary.json"
        missing = [
            str(path) for path in (tpr, fitted, edr, summary_path)
            if not path.is_file() or path.stat().st_size <= 0
        ]
        if missing:
            raise ValidationError(
                "Validated ensemble inputs are missing/empty: " + ", ".join(missing)
            )
        inputs.append(ReplicaAnalysisInput(
            replica=replica, topology=tpr, trajectory=fitted, energy=edr,
            analysis_root=analysis_root, summary=summary_path,
        ))
        metadata.append(_trajectory_metadata(tpr, fitted))
    identities = validate_atom_identities(
        [item["identities"] for item in metadata]
    )
    fit_selections = {str(item["fit_selection"]) for item in metadata}
    fit_indices = {tuple(item["fit_indices"]) for item in metadata}
    if len(fit_selections) != 1 or len(fit_indices) != 1:
        raise ValidationError(
            "Replica fit/analysis selection is inconsistent across trajectories"
        )
    times = [tuple(float(value) for value in item["times_ps"]) for item in metadata]
    cadences = [
        statistics.median([b - a for a, b in zip(values, values[1:])])
        for values in times
    ]
    tolerance = max(cadences) + 1e-6
    starts = [values[0] for values in times]
    ends = [values[-1] for values in times]
    if max(starts) - min(starts) > tolerance or max(ends) - min(ends) > tolerance:
        raise ValidationError(
            "Replica trajectories do not cover the same configured time window: "
            f"starts={starts}, ends={ends} ps"
        )
    common_start = max(starts)
    common_end = min(ends)
    window_indices = [
        [index for index, value in enumerate(values)
         if common_start - 1e-6 <= value <= common_end + 1e-6]
        for values in times
    ]
    analysis = config.get("analysis", {})
    analysis = analysis if isinstance(analysis, Mapping) else {}
    selected_within = equal_frame_indices(
        [len(values) for values in window_indices],
        int(analysis.get("max_analysis_frames", 5000) or 0),
    )
    selected = [
        tuple(window_indices[replica][index] for index in local)
        for replica, local in enumerate(selected_within)
    ]
    selected_times = [
        tuple(times[replica][index] for index in indices)
        for replica, indices in enumerate(selected)
    ]
    selected_cadences = [
        b - a for values in selected_times for a, b in zip(values, values[1:])
        if b > a
    ]
    display_step = statistics.median(selected_cadences) if selected_cadences else 1.0
    em_reference = project_root / "06_em" / "em.gro"
    reference = em_reference if _reference_matches(em_reference, identities) else Path(
        str(summaries[0].get("processed", {}).get("reference") or inputs[0].topology)
    )
    if not _reference_matches(reference, identities):
        reference = inputs[0].topology
    plan_config = {
        "analysis": {
            key: analysis.get(key) for key in (
                "start_time_ns", "end_time_ns", "max_analysis_frames",
                "combine_replicates", "generate_combined_replica_trajectory",
                "replica_weighting",
            )
        },
        "replicas": replicas_requested,
        "selected_indices": selected,
        "inputs": [
            file_fingerprints([item.topology, item.trajectory, item.summary])
            for item in inputs
        ],
    }
    return EnsemblePlan(
        replicas=tuple(inputs),
        frame_indices=tuple(selected),
        frame_times_ps=tuple(selected_times),
        frames_per_replica=len(selected[0]),
        reference_structure=reference.resolve(),
        fit_selection=fit_selections.pop(),
        atom_identities=identities,
        common_start_ps=common_start,
        common_end_ps=common_end,
        display_step_ps=float(display_step),
        config_fingerprint=fingerprint(plan_config),
    )


def frame_records(plan: EnsemblePlan) -> list[FrameRecord]:
    """Build a reversible mapping while keeping viewer times monotonic."""
    records: list[FrameRecord] = []
    display_offset = 0.0
    combined = 0
    for item, indices, times in zip(
        plan.replicas, plan.frame_indices, plan.frame_times_ps,
    ):
        origin = times[0]
        for index, original_time in zip(indices, times):
            records.append(FrameRecord(
                combined_frame=combined,
                replica=item.replica,
                replica_frame=int(index),
                original_time_ps=float(original_time),
                display_time_ps=float(display_offset + original_time - origin),
                trajectory=str(item.trajectory),
            ))
            combined += 1
        display_offset = records[-1].display_time_ps + plan.display_step_ps
    return records


def write_frame_map(plan: EnsemblePlan, output: Path) -> list[FrameRecord]:
    records = frame_records(plan)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    with temporary.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(asdict(records[0])))
        writer.writeheader()
        writer.writerows(asdict(record) for record in records)
    temporary.replace(output)
    return records


def write_ensemble_manifest(plan: EnsemblePlan, output: Path) -> dict[str, Any]:
    payload = {
        "schema_version": 1,
        "weighting": "equal",
        "replicas": len(plan.replicas),
        "frames_per_replica": plan.frames_per_replica,
        "total_frames": plan.frames_per_replica * len(plan.replicas),
        "replica_weight": 1.0 / len(plan.replicas),
        "common_start_ps": plan.common_start_ps,
        "common_end_ps": plan.common_end_ps,
        "reference_structure": str(plan.reference_structure),
        "fit_selection": plan.fit_selection,
        "config_fingerprint": plan.config_fingerprint,
        "continuous_dynamics": False,
        "interpretation": (
            "Equal-weight conformational ensemble of independent replicas; "
            "replica boundaries are not physical time-continuity points."
        ),
        "replica_inputs": [
            {
                "replica": item.replica,
                "topology": str(item.topology),
                "trajectory": str(item.trajectory),
                "analysis_summary": str(item.summary),
                "selected_frames": len(indices),
                "first_original_time_ps": times[0],
                "last_original_time_ps": times[-1],
            }
            for item, indices, times in zip(
                plan.replicas, plan.frame_indices, plan.frame_times_ps,
            )
        ],
    }
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(output)
    return payload


def _kabsch_aligned(
    positions: Any, reference: Any, fit_indices: Sequence[int],
):
    """Rigidly align one full-system frame to a common reference."""
    import numpy as np

    mobile = np.asarray(positions, dtype=float)
    target = np.asarray(reference, dtype=float)
    indices = np.asarray(fit_indices, dtype=int)
    if mobile.shape != target.shape or mobile.ndim != 2 or mobile.shape[1] != 3:
        raise ValidationError("Mobile/reference coordinate shapes do not match")
    if indices.size < 3:
        raise ValidationError("Common-reference alignment needs at least three fit atoms")
    mobile_center = mobile[indices].mean(axis=0)
    target_center = target[indices].mean(axis=0)
    x = mobile[indices] - mobile_center
    y = target[indices] - target_center
    u, _singular, vt = np.linalg.svd(x.T @ y)
    rotation = u @ vt
    if np.linalg.det(rotation) < 0:
        u[:, -1] *= -1
        rotation = u @ vt
    return (mobile - mobile_center) @ rotation + target_center


def _boundary_payload(
    records: Sequence[FrameRecord], frames_per_replica: int,
) -> dict[str, Any]:
    segments: list[dict[str, Any]] = []
    for offset in range(0, len(records), frames_per_replica):
        subset = records[offset:offset + frames_per_replica]
        if not subset:
            continue
        segments.append({
            "replica": subset[0].replica,
            "start_frame": subset[0].combined_frame,
            "end_frame": subset[-1].combined_frame,
            "display_start_ps": subset[0].display_time_ps,
            "display_end_ps": subset[-1].display_time_ps,
            "original_start_ps": subset[0].original_time_ps,
            "original_end_ps": subset[-1].original_time_ps,
        })
    return {
        "schema_version": 1,
        "continuous_dynamics": False,
        "warning": (
            "Replica boundaries are not physical time-continuity points. "
            "Do not calculate diffusion, autocorrelation, residence times or rates across them."
        ),
        "segments": segments,
    }


def _ensemble_vmd_tcl(boundaries: Mapping[str, Any]) -> str:
    messages = [
        "puts {AutoGMX equal-weight independent-replica ensemble}",
        "puts {WARNING: replica boundaries are not continuous dynamics.}",
    ]
    for segment in boundaries.get("segments", []):
        messages.append(
            "puts {Replica %s: frames %s-%s; original %.6g-%.6g ps}"
            % (
                segment["replica"], segment["start_frame"], segment["end_frame"],
                segment["original_start_ps"], segment["original_end_ps"],
            )
        )
    return "\n".join([
        "# AutoGMX equal-weight multi-replica VMD session",
        "if {$argc < 2} { error {Usage: vmd -e script.tcl -args topology combined.xtc} }",
        "set topology [file normalize [lindex $argv 0]]",
        "set trajectory [file normalize [lindex $argv 1]]",
        "mol new $topology waitfor all",
        "mol addfile $trajectory type xtc first 0 last -1 step 1 waitfor all",
        "mol delrep 0 top",
        "mol representation NewCartoon",
        "mol color Structure",
        "mol selection protein",
        "mol material Opaque",
        "mol addrep top",
        "mol representation Licorice 0.2 12.0 12.0",
        "mol color Name",
        "mol selection {not protein and not water and not ions}",
        "mol material Opaque",
        "mol addrep top",
        "display resetview",
        *messages,
        "animate goto 0",
        "",
    ])


def write_equal_weight_trajectory(
    plan: EnsemblePlan,
    output_dir: Path,
    *,
    cancel_check: Callable[[], None] | None = None,
) -> dict[str, str]:
    """Write the viewer-compatible XTC and its reversible replica mapping."""
    import MDAnalysis as mda
    import numpy as np

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    trajectory = output_dir / "combined_equal_weight.xtc"
    temporary_trajectory = output_dir / "combined_equal_weight.tmp.xtc"
    frame_map = output_dir / "frame_replica_map.csv"
    boundaries_path = output_dir / "replica_boundaries.json"
    session_path = output_dir / "load_combined_replica_ensemble.tcl"
    records = frame_records(plan)
    reference_universe = mda.Universe(str(plan.reference_structure))
    reference = np.asarray(reference_universe.atoms.positions, dtype=float).copy()
    if reference.shape[0] != len(plan.atom_identities):
        raise ValidationError(
            "Common reference atom count changed after ensemble plan validation"
        )
    first_universe = mda.Universe(
        str(plan.replicas[0].topology), str(plan.replicas[0].trajectory),
    )
    fit = first_universe.select_atoms(plan.fit_selection)
    fit_indices = tuple(int(value) for value in fit.indices)
    if len(fit_indices) < 3:
        raise ValidationError("Common fit selection contains fewer than three atoms")
    if temporary_trajectory.exists():
        temporary_trajectory.unlink()
    record_offset = 0
    try:
        with mda.Writer(
            str(temporary_trajectory),
            n_atoms=len(plan.atom_identities),
        ) as writer:
            for item, selected in zip(plan.replicas, plan.frame_indices):
                universe = mda.Universe(str(item.topology), str(item.trajectory))
                for frame_index in selected:
                    if cancel_check is not None:
                        cancel_check()
                    universe.trajectory[int(frame_index)]
                    aligned = _kabsch_aligned(
                        universe.atoms.positions, reference, fit_indices,
                    )
                    universe.atoms.positions = np.asarray(aligned, dtype=np.float32)
                    universe.trajectory.ts.time = records[record_offset].display_time_ps
                    try:
                        universe.trajectory.ts.dt = plan.display_step_ps
                    except (AttributeError, ValueError):
                        pass
                    writer.write(universe.atoms)
                    record_offset += 1
        if record_offset != len(records) or not temporary_trajectory.is_file():
            raise ValidationError(
                f"Combined trajectory wrote {record_offset}/{len(records)} frames"
            )
        temporary_trajectory.replace(trajectory)
    except Exception:
        temporary_trajectory.unlink(missing_ok=True)
        raise
    write_frame_map(plan, frame_map)
    boundaries = _boundary_payload(records, plan.frames_per_replica)
    temporary_boundaries = boundaries_path.with_suffix(".json.tmp")
    temporary_boundaries.write_text(
        json.dumps(boundaries, indent=2, ensure_ascii=False), encoding="utf-8",
    )
    temporary_boundaries.replace(boundaries_path)
    session_path.write_text(_ensemble_vmd_tcl(boundaries), encoding="utf-8")
    return {
        "topology": str(plan.replicas[0].topology),
        "trajectory": str(trajectory),
        "frame_map": str(frame_map),
        "boundaries": str(boundaries_path),
        "vmd_tcl": str(session_path),
    }


def fit_common_pca(coordinates: Any) -> dict[str, Any]:
    """Fit one PCA basis to the equal-frame coordinate ensemble."""
    import numpy as np

    array = np.asarray(coordinates, dtype=float)
    if array.ndim == 3 and array.shape[2] == 3:
        flat = array.reshape(array.shape[0], -1)
    elif array.ndim == 2:
        flat = array
    else:
        raise ValueError("PCA coordinates must be frames x atoms x 3 or frames x features")
    if flat.shape[0] < 3 or flat.shape[1] < 2 or not np.isfinite(flat).all():
        raise ValueError("PCA requires at least three finite frames and two features")
    mean = flat.mean(axis=0)
    centered = flat - mean
    _u, singular, vt = np.linalg.svd(centered, full_matrices=False)
    components = vt[: min(10, vt.shape[0])]
    projection = centered @ components.T
    eigenvalues = singular ** 2 / max(1, flat.shape[0] - 1)
    return {
        "mean": mean,
        "components": components,
        "eigenvalues": eigenvalues[: components.shape[0]],
        "projection": projection,
        "fit_count": int(flat.shape[0]),
    }


def _silhouette_score_sample(points: Any, labels: Any, *, limit: int | None = None) -> float:
    import numpy as np

    points = np.asarray(points, dtype=float)
    labels = np.asarray(labels, dtype=int)
    if limit is not None and limit > 0 and points.shape[0] > limit:
        indices = np.linspace(0, points.shape[0] - 1, limit, dtype=int)
        points, labels = points[indices], labels[indices]
    distances = np.sqrt(
        np.maximum(
            0.0,
            np.sum((points[:, None, :] - points[None, :, :]) ** 2, axis=2),
        )
    )
    values: list[float] = []
    for index, label in enumerate(labels):
        same = labels == label
        same[index] = False
        if not same.any():
            continue
        a = float(distances[index, same].mean())
        alternatives = [
            float(distances[index, labels == other].mean())
            for other in np.unique(labels) if other != label
        ]
        if not alternatives:
            continue
        b = min(alternatives)
        values.append((b - a) / max(a, b, 1e-12))
    return float(np.mean(values)) if values else -1.0


def cluster_common_projection(
    projection: Any, *, seed: int, silhouette_max_frames: int | None = None,
) -> dict[str, Any]:
    """Choose a compact deterministic k-means model on common PC1/PC2."""
    import numpy as np

    points = np.asarray(projection, dtype=float)[:, :2]
    if points.shape[0] < 4:
        return {
            "centroids": points.mean(axis=0, keepdims=True),
            "labels": np.zeros(points.shape[0], dtype=int),
            "k": 1,
            "silhouette": None,
        }
    scale = points.std(axis=0)
    scale[scale <= 1e-12] = 1.0
    standardized = (points - points.mean(axis=0)) / scale
    max_k = min(8, max(2, int(math.sqrt(points.shape[0]))))
    best: tuple[float, Any, Any, int] | None = None
    for k in range(2, max_k + 1):
        try:
            rng = np.random.default_rng(seed + k)
            centroids = [standardized[int(rng.integers(0, len(standardized)))]]
            while len(centroids) < k:
                distance_sq = np.min(
                    np.sum(
                        (standardized[:, None, :] - np.asarray(centroids)[None, :, :]) ** 2,
                        axis=2,
                    ),
                    axis=1,
                )
                total = float(distance_sq.sum())
                if total <= 1e-15:
                    break
                centroids.append(
                    standardized[int(rng.choice(len(standardized), p=distance_sq / total))]
                )
            if len(centroids) != k:
                continue
            centroids = np.asarray(centroids, dtype=float)
            labels = np.zeros(len(standardized), dtype=int)
            for _iteration in range(50):
                distances = np.sum(
                    (standardized[:, None, :] - centroids[None, :, :]) ** 2,
                    axis=2,
                )
                updated_labels = distances.argmin(axis=1)
                if _iteration and np.array_equal(updated_labels, labels):
                    break
                labels = updated_labels
                if len(np.unique(labels)) != k:
                    break
                centroids = np.asarray([
                    standardized[labels == cluster].mean(axis=0)
                    for cluster in range(k)
                ])
            if len(np.unique(labels)) != k:
                continue
            score = _silhouette_score_sample(
                standardized, labels, limit=silhouette_max_frames,
            )
        except (ValueError, FloatingPointError):
            continue
        if best is None or score > best[0]:
            best = (score, centroids, labels, k)
    if best is None:
        return {
            "centroids": points.mean(axis=0, keepdims=True),
            "labels": np.zeros(points.shape[0], dtype=int),
            "k": 1,
            "silhouette": None,
        }
    score, centroids_standard, labels, k = best
    centroids = centroids_standard * scale + points.mean(axis=0)
    return {
        "centroids": centroids,
        "labels": np.asarray(labels, dtype=int),
        "k": int(k),
        "silhouette": float(score),
    }


def _combined_coordinate_matrix(
    topology: Path, trajectory: Path,
    selected_frames: Sequence[int] | None = None,
) -> tuple[Any, str]:
    import MDAnalysis as mda
    import numpy as np

    universe = mda.Universe(str(topology), str(trajectory))
    atoms = universe.select_atoms("protein and name CA")
    selection = "protein and name CA"
    if atoms.n_atoms < 3:
        atoms = universe.select_atoms("protein and backbone")
        selection = "protein and backbone"
    if atoms.n_atoms < 3:
        raise ValidationError("Unified PCA needs at least three receptor atoms")
    selected = None if selected_frames is None else set(int(item) for item in selected_frames)
    frames = [
        np.asarray(atoms.positions, dtype=np.float32).copy()
        for frame in universe.trajectory
        if selected is None or int(frame.frame) in selected
    ]
    return np.asarray(frames, dtype=np.float32), selection


def _plot_replica_projection(
    projection: Any, records: Sequence[FrameRecord], output_base: Path,
) -> list[Path]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    values = np.asarray(projection, dtype=float)
    replica_labels = np.asarray([record.replica for record in records], dtype=int)
    _publication_style()
    fig, ax = plt.subplots(figsize=(6.2, 5.0), constrained_layout=True)
    for index, replica in enumerate(sorted(set(replica_labels.tolist()))):
        mask = replica_labels == replica
        ax.scatter(
            values[mask, 0], values[mask, 1], s=10, alpha=0.55,
            color=COLORBLIND[index % len(COLORBLIND)], edgecolors="none",
            rasterized=True, label=f"Replica {replica}",
        )
    ax.set_xlabel("PC1 projection")
    ax.set_ylabel("PC2 projection")
    ax.set_title("Common PCA model · equal-weight independent replicas")
    ax.legend(frameon=False)
    outputs = _save_figure(fig, output_base)
    plt.close(fig)
    return outputs


def run_unified_conformational_analysis(
    plan: EnsemblePlan,
    combined_trajectory: Path,
    output_dir: Path,
    plots_dir: Path,
    *,
    temperature_K: float = 300.0,
    max_frames_per_replica: int = 0,
) -> dict[str, Any]:
    """Fit one PCA/cluster/FEL model while retaining every replica label."""
    import numpy as np

    output_dir = Path(output_dir)
    plots_dir = Path(plots_dir)
    pca_dir = output_dir / "pca"
    cluster_dir = output_dir / "clustering"
    fel_dir = output_dir / "free_energy_landscape"
    for directory in (pca_dir, cluster_dir, fel_dir, plots_dir):
        directory.mkdir(parents=True, exist_ok=True)
    all_records = frame_records(plan)
    requested_limit = int(max_frames_per_replica)
    local_indices = equal_frame_indices(
        [plan.frames_per_replica] * len(plan.replicas),
        plan.frames_per_replica if requested_limit <= 0 else max(2, requested_limit),
    )
    selected_combined = [
        replica * plan.frames_per_replica + local
        for replica, values in enumerate(local_indices) for local in values
    ]
    records = [all_records[index] for index in selected_combined]
    coordinates, selection = _combined_coordinate_matrix(
        plan.replicas[0].topology, Path(combined_trajectory), selected_combined,
    )
    if coordinates.shape[0] != len(records):
        raise ValidationError(
            f"Combined trajectory has {coordinates.shape[0]} frames but mapping has {len(records)}"
        )
    pca = fit_common_pca(coordinates)
    model_path = pca_dir / "model.npz"
    np.savez_compressed(
        model_path, mean=pca["mean"], components=pca["components"],
        eigenvalues=pca["eigenvalues"], fit_count=pca["fit_count"],
        selection=selection,
    )
    projection = np.asarray(pca["projection"], dtype=float)
    projection_csv = pca_dir / "projections.csv"
    with projection_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "combined_frame", "replica", "replica_frame", "original_time_ps",
            "display_time_ps", "pc1", "pc2",
        ])
        for record, values in zip(records, projection):
            writer.writerow([
                record.combined_frame, record.replica, record.replica_frame,
                f"{record.original_time_ps:.12g}", f"{record.display_time_ps:.12g}",
                f"{values[0]:.12g}", f"{values[1]:.12g}",
            ])
    pca_plots = _plot_replica_projection(
        projection, records, plots_dir / "pca_replicas_common_model",
    )
    seed = int(hashlib.sha256(plan.config_fingerprint.encode()).hexdigest()[:8], 16)
    clusters = cluster_common_projection(projection, seed=seed)
    labels = np.asarray(clusters["labels"], dtype=int)
    assignments = cluster_dir / "assignments.csv"
    with assignments.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["combined_frame", "replica", "cluster"])
        writer.writerows(
            (record.combined_frame, record.replica, int(label) + 1)
            for record, label in zip(records, labels)
        )
    populations: list[dict[str, Any]] = []
    replica_ids = sorted({record.replica for record in records})
    for cluster in range(int(clusters["k"])):
        mask = labels == cluster
        row = {
            "cluster": cluster + 1,
            "overall_occupancy": float(mask.mean()),
            "replica_occupancy": {
                str(replica): float(np.mean([
                    label == cluster for label, record in zip(labels, records)
                    if record.replica == replica
                ]))
                for replica in replica_ids
            },
        }
        populations.append(row)
    populations_path = cluster_dir / "populations.json"
    populations_path.write_text(
        json.dumps({
            "k": clusters["k"], "silhouette": clusters["silhouette"],
            "populations": populations,
        }, indent=2, ensure_ascii=False), encoding="utf-8",
    )
    from .energy_landscape import (
        boltzmann_free_energy, build_basins, find_minima,
        plot_free_energy_surface,
    )

    surface, xedges, yedges = boltzmann_free_energy(
        projection[:, 0], projection[:, 1],
        bins=max(20, min(60, int(math.sqrt(len(records))))),
        temperature_K=float(temperature_K),
    )
    minima = find_minima(surface, xedges, yedges, max_minima=6)
    basins = build_basins(
        projection[:, 0], projection[:, 1], minima,
        times_ps=[record.display_time_ps for record in records],
    )
    fel_npz = fel_dir / "fel.npz"
    np.savez_compressed(
        fel_npz, free_energy=surface, xedges=xedges, yedges=yedges,
        replica=np.asarray([record.replica for record in records], dtype=int),
    )
    fel_plots = plot_free_energy_surface(
        surface, xedges, yedges, basins,
        plots_dir / "fel_common_model", coordinate_names=("PC1", "PC2"),
    )
    return {
        "selection": selection,
        "frames_per_replica": len(local_indices[0]),
        "pca_model": str(model_path),
        "pca_projection_csv": str(projection_csv),
        "pca_plots": [str(path) for path in pca_plots],
        "cluster_assignments": str(assignments),
        "cluster_populations": str(populations_path),
        "clusters": {"k": clusters["k"], "silhouette": clusters["silhouette"]},
        "fel_npz": str(fel_npz),
        "fel_plots": [str(path) for path in fel_plots],
        "fel_interpretation": (
            "Equal-weight sampling conformational probability landscape; "
            "not an absolute or binding free energy."
        ),
    }


def _summary_matrix_source(
    summary: Mapping[str, Any], key: str,
) -> Path | None:
    standard = summary.get("standard", {})
    standard = standard if isinstance(standard, Mapping) else {}
    matrices = standard.get("matrices", {})
    matrices = matrices if isinstance(matrices, Mapping) else {}
    value = str(matrices.get(key) or "")
    path = Path(value) if value else None
    return path if path is not None and path.is_file() else None


def _secondary_structure_replica_means(path: Path) -> list[float]:
    parsed = read_xvg(Path(path))
    columns = parsed["columns"][1:]
    rows = list(zip(*columns)) if columns else []
    fractions: list[list[float]] = []
    for row in rows:
        values = [max(0.0, float(value)) for value in row if math.isfinite(value)]
        total = sum(values)
        if total > 0 and len(values) == len(columns):
            fractions.append([value / total for value in values])
    if not fractions:
        raise ValidationError(f"No finite DSSP count rows in {path}")
    return [statistics.fmean(row[index] for row in fractions)
            for index in range(len(columns))]


def _calpha_contact_occupancies(
    plan: EnsemblePlan, *, cutoff_nm: float = 0.8,
    max_frames_per_replica: int = 0,
) -> list[Any]:
    import MDAnalysis as mda
    import numpy as np
    from MDAnalysis.lib.distances import distance_array

    occupancies: list[Any] = []
    requested_limit = int(max_frames_per_replica)
    local_indices = equal_frame_indices(
        [plan.frames_per_replica] * len(plan.replicas),
        plan.frames_per_replica if requested_limit <= 0 else max(2, requested_limit),
    )
    for item, selected_all, selected_local in zip(
        plan.replicas, plan.frame_indices, local_indices,
    ):
        selected = [selected_all[index] for index in selected_local]
        universe = mda.Universe(str(item.topology), str(item.trajectory))
        atoms = universe.select_atoms("protein and name CA")
        if atoms.n_atoms < 2:
            raise ValidationError("Residue contact occupancy needs at least two C-alpha atoms")
        counts = np.zeros((atoms.n_atoms, atoms.n_atoms), dtype=float)
        for frame_index in selected:
            universe.trajectory[int(frame_index)]
            distances_nm = distance_array(atoms.positions, atoms.positions) / 10.0
            counts += distances_nm <= float(cutoff_nm)
        occupancy = counts / len(selected)
        np.fill_diagonal(occupancy, 1.0)
        occupancies.append(occupancy)
    return occupancies


def aggregate_replica_matrices(
    plan: EnsemblePlan,
    summaries: Sequence[Mapping[str, Any]],
    output_dir: Path,
    plots_dir: Path,
) -> dict[str, Any]:
    """Combine matrix observables only after independent replica calculation."""
    import numpy as np

    from .matrices import (
        dccm_from_covariance, dccm_summary, equal_mean_matrices,
        fisher_z_mean_dccm, parse_xpm_matrix, plot_matrix,
        read_gmx_ascii_covariance,
    )

    output_dir = Path(output_dir)
    plots_dir = Path(plots_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    plots_dir.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {"warnings": []}

    dccm_sources = [
        _summary_matrix_source(summary, "dccm_covariance") for summary in summaries
    ]
    if all(dccm_sources):
        dccms = [
            dccm_from_covariance(read_gmx_ascii_covariance(path))
            for path in dccm_sources if path is not None
        ]
        dccm = fisher_z_mean_dccm(dccms)
        dccm_npz = output_dir / "dccm" / "fisher_z_equal_weight.npz"
        dccm_npz.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(dccm_npz, matrix=dccm)
        plots = plot_matrix(
            dccm, plots_dir / "dccm_fisher_z_equal_weight",
            title="Equal-weight replica DCCM (Fisher-z mean)", cmap="bwr",
            cbar_label="Cross-correlation", vmin=-1.0, vmax=1.0,
        )
        result["dccm"] = {
            "method": "per-replica DCCM followed by equal-weight Fisher-z mean",
            "matrix": str(dccm_npz),
            "plots": [str(path) for path in plots],
            "summary": dccm_summary(dccm),
        }
    else:
        result["warnings"].append(
            "DCCM was not available for every replica; no cross-replica DCCM was fabricated."
        )

    distance_sources = [
        _summary_matrix_source(summary, "residue_distance_xpm")
        for summary in summaries
    ]
    if all(distance_sources):
        matrices = [
            parse_xpm_matrix(path) for path in distance_sources if path is not None
        ]
        finite = [np.nan_to_num(matrix, nan=0.0) for matrix in matrices]
        valid = [np.isfinite(matrix).astype(float) for matrix in matrices]
        numerator = equal_mean_matrices(finite)
        denominator = equal_mean_matrices(valid)
        mean_distance = np.divide(
            numerator, denominator,
            out=np.full_like(numerator, np.nan), where=denominator > 0,
        )
        distance_npz = output_dir / "contacts" / "replica_mean_distance.npz"
        distance_npz.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(distance_npz, matrix=mean_distance)
        result["residue_mean_distance"] = {
            "matrix": str(distance_npz),
            "plots": [str(path) for path in plot_matrix(
                mean_distance, plots_dir / "residue_mean_distance_equal_weight",
                title="Equal-weight residue mean smallest distance",
                cmap="viridis_r", cbar_label="Distance (nm)",
            )],
        }
    else:
        result["warnings"].append(
            "Residue mean-distance map was not available for every replica."
        )

    try:
        occupancy_replicas = _calpha_contact_occupancies(plan)
        occupancy = equal_mean_matrices(occupancy_replicas)
        occupancy_npz = output_dir / "contacts" / "calpha_contact_occupancy.npz"
        occupancy_npz.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            occupancy_npz, matrix=occupancy,
            per_replica=np.stack(occupancy_replicas), cutoff_nm=0.8,
        )
        result["contact_occupancy"] = {
            "definition": "fraction of selected frames with C-alpha distance <= 0.8 nm",
            "aggregation": "occupancy per replica, then equal-weight mean",
            "frames_per_replica": plan.frames_per_replica,
            "matrix": str(occupancy_npz),
            "plots": [str(path) for path in plot_matrix(
                occupancy, plots_dir / "calpha_contact_occupancy_equal_weight",
                title="Equal-weight C-alpha contact occupancy",
                cmap="magma", cbar_label="Occupancy", vmin=0.0, vmax=1.0,
            )],
        }
    except Exception as exc:
        result["warnings"].append(f"C-alpha contact occupancy: {exc}")

    dssp_paths = [
        Path(item.analysis_root) / "secondary_structure" / "secondary_structure_count.xvg"
        for item in plan.replicas
    ]
    if all(path.is_file() for path in dssp_paths):
        try:
            per_replica = [_secondary_structure_replica_means(path) for path in dssp_paths]
            if len({len(values) for values in per_replica}) != 1:
                raise ValidationError("Replica DSSP class columns do not match")
            dssp_mean = [statistics.fmean(values[index] for values in per_replica)
                         for index in range(len(per_replica[0]))]
            dssp_path = output_dir / "secondary_structure" / "occupancy.json"
            dssp_path.parent.mkdir(parents=True, exist_ok=True)
            dssp_payload = {
                "aggregation": "per-replica class fractions followed by equal-weight mean",
                "per_replica": {
                    str(replica): values
                    for replica, values in zip(
                        [item.replica for item in plan.replicas], per_replica,
                    )
                },
                "equal_weight_mean": dssp_mean,
            }
            dssp_path.write_text(
                json.dumps(dssp_payload, indent=2, ensure_ascii=False), encoding="utf-8",
            )
            result["secondary_structure"] = {
                **dssp_payload, "record": str(dssp_path),
            }
        except Exception as exc:
            result["warnings"].append(f"Secondary-structure occupancy: {exc}")
    else:
        result["warnings"].append(
            "DSSP count output was not available for every replica."
        )
    return result


def aggregate_endpoint_free_energy(
    summaries: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Keep endpoint calculations replica-level and expose their exact files."""
    records: list[dict[str, Any]] = []
    for replica, summary in enumerate(summaries, 1):
        endpoint = summary.get("endpoint_free_energy")
        if not isinstance(endpoint, Mapping):
            continue
        outputs = [str(path) for path in endpoint.get("outputs") or []]
        delta_total = None
        for raw in outputs:
            path = Path(raw)
            if not path.is_file() or path.suffix.lower() not in {".dat", ".csv"}:
                continue
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                if not re.search(r"\bDELTA\s+TOTAL\b", line, re.IGNORECASE):
                    continue
                tail = re.split(
                    r"\bDELTA\s+TOTAL\b", line, maxsplit=1, flags=re.IGNORECASE,
                )[-1]
                numbers = re.findall(
                    r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?", tail,
                )
                if numbers:
                    delta_total = float(numbers[0])
                    break
            if delta_total is not None:
                break
        records.append({
            "replica": replica,
            "method": endpoint.get("method"),
            "outputs": outputs,
            "limitations": endpoint.get("limitations"),
            "delta_total_kcal_mol": delta_total,
        })
    values = [
        float(item["delta_total_kcal_mol"]) for item in records
        if item.get("delta_total_kcal_mol") is not None
    ]
    aggregate = None
    if values:
        aggregate = {
            "n_replicas": len(values),
            "mean_kcal_mol": statistics.fmean(values),
            "sample_standard_deviation_kcal_mol": (
                statistics.stdev(values) if len(values) > 1 else 0.0
            ),
            "minimum_kcal_mol": min(values),
            "maximum_kcal_mol": max(values),
        }
    return {
        "replicas_with_endpoint_results": len(records),
        "replica_results": records,
        "aggregate_delta_total": aggregate,
        "interpretation": (
            "Endpoint free energy remains one result per independent replica. "
            "DELTA TOTAL is parsed in gmx_MMPBSA's kcal/mol output convention when present; "
            "frame-level values are not treated as independent replicas."
        ),
    }


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(dict(payload), indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    temporary.replace(path)
    return path


def _referenced_files(payload: Any) -> list[Path]:
    files: list[Path] = []
    if isinstance(payload, Mapping):
        for value in payload.values():
            files.extend(_referenced_files(value))
    elif isinstance(payload, (list, tuple)):
        for value in payload:
            files.extend(_referenced_files(value))
    elif isinstance(payload, str):
        path = Path(payload)
        if path.is_file():
            files.append(path.resolve())
    return files


def _load_step_result(
    checkpoints: CheckpointStore,
    name: str,
    result_path: Path,
    inputs: Sequence[Path],
) -> dict[str, Any] | None:
    if not result_path.is_file():
        return None
    try:
        payload = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    references = _referenced_files(payload)
    missing_declared = [
        value for value in _string_paths(payload)
        if _looks_like_output_path(value) and not Path(value).is_file()
    ]
    if missing_declared:
        return None
    outputs = [result_path, *references]
    if checkpoints.is_complete(name, outputs, inputs=inputs):
        return payload
    marker = checkpoints.marker(name)
    if not marker.is_file() and outputs and all(
        path.is_file() and path.stat().st_size > 0 for path in outputs
    ):
        checkpoints.adopt_existing(
            name, outputs, inputs=inputs,
            validated_by="ensemble step result JSON and all referenced files are present",
            evidence={"result": str(result_path)},
        )
        return payload
    return None


def _string_paths(payload: Any) -> list[str]:
    values: list[str] = []
    if isinstance(payload, Mapping):
        for value in payload.values():
            values.extend(_string_paths(value))
    elif isinstance(payload, (list, tuple)):
        for value in payload:
            values.extend(_string_paths(value))
    elif isinstance(payload, str):
        values.append(payload)
    return values


def _looks_like_output_path(value: str) -> bool:
    suffix = Path(value).suffix.lower()
    return suffix in {
        ".json", ".csv", ".xvg", ".xtc", ".trr", ".gro", ".tpr",
        ".npz", ".png", ".svg", ".pdf", ".tiff", ".tcl", ".md",
    } and ("/" in value or "\\" in value)


def _complete_step(
    checkpoints: CheckpointStore,
    name: str,
    result_path: Path,
    payload: Mapping[str, Any],
    inputs: Sequence[Path],
) -> dict[str, Any]:
    _atomic_json(result_path, payload)
    outputs = [result_path, *_referenced_files(payload)]
    unique = list(dict.fromkeys(path.resolve() for path in outputs))
    checkpoints.complete(name, unique, inputs=inputs)
    return dict(payload)


def _write_ensemble_report(
    plan: EnsemblePlan,
    scalar_metrics: Mapping[str, Any],
    raw_curves: Mapping[str, Any],
    trajectory: Mapping[str, Any],
    conformations: Mapping[str, Any],
    matrices: Mapping[str, Any],
    endpoint: Mapping[str, Any],
    output_json: Path,
    output_markdown: Path,
) -> dict[str, Any]:
    warnings = list(matrices.get("warnings", []))
    # Compatibility statistics retain their original numbers, but have no
    # reviewed multi-run provenance contract for automatic interpretation.
    trust_notice = ENSEMBLE_LEGACY_NOTICE
    payload = {
        "schema_version": 1,
        "trust_status": "LEGACY_UNVERIFIED",
        "automatic_scientific_interpretation": False,
        "report_trust_format_version": 1,
        "analysis_type": "equal-weight independent-replica ensemble",
        "replicas": len(plan.replicas),
        "frames_per_replica": plan.frames_per_replica,
        "replica_weight": 1.0 / len(plan.replicas),
        "time_window_ps": [plan.common_start_ps, plan.common_end_ps],
        "raw_unaveraged_curves": dict(raw_curves),
        "aggregate_scalar_metrics": dict(scalar_metrics),
        "combined_trajectory": dict(trajectory),
        "unified_conformational_analysis": dict(conformations),
        "replica_first_matrix_analysis": dict(matrices),
        "endpoint_free_energy": dict(endpoint),
        "warnings": warnings,
        "scientific_limits": [
            "The combined trajectory is not continuous dynamics.",
            "Frames are not counted as independent replicas.",
            "No diffusion, time correlation, residence time or rate is calculated across replica boundaries.",
            "The PCA probability landscape is not an absolute binding free energy.",
        ],
    }
    write_compatibility_report(output_json, payload)
    lines = [
        "# Equal-weight multi-replica ensemble analysis", "",
        f"> {trust_notice}", "",
        f"- Independent replicas: {len(plan.replicas)}",
        f"- Frames per replica: {plan.frames_per_replica}",
        f"- Weight per replica: {1.0 / len(plan.replicas):.6g}",
        f"- Common original time window: {plan.common_start_ps:g}–{plan.common_end_ps:g} ps",
        "- Combined XTC is a viewer/conformational-ensemble file; replica boundaries are not continuous dynamics.",
        "", "## Mandatory unaveraged curves", "",
        f"- RMSD: `{raw_curves.get('rmsd', {}).get('png', '')}`",
        f"- RMSF: `{raw_curves.get('rmsf', {}).get('png', '')}`",
        f"- RMSF replica mean/SD (separate figure): "
        f"`{raw_curves.get('rmsf_replica_mean_sd', {}).get('png', '')}`",
        "", "## Replica-level scalar statistics", "",
        "| Metric | n replicas | Mean | Between-replica SD | 95% t interval |",
        "| --- | ---: | ---: | ---: | --- |",
    ]
    for name, record in sorted(scalar_metrics.items()):
        interval = record.get("exploratory_t95")
        interval_text = (
            "not reported" if interval is None
            else f"{float(interval[0]):.6g}–{float(interval[1]):.6g}"
        )
        lines.append(
            f"| `{name}` | {record['n_replicas']} | {record['mean']:.6g} | "
            f"{record['sample_standard_deviation']:.6g} | {interval_text} |"
        )
    lines.extend([
        "", "## Scientific interpretation limits", "",
        "- The statistical unit above is an independent production replica, never a trajectory frame.",
        "- RMSD and RMSF raw plots retain every replica as its own curve; an ensemble mean does not replace them.",
        "- DCCM is calculated per replica and then Fisher-z averaged; no covariance crosses a replica boundary.",
        "- Contact and secondary-structure occupancies are calculated per replica before equal-weight averaging.",
        "- PCA, clustering and FEL share one equal-frame model and retain replica labels.",
    ])
    if warnings:
        lines.extend(["", "## Warnings", ""])
        lines.extend(f"- {warning}" for warning in warnings)
    write_compatibility_report(output_markdown, "\n".join(lines) + "\n")
    return payload


def run_ensemble_analysis(
    project_root: Path,
    config: Mapping[str, Any],
    summaries: Sequence[Mapping[str, Any]],
    runner: Any,
    checkpoints: CheckpointStore,
) -> dict[str, Any]:
    """Run resumable joint analysis after all independent replicas finish."""
    options = ensemble_analysis_options(config)
    if not options["enabled"]:
        return {"status": "disabled", "reason": "single replica or explicitly disabled"}
    project_root = Path(project_root).resolve()
    analysis_dir = project_root / "analysis" / "ensemble"
    plots_dir = project_root / "plots" / "ensemble"
    reports_dir = project_root / "reports"
    analysis_dir.mkdir(parents=True, exist_ok=True)
    plots_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)
    progress_path = project_root / "analysis" / "ensemble_progress.json"
    started = time.monotonic()
    durations: list[float] = []
    total_steps = 6

    def progress(
        message: str, completed: int, *, status: str = "running",
        error: str | None = None,
    ) -> None:
        elapsed = max(0.0, time.monotonic() - started)
        average = statistics.fmean(durations) if durations else None
        remaining = (
            max(0.0, average * (total_steps - completed))
            if average is not None else None
        )
        _atomic_json(progress_path, {
            "schema_version": 2,
            "status": status,
            "phase": "ensemble",
            "current_step": message,
            "steps_completed": completed,
            "steps_total": total_steps,
            "percent": 100.0 * completed / total_steps,
            "replicas_processed": len(summaries),
            "replicas_total": len(summaries),
            "elapsed_seconds": elapsed,
            "estimated_remaining_seconds": remaining,
            "eta_confidence": (
                "complete" if completed >= total_steps else
                "high" if len(durations) >= 4 else
                "medium" if len(durations) >= 2 else
                "low" if durations else "calibrating"
            ),
            **({"error": error} if error else {}),
        })

    def execute(
        step: int,
        key: str,
        label: str,
        result_path: Path,
        inputs: Sequence[Path],
        action: Callable[[], Mapping[str, Any]],
    ) -> dict[str, Any]:
        runner.raise_if_cancelled()
        progress(label, step - 1)
        recovered = _load_step_result(
            checkpoints, key, result_path, list(inputs),
        )
        if recovered is not None:
            durations.append(0.0)
            progress(label + "（复用断点）", step)
            return recovered
        step_started = time.monotonic()
        payload = dict(action())
        result = _complete_step(
            checkpoints, key, result_path, payload, list(inputs),
        )
        durations.append(max(0.001, time.monotonic() - step_started))
        progress(label, step)
        return result

    try:
        # Step 1: strict plan and manifest.
        plan = build_ensemble_plan(project_root, config, summaries)
        manifest_path = analysis_dir / "ensemble_manifest.json"
        frame_map_path = analysis_dir / "frame_replica_map.csv"
        plan_inputs = [
            path for item in plan.replicas
            for path in (item.topology, item.trajectory, item.summary)
        ]
        manifest_result = execute(
            1, "ensemble_manifest", "联合输入一致性与等权抽帧",
            analysis_dir / "manifest_step.json",
            plan_inputs,
            lambda: {
                "manifest": str(manifest_path),
                "frame_map": str(frame_map_path),
                "payload": write_ensemble_manifest(plan, manifest_path),
                "mapped_frames": len(write_frame_map(plan, frame_map_path)),
            },
        )

        # Step 2: mandatory unaveraged RMSD/RMSF plus scalar statistics.
        replica_roots = {
            item.replica: item.analysis_root for item in plan.replicas
        }
        scalar_csv = analysis_dir / "aggregate_metrics.csv"
        raw_result = execute(
            2, "ensemble_raw_curves", "三重复原始 RMSD/RMSF 与标量统计",
            analysis_dir / "raw_curves_step.json",
            [item.summary for item in plan.replicas],
            lambda: {
                "raw_curves": write_raw_rmsd_rmsf(replica_roots, plots_dir),
                "scalar_metrics_csv": str(scalar_csv),
                "scalar_metrics": aggregate_replica_metrics(
                    replica_roots, scalar_csv,
                ),
            },
        )

        # Step 3: common-reference aligned XTC.  If viewer output is disabled,
        # keep only an internal cache needed by common PCA/cluster/FEL.
        exposed_trajectory = bool(options["generate_combined_trajectory"])
        trajectory_dir = analysis_dir if exposed_trajectory else analysis_dir / ".cache"
        trajectory_result = execute(
            3, "ensemble_trajectory", "共同参考对齐与重复边界轨迹",
            analysis_dir / "trajectory_step.json",
            [manifest_path, frame_map_path, *[item.trajectory for item in plan.replicas]],
            lambda: {
                **write_equal_weight_trajectory(
                    plan, trajectory_dir, cancel_check=runner.raise_if_cancelled,
                ),
                "viewer_output_enabled": exposed_trajectory,
            },
        )
        combined_trajectory = Path(str(trajectory_result["trajectory"]))

        # Step 4: one shared PCA/cluster/FEL model.
        conformation_result = execute(
            4, "ensemble_conformations", "统一 PCA、聚类与构象概率景观",
            analysis_dir / "conformations_step.json",
            [manifest_path, combined_trajectory],
            lambda: run_unified_conformational_analysis(
                plan, combined_trajectory, analysis_dir, plots_dir,
                temperature_K=float(
                    config.get("simulation", {}).get("temperature_K", 300.0)
                ),
                max_frames_per_replica=int(
                    config.get("analysis", {}).get(
                        "ensemble_max_frames_per_replica", 0
                    ) or 0
                ),
            ),
        )

        # Step 5: no cross-boundary covariance; aggregate per-replica matrices.
        matrix_result = execute(
            5, "ensemble_matrices", "逐重复矩阵与占有率等权汇总",
            analysis_dir / "matrices_step.json",
            [manifest_path, *[item.summary for item in plan.replicas]],
            lambda: aggregate_replica_matrices(
                plan, summaries, analysis_dir, plots_dir,
            ),
        )

        # Step 6: report and endpoint-file aggregation.
        report_json = reports_dir / "ensemble_analysis.json"
        report_md = reports_dir / "ensemble_analysis.md"
        report_result = execute(
            6, "ensemble_report", "联合图文报告",
            analysis_dir / "report_step.json",
            [
                manifest_path,
                analysis_dir / "raw_curves_step.json",
                analysis_dir / "trajectory_step.json",
                analysis_dir / "conformations_step.json",
                analysis_dir / "matrices_step.json",
            ],
            lambda: {
                "report_json": str(report_json),
                "report_markdown": str(report_md),
                "report": _write_ensemble_report(
                    plan,
                    raw_result["scalar_metrics"],
                    raw_result["raw_curves"],
                    trajectory_result,
                    conformation_result,
                    matrix_result,
                    aggregate_endpoint_free_energy(summaries),
                    report_json,
                    report_md,
                ),
            },
        )
        if report_result["report"].get("report_trust_format_version") != 1:
            # Upgrade only the cached presentation. In particular, do not
            # rerun endpoint aggregation or any of the five numerical stages.
            report_cache = analysis_dir / "report_step.json"
            with compatibility_report_transaction([
                report_json, report_md, report_cache, checkpoints.marker("ensemble_report"),
            ]):
                report_result = {
                    "report_json": str(report_json),
                    "report_markdown": str(report_md),
                    "report": _write_ensemble_report(
                        plan, raw_result["scalar_metrics"], raw_result["raw_curves"],
                        trajectory_result, conformation_result, matrix_result,
                        report_result["report"].get("endpoint_free_energy", {}),
                        report_json, report_md,
                    ),
                }
                write_compatibility_report(report_cache, report_result)
                report_outputs = [report_cache, *_referenced_files(report_result)]
                checkpoints.complete(
                    "ensemble_report", list(dict.fromkeys(path.resolve() for path in report_outputs)),
                    inputs=[manifest_path, analysis_dir / "raw_curves_step.json",
                            analysis_dir / "trajectory_step.json", analysis_dir / "conformations_step.json",
                            analysis_dir / "matrices_step.json"],
                )
        final = {
            "status": "complete",
            "manifest": manifest_result,
            "raw_curves": raw_result,
            "trajectory": trajectory_result,
            "conformations": conformation_result,
            "matrices": matrix_result,
            "report": report_result,
        }
        _atomic_json(analysis_dir / "ensemble_analysis.json", final)
        progress("联合分析完成", total_steps, status="complete")
        return final
    except WorkflowCancelled as exc:
        progress("联合分析已安全停止", len(durations), status="cancelled", error=str(exc))
        raise
    except Exception as exc:
        progress(
            "联合分析失败", len(durations), status="failed",
            error=f"{type(exc).__name__}: {exc}",
        )
        raise
