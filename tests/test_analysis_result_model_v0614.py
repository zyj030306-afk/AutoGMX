import dataclasses
import json
import math

import pytest

from analysis.result_model import (
    AnalysisFailure, AnalysisResult, AnalysisStatus, AnalysisWarning,
    FrameSamplingMetadata, freeze_json, thaw_json,
)


def valid_result(**changes):
    values = dict(
        analysis_id="rmsd", object_id="receptor_backbone", run_id="a" * 64,
        execution_id="11111111-1111-4111-8111-111111111111",
        status=AnalysisStatus.SUCCESS, statistics={"mean": 0.21, "max": 0.44},
        sampling=FrameSamplingMetadata(1001, 1001, 1001, 1, 0.0, 100000.0),
        method="gmx rms", method_version="2026.3", analysis_definition_digest="b" * 64,
    )
    values.update(changes)
    return AnalysisResult(**values)


def test_only_success_and_warning_allow_interpretation():
    for status in AnalysisStatus:
        legacy = status is AnalysisStatus.LEGACY_UNVERIFIED
        item = valid_result(
            status=status, run_id=None if legacy else "a" * 64,
            execution_id=None if legacy else valid_result().execution_id,
            warnings=(AnalysisWarning("CHECK", "not interpretable"),),
            failure=AnalysisFailure("BROKEN", "not usable") if status in {
                AnalysisStatus.INVALID, AnalysisStatus.FAILED, AnalysisStatus.BLOCKED
            } else None,
        )
        assert item.allows_scientific_interpretation == (status in {
            AnalysisStatus.SUCCESS, AnalysisStatus.WARNING})
        assert AnalysisResult.from_dict(item.to_dict()).to_dict() == item.to_dict()


def test_result_payload_is_deeply_immutable_and_round_trips():
    source = {"mean": 0.21, "nested": {"n": 4, "array": [1, {"ok": True}]}}
    result = valid_result(statistics=source, details=source, dependencies=["energy"], artifacts=["rmsd.xvg"])
    source["nested"]["n"] = 99
    assert result.to_dict()["statistics"]["nested"]["n"] == 4
    with pytest.raises(TypeError):
        result.statistics["nested"]["n"] = 5
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.status = AnalysisStatus.FAILED
    assert result.dependencies == ("energy",)
    assert result.artifacts == ("rmsd.xvg",)
    assert result.key == "rmsd::receptor_backbone"
    exported = result.to_dict()
    exported["details"]["nested"]["array"][1]["ok"] = False
    assert result.to_dict()["details"]["nested"]["array"][1]["ok"] is True
    assert AnalysisResult.from_dict(json.loads(json.dumps(result.to_dict()))).to_dict() == result.to_dict()


@pytest.mark.parametrize("field", ["analysis_id", "object_id", "run_id", "execution_id"])
@pytest.mark.parametrize("value", ["", "  ", None])
def test_reject_blank_identifiers(field, value):
    with pytest.raises((ValueError, TypeError)):
        valid_result(**{field: value})


@pytest.mark.parametrize("status", [AnalysisStatus.WARNING, AnalysisStatus.SUSPECT])
def test_warning_states_require_warning(status):
    with pytest.raises(ValueError):
        valid_result(status=status)


@pytest.mark.parametrize("status", [AnalysisStatus.FAILED, AnalysisStatus.BLOCKED, AnalysisStatus.INVALID])
def test_failure_states_require_failure(status):
    with pytest.raises((ValueError, TypeError)):
        valid_result(status=status)


@pytest.mark.parametrize("args", [(-1, 0, 0, 1, 0, 1), (2, 3, 1, 1, 0, 1),
    (3, 2, 3, 1, 0, 1), (3, 2, 1, 0, 0, 1), (True, 1, 1, 1, 0, 1),
    (1.5, 1, 1, 1, 0, 1), (3, 2, 1, 1, 2, 1), (3, 2, 1, 1, 0, math.inf),
    (2, None, 3, 1, 0, 1)])
def test_invalid_sampling(args):
    with pytest.raises((TypeError, ValueError)):
        FrameSamplingMetadata(*args)


def test_unknown_sampling_and_failure_roundtrip():
    effects = ["rmsd", "report"]
    failure = AnalysisFailure("NO_INPUT", "missing", "trajectory", effects, "logs/a.log")
    effects.append("changed")
    result = valid_result(status=AnalysisStatus.BLOCKED, failure=failure,
                          sampling=FrameSamplingMetadata(None, None, None, None, None, None))
    assert failure.downstream_effect == ("rmsd", "report")
    assert AnalysisResult.from_dict(result.to_dict()) == result


