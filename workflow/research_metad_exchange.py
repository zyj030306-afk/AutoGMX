"""PLUMED bias-aware nearest-neighbor configuration exchange."""

import math
import os
import re
from pathlib import Path
from random import Random

from .errors import DependencyError, ValidationError
from .research_plumed import _plumed_kernel, _plumed_table, _structure_atoms, build_metadynamics
from .research_pulling import validate_dynamics_mdp
from .research_remd import exchange_events, probe_mpi, run_mpi_exchange, temperature_ladder
from .system_builder import read_index_atom_groups


def check_grex_backend(gmx, inputs, command, *, hamiltonian=False):
    probe_mpi(gmx, inputs["mpi_launcher"], command)
    help_text = command([gmx, "mdrun", "-hidden", "-h"], timeout=30, echo_output=False)
    flags = help_text.stdout + "\n" + help_text.stderr
    if not re.search(r"-\[no\]hrex\b|(?m:^\s+-hrex\s)", flags) or not re.search(r"(?m)^\s+-plumed\s", flags):
        raise DependencyError("此副本交换模式需要提供 GREX/HREX 接口的外部 MPI GROMACS，请选择已打 PLUMED 补丁的构建。")
    probe = command([gmx, "--version"], timeout=30, echo_output=False)
    env = _plumed_kernel(inputs, probe.stdout + "\n" + probe.stderr)
    if not hamiltonian and "PLUMED_HREX" in os.environ:
        raise DependencyError("请从运行环境移除 PLUMED_HREX。MetaD 交换按相同底层哈密顿量计算偏置项。")
    return {**(env or {}), "GMX_DISABLE_MODULAR_SIMULATOR": "1"}


def _resolved_plumed_file(folder, name, slot):
    candidates = [path for path in (folder / f"{name}.{slot}", folder / name) if path.is_file()]
    if len(candidates) != 1:
        raise ValidationError(f"副本 {slot} 缺少可唯一识别的原生 PLUMED {name} 文件。")
    return candidates[0]


def check_bias_terms(log, slot, slots, stride):
    """Each adjacent attempt involving this slot must log an actual GREX contribution."""
    text = log.read_text(encoding="utf-8", errors="replace")
    attempts = sum(any(slot in (edge, edge + 1) for edge in edges)
                   for _, _, edges, _ in exchange_events(text.splitlines(), slots, stride))
    pattern = r"(?m)^\s*dplumed\s*=\s*(\S+)\s+dE_Term\s*=\s*(\S+)\s*\(kT\)\s*$"
    try:
        pairs = [(float(first), float(second)) for first, second in re.findall(pattern, text)]
    except ValueError as exc:
        raise ValidationError(f"副本 {slot} 的 GREX 偏置交换项不是数值。") from exc
    if not attempts or len(pairs) != attempts or any(not math.isfinite(a) or not math.isfinite(b) for a, b in pairs):
        raise ValidationError(f"副本 {slot} 原生日志中的 PLUMED 偏置交换项与实际尝试次数不一致。")
    return attempts, sum(abs(bias) > 1e-12 for bias, _ in pairs)


