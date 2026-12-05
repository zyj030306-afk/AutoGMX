"""Guide a substrate to a docking pose and release a separately modeled product."""

import json
import math

import numpy as np

from analysis.provenance import hash_file_sha256
from analysis.research_exchange_trajectories import read_xtc_timestamps
from analysis.residue_dynamics import kabsch_transform

from .errors import ValidationError
from .research_conformation import extract_trajectory_gro
from .research_methods import DataType, METHODS
from .research_plumed import _structure_atoms, resolve_atom_selection, run_plumed
from .research_plumed_repeats import native_columns
from .research_pulling import numeric_xvg, run_pulling
from .research_tasks import read_bundle
from .system_builder import read_index_atom_groups


def _positions(atoms, numbers):
    return np.asarray([(atoms[i - 1].x, atoms[i - 1].y, atoms[i - 1].z) for i in numbers]) / 10


def _mapped_fit(reference, mobile, chosen_reference, chosen_mobile):
    def identities(atoms, numbers):
        return [(atoms[i - 1].resid, atoms[i - 1].resname, atoms[i - 1].name) for i in numbers]

    if identities(reference, chosen_reference) != identities(mobile, chosen_mobile):
        raise ValidationError("两阶段的对应受体原子组必须按相同顺序选取相同残基与原子。")
    a, b = _positions(reference, chosen_reference), _positions(mobile, chosen_mobile)
    rotation, translation = kabsch_transform(b, a)
    rmsd = float(np.sqrt(np.mean(np.sum((b @ rotation + translation - a) ** 2, axis=1))))
    return rotation, translation, rmsd


def run_substrate_entry(_method, inputs, params, folder, gmx, command):
    start, target = (_structure_atoms(inputs[role]) for role in ("structure", "target"))
    grouped = read_index_atom_groups(inputs["index"])
    align = resolve_atom_selection(params["align_group"], grouped, len(start))
    measure = resolve_atom_selection(params["measure_group"], grouped, len(start))
    if set(align) & set(measure):
        raise ValidationError("受体对齐组和底物测量组不能共享原子。")
    if len(start) != len(target):
        raise ValidationError("底物起点和对接目标的全体系原子数不一致。")
    rotation, translation, _ = _mapped_fit(target, start, align, align)
    delta = _positions(start, measure) @ rotation + translation - _positions(target, measure)
    initial = float(np.sqrt(np.mean(np.sum(delta ** 2, axis=1))))
    limit = params["entry_rmsd_nm"]
    if initial <= limit:
        raise ValidationError("底物起始构象已达到入袋 RMSD 阈值。请使用口袋外的起始构象。")
    tmd = METHODS["tmd"].normalize({
        **{key: params[key] for key in params if key in METHODS["tmd"].parameters},
        "initial_rmsd_nm": initial, "colvar_stride": params["stride"], "target_tolerance_nm": limit,
    })
    files, metadata = run_plumed("tmd", inputs, tmd, folder, gmx, command)
    rows = list(native_columns(files["colvar"], ("time", "r")))
    times, atom_count = read_xtc_timestamps(files["trajectory"], command.runner.raise_if_cancelled)
    if (len(times) != len(rows) or atom_count != len(start)
            or any(not math.isclose(actual, sampled, rel_tol=1e-7, abs_tol=1e-6) for actual, (sampled, _) in zip(times, rows))):
        raise ValidationError("底物进入的 RMSD 序列和全原子轨迹未逐帧对应。")
    if rows[0][1] <= limit or not math.isclose(rows[0][1], initial, rel_tol=.01, abs_tol=.002):
        raise ValidationError("原生 PLUMED 起始 RMSD 与映射预测不一致，或已落在入袋阈值内。")
    arrived = next(((i, distance) for i, (_, distance) in enumerate(rows, 1) if distance <= limit), None)
    report = {**metadata, "entry_confirmed": arrived is not None, "entry_criterion_rmsd_nm": limit,
              "initial_substrate_rmsd_nm": rows[0][1], "entry_frame": None, "entry_time_ps": None,
              "entry_rmsd_nm": None, "entry_fit_atoms": align}
    if arrived is not None:
        frame, rmsd = arrived
        bound = folder / "bound-substrate.gro"
        actual, atoms = extract_trajectory_gro(gmx, command, bound, files["tpr"], files["trajectory"],
                                               time_ps=times[frame - 1], frame_number=frame)
        if len(atoms) != atom_count:
            raise ValidationError("入袋帧缺少全体系坐标。")
        files["bound_substrate"] = bound
        report.update(entry_frame=frame, entry_time_ps=actual, entry_rmsd_nm=rmsd)
    command.emit(f"底物入袋 · {'达到对接姿势阈值' if arrived is not None else '未达到对接姿势阈值'}")
    return files, report


