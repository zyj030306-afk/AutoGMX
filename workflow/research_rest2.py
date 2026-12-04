"""REST2 Hamiltonian scaling for A/B or native per-topology replica exchange."""

import math
from bisect import bisect_right
from collections import Counter
from pathlib import Path
from random import Random

from .errors import ValidationError
from .research_fep import export_observations, lambda_decks, prepare_fep
from .research_hybrid_topology import _atom_types, _one_block, _read_blocks
from .research_metad_exchange import check_bias_terms, check_grex_backend
from .research_pulling import read_mdp, validate_dynamics_mdp
from .research_remd import probe_mpi, run_mpi_exchange
from .system_builder import read_index_atom_groups


_BONDED_FORMS = {"bonds": (2, {1: (2, (1,)), 2: (2, (1,)), 6: (2, (1,))}),
                 "angles": (3, {1: (2, (1,)), 2: (2, (1,)), 5: (4, (1, 3))}),
                 "dihedrals": (4, {1: (3, (1,)), 2: (2, (1,)), 3: (6, tuple(range(6))),
                                   4: (3, (1,)), 9: (3, (1,))})}


def _scaled_bonded(rows, section, scale, hot, *, single_state):
    arity, forms = _BONDED_FORMS[section]
    for row in rows:
        fraction = _interaction_scale(row, arity, hot, scale)
        if fraction == 1.0:
            yield row
            continue
        if len(row) <= arity or not row[arity].isdigit() or int(row[arity]) not in forms:
            raise ValidationError(f"REST2 暂不支持此 [{section}] 函数。")
        width, factors = forms[int(row[arity])]
        if len(row) != arity + 1 + width:
            raise ValidationError(f"热区 [{section}] 需要显式单态键合参数。")
        original = row[arity + 1:]
        try:
            values = [float(token) for token in original]
        except ValueError as exc:
            raise ValidationError(f"热区 [{section}] 需要数值键合参数。") from exc
        if not all(map(math.isfinite, values)):
            raise ValidationError(f"热区 [{section}] 含非有限键合参数。")
        scaled = tuple(f"{values[i] * fraction:.16g}" if i in factors else token for i, token in enumerate(original))
        yield (*row[:arity+1], *scaled) if single_state else (*row, *scaled)


def _interaction_scale(row, arity, hot, scale):
    if len(row) <= arity or any(not atom.isdigit() for atom in row[:arity]):
        raise ValidationError("REST2 键合相互作用的原子编号或函数编号无效。")
    selected = sum(int(atom) in hot for atom in row[:arity])
    return scale if selected == arity else math.sqrt(scale) if selected else 1.0


def _scaled_pairs(rows, scale, hot, *, generated):
    for row in rows:
        fraction = _interaction_scale(row, 2, hot, scale)
        if fraction == 1.0 or (len(row) == 3 and row[2] == "1" and generated):
            yield row
            continue
        if len(row) != 5 or row[2] != "1":
            raise ValidationError("热区 1–4 pairs 需使用展开的类型 1 参数，或由 gen-pairs 生成且没有 pairtypes 覆盖。")
        try:
            sigma, epsilon = map(float, row[3:5])
        except ValueError as exc:
            raise ValidationError("热区 1–4 pair 的 σ 和 ε 须为数值。") from exc
        if not all(math.isfinite(v) and v >= 0 for v in (sigma, epsilon)):
            raise ValidationError("热区 1–4 pair 的 σ 和 ε 须为有限非负值。")
        yield (*row[:4], f"{epsilon * fraction:.16g}")


