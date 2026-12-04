"""Adapters to AutoGMX's existing trajectory and endpoint analysis engines."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from workflow.errors import ValidationError


def run_trajectory(method, inputs, params, folder, gmx, _command):
    from .standalone import AnalysisInputs, run_standalone_analysis

    if params["end_ps"] <= params["begin_ps"]:
        raise ValidationError("分析终点必须晚于起点。")
    outputs = run_standalone_analysis(
        AnalysisInputs(topology=inputs["tpr"], trajectory=inputs["trajectory"],
                       index=inputs.get("index"), coordinates=inputs.get("coordinates")),
        folder / "analysis",
        [method],
        gmx=gmx,
        runner=_command.runner,
        progress=_command.emit,
        start_ns=params["begin_ps"] / 1000.0,
        end_ns=None if params["end_ps"] == 1e20 else params["end_ps"] / 1000.0,
        pca_mass_weighting=params.get("mass_weighted", False),
        rmsd_reference_mode=params.get("reference_mode", "first_analyzed_frame"),
        system_type=params["system_type"],
        max_analysis_frames=params.get("max_frames", 5000),
        heavy_analysis_sampling_mode="capped" if "max_frames" in params else "auto",
    )
    traces = outputs.get("provenance") or {}
    if method not in outputs.get("realized_analyses", ()) or not any(
        isinstance(row, dict) and row.get("analysis") == method for row in traces.values()
    ):
        details = "；".join(str(value) for value in outputs.get("warnings", [])[:3])
        raise ValidationError(f"{method} 未产生带方法溯源的结果。{details}")
    files = {"summary": Path(outputs["summary_json"])}
    for path in [*outputs["produced"], *outputs["csv_files"], *outputs["plots"]]:
        file = Path(path)
        if not file.is_file() or not file.is_relative_to(folder):
            continue
        files[file.relative_to(folder).as_posix()] = file
    return files, {"analysis": method, "trajectory_semantics": params["trajectory_semantics"],
                   "interpretation": "Descriptive structural analysis of the selected frames."}


def run_endpoint(method, inputs, params, folder, gmx, command):
    from .free_energy import read_endpoint_summary, run_mmpbsa
    from workflow.system_builder import read_index_atom_groups, read_index_groups

    if not params["equilibrium_ensemble_reviewed"]:
        raise ValidationError("请先确认轨迹来自适用于端点估计的平衡系综，并已处理周期边界。")
    if params["end_ps"] <= params["begin_ps"]:
        raise ValidationError("分析终点必须晚于起点。")
    groups = read_index_atom_groups(inputs["index"])
    system, receptor, ligand = (params[key] for key in ("system_group", "receptor_group", "ligand_group"))
    if any(not groups.get(group) for group in (system, receptor, ligand)):
        raise ValidationError("NDX 缺少体系、受体或配体原子组。")
    if set(groups[receptor]) & set(groups[ligand]) or not (
        set(groups[receptor]) | set(groups[ligand])
    ).issubset(groups[system]):
        raise ValidationError("受体和配体必须为体系组内互不重叠的原子。")
    ordered = read_index_groups(inputs["index"])
    config = {"free_energy": {
        "method": method.upper(),
        "start_time_ns": params["begin_ps"] / 1000.0,
        "end_time_ns": None if params["end_ps"] == 1e20 else params["end_ps"] / 1000.0,
        "interval_ps": params["stride_ps"],
        "residue_decomposition": params["residue_decomposition"],
        "entropy": params["normal_mode_entropy"],
        "salt_molar": params["salt_molar"],
        "internal_dielectric": params["internal_dielectric"],
        "external_dielectric": params["external_dielectric"],
        **({"gb_model": int(params["gb_model"])} if method == "mmgbsa" else {}),
    }}
    if "executable" in inputs:
        config["free_energy"]["executable"] = str(inputs["executable"])
    result = run_mmpbsa(gmx, inputs["tpr"], inputs["trajectory"], inputs["topology"], inputs["index"],
                        {"System": ordered[system], "Receptor": ordered[receptor], "Ligand": ordered[ligand]},
                        config, folder, SimpleNamespace(run=command))
    report = Path(result["outputs"][0])
    estimate = read_endpoint_summary(report, method)
    if not estimate:
        raise ValidationError(f"gmx_MMPBSA 报告未包含 {method.upper()} 的有限总端点能量。")
    files = {Path(path).name: Path(path) for path in (*result["outputs"], result["limitations"])}
    for name in ("mmpbsa.in", "mmpbsa_frames.xtc"):
        files[name] = folder / name
    native_log = folder / "gmx_MMPBSA.log"
    if native_log.is_file():
        files[native_log.name] = native_log
    return files, {"estimator": method, "quantity": "endpoint_estimate", "units": "kcal/mol", **estimate}
