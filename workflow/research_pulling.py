"""Native GROMACS distance pulling and independent harmonic umbrella windows."""

from __future__ import annotations

import csv
import math
import re
from random import Random
from pathlib import Path

from analysis.provenance import hash_file_sha256

from .errors import ValidationError
from .research_methods import DataType
from .research_tasks import read_bundle
from .state_machine.store import _write_text_atomic
from .system_builder import read_index_atom_groups


def numeric_xvg(path: Path, *, columns: int | None = None) -> list[tuple[float, ...]]:
    rows = []
    width = columns
    for number, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.strip()
        if not line or line[0] in "#@":
            continue
        try:
            values = tuple(float(value) for value in line.split())
        except ValueError as exc:
            raise ValidationError(f"{path.name} 第 {number} 行不是单一有限数值表。") from exc
        width = len(values) if width is None else width
        if len(values) != width or not all(math.isfinite(value) for value in values):
            raise ValidationError(f"{path.name} 第 {number} 行的数值列缺失或非有限。")
        if rows and values[0] <= rows[-1][0]:
            raise ValidationError(f"{path.name} 的第一列必须严格递增。")
        rows.append(values)
    if len(rows) < 2:
        raise ValidationError(f"{path.name} 至少需要两个有效数据点。")
    return rows


def read_mdp(path: Path) -> dict[str, str]:
    settings = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.split(";", 1)[0].strip()
        if not line:
            continue
        key, sep, value = line.partition("=")
        normalized = key.strip().casefold().replace("_", "-")
        if not sep or not normalized or normalized in settings:
            raise ValidationError(f"{path.name} 包含无法解析或重复的 MDP 键 {key!r}。")
        settings[normalized] = value.strip()
    return settings


def validate_dynamics_mdp(mdp: Path, topology: Path, *, alchemical=False) -> tuple[dict[str, str], float]:
    base = read_mdp(mdp)
    if base.get("integrator", "").casefold() not in {"md", "sd", "md-vv", "md-vv-avek"}:
        raise ValidationError("基础 MDP 需要显式指定受支持的动力学 integrator。")
    excluded = ["pull", "awh", "rotation", "simulated-tempering", "expanded", "adress", "colvars-active"]
    if not alchemical:
        excluded.append("free-energy")
    for key in excluded:
        if base.get(key, "no").casefold() != "no":
            raise ValidationError(f"基础 MDP 已开启 {key}，请提供无额外偏置的参数。")
    if base.get("include", "").strip() or re.search(
        r"(?im)^\s*#\s*include\b", topology.read_text(encoding="utf-8-sig"),
    ):
        raise ValidationError("请使用已展开的 GROMACS TOP（grompp -pp），便于固定力场和拓扑来源。")
    try:
        dt = float(base["dt"])
    except (KeyError, ValueError) as exc:
        raise ValidationError("基础 MDP 需要指定 dt（ps）。") from exc
    if not math.isfinite(dt) or dt <= 0.0:
        raise ValidationError("基础 MDP 的 dt 必须为有限正数。")
    return base, dt


def _pull_base(inputs, params):
    base, dt = validate_dynamics_mdp(inputs["mdp"], inputs["topology"])
    groups = read_index_atom_groups(inputs["index"])
    ref = params["reference_group"]
    mobile = params["mobile_group"]
    for group, anchor in ((ref, params["reference_pbcatom"]), (mobile, params["mobile_pbcatom"])):
        if not re.fullmatch(r"[A-Za-z0-9_+.-]+", group) or not groups.get(group):
            raise ValidationError(f"NDX 缺少非空原子组 {group!r}，或原子组名包含不受支持的字符。")
        members = groups[group]
        if min(members) <= 0 or len(set(members)) != len(members) or (anchor and anchor not in members):
            raise ValidationError(f"{group} 的成员或 PBC 锚点无效。")
    if set(groups[ref]) & set(groups[mobile]):
        raise ValidationError("拉伸的参考组和移动组不能共享原子。")
    return {key: value for key, value in base.items() if not key.startswith("pull-")}, dt