def _assign_hot_regions(composition, molecules, selected, *, local_atoms):
    """Split molecule runs at heated copies while preserving global atom order."""
    assignments, revised = {}, []
    used = set(molecules)
    heated_copies, total_copies = Counter(), Counter()
    cursor = first_hot = 0
    for row in composition:
        if len(row) != 2 or row[0] not in molecules or not row[1].isdigit() or int(row[1]) <= 0:
            raise ValidationError("REST2 的 [ molecules ] 构成无效。")
        name, copies = row[0], int(row[1])
        size = len(molecules[name])
        end = cursor + size * copies
        stop = bisect_right(selected, end, lo=first_hot)
        total_copies[name] += copies
        if not local_atoms:
            if stop - first_hot not in {0, size * copies}:
                raise ValidationError("整分子热区须包含所选 moleculetype 的全部原子和实例。")
            if stop > first_hot:
                assignments[name] = (name, frozenset(range(1, size + 1)))
                heated_copies[name] += copies
            revised.append(row)
        else:
            by_copy = {}
            for atom in selected[first_hot:stop]:
                copy, position = divmod(atom - cursor - 1, size)
                by_copy.setdefault(copy, []).append(position + 1)
            previous = 0
            for copy, atom_ids in by_copy.items():
                if copy > previous:
                    revised.append((name, str(copy - previous)))
                key = (name, frozenset(atom_ids))
                if key not in assignments:
                    alias = f"AGXREST_MOL_{len(assignments) + 1:04d}"
                    if alias in used:
                        raise ValidationError("REST2 缩放分子类型名与输入 TOP 冲突。")
                    assignments[key] = alias
                revised.append((assignments[key], "1"))
                previous = copy + 1
            if copies > previous:
                revised.append((name, str(copies - previous)))
        cursor, first_hot = end, stop
    if first_hot != len(selected) or len(selected) == cursor:
        raise ValidationError("REST2 需要完整有效、同时具有非空热区和环境的体系。")
    if any(count != total_copies[name] for name, count in heated_copies.items()):
        raise ValidationError("整分子模式下一个 moleculetype 的全部实例必须同为热区或同为环境。")
    patterns = {alias: key for key, alias in assignments.items()} if local_atoms else assignments
    return revised, patterns, cursor


def build_rest2(top, index, group, scale, output, *, single_state=False, local_atoms=False):
    blocks = _read_blocks(top)
    defaults = _one_block(blocks, "defaults")
    if (len(defaults) != 1 or defaults[0][:2] != ("1", "2")
            or any(section in {"nonbond_params", "intermolecular_interactions", "implicit_genborn_params"}
                   for section, _ in blocks)):
        raise ValidationError("REST2 当前要求 LJ 12–6 Lorentz–Berthelot 混合规则，无自定义跨类型或跨分子拓扑项。")
    composition = _one_block(blocks, "molecules")
    sections = {}
    active = None
    for section, rows in blocks:
        if section == "moleculetype":
            if len(rows) != 1 or len(rows[0]) != 2 or rows[0][0] in sections:
                raise ValidationError("REST2 的 moleculetype 定义无效或重复。")
            active = sections[rows[0][0]] = []
        elif section in {"system", "molecules"}:
            active = None
        elif active is not None:
            active.append((section, rows))
    molecules = {name: _one_block(spec, "atoms") for name, spec in sections.items()}
    selected = read_index_atom_groups(index).get(group)
    if not selected or len(selected) != len(set(selected)) or min(selected) < 1:
        raise ValidationError("REST2 需要非空且不重复的 NDX 热区原子组。")
    if local_atoms and not single_state:
        raise ValidationError("局部热区需要每副本独立拓扑的 REST2 HREX 模式。")
    revised, patterns, total = _assign_hot_regions(composition, molecules, sorted(selected), local_atoms=local_atoms)
    if any(len(row) > 8 for rows in molecules.values() for row in rows):
        raise ValidationError("REST2 需要已有单态拓扑。")

    atom_types = _atom_types(blocks)
    scaled_types = {}
    charges, clones = [], []
    multiplicity = Counter()
    for name, copies in revised:
        multiplicity[name] += int(copies)
    allowed = {"atoms", "bonds", "angles", "dihedrals", "exclusions"}
    if single_state:
        allowed |= {"pairs", "constraints"}
    generated = defaults[0][2:3] == ("yes",) and not any(section == "pairtypes" for section, _ in blocks)
    for alias, (name, hot) in patterns.items():
        if any(section not in allowed for section, _ in sections[name]):
            raise ValidationError("热区拓扑含有当前模式未支持的虚拟点、约束、特殊非键项或外加势。")
        spec = [(section, rows.copy()) for section, rows in sections[name]] if local_atoms else sections[name]
        rows = _one_block(spec, "atoms")
        new = []
        for ordinal, atom in enumerate(rows, 1):
            if len(atom) != 8 or atom[0] != str(ordinal) or atom[1] not in atom_types:
                raise ValidationError("热区需要连续原子编号、显式质量和电荷。")
            if ordinal not in hot:
                new.append(atom)
                continue
            atype = atom_types[atom[1]]
            try:
                charge, mass, sigma, epsilon = map(float, (atom[6], atom[7], *atype[-2:]))
            except ValueError as exc:
                raise ValidationError("热区原子类型含非数值的 LJ、质量或电荷。") from exc
            if (len(atype) not in (6, 7, 8) or atype[-3] != "A" or not all(map(math.isfinite, (charge, mass, sigma, epsilon)))
                    or mass <= 0 or min(sigma, epsilon) < 0):
                raise ValidationError("热区需要普通点粒子以及有限的质量、σ 和 ε。")
            charges.append(charge * multiplicity[alias])
            if scale == 1.0:
                new.append(atom)
                continue
            hot_name = f"AGXREST_{atom[1]}"
            if hot_name in atom_types:
                raise ValidationError("REST2 缩放类型名与输入 TOP 冲突。")
            scaled_types[hot_name] = (hot_name, *atype[1:-1], f"{epsilon * scale:.16g}")
            scaled = (hot_name, f"{charge * math.sqrt(scale):.16g}", atom[7])
            new.append((atom[0], hot_name, *atom[2:6], *scaled[1:]) if single_state else (*atom, *scaled))
        rows[:] = new
        for section, rows in spec:
            if section in _BONDED_FORMS:
                rows[:] = list(_scaled_bonded(rows, section, scale, hot, single_state=single_state))
            elif section == "pairs":
                rows[:] = list(_scaled_pairs(rows, scale, hot, generated=generated))
        if local_atoms:
            molecule_header = next(rows[0] for section, rows in blocks if section == "moleculetype" and rows[0][0] == name)
            clones.extend([("moleculetype", [(alias, molecule_header[1])]), *spec])
    if abs(math.fsum(charges)) > 1e-6:
        raise ValidationError("当前 REST2 需要净中性的热区。")
    _one_block(blocks, "atomtypes").extend(scaled_types.values())
    composition[:] = revised
    system_rows = _one_block(blocks, "system")
    system = next(i for i, (_, rows) in enumerate(blocks) if rows is system_rows)
    blocks[system:system] = clones
    with output.open("w", encoding="utf-8") as handle:
        for section, rows in blocks:
            handle.write(f"[ {section} ]\n")
            handle.writelines(" ".join(row) + "\n" for row in rows)
            handle.write("\n")
    return len(selected), total


