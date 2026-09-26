import dataclasses
import json
from pathlib import Path
import subprocess
import sys

import pytest

from analysis.provenance import digest_json
from analysis.result_model import AnalysisFailure, AnalysisResult, AnalysisStatus, AnalysisWarning
from analysis.result_registry import (
    AnalysisResultRegistry, FrozenAnalysisResultRegistry,
    load_frozen_registry, write_frozen_registry,
)


RUN_ID = "a" * 64
EXECUTION_ID = "11111111-1111-4111-8111-111111111111"
KEY = "pca_projection::receptor_backbone"


def result(analysis_id="pca_projection", object_id="receptor_backbone", **changes):
    values = dict(analysis_id=analysis_id, object_id=object_id, run_id=RUN_ID,
                  execution_id=EXECUTION_ID, status=AnalysisStatus.SUCCESS,
                  statistics={"nested": {"values": [1, 2]}})
    values.update(changes)
    return AnalysisResult(**values)


def snapshot(*results):
    registry = AnalysisResultRegistry(RUN_ID, EXECUTION_ID)
    for item in results:
        registry.register(item)
    return registry.freeze()


def save_payload(path, payload, *, redigest=False):
    if redigest:
        payload["result_set_digest"] = digest_json({
            k: v for k, v in payload.items() if k != "result_set_digest"})
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_expected_missing_becomes_failure_without_overwriting_recorded_result():
    registry = AnalysisResultRegistry(RUN_ID, EXECUTION_ID)
    registry.expect("pca_projection", "receptor_backbone")
    registry.expect("pca_projection", "receptor_backbone")
    missing = registry.freeze().get(KEY)
    assert missing.status is AnalysisStatus.FAILED
    assert missing.failure.reason_code == "RESULT_NOT_RECORDED"
    assert (missing.run_id, missing.execution_id) == (RUN_ID, EXECUTION_ID)
    registry.register(result())
    assert registry.freeze().get(KEY).status is AnalysisStatus.SUCCESS


def test_duplicate_registration_rejected():
    registry = AnalysisResultRegistry(RUN_ID, EXECUTION_ID)
    registry.register(result())
    with pytest.raises(ValueError, match="duplicate"):
        registry.register(result())


@pytest.mark.parametrize("field", ["run_id", "execution_id"])
def test_registration_rejects_foreign_lineage(field):
    registry = AnalysisResultRegistry(RUN_ID, EXECUTION_ID)
    with pytest.raises(ValueError, match="lineage"):
        registry.register(result(**{field: "other"}))


@pytest.mark.parametrize("field", ["run_id", "execution_id"])
@pytest.mark.parametrize("value", [None, "", "  ", 1])
def test_mutable_registry_rejects_invalid_identity(field, value):
    with pytest.raises((TypeError, ValueError), match=field):
        AnalysisResultRegistry(**{**dict(run_id=RUN_ID, execution_id=EXECUTION_ID), field: value})


def test_required_success_and_warning_propagation_do_not_mutate_source():
    registry = AnalysisResultRegistry(RUN_ID, EXECUTION_ID)
    original = result(status=AnalysisStatus.WARNING, warnings=[AnalysisWarning("LOW_N", "Few frames")])
    registry.register(original)
    dependency = registry.dependency(KEY)
    assert dependency.status is AnalysisStatus.WARNING
    assert dependency.allows_scientific_interpretation
    assert [w.code for w in dependency.warnings] == ["LOW_N", "DEPENDENCY_WARNING"]
    assert registry.freeze().get(KEY).warnings == original.warnings
    assert registry.dependency(KEY).warnings == dependency.warnings
    registry.register(result("rmsd"))
    assert registry.dependency("rmsd::receptor_backbone").status is AnalysisStatus.SUCCESS


@pytest.mark.parametrize("status", [s for s in AnalysisStatus if s not in {
    AnalysisStatus.SUCCESS, AnalysisStatus.WARNING}])
def test_unusable_required_dependencies_block(status):
    registry = AnalysisResultRegistry(RUN_ID, EXECUTION_ID)
    source = result(status=status, warnings=[AnalysisWarning("CHECK", "Check")],
                    failure=AnalysisFailure("BAD", "Broken"))
    registry.register(source)
    dependency = registry.dependency(KEY)
    assert dependency.status is AnalysisStatus.BLOCKED
    assert dependency.failure.reason_code == "DEPENDENCY_BLOCKED"
    assert dependency.failure.dependency_id == KEY
    blocked = registry.blocked_from_dependency(
        analysis_id="free_energy_landscape", object_id="pc1_pc2", dependency=source)
    assert blocked.status is AnalysisStatus.BLOCKED
    assert blocked.key == "free_energy_landscape::pc1_pc2"
    assert blocked.failure.dependency_id == KEY
    assert blocked.dependencies == (KEY,)
    assert not blocked.statistics and not blocked.artifacts


