"""Native temperature replica exchange using one coupled MPI invocation."""

from __future__ import annotations

import csv
import math
import re
from pathlib import Path
from random import Random

from .errors import DependencyError, ValidationError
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


def summarize_exchange(log: Path, output: Path, temps, stride):
    count = len(temps)
    attempts = [0] * (count - 1)
    accepts = [0] * (count - 1)
    walker_at_slot = list(range(count))
    round_trips = [0] * count
    phases = [0] * count
    phases[0] = 1
    with log.open(encoding="utf-8", errors="replace") as lines, output.open(
        "w", newline="", encoding="utf-8"
    ) as handle:
        writer = csv.writer(handle)
        writer.writerow(["step", "time_ps", "walker", "slot", "temperature_K"])
        for step, time, tried, swapped in exchange_events(lines, count, stride):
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
            writer.writerows((step, time, walker, slot, temps[slot]) for slot, walker in enumerate(walker_at_slot))
    if not any(attempts):
        raise ValidationError("观察到交换调用，但没有相邻副本交换尝试。")
    return {"adjacent_exchange": [
        {"temperatures_K": temps[i:i + 2], "attempts": n, "accepted": accepts[i],
         "acceptance_fraction": accepts[i] / n if n else None}
        for i, n in enumerate(attempts)
    ], "round_trips_by_walker": round_trips}


def run_temperature_remd(_method, inputs, params, folder, gmx, command):
    result = command([gmx, "--version"], echo_output=False, timeout=30)
    mpi = re.search(r"(?mi)^MPI library:\s*(\S+)", result.stdout + "\n" + result.stderr)
    if not mpi or mpi[1].casefold() != "mpi":
        raise DependencyError("T-REMD 需要启用外部 MPI 的 GROMACS。请在 Linux 使用配套 mpirun 与 gmx_mpi。")
    mpi_launcher = inputs["mpi_launcher"]
    command([str(mpi_launcher), "--version"], required_inputs=[mpi_launcher], echo_output=False, timeout=30)
    temperatures = temperature_ladder(params["ladder"], params["low_K"], params["high_K"],
                                      params["replicas"], params["temperatures_K"])
    if params["mpi_ranks"] % len(temperatures):
        raise ValidationError("MPI rank 总数必须是副本数的整数倍。")
    every, steps, stride = (params[key] for key in ("exchange_steps", "steps", "stride"))
    if every >= steps or stride > steps:
        raise ValidationError("交换间隔须小于运行步数，输出间隔不得超过运行步数。")
    target = [idx for idx, temperature in enumerate(temperatures)
              if math.isclose(temperature, params["target_K"], abs_tol=1e-4, rel_tol=0)]
    if not target:
        raise ValidationError("目标温度须是温度阶梯的实际成员。")
    topology, ndx, structure = (inputs[key] for key in ("topology", "index", "structure"))
    base, dt = validate_dynamics_mdp(inputs["mdp"], topology)
    if base["integrator"].casefold() != "md" or base.get("tcoupl", "").casefold() not in {"v-rescale", "nose-hoover"}:
        raise ValidationError("温度交换需要 md 和 v-rescale 或 Nose–Hoover 恒温器。")
    pcoupl = base.get("pcoupl", "no").casefold()
    if pcoupl not in {"no", "parrinello-rahman", "c-rescale"}:
        raise ValidationError("T-REMD 只支持 NVT 或指定生产期 NPT 耦合器。")
    if set(base.get("annealing", "no").casefold().split()) != {"no"} or "posres" in base.get("define", "").lower():
        raise ValidationError("T-REMD 要求恒温且所有副本使用同一无位置约束的哈密顿量。")
    groups = base.get("tc-grps", "System").split()
    seeds = Random(params["seed"]).sample(range(1, 2**31), len(temperatures))
    tprs, checkpoints, outputs, directories, native_outputs = [], [], {}, [], []
    for slot, (temperature, seed) in enumerate(zip(temperatures, seeds)):
        directory = folder / f"replica-{slot:03d}"
        directory.mkdir(exist_ok=True)
        directories.append(directory.name)
        mdp = directory / "replica.mdp"
        settings = {**base, "nsteps": steps, "init-step": 0, "tinit": 0, "continuation": "no",
                    "gen-vel": "yes", "gen-seed": seed, "gen-temp": temperature,
                    "ref-t": " ".join([str(temperature)] * len(groups)),
                    "nstxout-compressed": stride, "compressed-x-grps": "", "nstenergy": stride}
        write_mdp(mdp, settings)
        tpr, effective = directory / "rex.tpr", directory / "effective.mdp"
        command([gmx, "grompp", "-f", str(mdp), "-c", str(structure), "-r", str(structure),
                 "-p", str(topology), "-n", str(ndx), "-o", str(tpr), "-po", str(effective)],
                cwd=directory, required_inputs=[mdp, structure, topology, ndx], expected_outputs=[tpr, effective])
        tprs.append(tpr)
        outputs[f"{directory.name}/tpr"] = tpr
        outputs[f"{directory.name}/effective_mdp"] = effective
        for role, ext in (("trajectory", "xtc"), ("energy", "edr"), ("log", "log"), ("checkpoint", "cpt"),
                          ("structure", "gro")):
            file = directory / f"rex.{ext}"
            outputs[f"{directory.name}/{role}"] = file
            native_outputs.append(file)
            if role == "checkpoint":
                checkpoints.append(file)
    if any(path.is_file() for path in checkpoints) and not all(path.is_file() for path in checkpoints):
        raise ValidationError("仅部分副本存在检查点，无法安全续算。请使用新的输出目录启动此任务。")
    command([str(mpi_launcher), "-np", str(params["mpi_ranks"]), gmx, "mdrun",
             "-multidir", *directories, "-s", "rex.tpr", "-deffnm", "rex",
             "-replex", str(every), "-nex", "0", "-reseed", str(params["seed"]),
             "-ntomp", str(params["threads"]), "-nb", "gpu" if params["gpu"] else "cpu",
             "-pme", "cpu", "-bonded", "cpu", "-update", "cpu", "-cpi", "rex.cpt",
             "-cpt", str(params["checkpoint_minutes"])],
            cwd=folder, required_inputs=[mpi_launcher, *tprs], expected_outputs=native_outputs,
            checkpoint_paths=checkpoints)
    history = folder / "exchange-history.csv"
    outputs["exchange_history"] = history
    details = summarize_exchange(outputs["replica-000/log"], history, temperatures, every)
    slot = target[0]
    return outputs, {**details, "temperatures_K": temperatures, "time_step_ps": dt,
                     "target_temperature_K": temperatures[slot],
                     "target_trajectory": f"replica-{slot:03d}/trajectory",
                     "time_semantics": "exchange_discontinuous_temperature_slot",
                     "interpretation": "A temperature-slot ensemble. Exchange time is unsuitable for kinetics."}
