"""Qt-free immutable analysis results and their JSON wire representation."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
import math
from types import MappingProxyType


def freeze_json(value):
    """Copy JSON-compatible values into immutable mappings and tuples.

    Reject non-string keys, non-finite numbers and arbitrary Python objects
    rather than silently producing a lossy or non-standard JSON payload.
    """
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise TypeError("JSON object keys must be strings")
        return MappingProxyType({key: freeze_json(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze_json(item) for item in value)
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("JSON numbers must be finite")
        return value
    raise TypeError(f"Unsupported JSON value: {type(value).__name__}")


def thaw_json(value):
    """Return an independent, JSON-serializable copy of a frozen payload."""
    if isinstance(value, Mapping):
        return {key: thaw_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [thaw_json(item) for item in value]
    return freeze_json(value)


def _text(value, name, *, blank=False):
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string")
    if not blank and not value.strip():
        raise ValueError(f"{name} must not be blank")


def _strings(value, name):
    if not isinstance(value, (list, tuple)):
        raise TypeError(f"{name} must be a list or tuple")
    for item in value:
        _text(item, name)
    return tuple(value)


class AnalysisStatus(str, Enum):
    SUCCESS = "SUCCESS"
    WARNING = "WARNING"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    BLOCKED = "BLOCKED"
    SUSPECT = "SUSPECT"
    INVALID = "INVALID"
    LEGACY_UNVERIFIED = "LEGACY_UNVERIFIED"


@dataclass(frozen=True)
class AnalysisWarning:
    code: str
    message: str

    def __post_init__(self):
        _text(self.code, "code")
        _text(self.message, "message")

    def to_dict(self):
        return {"code": self.code, "message": self.message}

    @classmethod
    def from_dict(cls, value):
        return cls(**value)


@dataclass(frozen=True)
class AnalysisFailure:
    reason_code: str
    message: str
    dependency_id: str | None = None
    downstream_effect: tuple[str, ...] = ()
    log_path: str | None = None

    def __post_init__(self):
        _text(self.reason_code, "reason_code")
        _text(self.message, "message")
        for name in ("dependency_id", "log_path"):
            if getattr(self, name) is not None:
                _text(getattr(self, name), name)
        object.__setattr__(self, "downstream_effect", _strings(self.downstream_effect, "downstream_effect"))

    def to_dict(self):
        return {"reason_code": self.reason_code, "message": self.message,
                "dependency_id": self.dependency_id, "downstream_effect": list(self.downstream_effect),
                "log_path": self.log_path}

    @classmethod
    def from_dict(cls, value):
        return cls(**value)


@dataclass(frozen=True)
class FrameSamplingMetadata:
    total_frames: int | None
    selected_frames: int | None
    analyzed_frames: int | None
    stride: int | None
    start_ps: float | None
    end_ps: float | None

    def __post_init__(self):
        for name in ("total_frames", "selected_frames", "analyzed_frames", "stride"):
            value = getattr(self, name)
            if value is not None:
                if type(value) is not int:
                    raise TypeError(f"{name} must be an integer or None")
                if value < (1 if name == "stride" else 0):
                    raise ValueError(f"Invalid {name}")
        counts = [v for v in (self.total_frames, self.selected_frames, self.analyzed_frames) if v is not None]
        if any(right > left for left, right in zip(counts, counts[1:])):
            raise ValueError("Frame counts must satisfy analyzed <= selected <= total")
        for name in ("start_ps", "end_ps"):
            value = getattr(self, name)
            if value is not None:
                if type(value) not in (int, float):
                    raise TypeError(f"{name} must be a number or None")
                if not math.isfinite(value):
                    raise ValueError(f"{name} must be finite")
        if self.start_ps is not None and self.end_ps is not None and self.start_ps > self.end_ps:
            raise ValueError("start_ps must not exceed end_ps")

    def to_dict(self):
        return {"total_frames": self.total_frames, "selected_frames": self.selected_frames,
                "analyzed_frames": self.analyzed_frames, "stride": self.stride,
                "start_ps": self.start_ps, "end_ps": self.end_ps}

    @classmethod
    def from_dict(cls, value):
        return cls(**value)


@dataclass(frozen=True)
class AnalysisResult:
    analysis_id: str
    object_id: str
    run_id: str | None
    execution_id: str | None
    status: AnalysisStatus
    statistics: Mapping[str, object] = field(default_factory=dict)
    sampling: FrameSamplingMetadata | None = None
    warnings: tuple[AnalysisWarning, ...] = ()
    failure: AnalysisFailure | None = None
    method: str = ""
    method_version: str = ""
    analysis_definition_digest: str = ""
    dependencies: tuple[str, ...] = ()
    artifacts: tuple[str, ...] = ()
    details: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(self, "status", AnalysisStatus(self.status))
        for name in ("analysis_id", "object_id"):
            _text(getattr(self, name), name)
        for name in ("run_id", "execution_id"):
            value = getattr(self, name)
            if value is not None or self.status is not AnalysisStatus.LEGACY_UNVERIFIED:
                _text(value, name)
        for name in ("statistics", "details"):
            value = getattr(self, name)
            if not isinstance(value, Mapping):
                raise TypeError(f"{name} must be a mapping")
            object.__setattr__(self, name, freeze_json(value))
        for name in ("dependencies", "artifacts"):
            object.__setattr__(self, name, _strings(getattr(self, name), name))
        for name in ("method", "method_version", "analysis_definition_digest"):
            _text(getattr(self, name), name, blank=True)
        if not isinstance(self.warnings, (list, tuple)) or any(
                not isinstance(item, AnalysisWarning) for item in self.warnings):
            raise TypeError("warnings must contain AnalysisWarning values")
        object.__setattr__(self, "warnings", tuple(self.warnings))
        if self.sampling is not None and not isinstance(self.sampling, FrameSamplingMetadata):
            raise TypeError("sampling must be FrameSamplingMetadata or None")
        if self.failure is not None and not isinstance(self.failure, AnalysisFailure):
            raise TypeError("failure must be AnalysisFailure or None")
        if self.status in {AnalysisStatus.WARNING, AnalysisStatus.SUSPECT} and not self.warnings:
            raise ValueError(f"{self.status.value} requires at least one warning")
        if self.status in {AnalysisStatus.FAILED, AnalysisStatus.BLOCKED, AnalysisStatus.INVALID} and self.failure is None:
            raise ValueError(f"{self.status.value} requires AnalysisFailure")

    @property
    def key(self) -> str:
        return f"{self.analysis_id}::{self.object_id}"

    @property
    def allows_scientific_interpretation(self) -> bool:
        return self.status in {AnalysisStatus.SUCCESS, AnalysisStatus.WARNING}

    def to_dict(self):
        return {
            "analysis_id": self.analysis_id, "object_id": self.object_id,
            "run_id": self.run_id, "execution_id": self.execution_id, "status": self.status.value,
            "statistics": thaw_json(self.statistics),
            "sampling": self.sampling.to_dict() if self.sampling is not None else None,
            "warnings": [warning.to_dict() for warning in self.warnings],
            "failure": self.failure.to_dict() if self.failure is not None else None,
            "method": self.method, "method_version": self.method_version,
            "analysis_definition_digest": self.analysis_definition_digest,
            "dependencies": list(self.dependencies), "artifacts": list(self.artifacts),
            "details": thaw_json(self.details),
        }

    @classmethod
    def from_dict(cls, value):
        data = dict(value)
        # These four fields are also required by the published wire schema.
        for name in ("analysis_id", "object_id", "status", "statistics"):
            if name not in data:
                raise ValueError(f"Missing required field: {name}")
        data.setdefault("run_id", None)
        data.setdefault("execution_id", None)
        warnings = data.get("warnings", ())
        if not isinstance(warnings, (list, tuple)):
            raise TypeError("warnings must be a list or tuple")
        data["warnings"] = tuple(AnalysisWarning.from_dict(item) for item in warnings)
        if data.get("sampling") is not None:
            data["sampling"] = FrameSamplingMetadata.from_dict(data["sampling"])
        if data.get("failure") is not None:
            data["failure"] = AnalysisFailure.from_dict(data["failure"])
        return cls(**data)