def run_rest2(_method, inputs, params, folder, gmx, command):
    mdp = read_mdp(inputs["mdp"])
    electrostatics = mdp.get("coulombtype", "cut-off").casefold()
    ladder = bool(params.get("scales"))
    local_atoms = params.get("hot_scope", "whole_molecules") == "local_atoms"
    if (local_atoms or electrostatics == "pme") and not ladder:
        raise ValidationError("局部热区或 PME 需要填写缩放梯度，以便使用逐拓扑 PLUMED HREX 模式。")
    if (electrostatics not in {"cut-off", "pme"} or mdp.get("vdwtype", "cut-off").casefold() != "cut-off"
            or mdp.get("dispcorr", "no").casefold() != "no"
            or mdp.get("constraints", "none").casefold() != "none"
            or mdp.get("coulomb-modifier", "potential-shift-verlet").casefold() not in {"none", "potential-shift-verlet", "potential-shift"}
            or mdp.get("vdw-modifier", "potential-shift-verlet").casefold() not in {"none", "potential-shift-verlet", "potential-shift"}
            or any(mdp.get(key, "").strip() for key in ("define", "energygrp-excl", "energygrp-table", "couple-moltype"))
            or any(value.strip() and key.startswith("electric-field-") for key, value in mdp.items())):
        raise ValidationError("REST2 支持截断 LJ 与截断或 PME 库仑，要求关闭色散修正和自动键约束，并使用展开拓扑。")
    if electrostatics == "pme" and (params["gpu"] or mdp.get("pbc", "xyz").casefold() != "xyz"
            or mdp.get("ewald-geometry", "3d").casefold() != "3d"):
        raise ValidationError("已验证的 REST2 PME 模式要求 CPU 非键计算与三维周期边界。")
    if ladder:
        return _run_rest2_ladder(inputs, params, folder, gmx, command, local_atoms=local_atoms, electrostatics=electrostatics)
    probe_mpi(gmx, inputs["mpi_launcher"], command)
    top = folder / "rest2.top"
    scale = params["scale"]
    warm, total = build_rest2(inputs["topology"], inputs["index"], params["hot_group"], scale, top)
    run_inputs = {**inputs, "topology": top}
    run_params = {**params, "lambda_schedule": [{"fep": 0}, {"fep": 1}], "sc_alpha": 0.0,
                  "sc_sigma_nm": 0.0, "sc_power": "mdp", "allow_zero_transform": False}
    base, dt, protocol = prepare_fep(run_inputs, run_params, exchange=True)
    base["sc-coul"] = "no"
    files, diagnostics = run_mpi_exchange(gmx, command, folder, run_inputs, run_params,
                                           lambda_decks(base, protocol, params["seed"]),
                                           [1.0, scale], label_name="rest2_scale",
                                           extra_outputs=(("dhdl", "dhdl.xvg"),), extra_args=("-dhdl", "dhdl.xvg"))
    paths = [files[f"replica-{i:03d}/dhdl"] for i in range(2)]
    files.update(export_observations(paths, protocol, run_params, folder), topology=top)
    return files, {**diagnostics, "scales": [1.0, scale], "temperature_K": params["temperature_K"],
                   "hot_effective_temperature_K": params["temperature_K"] / scale, "time_step_ps": dt,
                   "hot_atoms": warm, "environment_atoms": total - warm, "target_trajectory": "replica-000/trajectory",
                   "time_semantics": "exchange_discontinuous_rest2_slot"}