def test_missing_required_blocks_and_missing_optional_warns_without_registration():
    registry = AnalysisResultRegistry(RUN_ID, EXECUTION_ID)
    assert registry.dependency(KEY).status is AnalysisStatus.BLOCKED
    optional = registry.dependency(KEY, required=False)
    assert optional.status is AnalysisStatus.WARNING
    assert optional.warnings[0].code == "DEPENDENCY_OMITTED"
    assert not optional.statistics and not optional.artifacts
    assert registry.freeze().results == ()


def test_optional_failed_dependency_is_omitted():
    registry = AnalysisResultRegistry(RUN_ID, EXECUTION_ID)
    registry.register(result(status=AnalysisStatus.FAILED, failure=AnalysisFailure("BAD", "bad")))
    omitted = registry.dependency(KEY, required=False)
    assert omitted.status is AnalysisStatus.WARNING
    assert omitted.warnings[0].code == "DEPENDENCY_OMITTED"


def test_snapshot_is_deeply_immutable_sorted_detached_and_deterministic():
    first, second = result("z"), result("a")
    registry = AnalysisResultRegistry(RUN_ID, EXECUTION_ID)
    registry.register(first)
    registry.register(second)
    frozen = registry.freeze()
    reverse = snapshot(second, first)
    assert frozen.to_dict() == reverse.to_dict()
    assert [r.key for r in frozen.results] == [second.key, first.key]
    assert frozen.result_set_digest == digest_json({
        k: v for k, v in frozen.to_dict().items() if k != "result_set_digest"})
    assert frozen.get("unknown::object") is None
    with pytest.raises(dataclasses.FrozenInstanceError):
        frozen.run_id = "other"
    with pytest.raises(TypeError):
        frozen.results[0].statistics["nested"]["values"][0] = 9
    exported = frozen.to_dict()
    exported["results"][0]["statistics"]["nested"]["values"][0] = 9
    registry.register(result("third"))
    assert frozen.to_dict() == reverse.to_dict()


def test_digest_changes_with_payload_and_lineage():
    baseline = snapshot(result()).result_set_digest
    assert snapshot(result(statistics={"mean": 8})).result_set_digest != baseline
    registry = AnalysisResultRegistry(RUN_ID, "different-execution")
    registry.register(result(execution_id="different-execution"))
    assert registry.freeze().result_set_digest != baseline


def test_write_load_roundtrip(tmp_path):
    frozen = snapshot(result())
    path = tmp_path / "nested" / "results.json"
    write_frozen_registry(path, frozen)
    loaded = load_frozen_registry(path, expected_run_id=RUN_ID, expected_execution_id=EXECUTION_ID)
    assert loaded.to_dict() == frozen.to_dict()
    assert isinstance(loaded, FrozenAnalysisResultRegistry)


@pytest.mark.parametrize("field", ["run_id", "execution_id"])
def test_load_rejects_unexpected_identity(tmp_path, field):
    path = tmp_path / "results.json"
    write_frozen_registry(path, snapshot(result()))
    with pytest.raises(ValueError, match=field):
        load_frozen_registry(path, **{"expected_" + field: "other"})


def test_load_rejects_changed_payload_with_stale_digest(tmp_path):
    path = tmp_path / "results.json"
    payload = snapshot(result()).to_dict()
    payload["results"][0]["statistics"] = {"edited": True}
    save_payload(path, payload)
    with pytest.raises(ValueError, match="digest"):
        load_frozen_registry(path)


@pytest.mark.parametrize("field", ["run_id", "execution_id"])
def test_load_rejects_result_lineage_even_with_recomputed_digest(tmp_path, field):
    path = tmp_path / "results.json"
    payload = snapshot(result()).to_dict()
    payload["results"][0][field] = "foreign"
    save_payload(path, payload, redigest=True)
    with pytest.raises(ValueError, match="lineage"):
        load_frozen_registry(path)


def test_load_rejects_duplicate_result_keys_even_with_recomputed_digest(tmp_path):
    path = tmp_path / "results.json"
    payload = snapshot(result()).to_dict()
    payload["results"].append(payload["results"][0])
    save_payload(path, payload, redigest=True)
    with pytest.raises(ValueError, match="duplicate"):
        load_frozen_registry(path)


@pytest.mark.parametrize("raw", ["{", "[]", "null", '{"schema_version":1,"schema_version":1}',
                                      '{"nested":{"a":1,"a":2}}', '{"x":NaN}'])
