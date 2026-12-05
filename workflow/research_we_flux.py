"""Target flux and replicate-level uncertainty for endpoint-recycling WE."""

from collections import defaultdict
import csv
import math
import re

from analysis.provenance import hash_file_sha256

from .errors import ValidationError
from .research_methods import DataType
from .research_pulling import numeric_xvg
from .research_stochastic_paths import distance_bounds, inside
from .research_tasks import read_bundle


def _close(value, expected):
    return math.isclose(value, expected, abs_tol=1e-12, rel_tol=1e-10)


def _source_distribution(manifest, target):
    metadata = manifest["metadata"]
    declared = metadata.get("source_distribution")
    if declared is None:
        rows = [{"index": 1, "sha256": metadata["input_sha256"]["structure"],
                 "probability": 1.0, "distance_nm": metadata["source_distance_nm"]}]
    else:
        rows = declared
    if not isinstance(rows, list) or not 1 <= len(rows) <= 8:
        raise ValueError("source count")
    bounds = metadata.get("source_bounds_nm")
    if bounds is not None:
        bounds = distance_bounds(bounds, "WE 源态")
        if max(bounds[0], target[0]) <= min(bounds[1], target[1]):
            raise ValueError("source bounds")
    if len(rows) > 1 and bounds is None:
        raise ValueError("source bounds")
    normalized, hashes = [], set()
    for i, row in enumerate(rows, 1):
        sha = row["sha256"]
        probability, distance = float(row["probability"]), float(row["distance_nm"])
        if declared is not None and manifest["files"][row["role"]]["sha256"] != sha:
            raise ValueError("source artifact signature")
        if (row["index"] != i or not re.fullmatch(r"[0-9a-f]{64}", sha) or sha in hashes
                or not 0 < probability <= 1 or not math.isfinite(distance) or distance < 0
                or inside(distance, target) or (bounds is not None and not inside(distance, bounds))):
            raise ValueError("source configuration")
        hashes.add(sha)
        normalized.append((sha, probability, distance))
    if not _close(math.fsum(probability for _, probability, _ in normalized), 1):
        raise ValueError("source probabilities")
    return normalized


def _observed_piece(row, files, steps, stride, dt, target, endpoint, hit):
    offset, accepted = int(row["start_offset_steps"]), int(row["accepted_steps"])
    if (not 0 <= offset < offset + accepted <= steps or offset % stride or accepted % stride
            or (not hit and offset + accepted != steps)):
        raise ValueError("piece grid")
    prefix = f"segments/{row['segment']}/"
    samples = numeric_xvg(files[prefix + "colvar"], columns=2)
    if (len(samples) != accepted // stride + 1
            or any(not _close(t, j * stride * dt) or d < 0 for j, (t, d) in enumerate(samples))
            or any(inside(d, target) for _, d in samples[:-1])
            or not _close(samples[-1][1], endpoint) or inside(samples[-1][1], target) != hit):
        raise ValueError("native observation grid")
    return offset, offset + accepted