def pull_settings(base, params, *, center: float, rate: float, steps: int, k: float, restart: bool) -> dict:
    values = {**base, "nsteps": steps, "init-step": 0, "tinit": 0,
              "pull": "yes", "pull-ngroups": 2, "pull-ncoords": 1,
              "pull-group1-name": params["reference_group"], "pull-group2-name": params["mobile_group"],
              "pull-group1-pbcatom": params["reference_pbcatom"],
              "pull-group2-pbcatom": params["mobile_pbcatom"],
              "pull-coord1-type": "umbrella", "pull-coord1-geometry": "distance",
              "pull-coord1-groups": "1 2", "pull-coord1-dim": "Y Y Y",
              "pull-coord1-start": "yes" if rate else "no", "pull-coord1-init": center,
              "pull-coord1-rate": rate, "pull-coord1-k": k,
              "pull-nstxout": params["stride"], "pull-nstfout": params["stride"],
              "pull-print-com": "no", "pull-print-ref-value": "no", "pull-print-components": "no",
              "nstxout-compressed": params["stride"], "compressed-x-grps": ""}
    if restart:
        values.update({"continuation": "yes", "gen-vel": "no"})
    return values


def write_mdp(mdp, settings):
    mdp_text = "".join(f"{key} = {value}\n" for key, value in settings.items())
    if not mdp.is_file() or mdp.read_text(encoding="utf-8") != mdp_text:
        _write_text_atomic(mdp, mdp_text)


def run_native_stage(directory, name, gmx, command, params, *, settings, gro, top, ndx,
                     checkpoint=None, plumed=None, extra_files=None, resume=True, tmpi=True,
                     native_pull=True, mdrun_args=(), plumed_inputs=(), engine_env=None, before_mdrun=None):
    directory.mkdir(parents=True, exist_ok=True)
    mdp = directory / f"{name}.mdp"
    tpr, processed = (directory / f"{name}.{suffix}" for suffix in ("tpr", "processed.mdp"))
    write_mdp(mdp, settings)
    required = [mdp, gro, top, ndx]
    argv = [gmx, "grompp", "-f", str(mdp), "-c", str(gro), "-r", str(gro), "-p", str(top), "-n", str(ndx),
            "-po", str(processed), "-o", str(tpr)]
    if checkpoint is not None:
        argv.extend(["-t", str(checkpoint)])
        required.append(checkpoint)
    command(argv, cwd=directory, required_inputs=required, expected_outputs=[tpr, processed])
    files = {key: directory / f"{name}.{ext}" for key, ext in (
        ("structure", "gro"), ("trajectory", "xtc"), ("checkpoint", "cpt"), ("log", "log"), ("energy", "edr"),
    )}
    argv = [gmx, "mdrun", "-s", str(tpr), "-deffnm", name,
            "-ntomp", str(params["threads"]), "-nb", "gpu" if params["gpu"] else "cpu",
            "-pme", "cpu", "-bonded", "cpu", "-update", "cpu", "-cpt", str(params["checkpoint_minutes"])]
    required = [tpr]
    if tmpi:
        argv.extend(["-ntmpi", "1"])
    if resume:
        argv.extend(["-cpi", files["checkpoint"].name])
    if plumed is None and native_pull:
        files.update({"pullx": directory / f"{name}-pullx.xvg", "pullf": directory / f"{name}-pullf.xvg"})
        argv.extend(["-px", files["pullx"].name, "-pf", files["pullf"].name])
    elif plumed is not None:
        argv.extend(["-plumed", plumed.name])
        required.extend((plumed, *plumed_inputs))
    files.update(extra_files or {})
    argv.extend(mdrun_args)
    if before_mdrun is not None:
        before_mdrun()
    command(argv, cwd=directory, required_inputs=required, checkpoint_paths=[files["checkpoint"]],
            expected_outputs=list(files.values()), env=engine_env)
    files.update({"tpr": tpr, "mdp": mdp, "effective_mdp": processed})
    return files


def _work(files, out: Path, rate: float) -> None:
    times = numeric_xvg(files["pullx"], columns=2)
    forces = numeric_xvg(files["pullf"], columns=2)
    if [row[0] for row in times] != [row[0] for row in forces]:
        raise ValidationError("拉伸坐标与力的时间网格不匹配。")
    with out.open("w", newline="", encoding="utf-8") as handle:
        table = csv.writer(handle)
        table.writerow(["time_ps", "distance_nm", "pull_force_kj_mol_nm", "protocol_work_kj_mol"])
        accumulated = 0.0
        for i, ((time, distance), (_, force)) in enumerate(zip(times, forces)):
            if i:
                last_time, last_force = forces[i - 1]
                accumulated += 0.5 * (last_force + force) * (time - last_time) * rate
            table.writerow([time, distance, force, accumulated])


