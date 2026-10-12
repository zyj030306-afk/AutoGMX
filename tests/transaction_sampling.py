"""Sampling boundaries for transaction fixtures with sentinel trajectory bytes."""


def unavailable_sampling(*args, **kwargs):
    raise OSError("transaction sentinel fixture: actual sampling unavailable")


def patch_unavailable_transaction_sampling(monkeypatch, coordinator):
    from analysis import trajectory

    # Patch both the module used by standard's dynamic import and the direct
    # coordinator alias. Keep actual_sampling_from_role_evidence's hash gate real.
    monkeypatch.setattr(trajectory, "read_actual_sampling_evidence", unavailable_sampling)
    monkeypatch.setattr(coordinator, "read_actual_sampling_evidence", unavailable_sampling)


def unknown_planned_sampling(_topology, _trajectory, max_frames, *, start_ps=None, end_ps=None, **kwargs):
    return {
        "mode": "full", "requested_max_frames": max(0, int(max_frames)),
        "original_total_frames": None, "original_frames": None,
        "selected_interval_frames": None, "source_interval_frame_count": None,
        "frame_stride": 1, "estimated_analyzed_frames": None, "estimated_output_frames": None,
        "start_ps": start_ps, "end_ps": end_ps,
        "trajectory_start_ps": None, "trajectory_end_ps": None,
        "warning": "transaction sentinel fixture: sampling unavailable",
        "inspection_method": "transaction sentinel fixture: sampling unavailable", "cache_hit": False,
    }


def patch_unknown_planned_sampling(monkeypatch, coordinator):
    # A combined pipeline fixture may call _patch_coordinator after _setup.
    # Preserve only _setup's explicitly marked simulated planned-count chooser.
    if not getattr(coordinator.choose_analysis_sampling, "transaction_simulated_plan", False):
        monkeypatch.setattr(coordinator, "choose_analysis_sampling", unknown_planned_sampling)
