"""Prepare and run a distance-driven QM/MM stage from the attained docking pose."""

import json
import math
import re
import shutil

import numpy as np

from analysis.periodic_assembly import _minimum_image
from analysis.provenance import hash_file_sha256
from analysis.research_exchange_trajectories import read_xtc_timestamps

from .errors import DependencyError, ValidationError
from .research_methods import DataType
from .research_plumed import resolve_atom_selection
from .research_pulling import numeric_xvg, read_mdp, run_native_stage, validate_dynamics_mdp, write_mdp
from .research_reaction_path import confirmed_entry
from .research_reaction_product import _read_coordinates
from .research_tasks import read_bundle
from .state_machine.capabilities import GromacsCapabilities
from .system_builder import read_index_atom_groups


def _distance_schedule(rows, qm_atoms, positions, cell, duration):
    if not rows:
        raise ValidationError("请至少添加一项反应距离引导。")
    altitudes = [np.linalg.det(cell) / np.linalg.norm(np.cross(cell[i - 1], cell[i - 2])) for i in range(3)]
    limit = min(altitudes) / 2
    schedule = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {"atoms", "target_nm", "force_constant"}:
            raise ValidationError("反应距离引导需要 atoms、target_nm 和 force_constant。")
        pair = sorted(resolve_atom_selection(row["atoms"], {}, len(positions)))
        if len(pair) != 2 or not set(pair) <= qm_atoms or tuple(pair) in seen:
            raise ValidationError("每项引导须为量子区内两个不同的原子，同一对原子只定义一次。")
        seen.add(tuple(pair))
        target, force = row["target_nm"], row["force_constant"]
        if (type(target) not in (int, float) or not 0 < target < limit
                or type(force) not in (int, float) or not 0 < force < float("inf")):
            raise ValidationError("目标距离须小于周期盒最短垂直高度的一半，并填写正的有限力常数。")
        delta = positions[pair[0] - 1] - positions[pair[1] - 1]
        try:
            vector, _, tied = _minimum_image(delta, cell)
        except ValueError as exc:
            raise ValidationError("无法从周期盒可靠计算引导距离。") from exc
        start = float(np.linalg.norm(vector))
        if tied or not 0 < start < limit:
            raise ValidationError("起始引导距离在周期边界上不唯一，或已超出安全的最小镜像范围。")
        rate = (target - start) / duration
        if not math.isfinite(rate):
            raise ValidationError("反应引导速度无效，请检查步长、步数和目标。")
        schedule.append({"atoms": pair, "start_nm": start, "target_nm": target,
                         "rate_nm_ps": rate, "force_constant": force})
    return schedule


