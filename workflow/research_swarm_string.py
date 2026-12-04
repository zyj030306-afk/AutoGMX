"""Finite-temperature string in two distance CVs using short unbiased swarms."""

import csv
import math
import re
from pathlib import Path
from random import Random

import numpy as np

from .errors import ValidationError
from .research_neb import _gro_image, _initial_band
from .research_plumed import _check_thermostat, _plumed_kernel, _plumed_table, resolve_atom_selection
from .research_pulling import numeric_xvg, run_native_stage, validate_dynamics_mdp
from .system_builder import read_index_atom_groups


def _trace(path, columns, duration):
    fields, _ = _plumed_table(path)
    if fields != ["time", "d1", "d2", *columns]:
        raise ValidationError("String 原生 COLVAR 的距离或偏置列与计划不符。")
    data = np.asarray(numeric_xvg(path, columns=len(fields)))
    if not math.isclose(data[0, 0], 0, abs_tol=1e-8) or not math.isclose(data[-1, 0], duration, abs_tol=1e-7):
        raise ValidationError("String 原生距离序列未覆盖完整的模拟区间。")
    return data


def run_swarm_string(_method, inputs, params, folder, gmx, command):
    if not params["geometry_reviewed"]:
        raise ValidationError("请核对路径锚点、CV 与构象的原子映射及连续周期像。")
    base, dt = validate_dynamics_mdp(inputs["mdp"], inputs["topology"])
    _check_thermostat(base, params["temperature_K"])
    if (base["integrator"].casefold() not in {"md", "sd"} or base.get("pcoupl", "no").casefold() != "no"
            or base.get("pbc", "xyz").casefold() != "xyz" or base.get("define", "").strip()
            or base.get("freezegrps", "").strip() or base.get("acc-grps", "").strip()
            or any(key.startswith("electric-field-") and value.strip() for key, value in base.items())
            or re.search(r"(?mi)^\s*\[\s*\w+_restraints?\s*\]", inputs["topology"].read_text(encoding="utf-8-sig"))):
        raise ValidationError("String 需要恒温定容、三维周期边界及无额外势的基础 MDP 和展开 TOP。")
    version = command([gmx, "--version"], timeout=30, echo_output=False)
    engine = version.stdout + "\n" + version.stderr
    environment = _plumed_kernel(inputs, engine)
    kernel = [Path(environment["PLUMED_KERNEL"])] if environment else []
    thread_mpi = re.search(r"(?mi)^\s*MPI\s+library:\s*thread_mpi\b", engine) is not None

    ids, _, box = _gro_image(inputs["structure"])
    groups = read_index_atom_groups(inputs["index"])
    pairs = params["distance_pairs"]
    if len(pairs) != 2 or any(not isinstance(pair, list) or len(pair) != 2 for pair in pairs):
        raise ValidationError("String 需要两个原子距离，例如 [[1,2],[1,4]]。")
    pairs = [resolve_atom_selection(pair, groups, len(ids)) for pair in pairs]
    if set(pairs[0]) == set(pairs[1]):
        raise ValidationError("String 的两个距离 CV 不能重复。")
    pbc = np.asarray(box)
    definition = "UNITS LENGTH=nm ENERGY=kj/mol TIME=ps\n" + "".join(
        f"d{i}: DISTANCE ATOMS={a},{b}\n" for i, (a, b) in enumerate(pairs, 1))

    def distances(path):
        actual, xyz, other_box = _gro_image(path)
        if actual != ids or other_box != box:
            raise ValidationError("有限温度 String 的各构象必须保持相同原子顺序与正交盒。")
        vectors = np.asarray([xyz[a-1] - xyz[b-1] for a, b in pairs])
        vectors -= np.round(vectors / pbc) * pbc
        return np.linalg.norm(vectors, axis=1)

    anchors = [inputs[key] for key in ("structure", "waypoint", "target") if key in inputs]
    references = np.asarray([distances(path) for path in anchors])
    count, swarms, maximum = (params[key] for key in ("images", "swarm_size", "iterations"))
    if (count-2) * swarms * maximum > 4096:
        raise ValidationError("单次 String 任务最多运行 4096 组受限和无偏轨迹。")
    phase_steps = {"restrained": params["equilibration_steps"], "unbiased": params["swarm_steps"]}
    random = Random(params["seed"])
    seeds = iter(random.sample(range(1, 2**31), 3*(count-2)*swarms*maximum))
    k = params["force_constant"]
    current = _initial_band(references, slice(None), count)
    initial = current.copy()
    candidates = list(zip(references, anchors, strict=True))
    output = folder / "string-path.csv"
    drift_table = folder / "swarm-drifts.csv"
    diagnostics = folder / "iterations.csv"
    artifacts = {"path": output, "drifts": drift_table, "iterations": diagnostics}

    def sample(directory, phase, gro, center, checkpoint=None):
        directory.mkdir(parents=True)
        steps = phase_steps[phase]
        plumed = directory / "plumed.dat"
        colvar = directory / "COLVAR"
        restrained = phase == "restrained"
        text = definition
        if restrained:
            text += f"bias: RESTRAINT ARG=d1,d2 AT={center[0]:.12g},{center[1]:.12g} KAPPA={k},{k}\n"
        fields = "d1,d2,bias.bias" if restrained else "d1,d2"
        text += f"PRINT ARG={fields} STRIDE={steps} FILE=COLVAR FMT=%.12g\n"
        plumed.write_text(text, encoding="ascii")
        settings = {**base, "nsteps": steps, "init-step": 0, "tinit": 0,
                    "gen-vel": "yes" if restrained else "no", "continuation": "no" if restrained else "yes",
                    "gen-temp": params["temperature_K"], "ld-seed": next(seeds),
                    "nstxout-compressed": steps, "compressed-x-grps": ""}
        if restrained:
            settings["gen-seed"] = next(seeds)
        files = run_native_stage(directory, phase, gmx, command, params, settings=settings, gro=gro,
                                 top=inputs["topology"], ndx=inputs["index"], checkpoint=checkpoint,
                                 plumed=plumed, extra_files={"colvar": colvar}, resume=False, tmpi=thread_mpi,
                                 plumed_inputs=kernel, engine_env=environment)
        relative = directory.relative_to(folder).as_posix()
        artifacts.update({f"{relative}/{role}": path for role, path in {**files, "plumed_input": plumed}.items()})
        data = _trace(colvar, ["bias.bias"] if restrained else [], steps*dt)
        if restrained and not np.allclose(data[:, 3], .5*k*np.square(data[:, 1:3]-center).sum(axis=1), rtol=1e-7, atol=1e-8):
            raise ValidationError("String 平衡分支的原生约束势与输入距离不一致。")
        return files, data[:, 1:3]

    stable = 0
    with drift_table.open("w", newline="", encoding="ascii") as drift_stream, diagnostics.open("w", newline="", encoding="ascii") as diagnostic_stream:
        drift_rows, diagnostic_rows = csv.writer(drift_stream), csv.writer(diagnostic_stream)
        drift_rows.writerow(["iteration", "image", "member", "target_d1_nm", "target_d2_nm", "start_d1_nm", "start_d2_nm",
                              "end_d1_nm", "end_d2_nm"])
        diagnostic_rows.writerow(["iteration", "max_node_shift_nm", "max_mean_drift_nm", "consecutive_below_tolerance"])
        for iteration in range(1, maximum+1):
            next_candidates = list(zip(references, anchors, strict=True))
            drifts = np.zeros_like(current)
            command.emit(f"String 迭代 {iteration}/{maximum}")
            for image, center in enumerate(current[1:-1], 1):
                source = min(candidates, key=lambda pair: np.linalg.norm(pair[0]-center))[1]
                observations = []
                for member in range(1, swarms+1):
                    command.runner.raise_if_cancelled()
                    cell = folder / f"iteration-{iteration:03d}" / f"image-{image:03d}" / f"swarm-{member:03d}"
                    relaxed, restraint_trace = sample(cell / "restrained", "restrained", source, center)
                    if np.linalg.norm(restraint_trace[-1]-center) > params["release_tolerance_nm"]:
                        raise ValidationError(f"图像 {image} 的受限平衡未到达释放容差，请延长平衡或调整初始路径。")
                    free, trace = sample(cell / "unbiased", "unbiased", relaxed["structure"], center, relaxed["checkpoint"])
                    if not np.allclose(trace[0], restraint_trace[-1], rtol=0, atol=1e-5):
                        raise ValidationError("无偏轨迹未从已核对的受限平衡终点释放。")
                    observations.append(trace[-1]-trace[0])
                    drift_rows.writerow((iteration, image, member, *center, *trace[0], *trace[-1]))
                    next_candidates.append((trace[-1], free["structure"]))
                drifts[image] = np.mean(observations, axis=0)
            proposed = current + params["relaxation_fraction"]*drifts
            if np.any(proposed <= 0):
                raise ValidationError("String 距离节点离开正值域，请降低节点松弛比例。")
            updated = _initial_band(proposed, slice(None), count)
            shift = float(np.linalg.norm(updated-current, axis=1).max())
            stable = stable + 1 if shift <= params["node_tolerance_nm"] else 0
            diagnostic_rows.writerow((iteration, shift, np.linalg.norm(drifts, axis=1).max(), stable))
            candidates, current = next_candidates, updated
            if stable >= params["stable_iterations"]:
                break
    with output.open("w", newline="", encoding="ascii") as stream:
        rows = csv.writer(stream)
        rows.writerow(["image", "initial_d1_nm", "initial_d2_nm", "final_d1_nm", "final_d2_nm"])
        rows.writerows((i, *start, *end) for i, (start, end) in enumerate(zip(initial, current)))
    return artifacts, {"path_method": "finite_temperature_string_with_unbiased_swarms", "distance_pairs": pairs,
        "temperature_K": params["temperature_K"], "iterations_run": iteration, "max_last_node_shift_nm": shift,
        "stop_reason": "node_shift_tolerance" if stable >= params["stable_iterations"] else "iteration_limit",
        "swarm_duration_ps": phase_steps["unbiased"]*dt, "coordinate_units": ["nm", "nm"],
        "time_semantics": "independent_short_trajectories_and_cv_path_nodes"}