@pytest.mark.parametrize("value", [{1: "bad"}, {"x": math.nan}, {"x": math.inf}, {"x": {1, 2}}, {"x": object()}])
def test_payload_rejects_non_json_values(value):
    with pytest.raises((TypeError, ValueError)):
        valid_result(statistics=value)


def test_freeze_thaw_copies_nested_containers():
    original = {"a": [None, True, 1, 1.2, "x", {"b": []}]}
    frozen = freeze_json(original)
    assert thaw_json(frozen) == original
    assert thaw_json(frozen) is not original


def test_from_dict_rejects_unknown_fields_and_bad_nested_types():
    payload = valid_result().to_dict()
    with pytest.raises(TypeError):
        AnalysisResult.from_dict(dict(payload, unknown=True))
    for changes in ({"warnings": ["bad"]}, {"failure": "bad"}, {"sampling": "bad"},
                    {"statistics": []}, {"dependencies": "bad"}):
        with pytest.raises((ValueError, TypeError)):
            valid_result(**changes)


@pytest.mark.parametrize("status", [s for s in AnalysisStatus if s is not AnalysisStatus.LEGACY_UNVERIFIED])
@pytest.mark.parametrize("field", ["run_id", "execution_id"])
def test_all_verified_states_require_lineage(status, field):
    with pytest.raises((TypeError, ValueError), match=field):
        valid_result(status=status, warnings=[AnalysisWarning("CHECK", "check")],
                     failure=AnalysisFailure("BROKEN", "broken"), **{field: None})


def test_legacy_wire_payload_can_omit_lineage():
    result = AnalysisResult.from_dict(dict(analysis_id="old", object_id="protein",
        status="LEGACY_UNVERIFIED", statistics={}))
    assert result.run_id is None and result.execution_id is None
    assert not result.allows_scientific_interpretation


def test_schema_contract_shape():
    from pathlib import Path

    schema = json.loads((Path(__file__).parents[1] / "docs/schemas/analysis-results-v1.schema.json").read_text(encoding="utf-8"))
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]["status"]["enum"]) == {s.value for s in AnalysisStatus}
    assert schema["required"] == ["analysis_id", "object_id", "status", "statistics"]
    assert set(valid_result().to_dict()) == set(schema["properties"])


def test_schema_validates_state_and_lineage_constraints():
    from pathlib import Path

    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((Path(__file__).parents[1] / "docs/schemas/analysis-results-v1.schema.json").read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    validator.check_schema(schema)
    for status in AnalysisStatus:
        payload = valid_result(status=status, warnings=[AnalysisWarning("CHECK", "check")],
                               failure=AnalysisFailure("BAD", "bad")).to_dict()
        validator.validate(payload)
        if status is not AnalysisStatus.LEGACY_UNVERIFIED:
            for field in ("run_id", "execution_id"):
                for bad in (None, " "):
                    assert not validator.is_valid(dict(payload, **{field: bad}))
                missing = dict(payload)
                del missing[field]
                assert not validator.is_valid(missing)
        if status in {AnalysisStatus.WARNING, AnalysisStatus.SUSPECT}:
            assert not validator.is_valid(dict(payload, warnings=[]))
        if status in {AnalysisStatus.FAILED, AnalysisStatus.BLOCKED, AnalysisStatus.INVALID}:
            assert not validator.is_valid(dict(payload, failure=None))
    validator.validate(dict(analysis_id="old", object_id="protein", status="LEGACY_UNVERIFIED", statistics={}))
    assert not validator.is_valid(dict(valid_result().to_dict(), unexpected=True))


@pytest.mark.parametrize("warnings", ["", {}, "bad", {"code": "bad"}, None, 0, set()])
def test_from_dict_rejects_invalid_warning_containers(warnings):
    with pytest.raises(TypeError, match="warnings must be a list or tuple"):
        AnalysisResult.from_dict(dict(valid_result().to_dict(), warnings=warnings))


def test_model_import_needs_only_standard_library():
    from pathlib import Path
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, "-S", "-c",
         "from analysis.result_model import AnalysisResult; import sys; "
         "assert not any(k.startswith(('numpy', 'PySide', 'PyQt')) for k in sys.modules); "
         "print('stdlib-only import ok')"],
        cwd=Path(__file__).parents[1], capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "stdlib-only import ok"


def test_package_lazy_exports_preserve_compatibility():
    import analysis
    from analysis import (
        ResidueInteractionRequest, ResidueInteractionResult, ResiduePair,
        analyze_selected_residue_interactions, build_selected_pairs,
    )
    from analysis import residue_interactions

    for value in (ResidueInteractionRequest, ResidueInteractionResult, ResiduePair,
                  analyze_selected_residue_interactions, build_selected_pairs):
        assert value is getattr(residue_interactions, value.__name__)
        assert value is getattr(analysis, value.__name__)
    with pytest.raises(AttributeError):
        getattr(analysis, "not_an_export")
