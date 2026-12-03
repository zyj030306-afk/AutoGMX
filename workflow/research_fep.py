"""Sample scalar and staged alchemical paths using GROMACS DHDL output."""

from __future__ import annotations

import csv
from dataclasses import dataclass
import math
import re
from pathlib import Path
from random import Random

from analysis.research_reweighting import R

from .errors import ValidationError
from .research_pulling import numeric_xvg, run_native_stage, validate_dynamics_mdp


AXES = ("fep", "coul", "vdw", "bonded", "restraint")
TOL = 5.01e-5


@dataclass(frozen=True)
class LambdaPath:
    axes: tuple[str, ...]
    states: tuple[tuple[float, ...], ...]

    @property
    def scalar(self):
        return self.axes == ("fep",)

    @property
    def family(self):
        return "scalar_fep_lambdas" if self.scalar else "vector_fep_lambdas"

    def metadata(self):
        states = [row[0] if self.scalar else list(row) for row in self.states]
        return {"method_family": self.family, "lambda_states": states, "lambda_axes": list(self.axes)}


def lambda_path(base, override=()):
    editable = {f"{axis}-lambdas" for axis in AXES}
    if override:
        row = override[0]
        if not isinstance(row, dict) or not row or set(row) - set(AXES):
            raise ValidationError("λ 表的键应为 fep、coul、vdw、bonded 或 restraint。")
        if any(not isinstance(state, dict) or set(state) != set(row) for state in override):
            raise ValidationError("每个 λ 状态必须提供相同的分量。")
        if any(type(value) not in (float, int) for state in override for value in state.values()):
            raise ValidationError("λ 分量须为数值。")
        for key in editable:
            base.pop(key, None)
        for axis in row:
            base[f"{axis}-lambdas"] = " ".join(str(state[axis]) for state in override)
    if any(key.endswith("-lambdas") and key not in editable and value.strip() for key, value in base.items()):
        raise ValidationError("当前路径不支持温度或质量变化。")
    axes = tuple(axis for axis in AXES if base.get(f"{axis}-lambdas", "").strip())
    if not axes:
        raise ValidationError("请填写 λ 状态表，或在 MDP 提供 λ 序列。")
    try:
        columns = [[float(value) for value in base[f"{axis}-lambdas"].split()] for axis in axes]
    except ValueError as exc:
        raise ValidationError("λ 状态必须是有限数值。") from exc
    if len({len(column) for column in columns}) != 1 or not 2 <= len(columns[0]) <= 64:
        raise ValidationError("所有 λ 分量需使用相同的状态数（2–64）。")
    if any(column[0] != 0.0 or column[-1] != 1.0 or any(not math.isfinite(v) or not 0 <= v <= 1 for v in column)
           for column in columns):
        raise ValidationError("每个显式 λ 分量须从 0 到 1，全部状态均在 [0,1] 内。")
    if any(right < left for column in columns for left, right in zip(column, column[1:])):
        raise ValidationError("当前搭建器要求每个 λ 分量单调递增或保持不变。")
    states = tuple(zip(*columns))
    if len(set(states)) != len(states) or any(any(
        all(abs(left - right) <= 2*TOL for left, right in zip(a, b))
        for b in states[i+1:]
    ) for i, a in enumerate(states)):
        raise ValidationError("λ 状态必须唯一，且状态标签需能从 GROMACS 四位小数输出中区分。")
    return LambdaPath(axes, states)


