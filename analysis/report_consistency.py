"""Structured, Qt-free report render consistency checks."""
from dataclasses import dataclass
from collections.abc import Mapping
import math
from pathlib import Path

from .result_model import AnalysisStatus, AnalysisWarning, FrameSamplingMetadata, freeze_json
from .artifact_manifest import atomic_write_json

REL_TOL = 1e-5
ABS_TOL = 1e-8

@dataclass(frozen=True)
class RenderedResult:
    result_key: str
    status: AnalysisStatus
    statistics: Mapping[str, object]
    sampling: FrameSamplingMetadata | None = None
    warnings: tuple[AnalysisWarning, ...] = ()
    artifact_ids: tuple[str, ...] = ()
    scientific_interpretation: bool = False
    def __post_init__(self):
        object.__setattr__(self, "status", AnalysisStatus(self.status))
        object.__setattr__(self, "warnings", tuple(self.warnings))
        object.__setattr__(self, "artifact_ids", tuple(self.artifact_ids))
        if not isinstance(self.result_key, str) or not self.result_key.strip(): raise ValueError("result_key must be non-empty")
        if not isinstance(self.statistics, Mapping): raise TypeError("statistics must be a mapping")
        object.__setattr__(self, "statistics", freeze_json(self.statistics))

@dataclass(frozen=True)
class ReportRenderTrace:
    schema_version: int
    renderer_id: str
    run_id: str | None
    execution_id: str | None
    result_set_digest: str
    rendered_results: tuple[RenderedResult, ...]
    def __post_init__(self):
        object.__setattr__(self, "rendered_results", tuple(self.rendered_results))
        if not isinstance(self.run_id, str) or not self.run_id.strip(): raise ValueError("run_id must be non-empty")
        if not isinstance(self.result_set_digest, str) or not self.result_set_digest.strip(): raise ValueError("result_set_digest must be non-empty")
        keys=[r.result_key for r in self.rendered_results]
        if len(keys)!=len(set(keys)): raise ValueError("duplicate result_key")

@dataclass(frozen=True)
class ConsistencyIssue:
    code: str
    message: str
    result_key: str | None = None

@dataclass(frozen=True)
class ReportConsistencyReport:
    status: str
    numeric_comparison_performed: bool
    issues: tuple[ConsistencyIssue, ...]

def _issue(code, message, key=None): return ConsistencyIssue(code, message, key)

def _numbers(a, b, path=""):
    issues=[]; compared=False
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        for k in sorted(a.keys() & b.keys()):
            sub, c = _numbers(a[k], b[k], f"{path}.{k}".strip(".")); issues += sub; compared |= c
        return issues, compared
    if isinstance(a, (list,tuple)) and isinstance(b, (list,tuple)):
        if len(a)!=len(b): return [_issue("NUMERIC_MISMATCH", f"{path}: sequence length differs")], False
        for i,(x,y) in enumerate(zip(a,b)):
            sub,c=_numbers(x,y,f"{path}[{i}]"); issues+=sub; compared|=c
        return issues,compared
    if type(a) != type(b) and (a is None or b is None or isinstance(a,(Mapping,list,tuple)) or isinstance(b,(Mapping,list,tuple))):
        return [_issue("NUMERIC_MISMATCH", f"{path}: structure differs")], False
    elif isinstance(a, (int,float)) and not isinstance(a,bool) and isinstance(b,(int,float)) and not isinstance(b,bool):
        compared=True
        if not math.isclose(a,b, rel_tol=REL_TOL, abs_tol=ABS_TOL): issues.append(_issue("NUMERIC_MISMATCH", f"{path}: {a} != {b}"))
    elif (type(a) in (int, float)) != (type(b) in (int, float)):
        issues.append(_issue("NUMERIC_MISMATCH", f"{path}: numeric type differs"))
    return issues, compared

def validate_report_consistency(final_trace, detailed_trace, *, current_execution=False):
    issues=[]
    if final_trace.run_id != detailed_trace.run_id:
        return ReportConsistencyReport("REPORT_SOURCE_MISMATCH", False, (_issue("REPORT_SOURCE_MISMATCH", "run_id differs"),))
    if current_execution and final_trace.execution_id != detailed_trace.execution_id:
        issues.append(_issue("EXECUTION_MISMATCH", "execution_id differs"))
    if final_trace.result_set_digest != detailed_trace.result_set_digest:
        issues.append(_issue("RESULT_SET_DIGEST_MISMATCH", "result_set_digest differs"))
    fm={r.result_key:r for r in final_trace.rendered_results}; dm={r.result_key:r for r in detailed_trace.rendered_results}
    for x in tuple(fm.values()) + tuple(dm.values()):
        if x.scientific_interpretation and x.status in {AnalysisStatus.SUSPECT,AnalysisStatus.FAILED,AnalysisStatus.BLOCKED,AnalysisStatus.INVALID,AnalysisStatus.LEGACY_UNVERIFIED}:
            issues.append(_issue("SUPPRESSED_STATUS_INTERPRETATION", "scientific interpretation not allowed", x.result_key))
    for key in sorted(fm.keys() - dm.keys()):
        issues.append(_issue("RESULT_SET_MISMATCH", "final result missing from detailed", key))
    compared=False
    for key in sorted(fm.keys() & dm.keys()):
        a,b=fm[key],dm[key]
        if a.status != b.status: issues.append(_issue("STATUS_MISMATCH", "status differs", key))
        if a.sampling != b.sampling: issues.append(_issue("SAMPLING_MISMATCH", "frame/time sampling differs", key))
        if a.warnings != b.warnings: issues.append(_issue("WARNINGS_MISMATCH", "warnings differ", key))
        nums,c=_numbers(a.statistics,b.statistics); compared |= c; issues += [ConsistencyIssue(i.code,i.message,key) for i in nums]
    return ReportConsistencyReport("FAIL" if issues else "PASS", compared, tuple(issues))

def _json_report(report):
    return {"status": report.status, "numeric_comparison_performed": report.numeric_comparison_performed,
            "issues":[{"code":i.code,"message":i.message,"result_key":i.result_key} for i in report.issues]}

def write_report_consistency(path: str | Path, report: ReportConsistencyReport):
    atomic_write_json(Path(path), _json_report(report))
