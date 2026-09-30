"""Frame-count capability decisions for selected and realized trajectories.

Unknown evidence is not interpreted as a one-frame trajectory.  The same
policy is used by GUI preflight, execution planning and publication.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, Sequence
from typing import Any


_HEAVY = frozenset({
    "pca", "clustering", "dccm", "free_energy_landscape", "free_energy_basins",
})
_GEOMETRY = frozenset({
    "distance", "contacts", "hbond", "secondary_structure", "residue_contact_matrix",
})
_DYNAMIC = _HEAVY | frozenset({"rmsf", "trajectory_animation"})


@dataclass(frozen=True)
class CapabilityDecision:
    status: str
    reason: str | None
    frame_count: int | None
    trajectory_role: str

    @property
    def runnable(self) -> bool:
        return self.status in {"AVAILABLE", "SNAPSHOT_ONLY", "UNKNOWN"}

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status, "reason": self.reason,
            "frame_count": self.frame_count,
            "trajectory_role": self.trajectory_role,
            "temporal_semantics": (
                "SNAPSHOT" if self.status == "SNAPSHOT_ONLY" else
                "TIME_SERIES" if self.status == "AVAILABLE" else
                "UNKNOWN"
            ),
        }


@dataclass(frozen=True)
class TrajectoryCapabilityProfile:
    selected_frame_count: int | None
    selected_start_ps: float | None
    selected_end_ps: float | None
    role_frame_counts: Mapping[str, int | None]
    decisions: Mapping[str, CapabilityDecision]
    stage: str
    reference_mode: str

    @property
    def is_single_frame(self) -> bool:
        return self.selected_frame_count == 1

    @property
    def has_temporal_variation(self) -> bool:
        return self.selected_frame_count is not None and self.selected_frame_count >= 2

    def realized_selection(self, requested: Sequence[str]) -> list[str]:
        return [name for name in requested if self.decisions[name].runnable]

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "stage": self.stage,
            "reference_mode": self.reference_mode,
            "selected_frame_count": self.selected_frame_count,
            "selected_start_ps": self.selected_start_ps,
            "selected_end_ps": self.selected_end_ps,
            "role_frame_counts": dict(self.role_frame_counts),
            "is_single_frame": self.is_single_frame,
            "has_temporal_variation": self.has_temporal_variation,
            "capabilities": {name: decision.as_dict() for name, decision in self.decisions.items()},
        }


def build_trajectory_capability_profile(
    selected_frame_count: int | None,
    requested: Sequence[str],
    *,
    reference_mode: str = "first_analyzed_frame",
    selected_start_ps: float | None = None,
    selected_end_ps: float | None = None,
    role_frame_counts: Mapping[str, int | None] | None = None,
    stage: str = "preflight",
) -> TrajectoryCapabilityProfile:
    """Build a role-aware, immutable policy without scanning coordinate frames."""
    if selected_frame_count is not None and selected_frame_count < 0:
        raise ValueError("selected frame count cannot be negative")
    if reference_mode not in {"tpr", "first_analyzed_frame"}:
        raise ValueError("unknown RMSD reference mode")
    counts = dict(role_frame_counts or {})
    for role, count in counts.items():
        if count is not None and count < 0:
            raise ValueError(f"{role} frame count cannot be negative")
    if selected_frame_count == 0:
        raise ValueError("所选时间范围内没有轨迹帧。")
    decisions: dict[str, CapabilityDecision] = {}
    for name in dict.fromkeys(requested):
        role = (
            "heavy" if name in _HEAVY else
            "geometry" if name in _GEOMETRY else
            "SASAAnalysisTrajectory" if name == "sasa" else
            "aligned"
        )
        count = counts.get(role, selected_frame_count)
        decisions[name] = _decision(name, count, role, reference_mode)
    return TrajectoryCapabilityProfile(
        selected_frame_count, selected_start_ps, selected_end_ps,
        MappingProxyType(counts), MappingProxyType(decisions), stage, reference_mode,
    )


def _decision(name: str, count: int | None, role: str,
              reference_mode: str) -> CapabilityDecision:
    if count is None:
        status, reason = "UNKNOWN", "FRAME_COUNT_UNAVAILABLE"
    elif count == 0:
        status, reason = "BLOCKED_INVALID_INPUT", "NO_TRAJECTORY_FRAMES"
    elif count == 1 and name in {"free_energy_landscape", "free_energy_basins"}:
        status, reason = "NOT_APPLICABLE_DEPENDENCY", "PCA_PROJECTION_UNAVAILABLE"
    elif count == 1 and name == "rmsd" and reference_mode == "first_analyzed_frame":
        status, reason = "NOT_APPLICABLE", "SINGLE_FRAME_TRIVIAL_SELF_REFERENCE"
    elif count == 1 and name in _DYNAMIC:
        status, reason = "NOT_APPLICABLE", "INSUFFICIENT_TEMPORAL_FRAMES"
    elif count == 1:
        status, reason = "SNAPSHOT_ONLY", "SINGLE_FRAME_INPUT"
    else:
        status, reason = "AVAILABLE", None
    return CapabilityDecision(status, reason, count, role)


def decision_for_role(
    profile: TrajectoryCapabilityProfile | Mapping[str, Any],
    name: str,
    role: str,
) -> CapabilityDecision:
    """Apply the same policy to a metric's actual numerical trajectory role."""
    if isinstance(profile, TrajectoryCapabilityProfile):
        counts = profile.role_frame_counts
        selected = profile.selected_frame_count
        reference_mode = profile.reference_mode
    else:
        counts = profile.get("role_frame_counts")
        counts = counts if isinstance(counts, Mapping) else {}
        selected = profile.get("selected_frame_count")
        reference_mode = str(profile.get("reference_mode") or "first_analyzed_frame")
    count = counts.get(role, selected)
    if count is not None and (not isinstance(count, int) or isinstance(count, bool) or count < 0):
        raise ValueError(f"invalid {role} frame count")
    return _decision(name, count, role, reference_mode)


