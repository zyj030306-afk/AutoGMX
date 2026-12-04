"""Extract a real frame from the sampling result used to reconstruct a FES."""

import csv

from analysis.provenance import hash_file_sha256

from .errors import ValidationError
from .research_conformation import extract_trajectory_gro
from .research_methods import DataType
from .research_tasks import read_bundle


def run_fes_conformation(_method, inputs, params, folder, gmx, command):
    import numpy as np

    from analysis.research_exchange_trajectories import read_xtc_timestamps
    from analysis.research_fes_frames import load_surface, read_colvar, select_fes_sample

    fes, grid_files = read_bundle(inputs["fes"], DataType.FES)
    meta = fes["metadata"]
    exchanging = "exchange_sampling" in inputs
    source = inputs["exchange_sampling" if exchanging else "sampling"]
    expected_method = "exchange_metad_fes" if exchanging else "metad_fes"
    source_sha = hash_file_sha256(source)
    source_hashes = (meta.get(key) for key in ("input_sha256", "input_bundle_sha256"))
    if (meta.get("method") != expected_method or meta.get("estimator") != "plumed_sum_hills"
            or meta.get("quantity") != "relative_fes" or meta.get("energy_unit") != "kJ/mol"
            or not any(isinstance(hashes, dict) and hashes.get("sampling") == source_sha for hashes in source_hashes)):
        raise ValidationError("FES 必须由指定的同一份 MetaD 采样清单重构。")

    run, source_files = read_bundle(source, DataType.METAD_EXCHANGE_RUN if exchanging else DataType.BIASED)
    family = run["metadata"].get("method")
    if family != meta.get("source_method"):
        raise ValidationError("MetaD 方法与 FES 的来源记录不一致。")
    slot = meta.get("source_slot") if exchanging else None
    walker = params["walker_index"]
    if exchanging and (type(slot) is not int or not 0 <= slot <= 7):
        raise ValidationError("FES 缺少有效的交换槽编号。")
    if family != "mw_metad" and walker != 0:
        raise ValidationError("只有多行者 MetaD 可指定非零的行者编号。")
    prefix = f"replica-{slot:03d}/" if exchanging else f"walker-{walker:03d}/" if family == "mw_metad" else ""
    tpr, trajectory, colvar = (source_files.get(prefix + role) for role in ("tpr", "trajectory", "colvar"))
    if tpr is None or trajectory is None or trajectory.suffix.casefold() != ".xtc" or colvar is None:
        raise ValidationError("所选 MetaD 来源缺少对应的 TPR、完整轨迹或 COLVAR。")
    units = meta.get("cv_units")
    if (not isinstance(units, list) or not 1 <= len(units) <= 2
            or not all(unit in {"nm", "rad", "dimensionless", "nm²"} for unit in units) or "fes" not in grid_files):
        raise ValidationError("需要带明确 CV 单位的一维或二维 PLUMED FES 网格。")
    bounds = None
    if params["selection"] == "region":
        bounds = [(params[f"{axis}_min"], params[f"{axis}_max"]) for axis in "xy"[:len(units)]]
        if any(lo >= hi for lo, hi in bounds):
            raise ValidationError("所选 CV 区域的下限必须小于上限。")

    fields, periodic, surface = load_surface(grid_files["fes"], units)
    rows = read_colvar(colvar, fields)
    times, atom_count = read_xtc_timestamps(trajectory, command.runner.raise_if_cancelled)
    command.runner.raise_if_cancelled()
    maximum = params["max_relative_energy"]
    frame, record, cvs, energy, candidates, matched = select_fes_sample(
        surface, periodic, rows, np.asarray(times), bounds=bounds, max_energy=None if maximum < 0 else maximum,
        tolerance=params["tolerance_ps"],
    )
    target = folder / "structure.gro"
    time = float(times[frame])
    actual, atoms = extract_trajectory_gro(gmx, command, target, tpr, trajectory, frame_number=frame + 1,
                                          time_ps=time, tolerance_ps=params["tolerance_ps"])
    if len(atoms) != atom_count or atom_count != run["metadata"].get("atom_count", atom_count):
        raise ValidationError("提取的全体系原子数与原始采样记录不一致。")
    summary = {"source_slot": slot, "walker_index": walker if family == "mw_metad" else None,
               "frame_number": frame + 1, "time_ps": time, "gro_time_ps": actual, "colvar_time_ps": float(rows[record, 0]),
               "relative_energy_kj_mol": energy, "candidate_count": candidates, "matched_frames": matched,
               "atom_count": len(atoms)}
    values = {field: float(cv) for field, cv in zip(fields, cvs)}
    report = folder / "fes-representative.csv"
    with report.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=[*summary, *(f"cv:{field}" for field in fields)])
        writer.writeheader()
        writer.writerow({**summary, **{f"cv:{field}": value for field, value in values.items()}})
    return {"structure": target, "selection_report": report}, {
        **summary, "cv_values": values, "cv_units": dict(zip(fields, units)), "sampling_sha256": source_sha,
        "energy_assessment": "linear interpolation of the relative sum_hills surface at the recorded CV values",
    }
