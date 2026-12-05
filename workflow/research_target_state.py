"""Compound TMD target observation and native PLUMED first-entry stopping."""

from collections import deque
import math
import re

from .errors import ValidationError
from .research_conformation import extract_trajectory_gro
from .research_plumed import _validate_cv_definition, cv_definition_lines, finite_number


def validate_target_conditions(conditions):
    if not 0 <= len(conditions) <= 8:
        raise ValidationError("最多支持 8 条目标条件。")
    for row in conditions:
        if not isinstance(row, dict) or not isinstance(row.get("kind"), str):
            raise ValidationError("目标条件需要 CV 类型以及下限、上限中的至少一项。")
        cv = {key: value for key, value in row.items() if key not in {"lower", "upper"}}
        kind = cv["kind"]
        if kind == "rmsd":
            if cv != {"kind": "rmsd"}:
                raise ValidationError("RMSD 条件使用 TMD 的对齐组、测量组与参考构象。")
        elif set(cv) - {"kind", "atoms", "groups", "r0_nm", "terms"}:
            raise ValidationError("目标观测 CV 只定义原子、组和配位距离，不包含偏置参数。")
        else:
            _validate_cv_definition({**cv, "sigma": 1.0})
        limits = {key: finite_number(row[key], "目标条件边界") for key in ("lower", "upper") if key in row}
        domain_min, domain_max = {
            "angle": (0.0, math.pi), "torsion": (-math.pi, math.pi), "linear": (-math.inf, math.inf),
        }.get(kind, (0.0, math.inf))
        if (not limits or any(not domain_min <= value <= domain_max for value in limits.values())
                or ("lower" in limits and "upper" in limits and limits["lower"] == limits["upper"])
                or (kind != "torsion" and limits.get("lower", -math.inf) > limits.get("upper", math.inf))):
            raise ValidationError("目标条件的边界须位于 CV 定义域，且存在有效区间。二面角可跨越 ±π。")


def validate_tmd_targets(params):
    conditions = params["target_conditions"]
    validate_target_conditions(conditions)
    if params["target_mode"] == "disabled":
        if conditions:
            raise ValidationError("已设置目标条件，请选择 observe 或 first。")
    elif not conditions or params["target_check_stride"] > params["steps"]:
        raise ValidationError("目标状态需要条件，检查间隔不能超过总步数。")
    if params["target_mode"] == "first" and params["target_rule"] != "first":
        raise ValidationError("原生提前停止使用首次命中；持续时间、连续采样、滑动占比或进入次数使用 observe。")


def _combine(arguments, logic):
    if logic == "and":
        return "*".join(arguments)
    return "1-" + "*".join(f"(1-{value})" for value in arguments)


def tmd_target_deck(params, groups, atom_count):
    validate_tmd_targets(params)
    lines, arguments, variables = [], [], []
    for index, row in enumerate(params["target_conditions"], 1):
        label = f"targetcv{index}"
        arg = "r" if row["kind"] == "rmsd" else label
        if arg != "r":
            lines.extend(cv_definition_lines(row, label, groups, atom_count))
        pieces = []
        if "lower" in row:
            pieces.append(f"step(x-({row['lower']!r}))")
        if "upper" in row:
            pieces.append(f"step(({row['upper']!r})-x)")
        logic = "or" if row.get("lower", -math.inf) > row.get("upper", math.inf) else "and"
        condition = f"targetcondition{index}"
        lines.append(f"{condition}: CUSTOM ARG={arg} FUNC={_combine(pieces, logic)} PERIODIC=NO")
        arguments.append(condition)
        variables.append(f"v{index}")
    lines.append(f"targetstate: CUSTOM ARG={','.join(arguments)} VAR={','.join(variables)} "
                 f"FUNC={_combine(variables, params['target_logic'])} PERIODIC=NO")
    stride = params["target_check_stride"]
    lines.append(f"PRINT ARG=targetstate STRIDE={stride} FILE=TARGET_TRACE FMT=%.16g")
    if params["target_mode"] == "first":
        lines.append(f"COMMITTOR ARG=targetstate STRIDE={stride} BASIN_LL1=0.5 BASIN_UL1=1.5 FILE=TARGET_EVENTS")
    return "\n".join(lines) + "\n"


