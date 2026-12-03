"""Construct audited path CV reference files from a TMD trace or external PDB."""

from __future__ import annotations

import math
from pathlib import Path
import re

import numpy as np

from analysis.provenance import hash_file_sha256

from .errors import ValidationError
from .research_methods import DataType
from .research_tasks import read_bundle


def read_path_frames(path, atom_count, *, minimum_frames=2):
    """Validate PLUMED reference IDs and occupancy/B-factor mapping per milestone."""
    frames, current = [], []
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        kind = raw[:6].strip()
        if kind in {"END", "ENDMDL"} and current:
            frames.append(current)
            current = []
        elif kind in {"ATOM", "HETATM"}:
            try:
                index = int(raw[6:11])
                position = tuple(float(raw[i:i+8]) for i in (30, 38, 46))
                occ, beta = float(raw[54:60]), float(raw[60:66])
            except ValueError as exc:
                raise ValidationError("路径参考 PDB 含无效的编号、坐标或权重。") from exc
            if (not 1 <= index <= atom_count or not all(math.isfinite(v) for v in (*position, occ, beta))
                    or min(occ, beta) < 0 or raw[16:17].strip()):
                raise ValidationError("路径参考 PDB 的原子映射或权重无效。")
            current.append((index, occ, beta, position))
    if current:
        frames.append(current)
    if not minimum_frames <= len(frames) <= 64:
        raise ValidationError(f"路径 PDB 需要 {minimum_frames}–64 个用 END/ENDMDL 分隔的里程碑。")
    weights = [row[:3] for row in frames[0]]
    ids = [row[0] for row in weights]
    if len(set(ids)) != len(ids) or not any(row[2] > 0 for row in weights):
        raise ValidationError("参考原子不能重复，且须有 RMSD 测量原子。")
    for frame in frames:
        if [row[:3] for row in frame] != weights:
            raise ValidationError("所有路径里程碑须使用相同的原子顺序、拟合与测量权重。")
        fit = np.asarray([row[3] for row in frame if row[1] > 0])
        if len(fit) < 3 or np.linalg.matrix_rank(fit-fit.mean(axis=0), tol=1e-5) < 2:
            raise ValidationError("每个里程碑需要至少三个非共线的拟合原子。")
    if any(all(a[3] == b[3] for a, b in zip(left, right)) for left, right in zip(frames, frames[1:])):
        raise ValidationError("连续路径里程碑不能完全重复。")
    return frames, weights


def extract_tmd_path(_method, inputs, params, folder, gmx, command):
    from .research_plumed import _reference_records, _structure_atoms

    if not params["frames_reviewed"]:
        raise ValidationError("请确认 TMD 轨迹的原子映射和所需时间范围。")
    manifest, files = read_bundle(inputs["sampling"], DataType.BIASED)
    meta = manifest["metadata"]
    if meta.get("method") != "tmd" or "target_reference" not in files or "topology_sha256" not in meta:
        raise ValidationError("路径提取需要已登记的 TMD 原子映射与轨迹。")
    schedule = meta["parameters"]
    dt = meta["time_step_ps"]
    begin, end = params["begin_ps"], params["end_ps"]
    frame_ps = schedule["stride"] * dt
    start_index = max(0, math.ceil((begin-5e-8)/frame_ps))
    stop_index = min(schedule["steps"] // schedule["stride"], math.floor((end+5e-8)/frame_ps))
    frames = params["milestones"]
    if stop_index - start_index + 1 < frames:
        raise ValidationError("时间范围中的轨迹帧少于所需里程碑数。")
    indices = np.linspace(start_index, stop_index, frames, dtype=int)
    tpr, xtc = files["tpr"], files["trajectory"]
    atom_count = len(_structure_atoms(files["structure"]))
    _, weights = read_path_frames(files["target_reference"], atom_count, minimum_frames=1)
    path = folder / "path-reference.pdb"
    records, times = {}, []
    with path.open("w", encoding="ascii") as handle:
        for position, frame in enumerate(indices, 1):
            time = float(frame * frame_ps)
            sample = folder / f"milestone-{position:03d}.gro"
            command([gmx, "trjconv", "-s", str(tpr), "-f", str(xtc), "-dump", str(time), "-o", sample.name],
                    cwd=folder, stdin="0\n", required_inputs=[tpr, xtc], expected_outputs=[sample])
            title = sample.read_text(encoding="utf-8", errors="replace").splitlines()[0]
            actual = re.search(r"\bt=\s*([-+\d.eE]+)", title)
            if actual is None or abs(float(actual[1])-time) > max(1e-5, frame_ps/100):
                raise ValidationError("无法确认 GROMACS 提取的是预期路径帧。")
            atoms = _structure_atoms(sample)
            if len(atoms) != atom_count:
                raise ValidationError("里程碑与 TMD 体系的原子计数不一致。")
            handle.writelines(_reference_records(atoms, weights))
            handle.write("END\n")
            records[f"milestone_{position}"] = sample
            times.append(time)
    read_path_frames(path, atom_count)
    records["path_reference"] = path
    return records, {"times_ps": times, "topology_sha256": meta["topology_sha256"],
                     "time_semantics": "driven_path_milestones"}


def build_path_metadynamics(inputs, params, folder):
    from .research_plumed import _structure_atoms

    if not params["frames_reviewed"]:
        raise ValidationError("请确认各参考构象和起始构象使用同一原子映射与周期镜像。")
    if "path" in inputs:
        bundle, files = read_bundle(inputs["path"], DataType.PATH_REFERENCE)
        if bundle["metadata"].get("topology_sha256") != hash_file_sha256(inputs["topology"]):
            raise ValidationError("路径里程碑和当前模拟的拓扑校验值不一致。")
        source = files["path_reference"]
    else:
        source = inputs["references"]
    atoms = _structure_atoms(inputs["structure"])
    frames, _ = read_path_frames(source, len(atoms))
    target = folder / "path-reference.pdb"
    with target.open("w", encoding="ascii") as handle:
        for frame in frames:
            for i, occ, beta, (x, y, z) in frame:
                handle.write(f"ATOM  {i:5d}  C   UNK A   1    {x:8.3f}{y:8.3f}{z:8.3f}{occ:6.2f}{beta:6.2f}\n")
            handle.write("END\n")
    if 2 * params["pace"] > params["steps"]:
        raise ValidationError("总步数至少需要为 PACE 的两倍。")
    arg, width, units = "path.sss", str(params["sigma_s"]), ["dimensionless"]
    if params["bias_path_deviation"]:
        arg, width = arg + ",path.zzz", width + f",{params['sigma_z_nm2']}"
        units.append("nm²")
    text = ("UNITS LENGTH=nm ENERGY=kj/mol TIME=ps\n"
            f"path: PATHMSD REFERENCE={target.name} LAMBDA={params['smoothing_nm_minus2']} NOPBC\n"
            f"meta: METAD ARG={arg} SIGMA={width} HEIGHT={params['height_kj_mol']} PACE={params['pace']} "
            f"TEMP={params['temperature_K']} BIASFACTOR={params['bias_factor']} FILE=HILLS\n"
            f"PRINT ARG=path.sss,path.zzz,meta.bias STRIDE={params['colvar_stride']} FILE=COLVAR\n")
    return text, target, {"cv_units": units, "path_milestones": len(frames), "well_tempered": True,
                          "walls_applied": False, "path_distance_metric": "optimally_aligned_rmsd_squared"}
