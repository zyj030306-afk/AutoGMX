"""Native helpers must admit real inputs; a suffix is never ownership evidence."""

from pathlib import Path

import pytest

from analysis.capabilities import probe_analysis_features
from analysis.input_binding import AnalysisExecutionBoundary, BoundAnalysisRunner
from analysis.standard import run_standard_analyses, write_distance_selection_file
from test_analysis_upgrade_v0532 import RecordingRunner, _files, _groups, _options


class ProbeRunner(RecordingRunner):
    def __init__(self):
        super().__init__()
        self.resume_calls = 0

    def run(self, command, **kwargs):
        result = super().run(command, **kwargs)
        if command[1] == "--version":
            result.stdout = "GROMACS version: 2025.1"
        elif command[1] == "help":
            result.stdout = "-sf -oall -oav -ng -od -on"
        return result

    def can_resume(self, *_args, **_kwargs):
        self.resume_calls += 1
        return True


def _bound(tmp_path, *, root_name="out"):
    tpr, xtc, edr, index = _files(tmp_path)
    boundary = AnalysisExecutionBoundary(tmp_path / root_name, {
        "topology": tpr, "trajectory": xtc, "energy": edr, "index": index,
    })
    recording = ProbeRunner()
    return BoundAnalysisRunner(recording, boundary), (tpr, xtc, edr, index)


@pytest.mark.parametrize("operation", ["run", "can_resume"])
@pytest.mark.parametrize("suffix", [".ndx", ".txt", ".dat", ".sel", ".json"])
def test_unregistered_parameter_cannot_be_admitted_by_suffix(tmp_path, operation, suffix):
    runner, _ = _bound(tmp_path)
    foreign = runner.boundary.root / ("foreign" + suffix)
    foreign.write_text("other run", encoding="utf-8")
    with pytest.raises(RuntimeError, match="TRAJECTORY_LINEAGE_MISMATCH"):
        getattr(runner, operation)(["gmx", "distance"], cwd=runner.boundary.root,
                                   required_inputs=[foreign])
    assert runner.runner.calls == []
    assert runner.runner.resume_calls == 0


def test_selection_writer_admits_exact_bytes_and_topology_index_parents(tmp_path):
    runner, (tpr, _, _, index) = _bound(tmp_path)
    path = runner.boundary.root / "distance/selection.sel"
    write_distance_selection_file(path, "Protein", ["Ligand_L01", "Ligand_L02"],
                                  runner=runner, parents=[tpr, index])
    runner.boundary.verify_generated(path)
    record = runner.boundary._generated[path.resolve()]
    assert record["role"] == "distance_selection"
    assert [parent["role"] for parent in record["parents"]] == ["topology", "index"]
    assert path.read_text(encoding="utf-8") == (
        '"Protein-Ligand_L01" com of group "Protein" plus com of group "Ligand_L01";\n'
        '"Protein-Ligand_L02" com of group "Protein" plus com of group "Ligand_L02";\n'
    )


def test_selection_writer_rejects_outside_root_before_writing(tmp_path):
    runner, (tpr, _, _, index) = _bound(tmp_path)
    outside = tmp_path / "outside/selection.sel"
    with pytest.raises(RuntimeError, match="ARTIFACT_OUTSIDE_PUBLICATION_ROOT"):
        write_distance_selection_file(outside, "Protein", ["Ligand_L01"],
                                      runner=runner, parents=[tpr, index])
    assert not outside.exists()


@pytest.mark.parametrize("operation", ["run", "can_resume"])
def test_admitted_selection_changed_before_consumption_is_rejected(tmp_path, operation):
    runner, (tpr, _, _, index) = _bound(tmp_path)
    path = runner.boundary.root / "distance/selection.sel"
    write_distance_selection_file(path, "Protein", ["Ligand_L01"],
                                  runner=runner, parents=[tpr, index])
    path.write_text("changed", encoding="utf-8")
    with pytest.raises(RuntimeError, match="TRAJECTORY_LINEAGE_MISMATCH"):
        getattr(runner, operation)(["gmx", "distance", "-sf", str(path)],
                                   cwd=runner.boundary.root, required_inputs=[path])
    assert runner.runner.calls == []
    assert runner.runner.resume_calls == 0


@pytest.mark.parametrize("root_name", ["out", "analysis"])
def test_capabilities_fresh_and_validated_cache_admitted_in_each_session(tmp_path, root_name):
    runner, _ = _bound(tmp_path, root_name=root_name)
    path = runner.boundary.root / "logs/gromacs_analysis_capabilities.json"
    first = probe_analysis_features("gmx", runner, path)
    runner.boundary.verify_generated(path)
    assert first["cache_hit"] is False
    second_boundary = AnalysisExecutionBoundary(runner.boundary.root, runner.boundary.sources)
    second = BoundAnalysisRunner(ProbeRunner(), second_boundary)
    cached = probe_analysis_features("gmx", second, path)
    assert cached["cache_hit"] is True
    second.boundary.verify_generated(path)
    assert second.runner.calls == [["gmx", "--version"]]
    assert second.boundary._generated[path.resolve()]["role"] == "runtime_capabilities"
    path.write_text("changed", encoding="utf-8")
    second.runner.calls.clear()
    with pytest.raises(RuntimeError, match="TRAJECTORY_LINEAGE_MISMATCH"):
        second.run(["gmx", "distance"], cwd=second.boundary.root, required_inputs=[path])
    assert second.runner.calls == []


