"""Independent diagnostics for rescaled first passages recorded by PLUMED."""

import csv
import json
import math

import numpy as np
from scipy.stats import chi2

from .provenance import hash_file_sha256
from workflow.errors import ValidationError
from workflow.research_infrequent import EVENT_FIELDS
from workflow.research_methods import DataType
from workflow.research_tasks import read_bundle


def exponential_ks(times):
    """KS distance to an exponential with the mean fitted to each sample."""
    n = times.shape[-1]
    scaled = np.sort(times / times.mean(axis=-1, keepdims=True), axis=-1)
    expected = -np.expm1(-scaled)
    ecdf = np.arange(1, n + 1) / n
    return np.maximum(np.max(ecdf - expected, axis=-1), np.max(expected - (ecdf - 1 / n), axis=-1))


def run_infrequent_statistics(_method, inputs, params, folder, _gmx, command):
    source = inputs["sampling"]
    manifest, files = read_bundle(source, DataType.INFREQUENT_RUN)
    meta = manifest["metadata"]
    if (meta.get("method") != "infrequent_metad" or "events" not in files
            or type(meta.get("replicates")) is not int or not 2 <= meta["replicates"] <= 128):
        raise ValidationError("请选择已完成的低频元动力学重复结果。")
    events, seeds = [], set()
    with files["events"].open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != list(EVENT_FIELDS):
            raise ValidationError("首次到达表的列定义无效。")
        for index, row in enumerate(reader):
            try:
                identifier, velocity, dynamics, observed, start, stop = (int(row[key]) for key in EVENT_FIELDS[:6])
                biased, alpha, rescaled = (float(row[key]) for key in EVENT_FIELDS[6:9])
                hills = int(row["hills_after_source_exit"]) if observed else None
            except (TypeError, ValueError) as exc:
                raise ValidationError("首次到达表含无效数据。") from exc
            if (identifier != index or len({velocity, dynamics}) != 2 or min(velocity, dynamics) <= 0
                    or seeds.intersection((velocity, dynamics)) or observed not in (0, 1) or not 0 <= start <= stop
                    or observed and (start == stop or hills < 0) or not observed and row["hills_after_source_exit"] != ""
                    or not all(map(math.isfinite, (biased, alpha, rescaled))) or biased <= 0 or alpha < 1 - 1e-8
                    or not math.isclose(rescaled, biased * alpha, rel_tol=1e-10, abs_tol=0)):
                raise ValidationError("首次到达表的种子、事件或重标定时间不一致。")
            seeds.update((velocity, dynamics))
            events.append((bool(observed), rescaled, alpha, hills))
    arrivals = [row for row in events if row[0]]
    if len(events) != meta["replicates"] or len(arrivals) != meta.get("observed_events"):
        raise ValidationError("首次到达表的重复数与结果清单不一致。")

    times = np.array([row[1] for row in arrivals])
    censored = len(events) - len(arrivals)
    suspect = sum(row[3] > 0 for row in arrivals)
    result = {"replicates": len(events), "observed_events": len(times), "right_censored": censored,
              "events_with_hills_after_source_exit": suspect,
              "median_event_acceleration": float(np.median([row[2] for row in arrivals])) if arrivals else None,
              "exponential_test": None, "mean_first_passage_time_ps": None, "mean_ci_ps": None,
              "kinetics_status": "insufficient_evidence"}
    reasons = []
    if censored:
        reasons.append("right_censored_replicates_present")
    if len(times) < params["min_events"]:
        reasons.append("too_few_observed_events")
    if suspect:
        reasons.append("hills_deposited_between_last_source_frame_and_target")
    if not params["kinetic_assumptions_reviewed"]:
        reasons.append("initial_ensemble_and_transition_bias_not_reviewed")
    if not censored and len(times) >= params["min_events"]:
        # Exponential is a scale family, so the fitted-null bootstrap can use mean one.
        distance = float(exponential_ks(times))
        rng = np.random.default_rng(params["bootstrap_seed"])
        exceedances = 0
        repeats = params["bootstrap_repeats"]
        for start in range(0, repeats, 256):
            command.runner.raise_if_cancelled()
            draws = rng.exponential(size=(min(256, repeats - start), len(times)))
            exceedances += int(np.count_nonzero(exponential_ks(draws) >= distance))
        p = (exceedances + 1) / (repeats + 1)
        result["exponential_test"] = {"statistic": distance, "p_value": p, "replicates": repeats,
                                      "method": "fitted_exponential_parametric_bootstrap_ks"}
        if p < params["significance"]:
            reasons.append("exponential_model_rejected")
        if not reasons:
            total = float(times.sum())
            if not math.isfinite(total):
                raise ValidationError("重标定时间之和超出数值范围。")
            probabilities = [1 - params["significance"] / 2, params["significance"] / 2]
            result.update(kinetics_status="eligible_under_reviewed_assumptions",
                          mean_first_passage_time_ps=total / len(times),
                          mean_ci_ps=(total / (chi2.ppf(probabilities, df=2 * len(times)) / 2)).tolist())
    result["reasons"] = reasons
    result["source_sha256"] = hash_file_sha256(source)
    report = folder / "infrequent-statistics.json"
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return {"statistics": report}, result