def parse_dhdl(path, protocol, own, temperature):
    legends = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        match = re.fullmatch(r'\s*@\s+s(\d+)\s+legend\s+"(.*)"\s*', line)
        if match:
            legends[int(match[1])] = match[2]
    derivative, differences = {}, {}
    for i, legend in legends.items():
        axis = re.search(r"\b(fep|coul|vdw|bonded|restraint)-lambda\s*=\s*(\S+)$", legend)
        if axis and "dh/d" in legend.casefold() and axis[1] in protocol.axes:
            expected = protocol.states[own][protocol.axes.index(axis[1])]
            if axis[1] in derivative or abs(float(axis[2]) - expected) > TOL:
                raise ValidationError("DHDL 导数列的分量或当前 λ 状态与协议不匹配。")
            derivative[axis[1]] = i+1
        target = re.search(r"\bto\s+(\([^()]+\)|[0-9.]+)$", legend)
        if target:
            vector = tuple(float(value) for value in target[1].strip("()").split(","))
            candidates = [index for index, state in enumerate(protocol.states)
                          if len(vector) == len(state) and all(abs(a-b) <= TOL for a, b in zip(vector, state))]
            if len(candidates) != 1 or candidates[0] in differences:
                raise ValidationError("DHDL 外来 λ 不能唯一映射到预期状态。")
            differences[candidates[0]] = i+1
    if (set(derivative) != set(protocol.axes) or set(differences) != set(range(len(protocol.states)))
            or set(legends) != set(range(len(legends))) or len(legends) != len(derivative) + len(differences)):
        raise ValidationError(f"未验证 DHDL 数值列。发现 {list(legends.values())}")
    rt = R * temperature
    for row in numeric_xvg(path, columns=len(legends) + 1):
        energies = [row[differences[i]] / rt for i in range(len(protocol.states))]
        if abs(energies[own]) > 1e-6:
            raise ValidationError("DHDL 当前状态的 ΔH 必须为零。")
        yield row[0], tuple(row[derivative[axis]] for axis in protocol.axes), energies


def _check_perturbed_atoms(topology, protocol):
    """Disallow mass-changing scalar fallback and altered explicit constraints."""
    section = ""
    for raw in topology.read_text(encoding="utf-8-sig").splitlines():
        line = raw.split(";", 1)[0].strip()
        header = re.fullmatch(r"\[\s*(.*?)\s*\]", line)
        if header:
            section = header[1].lower()
        elif line and not line.startswith("#"):
            columns = line.split()
            if section == "atoms" and "fep" in protocol.axes and len(columns) > 8:
                if len(columns) >= 11:
                    a, b = float(columns[7]), float(columns[10])
                    if not (math.isfinite(a) and math.isfinite(b) and abs(a-b) <= 1e-10):
                        raise ValidationError("当前炼金工作流不支持 A/B 原子质量变化。")
                elif columns[1] != columns[8]:
                    raise ValidationError("标量 FEP 的变换原子须显式声明相等的 A/B 质量。")
            if section == "constraints" and len(columns) >= 5:
                if float(columns[3]) != float(columns[4]):
                    raise ValidationError("原生炼金工作流不接受改变约束距离的路径。")

def prepare_fep(inputs, params, *, exchange=False):
    base, dt = validate_dynamics_mdp(inputs["mdp"], inputs["topology"], alchemical=True)
    protocol = lambda_path(base, params["lambda_schedule"])
    _check_perturbed_atoms(inputs["topology"], protocol)
    if params["stride"] > params["steps"]:
        raise ValidationError("FEP 输出间隔不能超过采样步数。")
    integrator = base["integrator"].casefold()
    if (integrator not in ({"md"} if exchange else {"md", "sd"})
            or base.get("pcoupl", "no").casefold() != "no"
            or (integrator == "md" and base.get("tcoupl", "").casefold() not in {"v-rescale", "nose-hoover"})
            or set(base.get("annealing", "no").casefold().split()) != {"no"}):
        raise ValidationError("当前炼金工作流需要明确定义的恒温定容系综。副本交换使用 md 积分器。")
    # Kinetic terms would need separate mass and momentum accounting.
    if base.get("mass-lambdas", "").strip() or base.get("temperature-lambdas", "").strip():
        raise ValidationError("仅支持等温等质量炼金路径。")
    if params["sc_alpha"] >= 0:
        base["sc-alpha"] = params["sc_alpha"]
    if params["sc_sigma_nm"] > 0:
        base["sc-sigma"] = params["sc_sigma_nm"]
    if params["sc_power"] != "mdp":
        base["sc-power"] = params["sc_power"]
    temperature = params["temperature_K"]
    stride = params["stride"]
    groups = base.get("tc-grps", "System").split()
    if not groups:
        raise ValidationError("请在 MDP 指定有效温控分组。")
    base.update({
        "free-energy": "yes", "init-lambda": -1, "delta-lambda": 0, "calc-lambda-neighbors": -1,
        "dhdl-derivatives": "yes", "separate-dhdl-file": "yes", "dhdl-print-energy": "no",
        "nstdhdl": stride, "nstcalcenergy": math.gcd(stride, params["exchange_steps"]) if exchange else stride,
        "nstenergy": stride, "ref-t": " ".join([str(temperature)] * len(groups)), "gen-temp": temperature,
        "gen-vel": "yes", "continuation": "no", "nsteps": params["steps"], "tinit": 0, "init-step": 0,
        "nstxout-compressed": stride, "compressed-x-grps": "",
    })
    return base, dt, protocol


