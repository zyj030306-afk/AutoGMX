"""Sample a scalar A→B alchemical path with native GROMACS DHDL output."""

from __future__ import annotations

import csv
import math
import re
from pathlib import Path
from random import Random

from analysis.research_reweighting import R

from .errors import ValidationError
from .research_pulling import numeric_xvg, run_native_stage, validate_dynamics_mdp


def _lambdas(base):
    if any(key.endswith("-lambdas") and key != "fep-lambdas" and value.strip()
           for key, value in base.items()):
        raise ValidationError("本工作流要求 MDP 只使用标量 fep-lambdas。")
    try:
        values = [float(value) for value in base["fep-lambdas"].split()]
    except (KeyError, ValueError) as exc:
        raise ValidationError("请在 MDP 提供 fep-lambdas。") from exc
    if (not 2 <= len(values) <= 64 or values[0] != 0 or values[-1] != 1
            or any(not math.isfinite(v) for v in values) or any(b <= a for a, b in zip(values, values[1:]))):
        raise ValidationError("fep-lambdas 须在 0–1 严格递增，包含端点，共 2–64 个状态。")
    return values


def parse_scalar_dhdl(path, grid, own, temperature):
    legends = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        match = re.fullmatch(r'\s*@\s+s(\d+)\s+legend\s+"(.*)"\s*', line)
        if match:
            legends[int(match[1])] = match[2]
    derivative = [i for i, label in legends.items() if "dh/d" in label.casefold()]
    differences = {}
    for i, text in legends.items():
        target = re.search(r"\bto\s+\(?\s*([+-]?\d+(?:\.\d+)?)", text)
        if target:
            value = float(target[1])
            candidates = [index for index, coupling in enumerate(grid) if abs(value - coupling) < 5e-5]
            if len(candidates) != 1 or candidates[0] in differences:
                raise ValidationError("DHDL 目标 λ 不能唯一映射到预期状态。")
            differences[candidates[0]] = i + 1
    if len(derivative) != 1 or set(differences) != set(range(len(grid))):
        raise ValidationError(f"未验证 DHDL 数值列。发现 {list(legends.values())}")
    rt = R * temperature
    for row in numeric_xvg(path, columns=len(legends) + 1):
        values = [row[differences[i]] / rt for i in range(len(grid))]
        if abs(values[own]) > 1e-6:
            raise ValidationError("DHDL 当前状态的 ΔH 必须为零。")
        yield row[0], row[derivative[0] + 1], values


def run_fep(_method, inputs, params, folder: Path, gmx, command):
    base, dt = validate_dynamics_mdp(inputs["mdp"], inputs["topology"], alchemical=True)
    grid = _lambdas(base)
    if params["stride"] > params["steps"]:
        raise ValidationError("FEP 输出间隔不能超过采样步数。")
    if (base["integrator"].casefold() not in {"md", "sd"}
            or base.get("pcoupl", "no").casefold() != "no"
            or (base["integrator"].casefold() == "md"
                and base.get("tcoupl", "").casefold() not in {"v-rescale", "nose-hoover"})
            or set(base.get("annealing", "no").casefold().split()) != {"no"}):
        raise ValidationError("当前 FEP 工作流需要明确定义的恒温、定容采样。")
    temperature = params["temperature_K"]
    groups = base.get("tc-grps", "System").split()
    if not groups:
        raise ValidationError("请在 MDP 指定有效温控分组。")
    files = {}
    seeds = Random(params["seed"]).sample(range(1, 2**31), 2 * len(grid))
    base.update({
        "free-energy": "yes", "init-lambda": -1, "delta-lambda": 0, "calc-lambda-neighbors": -1,
        "dhdl-derivatives": "yes", "separate-dhdl-file": "yes", "dhdl-print-energy": "no",
        "nstdhdl": params["stride"], "nstcalcenergy": params["stride"], "nstenergy": params["stride"],
        "ref-t": " ".join([str(temperature)] * len(groups)), "gen-temp": temperature,
        "gen-vel": "yes", "continuation": "no", "nsteps": params["steps"], "tinit": 0, "init-step": 0,
        "nstxout-compressed": params["stride"], "compressed-x-grps": "",
    })
    matrix, derivatives = folder / "energy-matrix.csv", folder / "lambda-derivatives.csv"
    any_nontrivial = False
    with matrix.open("w", encoding="ascii", newline="") as energy_file, derivatives.open(
        "w", encoding="ascii", newline=""
    ) as derivative_file:
        energies, dhdl = csv.writer(energy_file), csv.writer(derivative_file)
        energies.writerow(["state", "time_ps", *(f"u_{i}_kT" for i in range(len(grid)))])
        dhdl.writerow(["lambda", "time_ps", "dhdl_kj_mol"])
        for index, coupling in enumerate(grid):
            prefix = f"lambda-{index:03d}"
            directory = folder / prefix
            path = directory / "dhdl.xvg"
            settings = {**base, "init-lambda-state": index, "gen-seed": seeds[2 * index],
                        "ld-seed": seeds[2 * index + 1]}
            outputs = run_native_stage(directory, "fep", gmx, command, params,
                                       settings=settings, gro=inputs["structure"], top=inputs["topology"],
                                       ndx=inputs["index"], native_pull=False, extra_files={"dhdl": path},
                                       mdrun_args=("-dhdl", path.name))
            for time, derivative, values in parse_scalar_dhdl(path, grid, index, temperature):
                any_nontrivial |= abs(derivative) > 1e-8 or any(abs(value) > 1e-8 for value in values)
                energies.writerow([index, time, *values])
                dhdl.writerow([coupling, time, derivative])
            files.update({f"{prefix}/{role}": output for role, output in outputs.items()})
    if not any_nontrivial and not params["allow_zero_transform"]:
        raise ValidationError("所有 DHDL 及状态能量差均为零。请检查拓扑中的 A/B 参数或声明恒等变换。")
    files.update({"energy_matrix": matrix, "lambda_derivatives": derivatives})
    return files, {"method_family": "scalar_fep_lambdas", "lambda_states": grid, "temperature_K": temperature,
                   "time_step_ps": dt, "time_semantics": "independent_lambda_samplings", "energy_difference_unit": "kT"}