def test_probe_rejects_outside_root_before_help_or_write(tmp_path):
    runner, _ = _bound(tmp_path)
    outside = tmp_path / "outside/capabilities.json"
    with pytest.raises(RuntimeError, match="ARTIFACT_OUTSIDE_PUBLICATION_ROOT"):
        probe_analysis_features("gmx", runner, outside)
    assert not outside.exists()
    assert runner.runner.calls == []


@pytest.mark.parametrize("operation", ["run", "can_resume"])
def test_selection_flag_cannot_bypass_required_input_list(tmp_path, operation):
    runner, (tpr, _, _, _) = _bound(tmp_path)
    path = runner.boundary.root / "foreign.sel"
    path.write_text("foreign", encoding="utf-8")
    with pytest.raises(RuntimeError, match="TRAJECTORY_LINEAGE_MISMATCH"):
        getattr(runner, operation)(["gmx", "distance", "-sf", str(path)],
                   cwd=runner.boundary.root, required_inputs=[tpr])
    assert runner.runner.calls == []
    assert runner.runner.resume_calls == 0


def test_three_ligands_bound_distance_and_contacts_pass_actual_native_helpers(tmp_path):
    runner, (tpr, xtc, edr, index) = _bound(tmp_path)
    cap_path = runner.boundary.root / "logs/gromacs_analysis_capabilities.json"
    caps = probe_analysis_features("gmx", runner, cap_path)
    runner.runner.calls.clear()
    result = run_standard_analyses(
        "gmx", tpr, xtc, edr, index, runner.boundary.root / "analysis", _groups(),
        {**_options(distance=True, contacts=True),
         "geometry_analysis_trajectory": str(xtc),
         "gromacs_analysis_features": caps["features"],
         "gromacs_capabilities_record": str(cap_path)}, runner,
    )
    assert result["distance_execution_mode"] == "batch"
    assert result["contact_execution_mode"] == "batch"
    assert [call[1] for call in runner.runner.calls].count("distance") == 1
    assert [call[1] for call in runner.runner.calls].count("mindist") == 1
    runner.boundary.verify_generated(runner.boundary.root / "analysis/distance/receptor_ligand_distance.sel")
    assert len([p for p in result["produced"] if "com.xvg" in str(p)]) == 3


@pytest.mark.parametrize("helper", ["selection", "fresh_probe", "cached_probe"])
def test_native_bytes_changed_between_helper_and_registration_are_rejected(tmp_path, helper, monkeypatch):
    runner, (tpr, _, _, index) = _bound(tmp_path)
    cap_path = runner.boundary.root / "logs/capabilities.json"
    if helper == "cached_probe":
        probe_analysis_features("gmx", runner, cap_path)
    original = runner.register_native_input

    def changed(path, **kwargs):
        Path(path).write_text("changed before admission", encoding="utf-8")
        return original(path, **kwargs)

    monkeypatch.setattr(runner, "register_native_input", changed)
    with pytest.raises(RuntimeError, match="TRAJECTORY_LINEAGE_MISMATCH"):
        if helper == "selection":
            write_distance_selection_file(runner.boundary.root / "selection.sel", "Protein", ["Ligand_L01"],
                                          runner=runner, parents=[tpr, index])
        else:
            probe_analysis_features("gmx", runner, cap_path)


@pytest.mark.parametrize("helper", ["selection", "fresh_probe", "cached_probe"])
def test_relative_native_target_uses_validated_root_not_process_cwd(tmp_path, helper, monkeypatch):
    runner, (tpr, _, _, index) = _bound(tmp_path)
    relative = Path("logs/selection.sel" if helper == "selection" else "logs/capabilities.json")
    target = runner.boundary.root / relative
    if helper == "cached_probe":
        probe_analysis_features("gmx", runner, target)
        runner = BoundAnalysisRunner(ProbeRunner(), AnalysisExecutionBoundary(
            runner.boundary.root, runner.boundary.sources))
    other_cwd = tmp_path / "other-cwd"
    unrelated = other_cwd / relative
    unrelated.parent.mkdir(parents=True)
    unrelated.write_bytes(b"unrelated file must remain intact")
    monkeypatch.chdir(other_cwd)
    if helper == "selection":
        returned = write_distance_selection_file(relative, "Protein", ["Ligand_L01"],
                                                runner=runner, parents=[tpr, index])
        assert returned == target
    else:
        result = probe_analysis_features("gmx", runner, relative)
        assert result["cache_hit"] is (helper == "cached_probe")
    runner.boundary.verify_generated(target)
    assert unrelated.read_bytes() == b"unrelated file must remain intact"