def confirmed_entry(path):
    entry, files = read_bundle(path, DataType.SUBSTRATE_ENTRY)
    meta = entry["metadata"]
    if meta.get("method") != "substrate_entry" or meta.get("entry_confirmed") is not True or "bound_substrate" not in files:
        raise ValidationError("此任务要求上游底物模拟达到对接姿势阈值并保存对应全原子帧。")
    fields = ("entry_frame", "entry_time_ps", "entry_fit_atoms")
    if any(meta.get(key) is None for key in fields) or not meta.get("topology_sha256"):
        raise ValidationError("入袋结果缺少轨迹帧、受体映射或原始拓扑来源。")
    source = {**{key: meta[key] for key in fields},
              "entry_result_sha256": hash_file_sha256(path),
              "entry_structure_sha256": entry["files"]["bound_substrate"]["sha256"],
              "substrate_topology_sha256": meta["topology_sha256"]}
    return source, files["bound_substrate"]


def run_product_release(_method, inputs, params, folder, gmx, command):
    chemistry_source = "user_prepared_product_state"
    reaction = inputs.get("reaction")
    if reaction is not None:
        manifest, assets = read_bundle(reaction, DataType.REACTION_PRODUCT)
        meta = manifest["metadata"]
        required = {"bound_substrate", "structure", "topology", "index", "mdp"}
        if (meta.get("method") != "reaction_product" or not required <= assets.keys()
                or manifest["files"]["bound_substrate"]["sha256"] != meta.get("entry_structure_sha256")):
            raise ValidationError("反应产物态清单缺少已核对的坐标、拓扑或入袋来源。")
        bound = assets["bound_substrate"]
        inputs = {role: assets[role] for role in required - {"bound_substrate"}}
        chemistry_source = meta.get("chemistry_source", "imported_reaction_endpoint")
    else:
        meta, bound = confirmed_entry(inputs["entry"])
    if not params["product_state_reviewed"]:
        raise ValidationError("请核对已建模的反应产物及其拓扑，并确认产物已放置在对应口袋。")
    product_top = hash_file_sha256(inputs["topology"])
    if product_top == meta.get("substrate_topology_sha256"):
        raise ValidationError("产物释放需要单独准备产物态拓扑，同一份底物拓扑无法表达这次切换。")
    substrate, product = (_structure_atoms(path) for path in (bound, inputs["structure"]))
    groups = read_index_atom_groups(inputs["index"])
    original = resolve_atom_selection(meta.get("entry_fit_atoms"), {}, len(substrate))
    fit = resolve_atom_selection(params["product_receptor_fit_group"], groups, len(product))
    if reaction is not None and fit != meta.get("product_fit_atoms"):
        raise ValidationError("产物受体对齐组必须与已核对的反应原子映射一致（含顺序）。")
    pocket = resolve_atom_selection(params["reference_group"], groups, len(product))
    ligand = resolve_atom_selection(params["mobile_group"], groups, len(product))
    if set(ligand) & (set(fit) | set(pocket)):
        raise ValidationError("移动产物组不能与受体对齐组或口袋参考组共享原子。")
    _, _, rmsd = _mapped_fit(substrate, product, original, fit)
    if rmsd > params["receptor_rmsd_limit_nm"]:
        raise ValidationError(f"底物入袋帧与产物模型的受体对齐 RMSD 为 {rmsd:.4g} nm，超过设定上限。")
    dynamics, report = run_pulling("smd", inputs, {**params, "offset_nm": 0.0}, folder, gmx, command)
    rows = numeric_xvg(dynamics["pullx"], columns=2)
    initial, final = rows[0][1], rows[-1][1]
    cutoff = params["release_distance_nm"]
    if initial >= cutoff:
        raise ValidationError("产物开始时已达到释放距离阈值。请核对产物初始位置、参考组及阈值。")
    confirmed = final >= cutoff
    handoff = {
        "entry_result_sha256": meta["entry_result_sha256"],
        "entry_frame": meta["entry_frame"], "entry_time_ps": meta["entry_time_ps"],
        "entry_structure_sha256": meta["entry_structure_sha256"],
        "substrate_topology_sha256": meta["substrate_topology_sha256"], "product_topology_sha256": product_top,
        "product_initial_structure_sha256": hash_file_sha256(inputs["structure"]),
        "handoff_receptor_rmsd_nm": rmsd, "chemistry_source": chemistry_source,
        "initial_pocket_distance_nm": initial, "final_pocket_distance_nm": final,
        "release_distance_nm": cutoff, "release_distance_criterion_met": confirmed,
    }
    if reaction is not None:
        handoff["reaction_result_sha256"] = hash_file_sha256(reaction)
    summary = folder / "product-release.json"
    summary.write_text(json.dumps(handoff, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    command.emit(f"产物释放 · 末帧距参考组 {final:.3f} nm，{'已达到' if confirmed else '未达到'}设定阈值 {cutoff:.3f} nm")
    return {**dynamics, "product_release_report": summary}, {**report, **handoff}
