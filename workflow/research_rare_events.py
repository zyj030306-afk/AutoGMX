"""Fixed-source stochastic shooting and weighted ensembles."""

import csv
import math
from bisect import bisect_right
from collections import defaultdict
from random import Random

from analysis.provenance import hash_file_sha256

from .errors import ValidationError
from .research_methods import DataType
from .research_stochastic_paths import StochasticSegments, distance_bounds, inside
from .research_tasks import read_bundle
from .research_we_sources import freeze_recycling_sources


def resample_weighted_bin(entries, count, random):
    """One uniform draw per stratum; marginal expected copies equal count*w/W."""
    total = math.fsum(weight for _, weight in entries)
    share = total / count
    if share <= 0:
        raise ValidationError("WE 副本权重低于可表示范围。请减少每箱副本或迭代数。")
    limits = []
    cumulative = 0.0
    for _, weight in entries:
        cumulative += weight
        limits.append(cumulative)
    limits[-1] = total
    return [(entries[min(bisect_right(limits, (i+random.random())*share), len(entries)-1)][0], share)
            for i in range(count)]


def _propagate_we_walker(runner, parent, source, target, draw_source, *, recycle, observed):
    """Yield each accepted piece and its recycled or continuing state."""
    offset = 0
    while offset < runner.steps:
        remaining = runner.steps - offset
        segment = runner.propagate(parent if source is None else None, absorbing=target if observed or not recycle else None,
                                   source_index=source if source is not None else 0, steps=remaining,
                                   discard_after_hit=observed)
        if recycle and not observed:
            hit = remaining if inside(segment.end_distance, target) else None
        else:
            hit = segment.first_hit_step
        if hit == 0:
            raise ValidationError("WE 原生传播的起点已位于目标态。")
        destination = draw_source() if recycle and hit is not None else None
        consumed = hit if observed and hit is not None else remaining
        yield segment, offset, consumed, hit, parent.id if parent is not None and source is not None else None, source, destination
        offset += consumed
        parent, source = segment, destination


