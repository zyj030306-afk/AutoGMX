"""Independent pose RMSD and contact-persistence analysis of recorded BPMD runs."""

import csv
import math
from statistics import fmean

from .provenance import hash_file_sha256
from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_plumed_repeats import native_columns
from workflow.research_tasks import read_bundle


def run_bpmd_score(_method, inputs, params, folder, _gmx, command):
    source = inputs["sampling"]
    manifest, files = read_bundle(source, DataType.BPMD_RUN)
    meta = manifest["metadata"]
    roles, contacts = meta.get("colvar_roles"), meta.get("contacts")
    if (meta.get("method") != "bpmd" or not isinstance(roles, list) or not 2 <= len(roles) <= 128
            or not all(isinstance(role, str) and role in files for role in roles)
            or len(set(roles)) != len(roles) or len({files[role] for role in roles}) != len(roles)
            or not isinstance(contacts, list) or len(contacts) > 128):
        raise ValidationError("请选择已完成并含完整 COLVAR 的 BPMD 结果。")
    begin, end = params["begin_ps"], params["end_ps"]
    if begin >= end:
        raise ValidationError("分析终点须大于起点。")
    count = len(contacts)
    specifications = []
    columns = ["time", "pose"]
    for i, entry in enumerate(contacts, 1):
        if (not isinstance(entry, dict) or entry.get("kind") not in ("hbond", "contact")
                or entry.get("distance") != f"d{i}"):
            raise ValidationError("BPMD 的候选接触定义无效。")
        atoms = entry.get("atoms")
        if (not isinstance(atoms, list) or len(atoms) != (3 if entry["kind"] == "hbond" else 2)
                or any(type(atom) is not int or atom <= 0 for atom in atoms)):
            raise ValidationError("BPMD 的候选接触原子编号无效。")
        columns.append(entry["distance"])
        distance = len(columns) - 1
        if entry["kind"] == "hbond":
            if entry.get("angle") != f"a{i}":
                raise ValidationError("BPMD 的候选氢键缺少 D–H–A 角。")
            columns.append(entry["angle"])
            specifications.append((distance, params["hbond_distance_nm"], len(columns) - 1))
        else:
            specifications.append((distance, params["contact_distance_nm"], None))
    angle_cut = math.radians(params["hbond_angle_deg"])

    summary_path = folder / "pose-replicates.csv"
    contacts_path = folder / "contact-persistence.csv"
    rmsd_means, pose_fractions, persistence = [], [], []
    with summary_path.open("w", newline="", encoding="utf-8") as handle, contacts_path.open(
        "w", newline="", encoding="utf-8"
    ) as details:
        table, contact_table = csv.writer(handle), csv.writer(details)
        table.writerow(["replicate", "frames", "mean_rmsd_nm", "fraction_within_rmsd", "baseline_contacts",
                        "mean_baseline_contact_persistence"])
        contact_table.writerow(["replicate", "id", "kind", "atoms", "present_at_start", "occupancy"])
        for index, role in enumerate(roles):
            previous, frames, total, within = -1.0, 0, 0.0, 0
            initial = None
            hits = [0] * count
            for row_index, row in enumerate(native_columns(files[role], columns)):
                if row_index % 4096 == 0:
                    command.runner.raise_if_cancelled()
                time, rmsd = row[:2]
                if time < 0 or time <= previous or rmsd < 0 or (initial is None and time != 0):
                    raise ValidationError("Pose 序列需要从时间零开始，并且时间递增、RMSD 非负。")
                previous = time
                present = [row[d] <= cutoff and (a is None or row[a] >= angle_cut)
                           for d, cutoff, a in specifications]
                if initial is None:
                    initial = present
                if begin <= time <= end:
                    frames += 1
                    total += rmsd
                    within += rmsd <= params["rmsd_tolerance_nm"]
                    hits = [current + sampled for current, sampled in zip(hits, present)]
            if frames < 2:
                raise ValidationError("每个 BPMD 重复在选定时间段内至少需要两帧。")
            occupancies = [n / frames for n in hits]
            baseline = [p for p, keep in zip(occupancies, initial) if keep]
            persist = fmean(baseline) if baseline else None
            table.writerow([index, frames, total / frames, within / frames, len(baseline), persist])
            for i, (entry, keep, fraction) in enumerate(zip(contacts, initial, occupancies), 1):
                contact_table.writerow([index, i, entry["kind"], " ".join(map(str, entry["atoms"])), int(keep), fraction])
            rmsd_means.append(total / frames)
            pose_fractions.append(within / frames)
            persistence.append(persist)

    mean_pose_fraction = fmean(pose_fractions)
    mean_persistence = fmean(persistence) if all(value is not None for value in persistence) else None
    meets_rmsd = mean_pose_fraction >= params["min_pose_fraction"]
    meets_contacts = mean_persistence >= params["min_contact_persistence"] if mean_persistence is not None else None
    return {"replicate_metrics": summary_path, "contact_metrics": contacts_path}, {
        "pose_label": meta.get("pose_label"), "replicates": len(roles), "source_sha256": hash_file_sha256(source),
        "mean_replicate_rmsd_nm": fmean(rmsd_means), "mean_replicate_pose_fraction": mean_pose_fraction,
        "mean_replicate_baseline_contact_persistence": mean_persistence,
        "meets_rmsd_criterion": meets_rmsd, "meets_contact_criterion": meets_contacts,
        "interpretation": "Descriptive stability during biased perturbations. No binding free energy or commercial score."}
