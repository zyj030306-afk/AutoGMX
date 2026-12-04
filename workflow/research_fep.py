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


def resolve_fep_topology(inputs):
    if "hybrid" not in inputs:
        return inputs
    from .research_methods import DataType
    from .research_tasks import read_bundle

    bundle, files = read_bundle(inputs["hybrid"], DataType.ALCHEMICAL_TOPOLOGY)
    method = bundle["metadata"].get("method")
    if method not in {"hybrid_topology", "terminal_topology"} or "topology" not in files:
        raise ValidationError("请选择已登记且通过校验的 A/B 拓扑。")
    if method == "terminal_topology":
        if not {"structure", "index"} <= files.keys() or {"structure", "index"} & inputs.keys():
            raise ValidationError("末端原子炼金拓扑与其生成的联合 GRO、NDX 须一起使用。请留空单独的坐标和索引输入。")
        return {**inputs, **{key: files[key] for key in ("topology", "structure", "index")}, "terminal_hybrid": True}
    if not {"structure", "index"} <= inputs.keys():
        raise ValidationError("固定骨架 A/B 拓扑需要端态 A 顺序的结构和索引文件。")
    return {**inputs, "topology": files["topology"]}


def _decoupling_settings(topology, params):
    from .research_hybrid_topology import _ligand_block, _one_block, _read_blocks

    blocks = _read_blocks(topology)
    molecule = params["decouple_molecule"]
    region = _ligand_block(blocks, molecule)
    if any(len(row) > 8 for section, rows in blocks if section == "atoms" for row in rows):
        raise ValidationError("自动去耦合需要常规单端态 TOP，不可与已存在的 A/B 原子变换混用。")
    atoms = _one_block(blocks[region], "atoms")
    try:
        charges = [float(row[6]) for row in atoms]
        if not all(map(math.isfinite, charges)):
            raise ValueError("non-finite charge")
    except (IndexError, ValueError) as exc:
        raise ValidationError("配体每个原子须具有显式有限电荷。") from exc
    total = math.fsum(charges)
    if abs(total) > 1e-6 and not params["allow_charge_change"]:
        raise ValidationError("去耦合会改变模拟盒净电荷。请核对并记录适用的电荷修正后再运行。")
    return {"couple-moltype": molecule, "couple-lambda0": "vdw-q", "couple-lambda1": "none", "couple-intramol": "no"}, total


def prepare_fep(inputs, params, *, exchange=False, coupling=None):
    base, dt = validate_dynamics_mdp(inputs["mdp"], inputs["topology"], alchemical=True)
    schedule = params["lambda_schedule"]
    terminal = inputs.get("terminal_hybrid", False)
    if terminal and not schedule and not any(base.get(f"{axis}-lambdas", "").strip() for axis in AXES):
        schedule = [{"vdw": fraction} for fraction in (0, .25, .5, .75, 1)]
    if coupling and not schedule:
        schedule = [{"coul": c, "vdw": v} for c, v in ((0, 0), (.5, 0), (1, 0), (1, .2), (1, .4), (1, .6), (1, .8), (1, 1))]
    protocol = lambda_path(base, schedule)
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
    if terminal:
        try:
            alpha = float(base.setdefault("sc-alpha", .5))
        except ValueError as exc:
            raise ValidationError("末端原子转换需要正的软核 α。") from exc
        if not math.isfinite(alpha) or alpha <= 0 or protocol.axes not in {("fep",), ("vdw",)}:
            raise ValidationError("末端原子转换须使用正的软核 α，以及仅含 vdw 或 fep 的完整 λ 路径。")
        if base.get("constraints", "none").casefold() != "none" or base.get("define", "").strip():
            raise ValidationError("末端炼金拓扑需关闭 MDP 自动键约束并使用无宏的拓扑。")
    if coupling:
        if protocol.axes != ("coul", "vdw") or any(c != 1 and v > 0 for c, v in protocol.states):
            raise ValidationError("自动去耦合需要先完成 coul 再启动 vdw 的分阶段 λ 表。")
        try:
            alpha = float(base.get("sc-alpha", "0"))
        except ValueError as exc:
            raise ValidationError("软核 α 须为有限正数。") from exc
        if not math.isfinite(alpha) or alpha <= 0:
            raise ValidationError("自动去耦合需要正的 VdW 软核 α。")
        base.update(coupling)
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


def run_fep(method, inputs, params, folder: Path, gmx, command):
    inputs = resolve_fep_topology(inputs)
    coupling, details = None, {}
    if "boresch" in inputs:
        from .research_methods import DataType
        from .research_tasks import read_bundle

        restraint, files = read_bundle(inputs["boresch"], DataType.BORESCH_TOPOLOGY)
        geometry = restraint["metadata"]
        if method == "abfe_decouple" and params["decouple_molecule"] != geometry["ligand_molecule"]:
            raise ValidationError("Boresch 约束所绑定的配体与去耦合配体不同。")
        attach = method == "fep_sampling"
        inputs = {**inputs, "topology": files["attach_topology" if attach else "restrained_topology"]}
        if attach and not params["lambda_schedule"]:
            params = {**params, "lambda_schedule": [{"fep": value} for value in (0, .25, .5, .75, 1)]}
        details["boresch_restraints"] = {key: geometry[key] for key in
                                        ("distance_nm", "angle_1_deg", "angle_2_deg", "torsions_deg", "force_constants")}
    if method == "abfe_decouple":
        coupling, net_removed = _decoupling_settings(inputs["topology"], params)
        details.update({"decoupled_molecule": params["decouple_molecule"], "intramolecular_interactions_retained": True,
                        "net_charge_change_e": -net_removed, "decoupling_backend": "gromacs_couple_moltype"})
    base, dt, protocol = prepare_fep(inputs, params, coupling=coupling)
    if "boresch" in inputs and method == "fep_sampling" and not protocol.scalar:
        raise ValidationError("附加 Boresch 约束分支需要标量 fep λ 序列。")
    probe = command([gmx, "--version"], timeout=30, echo_output=False)
    thread_mpi = re.search(r"(?mi)^\s*MPI\s+library:\s*thread_mpi\b", probe.stdout + "\n" + probe.stderr) is not None
    files, paths = {}, []
    for i, settings in enumerate(lambda_decks(base, protocol, params["seed"])):
        prefix = f"lambda-{i:03d}"
        directory = folder / prefix
        path = directory / "dhdl.xvg"
        outputs = run_native_stage(directory, "fep", gmx, command, params,
                                   settings=settings, gro=inputs["structure"], top=inputs["topology"],
                                   ndx=inputs["index"], native_pull=False, tmpi=thread_mpi, extra_files={"dhdl": path},
                                   mdrun_args=("-dhdl", path.name))
        paths.append(path)
        files.update({f"{prefix}/{role}": output for role, output in outputs.items()})
    files.update(export_observations(paths, protocol, params, folder))
    return files, {**protocol.metadata(), "temperature_K": params["temperature_K"],
                   "time_step_ps": dt, "time_semantics": "independent_lambda_samplings", "energy_difference_unit": "kT",
                   **details}