def _read_recycling_run(path):
    manifest, files = read_bundle(path, DataType.WE_RECYCLE_RUN)
    metadata = manifest["metadata"]
    try:
        semantics = metadata["time_semantics"]
        observed = semantics == "target_checked_at_each_observation"
        if (metadata["method"] != "weighted_ensemble_recycle"
                or not (observed or semantics == "target_checked_at_segment_endpoints")):
            raise ValueError("ensemble")
        duration = float(metadata["segment_duration_ps"])
        iterations = metadata["iterations_run"]
        if not math.isfinite(duration) or duration <= 0 or not 1 <= iterations <= 2048:
            raise ValueError("duration")
        target = distance_bounds(metadata["target_bounds_nm"], "WE 目标态")
        sources = _source_distribution(manifest, target)
        expected_ensemble = ("endpoint_recycling_coordinate_mixture_maxwell_velocities" if len(sources) > 1
                             else "endpoint_recycling_fixed_coordinates_maxwell_velocities")
        if metadata["ensemble"] != expected_ensemble:
            raise ValueError("ensemble")
        parameters = metadata["parameters"]
        target_interval = duration
        if observed:
            steps, stride = parameters["segment_steps"], parameters["observation_stride"]
            if (type(steps) is not int or type(stride) is not int or not 0 < stride <= steps
                    or steps % stride or parameters.get("recycling_detection") != "observed"):
                raise ValueError("observed protocol")
            dt = duration / steps
            target_interval = dt * stride
            if not _close(float(metadata["target_observation_interval_ps"]), target_interval):
                raise ValueError("observation interval")
        elif parameters.get("recycling_detection", "endpoint") != "endpoint":
            raise ValueError("endpoint protocol")
        hashes = metadata["input_sha256"]
        identity = (
            tuple(sorted(sources)),
            {name: hashes[name] for name in ("mdp", "topology", "index")},
            metadata["backend_sha256"], metadata["plumed_kernel_sha256"],
            {key: value for key, value in parameters.items()
             if key not in {"seed", "iterations", "checkpoint_minutes", "ensemble_reviewed",
                            "source_bounds_nm", "recycling_detection", "native_target_stop"}},
            target, duration, semantics, target_interval,
        )
        weights, arrivals, lineage, parents = defaultdict(list), defaultdict(list), {}, {}
        source_assignments, recycle_assignments = {}, {}
        audited_sources = metadata.get("source_distribution") is not None
        if observed and not audited_sources:
            raise ValueError("observed source identity")
        cursors, boundary = {}, set()
        with files["events"].open(newline="", encoding="ascii") as handle:
            for row in csv.DictReader(handle):
                i, weight = int(row["iteration"]), float(row["weight"])
                endpoint, start = float(row["end_distance_nm"]), float(row["start_ps"])
                hit = inside(endpoint, target)
                segment, parent, recycled = row["segment"], row["parent_segment"], row["recycled_from"]
                if not 1 <= i <= iterations or not 0 < weight <= 1 or not math.isfinite(endpoint) or endpoint < 0:
                    raise ValueError("event distance or weight")
                offset_ps, finish_ps = 0.0, duration
                new_walker = True
                if observed:
                    walker = int(row["walker"])
                    offset, finish = _observed_piece(row, files, steps, stride, dt, target, endpoint, hit)
                    offset_ps, finish_ps = offset * dt, finish * dt
                    key = i, walker
                    previous = cursors.get(key)
                    new_walker = offset == 0
                    if (walker < 1 or (new_walker and (previous is not None or walker != len(weights[i]) + 1))
                            or (not new_walker and (parent or previous != (recycled, offset, weight)))):
                        raise ValueError("piece lineage or weight")
                    cursors[key] = segment, finish, weight
                    if finish == steps:
                        boundary.add(segment)
                if (not _close(start, (i - 1) * duration + offset_ps) or bool(row["observed_hit_ps"]) != hit
                        or (hit and not _close(float(row["observed_hit_ps"]), (i - 1) * duration + finish_ps))):
                    raise ValueError("event time")
                if (not segment or segment in lineage
                        or (new_walker and i == 1 and (parent or recycled))
                        or (new_walker and i > 1 and (bool(parent) == bool(recycled)
                            or lineage.get(parent or recycled) != (i - 1, bool(recycled))
                            or (observed and (parent or recycled) not in boundary)))):
                    raise ValueError("lineage")
                if audited_sources:
                    source = int(row["source_configuration"]) if row["source_configuration"] else None
                    destination = int(row["recycle_to_configuration"]) if row["recycle_to_configuration"] else None
                    if (bool(source) != ((new_walker and i == 1) or bool(recycled)) or bool(destination) != hit
                            or any(not 1 <= index <= len(sources) for index in (source, destination) if index is not None)
                            or (recycled and source != recycle_assignments.get(recycled))):
                        raise ValueError("source assignment")
                    source_assignments[segment] = source
                    recycle_assignments[segment] = destination
                lineage[segment] = i, hit
                parents[segment] = parent
                if new_walker:
                    weights[i].append(weight)
                if hit:
                    arrivals[i].append(weight)
        if observed and any(finish != steps for _, finish, _ in cursors.values()):
            raise ValueError("incomplete walker duration")

        flux, cumulative = [], 0.0
        with files["weights"].open(newline="", encoding="ascii") as handle:
            for i, row in enumerate(csv.DictReader(handle), 1):
                weight = math.fsum(arrivals[i])
                cumulative = math.fsum((cumulative, weight))
                if (int(row["iteration"]) != i or int(row["incoming_walkers"]) != len(weights[i])
                        or int(row["target_walkers"]) != len(arrivals[i]) or not _close(math.fsum(weights[i]), 1)
                        or not _close(float(row["population_weight"]), 1)
                        or not _close(float(row["weight_after_resampling"]), 1)
                        or not _close(float(row["arriving_weight"]), weight)
                        or not _close(float(row["cumulative_arriving_weight"]), cumulative)):
                    raise ValueError("round weight")
                flux.append((len(arrivals[i]), weight))
        if (len(flux) != iterations or len(lineage) != metadata["branches"]
                or not _close(cumulative, float(metadata["cumulative_arriving_weight"]))):
            raise ValueError("round count")

        segments, streams = set(), set()
        with files["segments"].open(newline="", encoding="ascii") as handle:
            for row in csv.DictReader(handle):
                segment = row["segment"]
                if (segment not in lineage or segment in segments or row["parent_segment"] != parents[segment]
                        or bool(row["parent_segment"]) == bool(row["gen_seed"])):
                    raise ValueError("seed map")
                if audited_sources and (source := source_assignments[segment]) is not None:
                    if not math.isclose(float(row["initial_distance_nm"]), sources[source - 1][2],
                                        rel_tol=0, abs_tol=2e-6):
                        raise ValueError("source distance")
                segments.add(segment)
                for key in ("ld_seed", "gen_seed"):
                    if row[key]:
                        seed = int(row[key])
                        if not 0 < seed < 2**31 or (key, seed) in streams:
                            raise ValueError("repeated native seed")
                        streams.add((key, seed))
                if not row["ld_seed"]:
                    raise ValueError("native seed")
        if segments != lineage.keys():
            raise ValueError("segment coverage")
        seed = parameters["seed"]
        if type(seed) is not int or not 0 < seed < 2**31:
            raise ValueError("run seed")
        return identity, seed, streams, duration, flux
    except (KeyError, IndexError, TypeError, ValueError, OverflowError) as exc:
        raise ValidationError(f"回收式 WE 的来源、权重或事件表无效：{path.name}（{exc}）") from exc


