"""Observed water-shell occupancy and censored continuous residence episodes."""

import csv
from collections import Counter
import math

import numpy as np

from workflow.errors import ValidationError

from .research_spatial import selected_frames, selected_group, structure_universe
from .residue_interactions import _normalized_element


def periodic_box(matrix):
    from MDAnalysis.lib.mdamath import triclinic_box

    if matrix.shape != (3, 3) or not np.isfinite(matrix).all() or np.linalg.det(matrix) <= 0:
        raise ValidationError("溶剂分析需要每帧有效的周期盒。")
    box = triclinic_box(*matrix)
    if not np.isfinite(box).all() or not np.all(box[:3] > 0):
        raise ValidationError("溶剂分析需要每帧有效的周期盒。")
    return box


def _observations(trajectory, atom_count, site, water, params, command):
    from MDAnalysis.lib.distances import capped_distance

    cutoff = params["shell_radius_nm"]
    previous = interval = None
    for step, (_, time, positions, box_matrix) in enumerate(selected_frames(trajectory, atom_count, params)):
        command.runner.raise_if_cancelled()
        if previous is not None:
            delta = time-previous
            interval = delta if interval is None else interval
            # XTC stores times as single-precision values even in double builds.
            tolerance = max(1e-6, interval*1e-3, 2*abs(float(np.spacing(np.float32(time)))))
            if not math.isclose(delta, interval, rel_tol=0, abs_tol=tolerance):
                raise ValidationError("水驻留需要连续、等时间间隔的轨迹，检测到不一致的帧间距。")
        previous = time
        box = periodic_box(box_matrix)
        site_positions, water_positions = positions[site], positions[water]
        if not np.isfinite(site_positions).all() or not np.isfinite(water_positions).all():
            raise ValidationError("水或位点的轨迹坐标存在非有限值。")
        occupied = set()
        for offset in range(0, len(water), 2048):
            pair = capped_distance(water_positions[offset:offset+2048], site_positions, max_cutoff=cutoff,
                                   box=box, return_distances=False)
            occupied.update(int(index) + offset for index in np.unique(pair[:, 0]))
        yield step, time, interval, occupied


def _write_survival(path, exits, censored, dt):
    at_risk = sum(exits.values()) + sum(censored.values())
    initial = at_risk
    survival, median = 1., None
    steps = sorted(exits.keys() | censored.keys())
    with path.open("w", newline="", encoding="ascii") as handle:
        writer = csv.writer(handle)
        writer.writerow(("duration_ps", "episodes_at_risk", "exits", "right_censored", "survival"))
        if initial and 0 not in steps:
            writer.writerow((0, initial, 0, 0, 1.))
        for step in steps:
            finished, stopped = exits[step], censored[step]
            survival *= 1 - finished/at_risk
            time = step*dt
            writer.writerow((time, at_risk, finished, stopped, survival))
            if median is None and survival <= .5:
                median = time
            at_risk -= finished + stopped
    return initial, median


def run_water_residence(_method, inputs, params, folder, _gmx, command):
    if not params["kinetics_reviewed"]:
        raise ValidationError("请核对连续无偏轨迹的原子身份、时间顺序与每个水分子的唯一氧标记。")
    universe = structure_universe(inputs["structure"])
    site = selected_group(universe, inputs["index"], params["site_group"])
    water = selected_group(universe, inputs["index"], params["water_oxygen_group"])
    elements = getattr(water, "elements", [None]*len(water))
    if (len(set(water.resindices)) != len(water) or set(site.indices) & set(water.indices)
            or any(_normalized_element(element, name) != "O" for element, name in zip(elements, water.names))):
        raise ValidationError("水组每个残基只允许一个氧原子，且不得与位点原子组重叠。")
    episodes, occupancy, survival = (folder / name for name in (
        "water-episodes.csv", "water-occupancy.csv", "water-survival.csv",
    ))
    active = {}
    exits, censored, status_counts = Counter(), Counter(), Counter()
    last_step, last_time, dt = -1, None, None
    total = 0
    with (episodes.open("w", newline="", encoding="ascii") as handle,
          occupancy.open("w", newline="", encoding="ascii") as occupied_file):
        record, population = csv.writer(handle), csv.writer(occupied_file)
        record.writerow(("water_atom_index", "first_observed_ps", "exit_or_last_frame_ps", "duration_intervals",
                         "observed_duration_ps", "left_censored", "right_censored"))
        population.writerow(("frame_in_window", "time_ps", "water_count"))

        def finish(marker, stop_step, stop_time, right_censored):
            start, start_time = active.pop(marker)
            duration = stop_step-start
            left = start == 0
            status_counts[left, right_censored] += 1
            record.writerow((int(water.indices[marker])+1, start_time, stop_time, duration,
                             stop_time-start_time, int(left), int(right_censored)))
            if not left:
                (censored if right_censored else exits)[duration] += 1

        for step, time, interval, occupants in _observations(
            inputs["trajectory"], len(universe.atoms), site.indices, water.indices, params, command,
        ):
            for marker in sorted(active.keys() - occupants):
                finish(marker, step, time, False)
            for marker in sorted(occupants - active.keys()):
                active[marker] = (step, time)
            population.writerow((step+1, time, len(occupants)))
            total += len(occupants)
            last_step, last_time, dt = step, time, interval
        if last_step < 1:
            raise ValidationError("水驻留时间区间至少需要两个完整构象帧。")
        for marker in sorted(active):
            finish(marker, last_step, last_time, True)
    count, median = _write_survival(survival, exits, censored, dt)
    return {"episodes": episodes, "occupancy": occupancy, "survival": survival}, {
        "quantity": "observed_continuous_water_shell_residence", "frame_interval_ps": dt, "frames": last_step+1,
        "shell_radius_nm": params["shell_radius_nm"], "waters": len(water), "site_atoms": len(site),
        "mean_water_count": total/(last_step+1), "episodes": sum(status_counts.values()),
        "left_censored_episodes": sum(count for (left, _), count in status_counts.items() if left),
        "right_censored_episodes": sum(count for (_, right), count in status_counts.items() if right),
        "eligible_episodes": count, "eligible_exits": sum(exits.values()), "estimated_median_residence_ps": median,
    }