def apply_capability_to_standard_outcomes(
    standard: dict[str, Any], profile: TrajectoryCapabilityProfile,
) -> None:
    """Record blocked outcomes and annotate each produced metric's evidence."""
    outcomes = standard.setdefault("analysis_outcomes", [])
    for name, decision in profile.decisions.items():
        if not decision.runnable and name not in {
            "free_energy_landscape", "free_energy_basins", "trajectory_animation",
        }:
            target = "pc1-pc2-projection" if name == "pca" else "capability-gate"
            outcomes.append({
                "id": f"{name}:{target}", "analysis": name, "target": target,
                "status": "not-applicable", "outputs": [],
                "reason": decision.reason, "capability_status": decision.status,
                "capability_reason": decision.reason,
                "frame_count": decision.frame_count,
                "temporal_semantics": "SNAPSHOT" if decision.frame_count == 1 else "UNKNOWN",
                "trajectory_role": decision.trajectory_role,
            })
    for outcome in outcomes:
        if not isinstance(outcome, dict):
            continue
        decision = profile.decisions.get(str(outcome.get("analysis") or ""))
        if decision is None:
            continue
        role = str(outcome.get("trajectory_role") or "")
        trace = outcome.get("provenance")
        if not role and isinstance(trace, Mapping):
            parameters = trace.get("parameters")
            if isinstance(parameters, Mapping):
                role = str(parameters.get("trajectory_role") or "")
        if role and role in profile.role_frame_counts:
            decision = decision_for_role(profile, str(outcome["analysis"]), role)
        outcome.setdefault("capability_status", decision.status)
        outcome.setdefault("capability_reason", decision.reason)
        outcome.setdefault("frame_count", decision.frame_count)
        outcome.setdefault("temporal_semantics", (
            "SNAPSHOT" if decision.frame_count == 1 else
            "TIME_SERIES" if decision.frame_count is not None else "UNKNOWN"
        ))
        if isinstance(trace, dict):
            parameters = dict(trace.get("parameters") or {})
            parameters.update({
                "frame_count": decision.frame_count,
                "temporal_semantics": outcome["temporal_semantics"],
                "capability_status": decision.status,
                "capability_reason": decision.reason,
            })
            trace["parameters"] = parameters
        for raw in outcome.get("outputs", []):
            output_trace = (standard.get("provenance") or {}).get(str(raw))
            if isinstance(output_trace, dict):
                parameters = dict(output_trace.get("parameters") or {})
                parameters.update({
                    "frame_count": decision.frame_count,
                    "temporal_semantics": outcome["temporal_semantics"],
                    "capability_status": decision.status,
                    "capability_reason": decision.reason,
                })
                output_trace["parameters"] = parameters