def _run_rest2_ladder(inputs, params, folder, gmx, command, *, local_atoms, electrostatics):
    scales = params["scales"]
    if (not 2 <= len(scales) <= 8 or scales[0] != 1.0
            or any(type(scale) not in (int, float) or not 0.01 <= scale <= 1 for scale in scales)
            or any(left - right < 1e-4 for left, right in zip(scales, scales[1:]))):
        raise ValidationError("REST2 需要 2–8 个从 1.0 严格递减的缩放值，最小 0.01，相邻值至少相差 0.0001。")
    base, dt = validate_dynamics_mdp(inputs["mdp"], inputs["topology"])
    temp = params["temperature_K"]
    groups = base.get("tc-grps", "System").split()
    if (base["integrator"].casefold() != "md" or base.get("pcoupl", "no").casefold() != "no"
            or base.get("tcoupl", "").casefold() not in {"v-rescale", "nose-hoover"} or not groups
            or set(base.get("annealing", "no").casefold().split()) != {"no"}):
        raise ValidationError("多哈密顿量 REST2 需要 md 积分器与恒温定容的基础 MDP。")
    env = check_grex_backend(gmx, inputs, command, hamiltonian=True)
    native_inputs = [Path(env["PLUMED_KERNEL"])] if env.get("PLUMED_KERNEL") else []
    seeds = Random(params["seed"]).sample(range(1, 2**31), len(scales))
    stride = params["stride"]
    decks, topologies, artifacts = [], [], {}
    for slot, (scale, seed) in enumerate(zip(scales, seeds)):
        directory = folder / f"replica-{slot:03d}"
        directory.mkdir()
        top = directory / "rest2.top"
        warm, total = build_rest2(inputs["topology"], inputs["index"], params["hot_group"], scale, top,
                                 single_state=True, local_atoms=local_atoms)
        plumed = directory / "plumed.dat"
        plumed.write_text("# No external bias. GREX exchanges the scaled physical Hamiltonians.\n", encoding="ascii")
        topologies.append(top)
        native_inputs.append(plumed)
        artifacts.update({f"{directory.name}/topology": top, f"{directory.name}/plumed_input": plumed})
        decks.append({**base, "nsteps": params["steps"], "init-step": 0, "tinit": 0,
                      "continuation": "no", "gen-vel": "yes", "gen-temp": temp, "gen-seed": seed,
                      "ref-t": " ".join([str(temp)] * len(groups)), "nstenergy": stride,
                      "nstcalcenergy": math.gcd(stride, params["exchange_steps"]),
                      "nstxout-compressed": stride, "compressed-x-grps": ""})
    outputs, diagnostics = run_mpi_exchange(
        gmx, command, folder, inputs, params, decks, scales, topologies=topologies, label_name="rest2_scale",
        extra_args=("-plumed", "plumed.dat", "-hrex", *(("-npme", "0") if electrostatics == "pme" else ())),
        runtime_inputs=native_inputs, engine_env=env, resume=False,
    )
    terms = [check_bias_terms(outputs[f"replica-{slot:03d}/log"], slot, len(scales), params["exchange_steps"])
             for slot in range(len(scales))]
    return {**outputs, **artifacts}, {**diagnostics, "scales": scales, "temperature_K": temp,
        "hot_effective_temperatures_K": [temp / scale for scale in scales], "time_step_ps": dt,
        "hot_atoms": warm, "environment_atoms": total - warm, "target_trajectory": "replica-000/trajectory",
        "hot_scope": "local_atoms" if local_atoms else "whole_molecules", "electrostatics": electrostatics,
        "bonded_scaling": "lambda_pure_hot_sqrt_lambda_mixed_unscaled_cold",
        "grex_cross_hamiltonian_counts": [count for _, count in terms], "time_semantics": "exchange_discontinuous_rest2_slot"}
