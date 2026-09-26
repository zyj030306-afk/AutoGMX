"""Qt-free result registration, dependency decisions and verified snapshots."""

from dataclasses import dataclass, replace
import json
from pathlib import Path

from analysis.artifact_manifest import atomic_write_json
from analysis.provenance import digest_json
from analysis.result_model import AnalysisFailure, AnalysisResult, AnalysisStatus, AnalysisWarning


def _identity(value, name, *, nullable=False):
    if nullable and value is None:
        return
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonblank string")


def _lineage(result, run_id, execution_id):
    if (result.run_id, result.execution_id) != (run_id, execution_id):
        raise ValueError("Mismatched result run/execution lineage")


def _payload(schema_version, run_id, execution_id, results):
    return {"schema_version": schema_version, "run_id": run_id,
            "execution_id": execution_id, "results": [result.to_dict() for result in results]}


def _key_parts(result_key):
    _identity(result_key, "result_key")
    analysis_id, separator, object_id = result_key.partition("::")
    if not separator:
        raise ValueError("result_key must be analysis_id::object_id")
    _identity(analysis_id, "analysis_id")
    _identity(object_id, "object_id")
    return analysis_id, object_id


@dataclass(frozen=True)
class FrozenAnalysisResultRegistry:
    schema_version: int
    run_id: str | None
    execution_id: str | None
    result_set_digest: str
    results: tuple[AnalysisResult, ...]

    def __post_init__(self):
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError("Unsupported result registry schema_version")
        _identity(self.run_id, "run_id", nullable=True)
        _identity(self.execution_id, "execution_id", nullable=True)
        if not isinstance(self.results, (tuple, list)) or any(
                not isinstance(result, AnalysisResult) for result in self.results):
            raise TypeError("results must contain AnalysisResult values")
        keys = set()
        copied = []
        for result in self.results:
            _lineage(result, self.run_id, self.execution_id)
            if result.key in keys:
                raise ValueError(f"duplicate result key: {result.key}")
            keys.add(result.key)
            copied.append(AnalysisResult.from_dict(result.to_dict()))
        ordered = tuple(sorted(copied, key=lambda result: result.key))
        payload = _payload(self.schema_version, self.run_id, self.execution_id, ordered)
        if self.result_set_digest != digest_json(payload):
            raise ValueError("result_set_digest mismatch")
        object.__setattr__(self, "results", ordered)

    def get(self, result_key):
        """Return the recorded result, or None; never discover files implicitly."""
        return next((result for result in self.results if result.key == result_key), None)

    def to_dict(self):
        return dict(_payload(self.schema_version, self.run_id, self.execution_id, self.results),
                    result_set_digest=self.result_set_digest)


