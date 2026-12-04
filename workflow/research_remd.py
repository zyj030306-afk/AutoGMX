"""Native replica exchange using one coupled GROMACS MPI invocation."""

from __future__ import annotations

import csv
import json
import math
import re
from pathlib import Path
from random import Random

from .errors import DependencyError, ValidationError
from .research_fep import export_observations, lambda_decks, parse_dhdl, prepare_fep, resolve_fep_topology
from .research_pulling import _pull_base, numeric_xvg, pull_settings
from .research_pulling import validate_dynamics_mdp, write_mdp


def temperature_ladder(mode, low, high, count, manual):
    if mode == "manual":
        if not 2 <= len(manual) <= 128 or any(type(t) not in (float, int) for t in manual):
            raise ValidationError("手动温度阶梯须包含 2–128 个数值（K）。")
        try:
            values = [float(t) for t in manual]
        except OverflowError as exc:
            raise ValidationError("手动温度阶梯包含超范围温度。") from exc
    else:
        if manual:
            raise ValidationError("手动温度只用于 manual 阶梯。")
        if high <= low:
            raise ValidationError("最高温度须大于最低温度。")
        if mode == "linear":
            values = [low + (high - low) * i / (count - 1) for i in range(count)]
        else:
            values = [low * (high / low)**(i / (count - 1)) for i in range(count)]
        values[-1] = high
    if (any(not math.isfinite(t) or not 1 <= t <= 5000 for t in values)
            or any(b - a < 1e-3 for a, b in zip(values, values[1:]))):
        raise ValidationError("温度须有限、严格递增且相差至少 0.001 K（支持 1–5000 K）。")
    return values