def run_pulling(method, inputs, params, folder, gmx, command):
    base, dt = _pull_base(inputs, params)
    source_md = {"top": inputs["topology"], "ndx": inputs["index"]}
    if method == "smd":
        rate = params["rate_nm_ps"]
        if rate == 0 or params["stride"] > params["steps"]:
            raise ValidationError("SMD 需要非零速率，输出间隔须小于或等于总步数。")
        settings = pull_settings(base, params, center=params["offset_nm"], rate=rate,
                                 steps=params["steps"], k=params["force_constant"], restart=False)
        files = run_native_stage(folder, "pull", gmx, command, params, settings=settings,
                           gro=inputs["structure"], **source_md)
        files["work"] = folder / "work.csv"
        _work(files, files["work"], rate)
        return files, {
            "time_semantics": "driven_nonequilibrium", "interpretation": "Protocol work is not an equilibrium PMF.",
            "time_step_ps": dt,
            "topology_sha256": hash_file_sha256(inputs["topology"]),
            "index_sha256": hash_file_sha256(inputs["index"]),
        }

    chosen_times = set()
    coords = []
    if "path" in inputs:
        bundle, path_files = read_bundle(inputs["path"], DataType.SMD)
        provenance = bundle.get("metadata", {})
        if (provenance.get("topology_sha256") != hash_file_sha256(inputs["topology"])
                or provenance.get("index_sha256") != hash_file_sha256(inputs["index"])
                or any(provenance.get("parameters", {}).get(key) != params[key] for key in (
                    "reference_group", "mobile_group", "reference_pbcatom", "mobile_pbcatom",
                ))):
            raise ValidationError("SMD 路径的拓扑、索引或拉伸坐标定义与窗口不一致。")
        coords = numeric_xvg(path_files["pullx"], columns=2)
    outputs = {}
    rows = []
    rng = Random(params["seed"])
    seeds = iter(rng.sample(range(1, 2**31), 3 * len(params["windows"])))
    for i, window in enumerate(params["windows"], 1):
        prefix = f"window-{i:03d}"
        directory = folder / prefix
        directory.mkdir(exist_ok=True)
        equil_base = {**base, "gen-seed": next(seeds), "ld-seed": next(seeds)}
        sample_base = {**equil_base, "ld-seed": next(seeds)}
        center = window["center_nm"]
        coordinate = window.get("structure")
        if coordinate is None:
            time, value = min(coords, key=lambda pair: abs(pair[1] - center))
            if abs(value - center) > params["selection_tolerance_nm"] or time in chosen_times:
                raise ValidationError(f"{prefix} 找不到容差内的独立 SMD 帧。请调整窗口中心或导入构象。")
            chosen_times.add(time)
            gro = directory / "seed.gro"
            command([gmx, "trjconv", "-s", str(path_files["tpr"]), "-f", str(path_files["trajectory"]),
                     "-dump", str(time), "-o", str(gro)], cwd=directory, stdin="0\n",
                    required_inputs=[path_files["tpr"], path_files["trajectory"]], expected_outputs=[gro])
            outputs[f"{prefix}/seed"] = gro
        else:
            gro = Path(coordinate)
        if params["stride"] > window["steps"]:
            raise ValidationError(f"{prefix} 输出间隔不能超过采样步数。")
        checkpoint = None
        if window["equilibration_steps"]:
            equil = pull_settings(equil_base, params, center=center, rate=0, steps=window["equilibration_steps"],
                                  k=window["force_constant"], restart=False)
            equilibrated = run_native_stage(directory, "equil", gmx, command, params, settings=equil,
                                      gro=gro, **source_md)
            gro, checkpoint = equilibrated["structure"], equilibrated["checkpoint"]
            outputs.update({f"{prefix}/equil/{key}": value for key, value in equilibrated.items() if value.is_file()})
        settings = pull_settings(sample_base, params, center=center, rate=0, steps=window["steps"],
                                 k=window["force_constant"], restart=checkpoint is not None)
        files = run_native_stage(directory, "sample", gmx, command, params, settings=settings,
                           gro=gro, checkpoint=checkpoint, **source_md)
        numeric_xvg(files["pullx"], columns=2)
        outputs.update({f"{prefix}/{role}": file for role, file in files.items()})
        rows.append({"center_nm": center, "tpr": f"{prefix}/tpr", "pullx": f"{prefix}/pullx",
                     "source_time_ps": time if coordinate is None else None})
    return outputs, {"windows": rows, "time_step_ps": dt, "time_semantics": "static_harmonic_windows",
                     "interpretation": "Verify equilibrium, overlap and uncertainty before interpreting a PMF."}
