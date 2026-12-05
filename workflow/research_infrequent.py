"""Native accelerated first passages for independently seeded infrequent WT-MetaD."""

import csv
import math

from .errors import ValidationError
from .research_plumed import _structure_atoms, build_metadynamics, finite_number
from .research_plumed_repeats import native_columns, run_plumed_repeats
from .system_builder import read_index_atom_groups


EVENT_FIELDS = ("replicate", "velocity_seed", "dynamics_seed", "observed", "last_source_step", "stop_step",
                "biased_time_ps", "acceleration", "rescaled_time_ps", "hills_after_source_exit")


def basin_bounds(source, target, cvs):
    def normalize(rows):
        if len(rows) != len(cvs):
            raise ValidationError("每个 CV 均须填写一对盆地上下界。")
        bounds = []
        for row, cv in zip(rows, cvs):
            if not isinstance(row, list) or len(row) != 2:
                raise ValidationError("盆地的每一项须为 [下界, 上界]。")
            low, high = [finite_number(item, "盆地边界") for item in row]
            domain = {"torsion": (-math.pi, math.pi), "angle": (0, math.pi), "linear": (-math.inf, math.inf)}.get(
                cv["kind"], (0, math.inf),
            )
            if not domain[0] <= low < high <= domain[1]:
                raise ValidationError("盆地边界需递增且位于 CV 定义域内。周期扭角暂仅支持不跨 ±π 的区间。")
            bounds.append((low, high))
        return bounds

    start, goal = normalize(source), normalize(target)
    if all(max(a, c) <= min(b, d) for (a, b), (c, d) in zip(start, goal)):
        raise ValidationError("起始盆地和目标盆地不能相交或共享边界。")
    return start, goal


def first_passage(colvar, hills, source, target, *, dt, steps, pace, check_stop):
    def contains(values, bounds):
        return all(low <= value <= high for value, (low, high) in zip(values, bounds))

    cv_names = [f"cv{i + 1}" for i in range(len(source))]
    event = None
    last_source = final_step = -1
    for step, (time, acc, *values) in enumerate(native_columns(colvar, ("time", "meta.acc", *cv_names))):
        if step % 4096 == 0:
            check_stop()
        if step > steps or not math.isclose(time, step * dt, rel_tol=1e-8, abs_tol=1e-9):
            raise ValidationError("COLVAR 的逐步时间网格与积分步不匹配。")
        if step == 0 and not contains(values, source):
            raise ValidationError("重复的初始构象不在定义的起始盆地内。")
        if step and acc < 1.0 - 1e-8:
            raise ValidationError("原生加速因子小于 1，请检查 PLUMED 加速记录。")
        if event is None:
            if contains(values, source):
                last_source = step
            if contains(values, target):
                event = step, time, acc
        final_step, final_time, final_acc = step, time, acc
    if final_step != steps:
        raise ValidationError("COLVAR 提前结束，无法把该重复登记为右删失。")

    stop_step, time, acc = event if event else (final_step, final_time, final_acc)
    scaled = time * acc
    if not math.isfinite(scaled) or scaled <= 0:
        raise ValidationError("加速后的首次到达或删失时间超出表示范围。")
    previous_hill = count = 0
    for (t,) in native_columns(hills, ("time",)):
        step = round(t / dt)
        if (step != previous_hill + pace or step > steps
                or not math.isclose(t, step * dt, rel_tol=1e-8, abs_tol=1e-9)):
            raise ValidationError("HILLS 的沉积步数与设定的 PACE 不匹配。")
        if event and last_source < step <= stop_step:
            count += 1
        previous_hill = step
    if previous_hill != steps // pace * pace:
        raise ValidationError("HILLS 缺少预期沉积，无法验证最终过渡段。")
    return {"observed": int(event is not None), "last_source_step": last_source, "stop_step": stop_step,
            "biased_time_ps": time, "acceleration": acc, "rescaled_time_ps": scaled,
            "hills_after_source_exit": count if event else ""}


def run_infrequent_metad(_method, inputs, params, folder, gmx, command):
    if any(isinstance(cv, dict) and {"lower", "upper", "wall_kappa"}.intersection(cv) for cv in params["cvs"]):
        raise ValidationError("低频元动力学当前仅对无额外墙势的系综计算加速时间。")
    groups = read_index_atom_groups(inputs["index"])
    text, units = build_metadynamics(params["cvs"], groups, len(_structure_atoms(inputs["structure"])), params,
                                     well_tempered=True, acceleration=True)
    source, target = basin_bounds(params["source_bounds"], params["target_bounds"], params["cvs"])
    table_path = folder / "first-passages.csv"
    files = {"events": table_path}
    events = []
    with table_path.open("w", newline="", encoding="utf-8") as handle:
        table = csv.DictWriter(handle, fieldnames=EVENT_FIELDS)
        table.writeheader()
        for index, (prefix, native, dt, velocity, dynamics) in enumerate(
            run_plumed_repeats(inputs, params, folder, gmx, command, text)
        ):
            event = first_passage(native["colvar"], native["hills"], source, target, dt=dt,
                                  steps=params["steps"], pace=params["pace"], check_stop=command.runner.raise_if_cancelled)
            events.append(event)
            table.writerow({"replicate": index, "velocity_seed": velocity, "dynamics_seed": dynamics, **event})
            files.update({f"{prefix}/{role}": path for role, path in native.items()})
    observed = sum(event["observed"] for event in events)
    return files, {"cv_units": units, "time_step_ps": dt, "temperature_K": params["temperature_K"],
                   "replicates": len(events), "observed_events": observed, "right_censored": len(events) - observed,
                   "time_semantics": "first_passage_rescaled_by_native_plumed_acceleration",
                   "sampling_protocol": "shared_initial_coordinates_independent_velocity_and_dynamics_seeds",
                   "interpretation": "Each run continues to its step cap. First target entry defines the event."}