def prepare_reaction_qmmm(_method, inputs, params, folder, _gmx, command):
    if not params["qm_region_reviewed"]:
        raise ValidationError("请先确认整个反应区域、质子化、净电荷、自旋和 QM/MM 边界。")
    source, start = confirmed_entry(inputs["entry"])
    if source["substrate_topology_sha256"] != hash_file_sha256(inputs["topology"]):
        raise ValidationError("QM/MM 反应必须从入袋计算使用的同一份展开反应物拓扑开始。")
    base, dt = validate_dynamics_mdp(inputs["mdp"], inputs["topology"])
    if (base["integrator"].casefold() != "md" or dt < .0001 or dt > .002
            or base.get("pbc", "xyz").casefold() != "xyz" or base.get("pcoupl", "no").casefold() != "no"
            or base.get("constraints", "none").casefold() != "none" or base.get("mts", "no").casefold() != "no"):
        raise ValidationError("QM/MM 引导要求 integrator=md、0.1–2 fs 步长、三维周期边界、固定盒、无自动键约束及无多时间步。")
    if params["steps"] % params["stride"]:
        raise ValidationError("总步数须为输出间隔的整数倍，以保存实际末步的距离和量子能量。")
    _, positions, cell, _ = _read_coordinates(start)
    groups = read_index_atom_groups(inputs["index"])
    name = params["qm_group"]
    if not re.fullmatch(r"[A-Za-z0-9_.+-]+", name):
        raise ValidationError("QM 组名需同 NDX 一致，使用字母、数字或 _ . + -。")
    qm_atoms = resolve_atom_selection(name, groups, len(positions))
    steps, stride = params["steps"], params["stride"]
    duration = steps * dt
    schedule = _distance_schedule(params["reaction_restraints"], set(qm_atoms), positions, cell, duration)
    groups_used = sorted({atom for row in schedule for atom in row["atoms"]})
    group_ids = {atom: i for i, atom in enumerate(groups_used, 1)}
    tags = {atom: f"AutoGMX_Reaction_{atom}" for atom in groups_used}
    if {tag.casefold() for tag in tags.values()} & {group.casefold() for group in groups}:
        raise ValidationError("NDX 已有与自动反应原子组冲突的组名，请改名后重试。")
    index = folder / "reaction.ndx"
    additions = "".join(f"[ {tags[atom]} ]\n{atom}\n" for atom in groups_used)
    index.write_text(inputs["index"].read_text(encoding="utf-8-sig").rstrip() + "\n\n" + additions, encoding="utf-8")
    settings = {key: value for key, value in base.items() if not key.startswith(("pull-", "qmmm-cp2k-"))}
    settings.update({"nsteps": steps, "init-step": 0, "tinit": 0, "continuation": "no",
                     "gen-vel": "yes", "gen-seed": params["seed"], "nstenergy": stride, "nstcalcenergy": stride,
                     "nstxout-compressed": stride, "compressed-x-grps": "", "nstxout": 0, "nstvout": 0, "nstfout": 0,
                     "qmmm-cp2k-active": "yes", "qmmm-cp2k-qmgroup": name, "qmmm-cp2k-qmmethod": params["qm_method"],
                     "qmmm-cp2k-qmcharge": params["qm_charge"], "qmmm-cp2k-qmmultiplicity": params["qm_multiplicity"],
                     "qmmm-cp2k-qmfilenames": "reaction-cp2k", "pull": "yes", "pull-ngroups": len(groups_used),
                     "pull-ncoords": len(schedule), "pull-nstxout": stride, "pull-nstfout": stride})
    for atom, group in group_ids.items():
        settings[f"pull-group{group}-name"] = tags[atom]
    for coord, row in enumerate(schedule, 1):
        keys = {"type": "umbrella", "geometry": "distance", "dim": "Y Y Y", "start": "yes", "init": 0,
                "groups": " ".join(str(group_ids[atom]) for atom in row["atoms"]),
                "rate": row["rate_nm_ps"], "k": row["force_constant"]}
        settings.update({f"pull-coord{coord}-{key}": value for key, value in keys.items()})
    assets = {"index": index, "structure": folder / "bound-substrate.gro", "topology": folder / "reactant.top",
              "mdp": folder / "reaction.mdp", "report": folder / "reaction-inputs.json"}
    shutil.copyfile(start, assets["structure"])
    shutil.copyfile(inputs["topology"], assets["topology"])
    write_mdp(assets["mdp"], settings)
    report = {**source, "qm_atoms": qm_atoms, "time_step_ps": dt, "duration_ps": duration,
              "distance_schedule": schedule, "chemistry_status": "prepared"}
    assets["report"].write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    command.emit(f"已准备含 {len(qm_atoms)} 个 QM 原子和 {len(schedule)} 项距离引导的计算输入。")
    return assets, report


