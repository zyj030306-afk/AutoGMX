"""Extract one audited, full-system frame for structure and target inputs."""

import csv
import math
import re
from zipfile import BadZipFile

from .errors import ValidationError


def extract_trajectory_gro(gmx, command, target, tpr, trajectory, *, time_ps=None, frame_number=None, tolerance_ps=1e-3):
    from .research_plumed import _structure_atoms

    args = [gmx, "trjconv", "-s", str(tpr), "-f", str(trajectory), "-o", target.name, "-novel"]
    required = [tpr, trajectory]
    stdin = "0\n"
    if frame_number is not None:
        index = target.with_suffix(".ndx")
        index.write_text(f"[ SelectedFrame ]\n{frame_number}\n", encoding="ascii")
        required.append(index)
        args.extend(["-fr", index.name])
        stdin += "0\n"
    elif time_ps is not None:
        args.extend(["-dump", str(time_ps)])
    elif trajectory.suffix.casefold() != ".cpt":
        raise ValidationError("多帧轨迹须指定帧或提取时间。")
    command(args, cwd=target.parent, stdin=stdin, required_inputs=required, expected_outputs=[target])
    title = target.read_text(encoding="utf-8", errors="replace").splitlines()[0]
    actual = re.search(r"\bt=\s*([-+\d.eE]+)", title)
    if actual is None or not math.isfinite(float(actual[1])):
        raise ValidationError("GROMACS 输出缺少可核对的帧时间。")
    time = float(actual[1])
    if time_ps is not None and abs(time-time_ps) > tolerance_ps:
        raise ValidationError(f"最近的轨迹帧为 {time:g} ps，超出请求时间 {time_ps:g} ps 的容差。")
    return time, _structure_atoms(target)


def run_trajectory_frame(_method, inputs, params, folder, gmx, command):
    if not params["mapping_reviewed"]:
        raise ValidationError("请核对 TPR 与轨迹原子顺序和完整性。")
    target = folder / "structure.gro"
    time_mode = params["selection"] == "time"
    frame = None if time_mode else params["frame_number"]
    requested = params["time_ps"] if time_mode else None
    time, atoms = extract_trajectory_gro(gmx, command, target, inputs["tpr"], inputs["trajectory"],
                                       time_ps=requested, frame_number=frame, tolerance_ps=params["tolerance_ps"])
    return {"structure": target}, {"time_ps": time, "frame_number": frame, "requested_time_ps": requested,
                                   "atom_count": len(atoms), "selection": params["selection"]}


def _cluster_catalog(path):
    header = False
    declared = None
    records = {}
    for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        if match := re.fullmatch(r"\s*Found (\d+) clusters\s*", raw):
            declared = int(match[1])
        head, sep, tail = raw.partition("|")
        if not header:
            header = head.strip() == "cl." and "#st" in tail and "middle" in tail
            continue
        cluster = head.strip()
        if not sep or not cluster.isdecimal():
            continue
        columns = tail.split("|")
        if len(columns) != 3:
            raise ValidationError("GROMACS 聚类表的列数无效。")
        try:
            cluster_id = int(cluster)
            count = int(columns[0].split()[0])
            # Native cluster prints the middle time followed by a width-five RMSD.
            middle = float(columns[1][:-5].strip())
        except (IndexError, ValueError) as exc:
            raise ValidationError("GROMACS 聚类表缺少簇大小或代表帧时间。") from exc
        if cluster_id in records or count <= 0 or not math.isfinite(middle):
            raise ValidationError("GROMACS 聚类表的簇编号、大小或代表帧时间无效。")
        records[cluster_id] = (count, middle)
    if not records or declared != len(records) or set(records) != set(range(1, len(records) + 1)):
        raise ValidationError("输入不是包含完整代表帧时间的 GROMACS 聚类日志。")
    return records


def run_cluster_conformation(_method, inputs, params, folder, gmx, command):
    if not params["mapping_reviewed"]:
        raise ValidationError("请核对聚类日志、原轨迹时间轴与 TPR 的全体系原子映射。")
    clusters = _cluster_catalog(inputs["cluster_log"])
    total = sum(count for count, _ in clusters.values())
    cluster = (max(clusters, key=lambda i: (clusters[i][0], -i))
               if params["selection"] == "largest" else params["cluster_id"])
    if cluster not in clusters:
        raise ValidationError(f"聚类日志中没有簇 {cluster}。")
    count, requested = clusters[cluster]
    target = folder / "structure.gro"
    time, atoms = extract_trajectory_gro(gmx, command, target, inputs["tpr"], inputs["trajectory"],
                                         time_ps=requested, tolerance_ps=params["tolerance_ps"])
    catalog = folder / "clusters.csv"
    with catalog.open("w", newline="", encoding="ascii") as handle:
        table = csv.writer(handle)
        table.writerow(["cluster_id", "members", "fraction", "representative_time_ps"])
        table.writerows((i, size, size/total, middle) for i, (size, middle) in sorted(clusters.items()))
    return {"structure": target, "clusters": catalog}, {"cluster_id": cluster, "members": count,
        "fraction": count/total, "time_ps": time, "cluster_middle_time_ps": requested, "atom_count": len(atoms)}