def summarize_target_trace(rows, params, interval, check_cancel):
    """Summarize regularly sampled target membership without implying continuous detection."""
    rule = params["target_rule"]
    duration, count = params["target_duration_ps"], params["target_samples"]
    window_steps = 0
    if rule == "occupancy":
        width = duration / interval
        if not math.isfinite(width) or width > 1000000:
            raise ValidationError("滑动占比窗口最多允许 1,000,000 个采样间隔。")
        window_steps = max(1, math.ceil(width - 1e-9))
    recent = deque()
    occupied = consecutive = entered = transitions = 0
    first_hit = first_satisfied = last_sample = None
    for index, (time, state) in enumerate(rows):
        if index % 4096 == 0:
            check_cancel()
        if state not in (0.0, 1.0) or not math.isclose(time, index * interval, rel_tol=1e-8, abs_tol=1e-8):
            raise ValidationError("目标状态记录包含无效的布尔值或时间网格。")
        if state and consecutive == 0:
            entered += 1
            transitions += int(index > 0)
            if first_hit is None:
                first_hit = time
        consecutive = consecutive + 1 if state else 0
        if rule == "occupancy":
            recent.append(int(state))
            occupied += int(state)
            if len(recent) > window_steps + 1:
                occupied -= recent.popleft()
            matches = len(recent) == window_steps + 1 and occupied / len(recent) >= params["target_fraction"]
        elif rule == "hold":
            matches = consecutive > 0 and (consecutive - 1) * interval + 1e-9 >= duration
        elif rule == "consecutive":
            matches = consecutive >= count
        elif rule == "entries":
            matches = transitions >= count
        else:
            matches = bool(state)
        if matches and first_satisfied is None:
            first_satisfied = time
        last_sample = time
    if last_sample is None:
        raise ValidationError("目标状态未生成有效采样。")
    return {"target_first_hit_ps": first_hit, "target_entries": entered, "target_reentries": transitions,
            "target_rule": rule, "target_rule_satisfied_ps": first_satisfied, "target_last_observed_ps": last_sample}


def audit_tmd_target(files, params, dt, command, gmx):
    from .research_plumed_repeats import native_columns

    interval = params["target_check_stride"] * dt
    summary = summarize_target_trace(native_columns(files["target_trace"], ("time", "targetstate")),
                                     params, interval, command.runner.raise_if_cancelled)
    first_hit, last_sample = summary["target_first_hit_ps"], summary["target_last_observed_ps"]

    checkpoint = files["checkpoint"]
    end_step = limit = params["steps"]
    if params["target_mode"] == "first":
        # Some patched GROMACS versions finish cleanly without writing the end-state GRO.
        final = files["structure"]
        if final.is_file():
            final = checkpoint.parent / "final-checkpoint.gro"
        time, _ = extract_trajectory_gro(gmx, command, final, files["tpr"], checkpoint, time_ps=None)
        with final.open(encoding="utf-8") as handle:
            match = re.search(r"\bstep=\s*(\d+)", handle.readline())
        if match is None or not math.isclose(time, int(match[1]) * dt, rel_tol=1e-8, abs_tol=1e-5):
            raise ValidationError("无法核对 TMD 最终检查点的积分步和时间。")
        end_step = int(match[1])
        files["structure"] = final
    expected_sample = end_step // params["target_check_stride"] * interval
    if end_step > limit or not math.isclose(last_sample, expected_sample, rel_tol=1e-8, abs_tol=1e-8):
        raise ValidationError("目标状态记录和最终检查点的时间范围不一致。")
    stopped = end_step < limit
    if params["target_mode"] == "first" and first_hit is not None:
        events = checkpoint.parent / "TARGET_EVENTS"
        if not events.is_file() or "COMMITTED TO BASIN 1" not in events.read_text(encoding="utf-8"):
            raise ValidationError("PLUMED 没有登记原生目标命中事件。")
        files["target_events"] = events
        if not stopped and round(first_hit / dt) < limit - params["target_check_stride"]:
            raise ValidationError("PLUMED 已命中目标但后端没有提前退出。请选用支持 COMMITTOR 停止的 GROMACS / PLUMED。")
    elif stopped:
        raise ValidationError("TMD 提前结束，缺少对应的原生目标停止证据。")
    return {**summary, "target_detection": params["target_mode"], "target_observation_interval_ps": interval,
            "final_integration_step": end_step, "completed_time_ps": end_step * dt,
            "termination_reason": "target_reached" if stopped else "step_limit"}