def run_weighted_ensemble(method, inputs, params, folder, gmx, command):
    recycle = method == "weighted_ensemble_recycle"
    observed = recycle and params["recycling_detection"] == "observed"
    target = distance_bounds(params["target_bounds_nm"], "WE 目标态")
    edges = params["bin_edges_nm"]
    if (not 1 <= len(edges) <= 63 or any(type(edge) not in (int, float) or not 0 < edge <= 1e6 for edge in edges)
            or any(right <= left for left, right in zip(edges, edges[1:]))):
        raise ValidationError("WE 需要 1–63 个有限、严格递增的正分箱边界。首尾为开放区间。")
    count, limit, iterations = (params[key] for key in ("walkers_per_bin", "initial_walkers", "iterations"))
    budget = limit + (iterations-1)*count*(len(edges)+1)
    if budget > 4096:
        raise ValidationError("单次 WE 最多可产生 4096 段，请减少分箱、副本数或迭代数。")
    random = Random(params["seed"])
    source_models = freeze_recycling_sources(inputs, folder, command) if recycle else []
    paths = tuple(path for _, path, _, _ in source_models) if recycle else (inputs["structure"],)
    probabilities = tuple(probability for _, _, probability, _ in source_models) if recycle else (1.0,)
    native_limit = min(4096, budget * (params["segment_steps"] // params["observation_stride"])) if observed else budget
    runner = StochasticSegments(inputs, params, folder, gmx, command, random, limit=native_limit, source_paths=paths)
    source_bounds = params.get("source_bounds_nm")
    if source_bounds:
        source_bounds = distance_bounds(source_bounds, "WE 源态")
        if max(source_bounds[0], target[0]) <= min(source_bounds[1], target[1]):
            raise ValidationError("WE 源态与目标态不得重叠或共享边界。")
        if any(not inside(distance, source_bounds) for distance in runner.source_distances):
            raise ValidationError("WE 源构象集合中存在不在指定源态区间的构象。")
    if any(inside(distance, target) for distance in runner.source_distances):
        raise ValidationError("WE 源构象不得落在目标态。")

    def draw_source():
        return random.choices(range(len(paths)), weights=probabilities, k=1)[0] if len(paths) > 1 else 0

    walkers = [((None, draw_source()), 1/limit) for _ in range(limit)]
    rounds = folder / "iteration-weights.csv"
    events = folder / "weighted-segments.csv"
    assignments = folder / "resampling.csv"
    population = folder / ("final-population.csv" if recycle else "final-survivors.csv")
    absorbed = 0.0
    with (rounds.open("w", newline="", encoding="ascii") as round_log,
          events.open("w", newline="", encoding="ascii") as event_log,
          assignments.open("w", newline="", encoding="ascii") as resample_log):
        history, rows, choices = (csv.writer(handle) for handle in (round_log, event_log, resample_log))
        if recycle:
            history.writerow(["iteration", "incoming_walkers", "target_walkers", "occupied_bins", "population_weight",
                              "arriving_weight", "cumulative_arriving_weight", "weight_after_resampling"])
        else:
            history.writerow(["iteration", "incoming_walkers", "absorbed_walkers", "occupied_bins", "surviving_weight",
                              "absorbed_this_iteration", "cumulative_absorbed", "weight_after_resampling"])
        event_fields = ["iteration", "segment", "parent_segment", "weight", "start_ps", "observed_hit_ps", "end_distance_nm"]
        if recycle:
            event_fields.extend(("recycled_from", "source_configuration", "recycle_to_configuration"))
        if observed:
            event_fields.extend(("walker", "start_offset_steps", "accepted_steps"))
        rows.writerow(event_fields)
        choices.writerow(["iteration", "bin", "parent_segment", "parent_weight", "copies", "combined_child_weight"])
        for iteration in range(1, iterations+1):
            command.emit(f"WE 迭代 {iteration}/{iterations} · {len(walkers)} 个轨迹副本")
            bins = defaultdict(list)
            arrivals = []
            for walker, ((parent, source_index), weight) in enumerate(walkers, 1):
                start_step = (iteration - 1) * runner.steps
                for segment, offset, consumed, hit, lineage, source, next_source in _propagate_we_walker(
                    runner, parent, source_index, target, draw_source, recycle=recycle, observed=observed,
                ):
                    if hit is not None:
                        arrivals.append(weight)
                    distance = segment.first_hit_distance if observed and hit is not None else segment.end_distance
                    event = (iteration, segment.id, segment.parent, weight, (start_step + offset) * runner.dt,
                             (start_step + offset + hit) * runner.dt if hit is not None else None, distance)
                    if recycle:
                        event += (lineage, source + 1 if source is not None else None,
                                  next_source + 1 if next_source is not None else None)
                    if observed:
                        event += (walker, offset, consumed)
                    rows.writerow(event)
                if recycle or hit is None:
                    bin_distance = runner.source_distances[next_source] if next_source is not None else segment.end_distance
                    bins[bisect_right(edges, bin_distance)].append(((segment, next_source), weight))
            incoming = len(walkers)
            live = [(segment, weight) for entries in bins.values() for segment, weight in entries]
            reached, remaining = math.fsum(arrivals), math.fsum(weight for _, weight in live)
            absorbed = math.fsum((absorbed, reached))
            population_weight = remaining if recycle else absorbed + remaining
            if not math.isclose(population_weight, 1, rel_tol=0, abs_tol=1e-12):
                raise ValidationError("WE 传播或吸收后的总概率权重不守恒。")
            walkers = live
            if live and iteration < iterations:
                walkers = []
                for label, entries in sorted(bins.items()):
                    selected = resample_weighted_bin(entries, count, random)
                    totals = defaultdict(list)
                    for (segment, _), weight in selected:
                        totals[segment.id].append(weight)
                    for (segment, _), weight in entries:
                        copied = totals[segment.id]
                        choices.writerow((iteration, label, segment.id, weight, len(copied), math.fsum(copied)))
                    walkers.extend(selected)
            after = math.fsum(weight for _, weight in walkers)
            if not math.isclose(after, remaining, rel_tol=0, abs_tol=1e-12):
                raise ValidationError("WE 分箱重采样后的总概率权重不守恒。")
            history.writerow((iteration, incoming, len(arrivals), len(bins), remaining, reached, absorbed, after))
            if not walkers:
                break
    with population.open("w", newline="", encoding="ascii") as handle:
        table = csv.writer(handle)
        columns = ["segment", "weight", "distance_nm"]
        if recycle:
            columns.extend(("recycle_at_restart", "recycle_to_configuration"))
        table.writerow(columns)
        for (segment, next_source), weight in walkers:
            row = (segment.id, weight, segment.end_distance)
            if recycle:
                row += (int(next_source is not None), next_source + 1 if next_source is not None else None)
            table.writerow(row)
    files = {**runner.record(), "weights": rounds, "events": events, "resampling": assignments}
    metadata = {"temperature_K": params["temperature_K"], "target_bounds_nm": list(target), "bin_edges_nm": edges,
                "segment_duration_ps": runner.steps * runner.dt, "observation_interval_ps": runner.stride * runner.dt,
                "iterations_run": iteration, "branches": len(runner.series)}
    if recycle:
        distribution = [
            {"index": i, "role": role, "sha256": signature, "probability": probability, "distance_nm": distance}
            for i, ((role, _, probability, signature), distance) in enumerate(
                zip(source_models, runner.source_distances, strict=True), 1)
        ]
        files.update({role: path for role, path, _, _ in source_models})
        ensemble = ("endpoint_recycling_coordinate_mixture_maxwell_velocities" if len(paths) > 1
                    else "endpoint_recycling_fixed_coordinates_maxwell_velocities")
        requested = sum(segment.requested_steps for segment, _, _ in runner.series)
        executed = sum(segment.executed_steps for segment, _, _ in runner.series)
        early = sum(segment.executed_steps < segment.requested_steps for segment, _, _ in runner.series)
        if params["native_target_stop"]:
            command.emit(f"WE 原生停机 · {early} 段提前结束，实际积分 {executed}/{requested} 步")
        return {**files, "population": population}, {
            **metadata, "ensemble": ensemble,
            "time_semantics": "target_checked_at_each_observation" if observed else "target_checked_at_segment_endpoints",
            "target_observation_interval_ps": (runner.stride if observed else runner.steps) * runner.dt,
            "native_target_stop": params["native_target_stop"],
            "native_early_stops": early, "native_executed_steps": executed, "native_requested_steps": requested,
            "source_distance_nm": runner.source_distance, "source_distribution": distribution,
            "source_bounds_nm": list(source_bounds) if source_bounds else None, "cumulative_arriving_weight": absorbed,
            "plumed_kernel_sha256": hash_file_sha256(runner.kernel[0]) if runner.kernel else None,
        }
    return {**files, "survivors": population}, {
        **metadata, "ensemble": "transient_absorbing_fixed_initial_coordinates",
        "final_absorbed_weight": absorbed, "final_surviving_weight": after,
        "time_semantics": "weighted_branching_trajectories_until_sampled_first_passage",
    }


def run_tps(_method, inputs, params, folder, gmx, command):
    source = distance_bounds(params["source_bounds_nm"], "TPS 起始态")
    target = distance_bounds(params["target_bounds_nm"], "TPS 目标态")
    if max(source[0], target[0]) <= min(source[1], target[1]):
        raise ValidationError("TPS 起始态和目标态不得重叠。")
    count, trials, attempts = (params[key] for key in ("path_segments", "shooting_moves", "seed_attempts"))
    if count*(trials+attempts) > 4096:
        raise ValidationError("单次 TPS 最多可产生 4096 段，请减少路径长度或射击次数。")
    random = Random(params["seed"])
    runner = StochasticSegments(inputs, params, folder, gmx, command, random, limit=count*(trials+attempts))
    if not inside(runner.source_distance, source):
        raise ValidationError("TPS 的初始构象不在指定起始态内。")

    def extend(prefix):
        path = list(prefix)
        for _ in range(count-len(prefix)):
            path.append(runner.propagate(path[-1] if path else None))
        return path

    for seed_count in range(1, attempts+1):
        command.emit(f"TPS 搜索初始反应路径 {seed_count}/{attempts}")
        current = extend(())
        if inside(current[-1].end_distance, target):
            break
    else:
        raise ValidationError("初始路径尝试已耗尽：没有固定时长且末端进入目标态的原生轨迹。")

    path_index = folder / "path-chain.csv"
    shooting = folder / "shooting-moves.csv"
    accepted = refreshes = 0
    with path_index.open("w", newline="", encoding="ascii") as path_file, shooting.open("w", newline="", encoding="ascii") as move_file:
        chain, moves = csv.writer(path_file), csv.writer(move_file)
        chain.writerow(["move", "path_state", "position", "start_ps", "segment"])
        moves.writerow(["move", "shooting_cut", "proposal_end_distance_nm", "accepted", "path_state", "retained_end_distance_nm"])
        state = 0
        chain.writerows((0, state, i, i*runner.steps*runner.dt, segment.id) for i, segment in enumerate(current))
        for move in range(1, trials+1):
            command.emit(f"TPS 正向射击 {move}/{trials}")
            cut = random.randrange(count)
            # At cut zero, make an independent full-path proposal with a new
            # Maxwell velocity draw at the same fixed source coordinates.
            proposed = extend(current[:cut])
            reactive = inside(proposed[-1].end_distance, target)
            if reactive:
                current = proposed
                state = move
                accepted += 1
                refreshes += cut == 0
            moves.writerow((move, cut, proposed[-1].end_distance, int(reactive), state, current[-1].end_distance))
            chain.writerows((move, state, i, i*runner.steps*runner.dt, segment.id) for i, segment in enumerate(current))
    return {**runner.record(), "chain": path_index, "shooting_moves": shooting}, {
        "ensemble": "fixed_duration_stochastic_paths_conditioned_on_fixed_source_and_final_basin",
        "source_bounds_nm": list(source), "target_bounds_nm": list(target), "temperature_K": params["temperature_K"],
        "moves": trials, "accepted_moves": accepted, "accepted_source_refreshes": refreshes,
        "initial_attempts": seed_count, "segments_per_path": count, "path_duration_ps": count*runner.steps*runner.dt,
        "time_semantics": "markov_chain_of_full_paths_including_rejections",
    }


def estimate_weighted_arrivals(_method, inputs, _params, folder, _gmx, _command):
    bundle, files = read_bundle(inputs["sampling"], DataType.WE_RUN)
    meta = bundle["metadata"]
    if meta.get("ensemble") != "transient_absorbing_fixed_initial_coordinates":
        raise ValidationError("需要已登记的吸收式 WE 采样。")
    duration = meta["segment_duration_ps"]
    maximum = meta["iterations_run"] * duration
    arrivals, arrival_rounds = defaultdict(list), defaultdict(list)
    with files["events"].open(newline="", encoding="ascii") as handle:
        for event in csv.DictReader(handle):
            if event["observed_hit_ps"]:
                time, weight = float(event["observed_hit_ps"]), float(event["weight"])
                i = int(event["iteration"])
                if (not 1 <= i <= meta["iterations_run"] or not (i - 1) * duration < time <= i * duration + 1e-9
                        or not 0 < weight <= 1):
                    raise ValidationError("WE 首次到达时间或概率权重越界。")
                arrivals[min(time, maximum)].append(weight)
                arrival_rounds[i].append(weight)
    cumulative = restricted_mean = previous_time = 0.0
    table = folder / "first-passage.csv"
    with table.open("w", newline="", encoding="ascii") as handle:
        rows = csv.writer(handle)
        rows.writerow(["time_ps", "absorbed_weight_at_time", "cumulative_absorbed_weight", "survival_weight"])
        rows.writerow((0, 0, 0, 1))
        for time, weights in sorted(arrivals.items()):
            absorbed = math.fsum(weights)
            restricted_mean += (time - previous_time) * max(0., 1 - cumulative)
            previous_time = time
            cumulative = math.fsum((cumulative, absorbed))
            rows.writerow((time, absorbed, min(1., cumulative), max(0., 1-cumulative)))
        if maximum not in arrivals:
            restricted_mean += (maximum - previous_time) * max(0., 1 - cumulative)
            rows.writerow((maximum, 0, min(1., cumulative), max(0., 1-cumulative)))
    if not math.isclose(cumulative, meta["final_absorbed_weight"], abs_tol=1e-12, rel_tol=0):
        raise ValidationError("WE 事件表累积权重与采样清单不符。")
    flux = folder / "transient-flux.csv"
    with flux.open("w", newline="", encoding="ascii") as handle:
        rows = csv.writer(handle)
        rows.writerow(["iteration", "start_ps", "end_ps", "absorbed_weight", "flux_per_ps"])
        for i in range(1, meta["iterations_run"] + 1):
            weight = math.fsum(arrival_rounds[i])
            rows.writerow((i, (i - 1) * duration, i * duration, weight, weight / duration))
    return {"first_passage": table, "transient_flux": flux}, {
        "duration_ps": maximum, "cumulative_absorbed_weight": min(1., cumulative),
        "survival_weight": max(0., 1.-cumulative), "restricted_mean_passage_ps": restricted_mean,
        "observation_interval_ps": meta["observation_interval_ps"],
        "quantity": "transient_weighted_first_passage_cdf",
    }