def exchange_events(text, count, stride):
    """Read actual attempts from the GROMACS nearest-neighbor exchange log."""
    previous_step = 0
    pending = None
    for line in text:
        match = re.fullmatch(r"\s*Replica exchange at step (\d+) time (\S+)\s*", line)
        if match:
            if pending is not None:
                raise ValidationError("REMD 日志缺少交换结果。")
            step, raw_time = match.groups()
            step, time = int(step), float(raw_time)
            if step <= previous_step or step % stride or not math.isfinite(time):
                raise ValidationError("REMD 交换日志时间或步数不连续。")
            pending = step, time
        elif line.startswith("Repl ex") and pending is not None:
            fields = line[len("Repl ex"):].split()
            ordered = [token for token in fields if token != "x"]
            if ordered != [str(index) for index in range(count)]:
                raise ValidationError("REMD 日志中的温度位置与输入阶梯不一致。")
            swaps = [int(fields[i - 1]) for i, token in enumerate(fields) if token == "x" and i]
            step, time = pending
            tried = list(range((step // stride + 1) % 2, count - 1, 2))
            if len(set(swaps)) != len(swaps) or set(swaps) - set(tried):
                raise ValidationError("接受的交换与 GROMACS 相邻交换计划不匹配。")
            previous_step, pending = step, None
            yield step, time, tried, swaps
    if pending is not None or previous_step == 0:
        raise ValidationError("没有完整的实际副本交换记录。")


def summarize_exchange(log: Path, output: Path, labels, stride, *, label_name="temperature_K"):
    count = len(labels)
    attempts = [0] * (count - 1)
    accepts = [0] * (count - 1)
    walker_at_slot = list(range(count))
    round_trips = [0] * count
    phases = [0] * count
    phases[0] = 1
    transition_counts = [[0] * count for _ in range(count)]
    with log.open(encoding="utf-8", errors="replace") as lines, output.open(
        "w", newline="", encoding="utf-8"
    ) as handle:
        writer = csv.writer(handle)
        writer.writerow(["step", "time_ps", "walker", "slot", label_name])
        for step, time, tried, swapped in exchange_events(lines, count, stride):
            previous = {walker: i for i, walker in enumerate(walker_at_slot)}
            for edge in tried:
                attempts[edge] += 1
            for edge in swapped:
                accepts[edge] += 1
                walker_at_slot[edge], walker_at_slot[edge + 1] = walker_at_slot[edge + 1], walker_at_slot[edge]
            low, high = walker_at_slot[0], walker_at_slot[-1]
            if phases[low] == 2:
                round_trips[low] += 1
            phases[low] = 1
            if phases[high] == 1:
                phases[high] = 2
            for slot, walker in enumerate(walker_at_slot):
                transition_counts[previous[walker]][slot] += 1
                label = labels[slot]
                writer.writerow((step, time, walker, slot, json.dumps(label) if isinstance(label, (list, tuple)) else label))
    if not any(attempts):
        raise ValidationError("观察到交换调用，但没有相邻副本交换尝试。")
    pair_label = {"temperature_K": "temperatures_K", "lambda_state": "lambda_states",
                  "center_nm": "centers_nm", "rest2_scale": "rest2_scales", "bias_cv": "bias_cvs"}[label_name]
    return {"adjacent_exchange": [
        {pair_label: labels[i:i + 2], "attempts": n, "accepted": accepts[i],
         "acceptance_fraction": accepts[i] / n if n else None}
        for i, n in enumerate(attempts)
    ], "round_trips_by_walker": round_trips, "slot_transition_counts": transition_counts}


def probe_mpi(gmx, mpi_launcher, command):
    result = command([gmx, "--version"], echo_output=False, timeout=30)
    mpi = re.search(r"(?mi)^MPI library:\s*(\S+)", result.stdout + "\n" + result.stderr)
    if not mpi or mpi[1].casefold() != "mpi":
        raise DependencyError("此方法需要启用外部 MPI 的 GROMACS。请使用配套 mpirun 与 gmx_mpi。")
    command([str(mpi_launcher), "--version"], required_inputs=[mpi_launcher], echo_output=False, timeout=30)


def run_temperature_remd(_method, inputs, params, folder, gmx, command):
    probe_mpi(gmx, inputs["mpi_launcher"], command)
    temperatures = temperature_ladder(params["ladder"], params["low_K"], params["high_K"],
                                      params["replicas"], params["temperatures_K"])
    target = [idx for idx, temperature in enumerate(temperatures)
              if math.isclose(temperature, params["target_K"], abs_tol=1e-4, rel_tol=0)]
    if not target:
        raise ValidationError("目标温度须是温度阶梯的实际成员。")
    base, dt = validate_dynamics_mdp(inputs["mdp"], inputs["topology"])
    if base["integrator"].casefold() != "md" or base.get("tcoupl", "").casefold() not in {"v-rescale", "nose-hoover"}:
        raise ValidationError("温度交换需要 md 和 v-rescale 或 Nose–Hoover 恒温器。")
    pcoupl = base.get("pcoupl", "no").casefold()
    if pcoupl not in {"no", "parrinello-rahman", "c-rescale"}:
        raise ValidationError("T-REMD 只支持 NVT 或指定生产期 NPT 耦合器。")
    if set(base.get("annealing", "no").casefold().split()) != {"no"} or "posres" in base.get("define", "").lower():
        raise ValidationError("T-REMD 要求恒温且所有副本使用同一无位置约束的哈密顿量。")
    groups = base.get("tc-grps", "System").split()
    seeds = Random(params["seed"]).sample(range(1, 2**31), len(temperatures))
    stride = params["stride"]
    decks = [{**base, "nsteps": params["steps"], "init-step": 0, "tinit": 0, "continuation": "no",
              "gen-vel": "yes", "gen-seed": seed, "gen-temp": temperature,
              "ref-t": " ".join([str(temperature)] * len(groups)),
              "nstxout-compressed": stride, "compressed-x-grps": "", "nstenergy": stride}
             for temperature, seed in zip(temperatures, seeds)]
    outputs, details = run_mpi_exchange(gmx, command, folder, inputs, params, decks, temperatures)
    slot = target[0]
    return outputs, {**details, "temperatures_K": temperatures, "time_step_ps": dt,
                     "target_temperature_K": temperatures[slot],
                     "target_trajectory": f"replica-{slot:03d}/trajectory",
                     "time_semantics": "exchange_discontinuous_temperature_slot",
                     "interpretation": "A temperature-slot ensemble. Exchange time is unsuitable for kinetics."}


def run_mpi_exchange(gmx, command, folder, inputs, params, decks, labels, *, label_name="temperature_K",
                     extra_outputs=(), extra_args=(), runtime_inputs=(), engine_env=None, resume=True,
                     topologies=None):
    if params["mpi_ranks"] % len(decks):
        raise ValidationError("MPI rank 总数必须是副本数的整数倍。")
    every, steps, stride = (params[key] for key in ("exchange_steps", "steps", "stride"))
    if every >= steps or stride > steps:
        raise ValidationError("交换间隔须小于运行步数，输出间隔不得超过运行步数。")
    mpi_launcher, ndx, structure = (inputs[key] for key in ("mpi_launcher", "index", "structure"))
    if topologies is None:
        topologies = [inputs["topology"]] * len(decks)
    tprs, checkpoints, outputs, directories, native_outputs = [], [], {}, [], []
    for slot, (settings, topology) in enumerate(zip(decks, topologies, strict=True)):
        directory = folder / f"replica-{slot:03d}"
        directory.mkdir(exist_ok=True)
        directories.append(directory.name)
        mdp = directory / "replica.mdp"
        write_mdp(mdp, settings)
        tpr, effective = directory / "rex.tpr", directory / "effective.mdp"
        command([gmx, "grompp", "-f", str(mdp), "-c", str(structure), "-r", str(structure),
                 "-p", str(topology), "-n", str(ndx), "-o", str(tpr), "-po", str(effective)],
                cwd=directory, required_inputs=[mdp, structure, topology, ndx], expected_outputs=[tpr, effective])
        tprs.append(tpr)
        outputs[f"{directory.name}/tpr"] = tpr
        outputs[f"{directory.name}/effective_mdp"] = effective
        outputs[f"{directory.name}/mdp"] = mdp
        files = [("trajectory", "rex.xtc"), ("energy", "rex.edr"), ("log", "rex.log"),
                 ("checkpoint", "rex.cpt"), ("structure", "rex.gro"), *extra_outputs]
        for role, basename in files:
            file = directory / basename
            outputs[f"{directory.name}/{role}"] = file
            native_outputs.append(file)
            if role == "checkpoint":
                checkpoints.append(file)
    if resume and any(path.is_file() for path in checkpoints) and not all(path.is_file() for path in checkpoints):
        raise ValidationError("仅部分副本存在检查点，无法安全续算。请使用新的输出目录启动此任务。")
    command([str(mpi_launcher), "-np", str(params["mpi_ranks"]), gmx, "mdrun",
             "-multidir", *directories, "-s", "rex.tpr", "-deffnm", "rex",
             "-replex", str(every), "-nex", "0", "-reseed", str(params["seed"]),
             "-ntomp", str(params["threads"]), "-nb", "gpu" if params["gpu"] else "cpu",
             "-pme", "cpu", "-bonded", "cpu", "-update", "cpu", *(["-cpi", "rex.cpt"] if resume else []),
             "-cpt", str(params["checkpoint_minutes"]), *extra_args],
            cwd=folder, required_inputs=[mpi_launcher, *tprs, *runtime_inputs], expected_outputs=native_outputs,
            **({"env": engine_env} if engine_env else {}),
            checkpoint_paths=checkpoints)
    history = folder / "exchange-history.csv"
    outputs["exchange_history"] = history
    details = summarize_exchange(outputs["replica-000/log"], history, labels, every, label_name=label_name)
    return outputs, details


def run_h_remd(_method, inputs, params, folder, gmx, command):
    inputs = resolve_fep_topology(inputs)
    probe_mpi(gmx, inputs["mpi_launcher"], command)
    base, dt, protocol = prepare_fep(inputs, params, exchange=True)
    slot = params["target_state"]
    if slot >= len(protocol.states):
        raise ValidationError("目标 λ 槽不在输入状态范围内。")
    labels = [state[0] if protocol.scalar else list(state) for state in protocol.states]
    outputs, diagnostics = run_mpi_exchange(
        gmx, command, folder, inputs, params, lambda_decks(base, protocol, params["seed"]),
        labels, label_name="lambda_state", extra_outputs=(("dhdl", "dhdl.xvg"),),
        extra_args=("-dhdl", "dhdl.xvg"),
    )
    paths = [outputs[f"replica-{i:03d}/dhdl"] for i in range(len(labels))]
    outputs.update(export_observations(paths, protocol, params, folder))
    return outputs, {**protocol.metadata(), **diagnostics, "temperature_K": params["temperature_K"],
                     "time_step_ps": dt, "time_semantics": "exchange_discontinuous_lambda_slot",
                     "target_state": slot, "target_trajectory": f"replica-{slot:03d}/trajectory",
                     "energy_difference_unit": "kT"}


def reus_pull_config(base, params, low, high):
    k = params["force_constant"]
    config = pull_settings(base, params, center=low, rate=0, steps=params["steps"], k=k, restart=False)
    coord2 = {key.replace("coord1", "coord2"): value for key, value in config.items()
              if key.startswith("pull-coord1-")}
    config.update(coord2)
    config.update({"pull-ncoords": 2, "pull-coord1-kb": 0, "pull-coord2-init": high,
                   "pull-coord2-k": 0, "pull-coord2-kb": k})
    return config


def run_reus(_method, inputs, params, folder, gmx, command):
    from analysis.research_reweighting import R

    probe_mpi(gmx, inputs["mpi_launcher"], command)
    coords, dt = _pull_base(inputs, params)
    if any(key.endswith("-lambdas") and val.strip() for key, val in coords.items()):
        raise ValidationError("REUS 使用由距离窗口推导的约束 λ，请移除基础 MDP 里其他炼金分量。")
    centers = params["centers_nm"]
    if (not 2 <= len(centers) <= 64 or any(type(c) not in (int, float) or not 0 <= c <= 100 for c in centers)
            or any(b <= a for a, b in zip(centers, centers[1:]))):
        raise ValidationError("REUS 需要 2–64 个递增的距离中心，单位 nm。")
    low, high = centers[0], centers[-1]
    k = params["force_constant"]
    lambdas = [(c-low)/(high-low) for c in centers]
    lam_params = {**params, "lambda_schedule": [{"restraint": value} for value in lambdas],
                  "sc_alpha": -1.0, "sc_sigma_nm": 0.0, "sc_power": "mdp"}
    base, _, protocol = prepare_fep(inputs, lam_params, exchange=True)
    config = reus_pull_config(base, params, low, high)
    outputs, diagnostics = run_mpi_exchange(
        gmx, command, folder, inputs, params, lambda_decks(config, protocol, params["seed"]),
        centers, label_name="center_nm", extra_outputs=(("dhdl", "dhdl.xvg"), ("pullx", "pullx.xvg")),
        extra_args=("-dhdl", "dhdl.xvg", "-px", "pullx.xvg"),
    )
    # Check the engine-computed foreign-state energy differences against the
    # two interpolating harmonic restraints, including the state constants.
    rt = R * params["temperature_K"]
    coordinate_table = folder / "reus-distances.csv"
    with coordinate_table.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(["slot", "time_ps", "distance_nm"])
        for slot, own in enumerate(lambdas):
            prefix = f"replica-{slot:03d}"
            native = parse_dhdl(outputs[f"{prefix}/dhdl"], protocol, slot, params["temperature_K"])
            coordinates = numeric_xvg(outputs[f"{prefix}/pullx"], columns=3)
            for (time, _, energies), (ct, left, right) in zip(native, coordinates, strict=True):
                if abs(time-ct) > 5.01e-5 or abs(left-right) > 1e-6:
                    raise ValidationError("REUS 两个约束应使用同一反应坐标，并与 DHDL 时间匹配。")
                derivative = 0.5*k*((left-high)**2 - (left-low)**2)
                tolerance = 1e-5 + 1e-5*k*(high-low)/rt
                if any(abs(energy - (wanted-own)*derivative/rt) > tolerance
                       for energy, wanted in zip(energies, lambdas)):
                    raise ValidationError("REUS 的原生外来能量与所声明的约束模型不一致。")
                writer.writerow([slot, time, left])
    outputs["coordinates"] = coordinate_table
    return outputs, {**diagnostics, "centers_nm": centers, "force_constant": k, "time_step_ps": dt,
                     "temperature_K": params["temperature_K"],
                     "time_semantics": "exchange_discontinuous_umbrella_slot",
                     "bias_model": "linear_interpolation_of_two_harmonic_distances"}