def _match_sample_times(requested, trajectory, tolerance):
    import numpy as np

    from analysis.trajectory import read_actual_sampling_evidence

    try:
        evidence = read_actual_sampling_evidence(trajectory)
    except (ImportError, OSError, ValueError, RuntimeError, TypeError) as exc:
        raise ValidationError(f"无法读取原轨迹时间：{exc}") from exc
    if not evidence.frame_count or evidence.monotonicity != "strictly_increasing":
        raise ValidationError("原轨迹时间必须有限且严格递增，不能包含重复时间或重置。")
    times = np.asarray(evidence.timestamps_ps)
    requested = np.asarray(requested, dtype=float)
    left = np.searchsorted(times, requested - tolerance, side="left")
    right = np.searchsorted(times, requested + tolerance, side="right")
    if np.any(right - left != 1) or np.any(np.diff(left) <= 0):
        raise ValidationError("每条记录必须唯一对应一个原轨迹时间。请核对轨迹、时间单位和容差。")
    return [(int(index) + 1, float(times[index])) for index in left]


def _match_projection_times(records, trajectory, tolerance):
    matches = _match_sample_times([record.time_ps for record in records], trajectory, tolerance)
    if any(record.frame_index is not None and frame - 1 != record.frame_index for record, (frame, _) in zip(records, matches)):
        raise ValidationError("原轨迹时间和投影表记录的帧号不一致。请核对源轨迹及副本。")
    return {record.time_ps: match for record, match in zip(records, matches)}


def run_state_conformation(_method, inputs, params, folder, gmx, command):
    if not params["mapping_reviewed"]:
        raise ValidationError("请核对状态标签、原轨迹段与 TPR 的全体系原子映射。")
    segment, state = params["segment"], params["state_id"]
    rows = []
    with inputs["assignments"].open(newline="", encoding="utf-8-sig") as stream:
        table = csv.reader(stream)
        if next(table, None) != ["segment", "time_ps", "state"]:
            raise ValidationError("状态 CSV 需要 segment,time_ps,state 表头。")
        for number, row in enumerate(table, 2):
            if len(row) != 3 or not row[0].strip():
                raise ValidationError(f"状态 CSV 第 {number} 行缺少分段、时间或状态。")
            if row[0] != segment:
                continue
            try:
                time, label = map(float, row[1:])
                if not math.isfinite(time) or not label.is_integer() or not 0 <= label < 2**31:
                    raise ValueError
            except ValueError as exc:
                raise ValidationError(f"状态 CSV 第 {number} 行的时间或状态编号无效。") from exc
            rows.append((time, int(label)))
    if not rows or any(right[0] <= left[0] for left, right in zip(rows, rows[1:])):
        raise ValidationError("所选轨迹段须存在且状态记录时间严格递增。")
    candidates = [index for index, (_, label) in enumerate(rows) if state == label]
    if not candidates:
        raise ValidationError(f"轨迹段 {segment} 未访问状态 {state}。")
    matched = _match_sample_times([time for time, _ in rows], inputs["trajectory"], params["tolerance_ps"])
    selected = candidates[(len(candidates) - 1) // 2]
    frame, time = matched[selected]
    target = folder / "structure.gro"
    actual, atoms = extract_trajectory_gro(gmx, command, target, inputs["tpr"], inputs["trajectory"],
                                           frame_number=frame, time_ps=time, tolerance_ps=params["tolerance_ps"])
    return {"structure": target}, {"state_id": state, "segment": segment, "frame_number": frame,
                                   "time_ps": actual, "assignment_time_ps": rows[selected][0],
                                   "state_samples": len(candidates), "segment_samples": len(rows),
                                   "atom_count": len(atoms), "selection": "chronological_lower_median_state_sample"}


def run_fel_conformation(_method, inputs, params, folder, gmx, command):
    from analysis.fel_frames import read_fel_histogram, read_projection_frames, select_fel_frame

    if not params["mapping_reviewed"]:
        raise ValidationError("请核对 FEL 网格、投影表、源轨迹、副本及 TPR 的原子映射。")
    bounds = None
    if params["selection"] == "region":
        bounds = tuple(params[key] for key in ("x_min", "x_max", "y_min", "y_max"))
        if bounds[0] >= bounds[1] or bounds[2] >= bounds[3]:
            raise ValidationError("FEL 区域的 X 和 Y 下限必须分别小于上限。")
    energy_limit = params["max_relative_energy"]
    try:
        surface, xedges, yedges, unit, coordinate_digest = read_fel_histogram(
            inputs["landscape"], legacy_grid_kj_mol=params["legacy_grid_kj_mol"],
        )
        records = read_projection_frames(inputs["projection"])
        selected, energy, cell, candidate_count = select_fel_frame(
            records, surface, xedges, yedges, replica=params["replica"], bounds=bounds,
            max_energy=None if energy_limit < 0 else energy_limit, coordinate_digest=coordinate_digest,
        )
    except (OSError, ValueError, KeyError, EOFError, BadZipFile) as exc:
        raise ValidationError(f"FEL 构象选择失败。{exc}") from exc
    source_records = [record for record in records if record.replica == selected.replica]
    matched = _match_projection_times(source_records, inputs["trajectory"], params["tolerance_ps"])
    frame, time = matched[selected.time_ps]
    target = folder / "structure.gro"
    extracted_time, atoms = extract_trajectory_gro(gmx, command, target, inputs["tpr"], inputs["trajectory"],
                                                   frame_number=frame, time_ps=time, tolerance_ps=params["tolerance_ps"])
    summary = {"replica": selected.replica, "frame_number": frame, "time_ps": time,
               "projection_time_ps": selected.time_ps, "gro_time_ps": extracted_time,
               "x": selected.x, "y": selected.y, "relative_energy": energy, "energy_unit": unit,
               "bin_index_zero_based": list(cell), "candidate_count": candidate_count, "atom_count": len(atoms)}
    report = folder / "fel-representative.csv"
    with report.open("w", newline="", encoding="ascii") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(summary))
        writer.writeheader()
        writer.writerow(summary)
    return {"structure": target, "selection_report": report}, summary