class AnalysisResultRegistry:
    def __init__(self, run_id, execution_id):
        _identity(run_id, "run_id")
        _identity(execution_id, "execution_id")
        self.run_id = run_id
        self.execution_id = execution_id
        self._expected = {}
        self._results = {}

    def expect(self, analysis_id, object_id):
        _identity(analysis_id, "analysis_id")
        _identity(object_id, "object_id")
        self._expected[f"{analysis_id}::{object_id}"] = (analysis_id, object_id)

    def register(self, result):
        if not isinstance(result, AnalysisResult):
            raise TypeError("result must be AnalysisResult")
        _lineage(result, self.run_id, self.execution_id)
        if result.key in self._results:
            raise ValueError(f"duplicate result key: {result.key}")
        self._results[result.key] = result

    def dependency(self, result_key, required=True):
        """Return a dependency decision as a result, without registering it.

        SUCCESS is usable; WARNING is usable with DEPENDENCY_WARNING. Missing
        or non-interpretable dependencies become BLOCKED when required, or an
        empty WARNING/DEPENDENCY_OMITTED when optional. The caller propagates
        these warnings into its downstream result; registry source records are
        never rewritten by a dependency lookup.
        """
        analysis_id, object_id = _key_parts(result_key)
        if type(required) is not bool:
            raise TypeError("required must be a bool")
        source = self._results.get(result_key)
        if source is not None and source.allows_scientific_interpretation:
            if source.status is AnalysisStatus.SUCCESS:
                return source
            warning = AnalysisWarning("DEPENDENCY_WARNING", f"Dependency {result_key} has warnings")
            return replace(source, warnings=(*source.warnings, warning))
        status = "missing" if source is None else source.status.value
        message = f"Dependency {result_key} is {status}"
        identity = dict(analysis_id=analysis_id, object_id=object_id,
                        run_id=self.run_id, execution_id=self.execution_id)
        if not required:
            return AnalysisResult(**identity, status=AnalysisStatus.WARNING,
                                  warnings=(AnalysisWarning("DEPENDENCY_OMITTED", message),))
        return AnalysisResult(**identity, status=AnalysisStatus.BLOCKED,
                              failure=AnalysisFailure("DEPENDENCY_BLOCKED", message, result_key))

    def blocked_from_dependency(self, *, analysis_id, object_id, dependency):
        """Build (but do not register) a downstream result for an unusable input."""
        if not isinstance(dependency, AnalysisResult):
            raise TypeError("dependency must be AnalysisResult")
        _lineage(dependency, self.run_id, self.execution_id)
        if dependency.allows_scientific_interpretation:
            raise ValueError("A usable dependency cannot block a result")
        return AnalysisResult(
            analysis_id=analysis_id, object_id=object_id,
            run_id=self.run_id, execution_id=self.execution_id,
            status=AnalysisStatus.BLOCKED, dependencies=(dependency.key,),
            failure=AnalysisFailure("DEPENDENCY_BLOCKED",
                f"Dependency {dependency.key} is {dependency.status.value}", dependency.key),
        )

    def freeze(self):
        """Snapshot current records; later registrations do not change this snapshot."""
        results = dict(self._results)
        for key, (analysis_id, object_id) in self._expected.items():
            if key not in results:
                results[key] = AnalysisResult(
                    analysis_id=analysis_id, object_id=object_id,
                    run_id=self.run_id, execution_id=self.execution_id,
                    status=AnalysisStatus.FAILED,
                    failure=AnalysisFailure("RESULT_NOT_RECORDED", f"Expected result {key} was not recorded"),
                )
        ordered = tuple(results[key] for key in sorted(results))
        digest = digest_json(_payload(1, self.run_id, self.execution_id, ordered))
        return FrozenAnalysisResultRegistry(1, self.run_id, self.execution_id, digest, ordered)


def write_frozen_registry(path, snapshot):
    """Write exactly this verified snapshot using the existing atomic JSON writer."""
    if not isinstance(snapshot, FrozenAnalysisResultRegistry):
        raise TypeError("snapshot must be FrozenAnalysisResultRegistry")
    atomic_write_json(path, snapshot.to_dict())


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def _reject_constant(value):
    raise ValueError(f"Non-finite JSON constant: {value}")


def load_frozen_registry(path, expected_run_id=None, expected_execution_id=None):
    """Read only path, fail closed on invalid data, and never scan sibling files."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"),
                          object_pairs_hook=_unique_object, parse_constant=_reject_constant)
        fields = {"schema_version", "run_id", "execution_id", "result_set_digest", "results"}
        if not isinstance(data, dict) or set(data) != fields:
            raise ValueError("Invalid result registry envelope fields")
        if not isinstance(data["results"], list):
            raise ValueError("results must be a JSON array")
        payload = {key: value for key, value in data.items() if key != "result_set_digest"}
        if data["result_set_digest"] != digest_json(payload):
            raise ValueError("result_set_digest mismatch")
        for name, expected in (("run_id", expected_run_id), ("execution_id", expected_execution_id)):
            if expected is not None and data[name] != expected:
                raise ValueError(f"Unexpected {name}")
        data["results"] = tuple(AnalysisResult.from_dict(result) for result in data["results"])
        return FrozenAnalysisResultRegistry(**data)
    except (TypeError, KeyError, ValueError) as exc:
        raise ValueError(f"Invalid frozen result registry: {exc}") from exc