def test_load_rejects_malformed_or_ambiguous_json(tmp_path, raw):
    path = tmp_path / "results.json"
    path.write_text(raw, encoding="utf-8")
    with pytest.raises(ValueError):
        load_frozen_registry(path)


@pytest.mark.parametrize("changes", [{"schema_version": True}, {"schema_version": 2},
                                    {"unknown": 1}, {"results": {}}, {"results": [None]},
                                    {"run_id": ""}, {"execution_id": ""}])
def test_load_rejects_invalid_envelope(tmp_path, changes):
    path = tmp_path / "results.json"
    payload = dict(snapshot(result()).to_dict(), **changes)
    save_payload(path, payload, redigest=True)
    with pytest.raises(ValueError):
        load_frozen_registry(path)


def test_load_never_uses_a_sibling_fallback(tmp_path):
    write_frozen_registry(tmp_path / "valid-results.json", snapshot(result()))
    with pytest.raises(FileNotFoundError):
        load_frozen_registry(tmp_path / "missing-results.json")
    (tmp_path / "broken-results.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError):
        load_frozen_registry(tmp_path / "broken-results.json")


def test_registry_import_is_stdlib_only():
    completed = subprocess.run([sys.executable, "-S", "-c",
        "import analysis.result_registry; import sys; "
        "assert not any(k.startswith(('numpy', 'PySide', 'PyQt')) for k in sys.modules)"],
        cwd=Path(__file__).parents[1], capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr


def test_legacy_only_snapshot_can_preserve_unknown_lineage(tmp_path):
    legacy = result(status=AnalysisStatus.LEGACY_UNVERIFIED, run_id=None, execution_id=None)
    payload = dict(schema_version=1, run_id=None, execution_id=None, results=[legacy.to_dict()])
    frozen = FrozenAnalysisResultRegistry(1, None, None, digest_json(payload), [legacy])
    path = tmp_path / "legacy.json"
    write_frozen_registry(path, frozen)
    assert load_frozen_registry(path).get(KEY).status is AnalysisStatus.LEGACY_UNVERIFIED
    with pytest.raises(ValueError, match="run_id"):
        load_frozen_registry(path, expected_run_id=RUN_ID)


def test_frozen_constructor_rejects_invalid_digest_and_duplicate_results():
    original = snapshot(result())
    with pytest.raises(ValueError, match="digest"):
        dataclasses.replace(original, result_set_digest="wrong")
    with pytest.raises(ValueError, match="duplicate"):
        dataclasses.replace(original, results=[result(), result()])


def test_load_rejects_unsorted_results_with_recomputed_digest(tmp_path):
    payload = snapshot(result("a"), result("b")).to_dict()
    payload["results"].reverse()
    path = tmp_path / "unsorted.json"
    save_payload(path, payload, redigest=True)
    with pytest.raises(ValueError, match="digest"):
        load_frozen_registry(path)


def test_blocked_helper_rejects_usable_and_foreign_dependency():
    registry = AnalysisResultRegistry(RUN_ID, EXECUTION_ID)
    for source in (result(), result(status=AnalysisStatus.WARNING,
                                   warnings=[AnalysisWarning("CHECK", "check")])):
        with pytest.raises(ValueError, match="usable"):
            registry.blocked_from_dependency(analysis_id="fel", object_id="pc1_pc2", dependency=source)
    source = result(run_id="foreign", status=AnalysisStatus.FAILED, failure=AnalysisFailure("BAD", "bad"))
    with pytest.raises(ValueError, match="lineage"):
        registry.blocked_from_dependency(analysis_id="fel", object_id="pc1_pc2", dependency=source)


@pytest.mark.parametrize("key", [None, "", "pca", "::object", "pca::", "pca:: "])
def test_dependency_rejects_malformed_keys(key):
    with pytest.raises(ValueError):
        AnalysisResultRegistry(RUN_ID, EXECUTION_ID).dependency(key)


def test_mutable_boundary_rejects_wrong_types():
    registry = AnalysisResultRegistry(RUN_ID, EXECUTION_ID)
    with pytest.raises(TypeError, match="AnalysisResult"):
        registry.register(result().to_dict())
    with pytest.raises(TypeError, match="required"):
        registry.dependency(KEY, required="false")


def test_missing_synthesis_digest_is_deterministic_across_expectation_order():
    registries = [AnalysisResultRegistry(RUN_ID, EXECUTION_ID) for _ in range(2)]
    for registry, order in zip(registries, (("a", "z"), ("z", "a"))):
        for analysis_id in order:
            registry.expect(analysis_id, "object")
    assert registries[0].freeze().to_dict() == registries[1].freeze().to_dict()