def run_metad_exchange(method, inputs, params, folder, gmx, command):
    engine_env = check_grex_backend(gmx, inputs, command)
    native_inputs = [Path(engine_env["PLUMED_KERNEL"])] if engine_env.get("PLUMED_KERNEL") else []
    base, dt = validate_dynamics_mdp(inputs["mdp"], inputs["topology"])
    if (base["integrator"].casefold() != "md" or base.get("pcoupl", "no").casefold() != "no"
            or base.get("tcoupl", "").casefold() not in {"v-rescale", "nose-hoover"}
            or set(base.get("annealing", "no").casefold().split()) != {"no"}
            or base.get("define", "").strip()):
        raise ValidationError("MetaD 副本交换需要使用 md 积分器、恒温定容和无额外偏置的展开 TOP/MDP。")
    steps, every, pace = (params[key] for key in ("steps", "exchange_steps", "pace"))
    if steps < 3 * max(every, pace) or max(params["stride"], params["colvar_stride"]) > steps:
        raise ValidationError("总步数需涵盖至少三次沉积及交换，并允许输出轨迹和 COLVAR。")
    cvs = params["cvs"]
    if any(isinstance(cv, dict) and {"lower", "upper", "wall_kappa"}.intersection(cv) for cv in cvs):
        raise ValidationError("当前 MetaD 交换模式使用无额外墙势的 CV。")
    if method == "bias_exchange_metad":
        identities = {repr(sorted((key, value) for key, value in cv.items() if key != "sigma"))
                      for cv in cvs if isinstance(cv, dict)}
        if not 2 <= len(cvs) <= 8 or len(identities) != len(cvs):
            raise ValidationError("偏置交换需要 2–8 个不同的 CV，分别分配给各副本。")
        temps = [params["temperature_K"]] * len(cvs)
        labels, label_name = [f"CV-{i+1}" for i in range(len(cvs))], "bias_cv"
        definitions = [[entry] for entry in cvs]
    else:
        temps = temperature_ladder("manual", None, None, None, params["temperatures_K"])
        if len(temps) > 8:
            raise ValidationError("当前平行回火 MetaD 支持 2–8 个温度槽。")
        labels, label_name = temps, "temperature_K"
        definitions = [cvs] * len(temps)
    seeds = Random(params["seed"]).sample(range(1, 2**31), len(temps))
    groups = read_index_atom_groups(inputs["index"])
    atoms = len(_structure_atoms(inputs["structure"]))
    coupling_groups = base.get("tc-grps", "System").split()
    if not coupling_groups:
        raise ValidationError("请在 MDP 指定有效温控分组。")
    settings = {**base, "nsteps": steps, "init-step": 0, "tinit": 0, "continuation": "no", "gen-vel": "yes",
                "nstenergy": params["stride"], "nstcalcenergy": math.gcd(every, params["stride"]),
                "nstxout-compressed": params["stride"], "compressed-x-grps": ""}
    decks, artifacts, units_by_slot = [], {}, []
    for i, (temp, selections, seed) in enumerate(zip(temps, definitions, seeds)):
        directory = folder / f"replica-{i:03d}"
        directory.mkdir()
        plumed = directory / "plumed.dat"
        text, units = build_metadynamics(selections, groups, atoms, {**params, "temperature_K": temp}, well_tempered=True)
        plumed.write_text(text, encoding="ascii")
        native_inputs.append(plumed)
        artifacts[f"{directory.name}/plumed_input"] = plumed
        decks.append({**settings, "gen-temp": temp, "gen-seed": seed, "ref-t": " ".join([str(temp)] * len(coupling_groups))})
        units_by_slot.append(units)

    outputs, diagnostics = run_mpi_exchange(gmx, command, folder, inputs, params, decks, labels,
                                           label_name=label_name, extra_args=("-plumed", "plumed.dat"),
                                           runtime_inputs=native_inputs, engine_env=engine_env, resume=False)
    evidence = []
    for slot in range(len(temps)):
        prefix = f"replica-{slot:03d}"
        for name in ("HILLS", "COLVAR"):
            file = _resolved_plumed_file(folder / prefix, name, slot)
            _plumed_table(file)
            artifacts[f"{prefix}/{name.lower()}"] = file
        attempts, nonzero = check_bias_terms(outputs[f"{prefix}/log"], slot, len(temps), every)
        evidence.append({"attempts_with_plumed_bias": attempts, "nonzero_bias_terms": nonzero})
    return {**outputs, **artifacts}, {
        **diagnostics, "temperatures_K": temps, "cv_units_by_slot": units_by_slot, "grex_bias_evidence": evidence,
        "cv_definitions_by_slot": definitions, "walls_applied": False, "time_step_ps": dt,
        "time_semantics": "configuration_exchange_with_time_dependent_bias",
    }
