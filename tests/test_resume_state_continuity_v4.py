import json

from workflow.md_restart import _topology_state_continuity_ok


def _write(tmp_path, payload):
    path = tmp_path / "topology_components.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_missing_file_is_reusable(tmp_path):
    assert _topology_state_continuity_ok(tmp_path / "absent.json") is True


def test_legacy_metadata_without_audit_is_reusable(tmp_path):
    path = _write(tmp_path, {"schema_version": 4, "component_charges": []})
    assert _topology_state_continuity_ok(path) is True


def test_pass_audit_is_reusable(tmp_path):
    path = _write(tmp_path, {"state_continuity": {"status": "PASS"}})
    assert _topology_state_continuity_ok(path) is True


def test_fail_audit_is_not_reusable(tmp_path):
    path = _write(tmp_path, {"state_continuity": {"status": "FAIL", "ligands": []}})
    assert _topology_state_continuity_ok(path) is False


def test_corrupt_json_is_not_reusable(tmp_path):
    path = tmp_path / "topology_components.json"
    path.write_text("{ not json", encoding="utf-8")
    assert _topology_state_continuity_ok(path) is False


def test_non_mapping_audit_field_is_treated_as_legacy(tmp_path):
    path = _write(tmp_path, {"state_continuity": None})
    assert _topology_state_continuity_ok(path) is True
