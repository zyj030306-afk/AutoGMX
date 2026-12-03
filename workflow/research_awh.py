"""Native GROMACS distance AWH sampling and independent EDR extraction."""

from __future__ import annotations

import re
from pathlib import Path

from .errors import ValidationError
from .research_methods import DataType
from .research_pulling import _pull_base, numeric_xvg, pull_settings, run_native_stage
from .research_tasks import read_bundle


def run_awh(_method, inputs, params, folder, gmx, command):
    base, dt = _pull_base(inputs, params)
    start, stop = params["range_min_nm"], params["range_max_nm"]
    sampling = params["sample_stride"]
    nstout = params["bias_output_stride"]
    if stop <= start or nstout > params["steps"] or params["stride"] > params["steps"]:
        raise ValidationError("AWH 需要递增的距离区间，输出间隔不得超过总步数。")
    if nstout % (sampling * params["samples_per_update"]):
        raise ValidationError("AWH 输出间隔必须是采样与更新周期乘积的整数倍。")
    if (base.get("integrator", "").casefold() != "sd"
            and base.get("tcoupl", "").casefold() not in {"v-rescale", "nose-hoover"}):
        raise ValidationError("AWH 需要明确的恒温动力学系综。")
    if set(base.get("annealing", "no").casefold().split()) != {"no"}:
        raise ValidationError("当前 AWH 距离采样仅支持恒温。")
    settings = pull_settings(base, params, center=0, rate=0, steps=params["steps"], k=0, restart=False)
    settings.update({
        "pull-coord1-type": "external-potential", "pull-coord1-potential-provider": "awh",
        "awh": "yes", "awh-nbias": 1, "awh-potential": "convolved", "awh-seed": params["seed"],
        "awh-nstout": nstout, "awh-nstsample": sampling, "awh-nsamples-update": params["samples_per_update"],
        "awh1-ndim": 1, "awh1-error-init": params["initial_error_kj_mol"],
        "awh1-dim1-coord-provider": "pull", "awh1-dim1-coord-index": 1,
        "awh1-dim1-start": start, "awh1-dim1-end": stop,
        "awh1-dim1-force-constant": params["force_constant"], "awh1-dim1-diffusion": params["diffusion_nm2_ps"],
    })
    files = run_native_stage(folder, "awh", gmx, command, params, settings=settings,
                             gro=inputs["structure"], top=inputs["topology"], ndx=inputs["index"])
    return files, {"reaction_coordinate": "distance_nm", "time_step_ps": dt, "range_nm": [start, stop],
                   "time_semantics": "adaptively_biased"}


def extract_awh(_method, inputs, params, folder: Path, gmx, command):
    bundle, sources = read_bundle(inputs["sampling"], DataType.AWH_RUN)
    if bundle["metadata"].get("reaction_coordinate") != "distance_nm":
        raise ValidationError("请提供 AutoGMX 一维距离 AWH 采样结果。")
    tpr, edr = sources["tpr"], sources["energy"]
    args = [gmx, "awh", "-f", str(edr), "-s", str(tpr), "-o", "awh-pmf.xvg",
            "-b", str(params["begin_ps"]), "-skip", str(params["skip"])]
    if params["end_ps"] != 1e20:
        if params["end_ps"] <= params["begin_ps"]:
            raise ValidationError("分析终点必须晚于起点。")
        args.extend(["-e", str(params["end_ps"])])
    command(args, cwd=folder, required_inputs=[edr, tpr])
    profiles = []
    for path in folder.glob("awh-pmf_t*.xvg"):
        match = re.fullmatch(r"awh-pmf_t([-0-9.eE+]+)\.xvg", path.name)
        if match:
            numeric_xvg(path, columns=2)
            profiles.append((float(match[1]), path))
    if not profiles:
        raise ValidationError("未提取到 AWH 自由能曲线，请检查 EDR 输出区间。")
    profiles.sort()
    last = profiles[-1][1]
    return {**{f"time_{i}": path for i, (_, path) in enumerate(profiles)}, "pmf": last}, {
        "estimator": "gmx_awh", "quantity": "relative_pmf", "unit": "kJ/mol",
        "profile_times_ps": [time for time, _ in profiles],
        "interpretation": "Adaptive PMF snapshots require independent convergence assessment.",
    }