def run_vina_conformation(_method, inputs, params, folder, _gmx, _command):
    from .docking import read_vina_poses
    from .research_plumed import _structure_atoms
    from .system_builder import read_index_atom_groups

    if not params["mapping_reviewed"]:
        raise ValidationError("请核对对接与复合物使用相同坐标系，并核对配体化学身份及原子映射。")
    try:
        poses = read_vina_poses(inputs["poses"])
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    rank = params["pose_rank"]
    if rank > len(poses):
        raise ValidationError(f"Vina 结果只有 {len(poses)} 个构象。")
    pose, model = poses[rank-1]
    positions = {}
    try:
        for row in model.splitlines():
            if row.startswith(("ATOM  ", "HETATM")):
                ordinal = int(row[6:11])
                xyz = tuple(float(row[i:i+8]) / 10 for i in (30, 38, 46))
                if ordinal in positions or ordinal < 1 or row[16:17].strip() or not all(map(math.isfinite, xyz)):
                    raise ValueError("invalid pose atom")
                positions[ordinal] = xyz
    except ValueError as exc:
        raise ValidationError("Vina 构象含无效或重复的 PDBQT 原子坐标。") from exc
    template = inputs["structure"]
    atoms = _structure_atoms(template)
    group = read_index_atom_groups(inputs["index"]).get(params["ligand_group"], [])
    if not group or len(set(group)) != len(group) or min(group) < 1 or max(group) > len(atoms):
        raise ValidationError("NDX 配体组缺失或包含无效原子编号。")
    mapping = {}
    with inputs["atom_map"].open(newline="", encoding="utf-8-sig") as handle:
        rows = csv.reader(handle)
        if next(rows, []) != ["pose_atom", "system_atom"]:
            raise ValidationError("映射 CSV 需要 pose_atom,system_atom 两列。")
        for row in rows:
            try:
                a, b = map(int, row)
            except ValueError as exc:
                raise ValidationError("原子映射须由两个整数编号构成。") from exc
            if a in mapping:
                raise ValidationError("原子映射重复使用同一个 Vina 原子。")
            mapping[a] = b
    if set(mapping) != set(positions) or len(mapping) != len(group) or set(mapping.values()) != set(group):
        raise ValidationError("映射须覆盖所选 Vina 构象及模板配体的所有原子。包括缺氢的情况，需先准备同原子集合。")
    lines = template.read_text(encoding="utf-8-sig").splitlines()
    if any(len(line) not in {44, 68} for line in lines[2:-1]):
        raise ValidationError("复合物模板需使用标准 8.3 位宽的 GRO 坐标。")
    for serial, target_atom in mapping.items():
        coord = [f"{value:8.3f}" for value in positions[serial]]
        if any(len(value) != 8 for value in coord):
            raise ValidationError("对接构象超出 GRO 坐标格式。")
        lines[1 + target_atom] = lines[1 + target_atom][:20] + "".join(coord)
    # Write coordinates only. A new pose must not inherit template velocities.
    target = folder / "structure.gro"
    target.write_text("\n".join([f"Mapped Vina pose {rank}", lines[1], *(line[:44] for line in lines[2:-1]), lines[-1]]) + "\n",
                      encoding="utf-8")
    _structure_atoms(target)
    catalog = folder / "vina-poses.csv"
    with catalog.open("w", newline="", encoding="ascii") as handle:
        table = csv.writer(handle)
        table.writerow(["rank", "affinity_kcal_mol", "rmsd_lower_angstrom", "rmsd_upper_angstrom"])
        table.writerows((p.rank, p.affinity, p.rmsd_lower, p.rmsd_upper) for p, _ in poses)
    return {"structure": target, "pose_catalog": catalog}, {"pose_rank": rank, "affinity_kcal_mol": pose.affinity,
        "mapped_atom_count": len(mapping), "ligand_group": params["ligand_group"]}