def estimate_we_flux(_method, inputs, params, folder, _gmx, command):
    import numpy as np

    runs, top_seeds, streams = [], set(), set()
    protocol = None
    for label, path in inputs.items():
        command.runner.raise_if_cancelled()
        identity, seed, assigned, duration, flux = _read_recycling_run(path)
        if protocol is not None and identity != protocol:
            raise ValidationError("合并 WE 重复时需使用相同源构象、后端、目标、分箱和传播协议。")
        if seed in top_seeds or streams & assigned:
            raise ValidationError("WE 重复使用了相同运行种子或 GROMACS 随机流。请使用独立采样。")
        protocol = identity
        top_seeds.add(seed)
        streams.update(assigned)
        runs.append((label, path, seed, flux))

    common = min(len(rows) for _, _, _, rows in runs)
    first, last = params["first_iteration"], params["last_iteration"] or common
    if not 1 <= first < last <= common:
        raise ValidationError("通量分析需至少两轮，且所有独立重复都须覆盖该区间。")
    n_rounds = last - first + 1
    summary = folder / "replicate-flux.csv"
    profile = folder / "iteration-flux.csv"
    means = []
    with (summary.open("w", newline="", encoding="ascii") as run_file,
          profile.open("w", newline="", encoding="ascii") as profile_file):
        by_run, by_round = csv.writer(run_file), csv.writer(profile_file)
        by_run.writerow(["replicate", "seed", "input_sha256", "target_events", "arrival_weight", "mean_flux_per_ps",
                         "first_half_flux_per_ps", "second_half_flux_per_ps"])
        by_round.writerow(["replicate", "iteration", "end_ps", "target_events", "arrival_weight", "flux_per_ps",
                           "running_flux_per_ps"])
        for label, path, seed, rows in runs:
            weight, events = 0.0, 0
            for i, (count, value) in enumerate(rows[first - 1:last], first):
                weight = math.fsum((weight, value))
                events += count
                by_round.writerow((label, i, i * duration, count, value, value / duration,
                                   weight / ((i - first + 1) * duration)))
            mean = weight / (n_rounds * duration)
            middle = first - 1 + n_rounds // 2
            before = math.fsum(value for _, value in rows[first - 1:middle]) / ((n_rounds // 2) * duration)
            after = math.fsum(value for _, value in rows[middle:last]) / ((last - middle) * duration)
            by_run.writerow((label, seed, hash_file_sha256(path), events, weight, mean, before, after))
            means.append(mean)

    average = math.fsum(means) / len(means)
    interval = None
    if len(means) > 1 and average > 0:
        rng = np.random.default_rng(params["bootstrap_seed"])
        weights = rng.dirichlet(np.ones(len(means)), size=params["bootstrap_draws"])
        interval = [float(value) for value in np.quantile(np.sum(weights * means, axis=1), [.025, .975])]
    rate = average if params["stationarity_reviewed"] and average > 0 else None
    return {"run_flux": summary, "iteration_flux": profile}, {
        "quantity": ("observation_recycling_probability_flux" if protocol[-2] == "target_checked_at_each_observation"
                     else "endpoint_recycling_probability_flux"),
        "first_iteration": first, "last_iteration": last, "target_observation_interval_ps": protocol[-1],
        "resampling_interval_ps": duration,
        "independent_runs": len(runs), "mean_flux_per_ps": average, "flux_interval_95_per_ps": interval,
        "interval_method": "bayesian_bootstrap_over_independent_runs" if interval is not None else None,
        "source_protocol": ("weighted_coordinate_mixture_fresh_maxwell_velocities" if len(protocol[0]) > 1
                            else "fixed_coordinates_fresh_maxwell_velocities"),
        "source_distribution": [{"sha256": sha, "probability": probability, "distance_nm": distance}
                                for sha, probability, distance in protocol[0]],
        "stationarity_reviewed": params["stationarity_reviewed"],
        "rate_estimate_per_ps": rate, "mfpt_estimate_ps": 1 / rate if rate is not None else None,
        "mfpt_interval_95_ps": [1 / interval[1], 1 / interval[0]] if rate and interval and interval[0] > 0 else None,
    }