def lambda_decks(base, protocol, seed):
    n = len(protocol.states)
    seeds = Random(seed).sample(range(1, 2**31), 2 * n)
    return [{**base, "init-lambda-state": i, "gen-seed": seeds[2*i], "ld-seed": seeds[2*i+1]}
            for i in range(n)]


def export_observations(paths, protocol, params, folder):
    matrix, derivatives = folder / "energy-matrix.csv", folder / "lambda-derivatives.csv"
    any_nontrivial = False
    with matrix.open("w", encoding="ascii", newline="") as energy_file, derivatives.open(
        "w", encoding="ascii", newline=""
    ) as derivative_file:
        energies, dhdl = csv.writer(energy_file), csv.writer(derivative_file)
        energies.writerow(["state", "time_ps", *(f"u_{i}_kT" for i in range(len(protocol.states)))])
        if protocol.scalar:
            dhdl.writerow(["lambda", "time_ps", "dhdl_kj_mol"])
        else:
            dhdl.writerow(["state", "time_ps", *(f"lambda_{axis}" for axis in protocol.axes),
                           *(f"dhdl_{axis}_kj_mol" for axis in protocol.axes)])
        for i, path in enumerate(paths):
            state = protocol.states[i]
            for time, derivative, values in parse_dhdl(path, protocol, i, params["temperature_K"]):
                any_nontrivial |= any(abs(value) > 1e-8 for value in (*derivative, *values))
                energies.writerow([i, time, *values])
                dhdl.writerow([state[0], time, derivative[0]] if protocol.scalar else [i, time, *state, *derivative])
    if not any_nontrivial and not params["allow_zero_transform"]:
        raise ValidationError("所有 DHDL 和状态能量差均为零，请检查 A/B 拓扑或声明恒等变换。")
    return {"energy_matrix": matrix, "lambda_derivatives": derivatives}


def run_fep(_method, inputs, params, folder: Path, gmx, command):
    base, dt, protocol = prepare_fep(inputs, params)
    files, paths = {}, []
    for i, settings in enumerate(lambda_decks(base, protocol, params["seed"])):
        prefix = f"lambda-{i:03d}"
        directory = folder / prefix
        path = directory / "dhdl.xvg"
        outputs = run_native_stage(directory, "fep", gmx, command, params,
                                   settings=settings, gro=inputs["structure"], top=inputs["topology"],
                                   ndx=inputs["index"], native_pull=False, extra_files={"dhdl": path},
                                   mdrun_args=("-dhdl", path.name))
        paths.append(path)
        files.update({f"{prefix}/{role}": output for role, output in outputs.items()})
    files.update(export_observations(paths, protocol, params, folder))
    return files, {**protocol.metadata(), "temperature_K": params["temperature_K"],
                   "time_step_ps": dt, "time_semantics": "independent_lambda_samplings", "energy_difference_unit": "kT"}
