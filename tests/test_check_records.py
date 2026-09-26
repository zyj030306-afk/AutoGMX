from pathlib import Path

from workflow.checks import CheckRecordStore


def test_check_record_reuses_only_unchanged_inputs_and_outputs(tmp_path: Path) -> None:
    source = tmp_path / "input.pdb"
    output = tmp_path / "validation.json"
    source.write_text("first\n", encoding="utf-8")
    output.write_text("{}\n", encoding="utf-8")
    store = CheckRecordStore(tmp_path / "project")
    context = {"forcefield": "amber99sb-ildn"}
    store.pass_check("validation", context, inputs=[source], outputs=[output])
    assert store.current("validation", context, inputs=[source], outputs=[output]) is not None

    source.write_text("second\n", encoding="utf-8")
    assert store.current("validation", context, inputs=[source], outputs=[output]) is None


def test_failed_check_is_recorded_but_not_reused(tmp_path: Path) -> None:
    store = CheckRecordStore(tmp_path / "project")
    store.fail_check("ligand", {"id": "component_2"}, ValueError("bad ligand"))
    assert store.current("ligand", {"id": "component_2"}) is None
    assert store.status()[0]["status"] == "FAIL"
    assert (tmp_path / "project" / "logs" / "checks.jsonl").is_file()