def _validate_qmmm_sampling(final, energy, start, settings, meta, check_cancel):
    """Check every published time series against the complete scheduled grid."""
    try:
        steps = int(settings["nsteps"])
        stride = int(settings["nstxout-compressed"])
        dt = float(settings["dt"])
        duration = meta["duration_ps"]
        coordinates = len(meta["distance_schedule"])
        valid = (steps > 0 and stride > 0 and not steps % stride and coordinates > 0
                 and math.isfinite(dt) and dt > 0
                 and math.isclose(steps * dt, duration, rel_tol=1e-7, abs_tol=1e-8))
    except (KeyError, TypeError, ValueError, OverflowError):
        valid = False
    if not valid:
        raise ValidationError("QM/MM 输入包中的步数、输出间隔、引导数或模拟时长不一致。")

    expected_samples = steps // stride + 1

    def same_time(a, b):
        # XTC stores times in single precision; XVG has decimal rounding.
        return math.isclose(a, b, abs_tol=1e-5, rel_tol=1e-7)

    times, atoms = read_xtc_timestamps(final["trajectory"], check_cancel)
    _, initial_atoms, _, _ = _read_coordinates(start)
    _, final_atoms, _, _ = _read_coordinates(final["structure"])
    if atoms != len(initial_atoms) or atoms != len(final_atoms):
        raise ValidationError("QM/MM 轨迹、起点或终点的全体系原子数不一致，不能交接终点。")
    if (len(times) != expected_samples
            or any(not same_time(time, i * stride * dt) for i, time in enumerate(times))):
        raise ValidationError("QM/MM 轨迹时间轴不完整或偏离计划，不能交接终点。")

    counts = {"trajectory_samples": len(times)}
    for role, path, width in (
        ("quantum_energy_samples", energy, 2),
        ("pull_distance_samples", final["pullx"], coordinates + 1),
        ("pull_force_samples", final["pullf"], coordinates + 1),
    ):
        rows = numeric_xvg(path, columns=width)
        if len(rows) != len(times) or any(not same_time(row[0], time) for row, time in zip(rows, times)):
            raise ValidationError(f"{path.name} 与 QM/MM 全体系轨迹未逐帧对应，不能交接终点。")
        counts[role] = len(rows)
    return counts


def run_reaction_qmmm(_method, inputs, params, folder, gmx, command):
    prepared, assets = read_bundle(inputs["prepared"], DataType.REACTION_QMMM_INPUT)
    meta = prepared["metadata"]
    if (meta.get("method") != "reaction_qmmm_input" or meta.get("chemistry_status") != "prepared"
            or not {"structure", "topology", "index", "mdp"} <= assets.keys()):
        raise ValidationError("需要选择完整的 QM/MM 反应输入包。")
    version = command([gmx, "--version"], timeout=30, echo_output=False)
    capability = GromacsCapabilities.parse(version.stdout + version.stderr)
    if capability.qmmm_cp2k is False:
        raise DependencyError("当前 GROMACS 未链接 CP2K。请切换已启用接口的 GROMACS；已准备的输入可以继续使用。")
    settings = read_mdp(assets["mdp"])
    if (settings.get("qmmm-cp2k-active", "").lower() != "yes"
            or hash_file_sha256(assets["structure"]) != meta.get("entry_structure_sha256")
            or hash_file_sha256(assets["topology"]) != meta.get("substrate_topology_sha256")):
        raise ValidationError("反应输入包未启用 QM/MM，或起点和拓扑来源不匹配。")
    cp2k_output = folder / "reaction-cp2k.out"
    final = run_native_stage(folder, "reaction", gmx, command, {**params, "gpu": False}, settings=settings,
                             gro=assets["structure"], top=assets["topology"], ndx=assets["index"],
                             resume=False, tmpi=capability.mpi_library == "thread_mpi",
                             extra_files={"reaction_log": cp2k_output, "cp2k_input": folder / "reaction-cp2k.inp",
                                          "cp2k_coordinates": folder / "reaction-cp2k.pdb"})
    with cp2k_output.open(encoding="utf-8", errors="replace") as log:
        if any(re.search(r"\bSCF (?:run|iteration[s]?)\s+(?:did not converge|not converged)\b", line, re.I) for line in log):
            raise ValidationError("CP2K 日志报告 SCF 未收敛，请检查量子区域或电子结构设置。")
    energy = folder / "quantum-energy.xvg"
    command([gmx, "energy", "-f", str(final["energy"]), "-o", str(energy), "-xvg", "none"],
            stdin="Quantum\n0\n", required_inputs=[final["energy"]], expected_outputs=[energy])
    sample_counts = _validate_qmmm_sampling(
        final, energy, assets["structure"], settings, meta, command.runner.raise_if_cancelled,
    )
    final["reaction_start"] = folder / "reaction-start.gro"
    shutil.copyfile(assets["structure"], final["reaction_start"])
    final["quantum_energy"] = energy
    report = {key: meta[key] for key in ("entry_result_sha256", "entry_structure_sha256", "distance_schedule")}
    report.update(chemistry_status="driven_qmmm_completed",
                  prepared_sha256=hash_file_sha256(inputs["prepared"]), **sample_counts)
    return final, report
