"""Equilibrium umbrella windows along a fixed PLUMED path coordinate."""

import math
import re
from pathlib import Path
from random import Random
from shutil import copyfile

from .errors import ValidationError
from .research_path_metad import prepare_path_reference
from .research_plumed import _check_thermostat, _plumed_kernel, _plumed_table
from .research_pulling import numeric_xvg, run_native_stage, validate_dynamics_mdp


def read_path_umbrella_colvar(path, center, kappa):
    fields, _ = _plumed_table(path)
    if fields != ["time", "path.sss", "path.zzz", "bias.bias"]:
        raise ValidationError("路径窗口的 COLVAR 缺少原生路径坐标或约束能量。")
    rows = numeric_xvg(path, columns=len(fields))
    for _, progress, _, bias in rows:
        predicted = 0.5 * kappa * (progress - center)**2
        # PRINT uses a truncated decimal representation of both columns.
        if abs(bias - predicted) > 5e-6 + kappa * (abs(progress - center) + 1e-6) * 1e-6:
            raise ValidationError("原生 COLVAR 约束能量与声明的路径伞形势不一致。")
    return rows


def run_path_umbrella(_method, inputs, params, folder, gmx, command):
    definition, reference, milestones = prepare_path_reference(inputs, params, folder)
    centers = params["centers_s"]
    if (not 2 <= len(centers) <= 64
            or any(type(center) not in (int, float) or not 1 <= center <= milestones for center in centers)
            or any(right <= left for left, right in zip(centers, centers[1:]))):
        raise ValidationError("请按升序输入 2–64 个不重复的路径窗口中心 s，范围为 1 至里程碑总数。")
    steps = params["steps"]
    if max(params["stride"], 2 * params["colvar_stride"]) > steps:
        raise ValidationError("窗口步数须允许输出轨迹和多个 COLVAR 数据点。")
    base, dt = validate_dynamics_mdp(inputs["mdp"], inputs["topology"])
    _check_thermostat(base, params["temperature_K"])
    if (base.get("pcoupl", "no").casefold() != "no" or base.get("define", "").strip()
            or any(key.startswith("electric-field-") and value.strip() for key, value in base.items())):
        raise ValidationError("路径伞形窗口需要无额外偏置的恒温定容体系。")
    version = command([gmx, "--version"], timeout=30, echo_output=False)
    engine = version.stdout + "\n" + version.stderr
    environment = _plumed_kernel(inputs, engine)
    kernel = [Path(environment["PLUMED_KERNEL"])] if environment else []
    tmpi = re.search(r"(?mi)^\s*MPI\s+library:\s*thread_mpi\b", engine) is not None
    seeds = Random(params["seed"]).sample(range(1, 2**31), 2 * len(centers))
    kappa = params["force_constant"]
    files = {"path_reference": reference}
    windows = []
    for i, center in enumerate(centers):
        prefix = f"window-{i:03d}"
        directory = folder / prefix
        directory.mkdir()
        local_reference = directory / reference.name
        copyfile(reference, local_reference)
        plumed, colvar = directory / "plumed.dat", directory / "COLVAR"
        plumed.write_text(definition + f"bias: RESTRAINT ARG=path.sss AT={center} KAPPA={kappa}\n"
                          f"PRINT ARG=path.sss,path.zzz,bias.bias STRIDE={params['colvar_stride']} FILE=COLVAR\n",
                          encoding="ascii")
        settings = {**base, "nsteps": steps, "init-step": 0, "tinit": 0, "continuation": "no", "gen-vel": "yes",
                    "gen-temp": params["temperature_K"], "gen-seed": seeds[2*i], "ld-seed": seeds[2*i+1],
                    "nstxout-compressed": params["stride"], "compressed-x-grps": ""}
        outputs = run_native_stage(directory, "path-us", gmx, command, params, settings=settings,
                                   gro=inputs["structure"], top=inputs["topology"], ndx=inputs["index"],
                                   plumed=plumed, extra_files={"colvar": colvar}, resume=False, tmpi=tmpi,
                                   plumed_inputs=[local_reference, *kernel], engine_env=environment)
        rows = read_path_umbrella_colvar(colvar, center, kappa)
        if len(rows) != steps // params["colvar_stride"] + 1 or not math.isclose(
            rows[-1][0], (steps // params["colvar_stride"]) * params["colvar_stride"] * dt, abs_tol=5e-6,
        ):
            raise ValidationError("路径窗口的原生 COLVAR 帧数或末帧时间与计划不符。")
        files.update({f"{prefix}/{role}": path for role, path in {**outputs, "plumed_input": plumed}.items()})
        windows.append({"center_s": center, "kappa_kj_mol": kappa, "colvar_role": f"{prefix}/colvar", "frames": len(rows)})
    return files, {"windows": windows, "temperature_K": params["temperature_K"], "time_step_ps": dt,
                   "path_milestones": milestones, "bias_model": "harmonic_path_progress",
                   "walls_applied": False, "time_semantics": "static_harmonic_windows"}
