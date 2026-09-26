"""Regression, performance and interpretation coverage for AutoGMX 0.5.32."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis.capabilities import probe_analysis_features
from analysis.plan import build_analysis_plan
from analysis.plotting import derive_figure_insight, read_xvg, write_figure_insight
from analysis.standalone import (
    AnalysisInputs,
    StandaloneAnalysisError,
    choose_analysis_sampling,
    detect_ligand_resnames,
    estimate_analysis_command_count,
)
from analysis.standard import (
    run_standard_analyses,
    split_batch_xvg,
    write_distance_selection_file,
)
from analysis.trajectory import preprocess_trajectory
from version import __version__


class RecordingRunner:
    def __init__(self, *, batch_failure: str | None = None) -> None:
        self.calls: list[list[str]] = []
        self.stdins: list[str | None] = []
        self.batch_failure = batch_failure

    def run(
        self,
        command,
        *,
        cwd,
        stdin=None,
        required_inputs=(),
        expected_outputs=(),
        env=None,
        timeout=None,
        allow_failure=False,
    ):
        argv = [str(item) for item in command]
        self.calls.append(argv)
        self.stdins.append(stdin)
        if self.batch_failure and self.batch_failure in argv and "-ng" in argv + [""]:
            return SimpleNamespace(returncode=1, stdout="", stderr="forced batch failure")
        if self.batch_failure == "distance" and len(argv) > 1 and argv[1] == "distance" and "-sf" in argv:
            return SimpleNamespace(returncode=1, stdout="", stderr="forced batch failure")
        for output in expected_outputs:
            path = Path(output)
            path.parent.mkdir(parents=True, exist_ok=True)
            if len(argv) > 1 and argv[1] in {"distance", "mindist"} and (
                "-sf" in argv or "-ng" in argv
            ):
                path.write_text(
                    '@ xaxis  label "Time (ps)"\n'
                    '@ yaxis  label "Value"\n'
                    '@ s0 legend "Protein-Ligand_L01"\n'
                    '@ s1 legend "Protein-Ligand_L02"\n'
                    '@ s2 legend "Protein-Ligand_L03"\n'
                    "0 0.1 0.2 0.3\n10 0.4 0.5 0.6\n",
                    encoding="utf-8",
                )
            else:
                path.write_text("0 0.1\n10 0.2\n", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def _files(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    paths = tuple(tmp_path / name for name in ("md.tpr", "md.xtc", "md.edr", "index.ndx"))
    for path in paths:
        path.write_bytes(b"x")
    (tmp_path / "md_center.xtc").write_bytes(b"geometry")
    paths[3].write_text(
        "[ System ]\n1 2 3 4\n[ Protein ]\n1\n[ Backbone ]\n1\n"
        "[ C-alpha ]\n1\n[ Solute ]\n1 2 3 4\n[ Complex ]\n1 2\n"
        "[ Ligand ]\n2 3 4\n[ Ligand_L01 ]\n2\n[ Ligand_L02 ]\n3\n"
        "[ Ligand_L03 ]\n4\n[ Primary_Ligand ]\n2\n"
        "[ Selected_Complex ]\n1 2 3 4\n[ Molecular_Complex ]\n1 2 3 4\n"
        "[ Molecular_Complex_Cofactors ]\n[ SASA_Surface ]\n1 2 3 4\n",
        encoding="ascii",
    )
    return paths  # type: ignore[return-value]


def _groups() -> dict[str, int | None]:
    return {
        "System": 0,
        "Protein": 1,
        "Nucleic": None,
        "Backbone": 2,
        "C-alpha": 3,
        "Solute": 4,
        "Complex": 5,
        "Ligand": 6,
        "Ligand_L01": 7,
        "Ligand_L02": 8,
        "Ligand_L03": 9,
    }


def _options(**enabled: bool) -> dict[str, object]:
    names = {
        "rmsd", "rmsf", "gyration", "hbond", "sasa", "distance", "contacts",
        "secondary_structure", "pca", "clustering", "dccm",
        "residue_contact_matrix",
    }
    result: dict[str, object] = {name: False for name in names}
    result.update(enabled)
    result.update({
        "trajectory_preprocessed_time_range": True,
        "gromacs_analysis_features": {
            "distance_selection_file": True,
            "distance_all_output": True,
            "mindist_multiple_groups": True,
            "mindist_distance_output": True,
            "mindist_contact_output": True,
        },
    })
    return result


def test_time_range_and_stride_are_applied_only_to_first_trjconv(tmp_path: Path) -> None:
    tpr, xtc, _edr, index = _files(tmp_path)
    runner = RecordingRunner()
    preprocess_trajectory(
        "gmx", tpr, xtc, index, tmp_path / "含 空格" / "processed",
        _groups(), runner, start_ps=80_000, end_ps=100_000, frame_stride=5,
    )
    first = runner.calls[0]
    assert first[first.index("-b") + 1] == "80000"
    assert first[first.index("-e") + 1] == "100000"
    # The selected interval is applied to raw reconstruction, but temporal
    # downsampling is deferred until after PBC continuity is established.
    assert "-skip" not in first
    assert all("-b" not in call and "-e" not in call and "-skip" not in call for call in runner.calls[1:])


def test_invalid_time_range_is_rejected_before_gromacs(tmp_path: Path) -> None:
    tpr, xtc, _edr, index = _files(tmp_path)
    runner = RecordingRunner()
    with pytest.raises(ValueError, match="earlier"):
        preprocess_trajectory(
            "gmx", tpr, xtc, index, tmp_path / "processed",
            _groups(), runner, start_ps=10, end_ps=10,
        )
    assert not runner.calls


def test_sampling_stride_uses_selected_time_interval(monkeypatch, tmp_path: Path) -> None:
    class Trajectory:
        times = list(range(0, 100_001, 10))
        def __len__(self):
            return len(self.times)
        def close(self):
            return None

    class Universe:
        def __init__(self, *_args):
            self.trajectory = Trajectory()

    monkeypatch.setitem(sys.modules, "MDAnalysis", SimpleNamespace(Universe=Universe))
    sample = choose_analysis_sampling(
        tmp_path / "md.tpr", tmp_path / "md.xtc", 500,
        start_ps=80_000, end_ps=100_000,
    )
    assert sample["original_total_frames"] == 10_001
    assert sample["selected_interval_frames"] == 2_001
    assert sample["frame_stride"] == 5
    assert sample["estimated_analyzed_frames"] == 401


def test_outside_time_interval_has_explicit_diagnostic(monkeypatch, tmp_path: Path) -> None:
    class Trajectory:
        times = [0.0, 10.0, 20.0]
        def __len__(self):
            return 3
        def close(self):
            return None

    monkeypatch.setitem(
        sys.modules,
        "MDAnalysis",
        SimpleNamespace(Universe=lambda *_: SimpleNamespace(trajectory=Trajectory())),
    )
    with pytest.raises(StandaloneAnalysisError, match="0–20 ps"):
        choose_analysis_sampling(
            tmp_path / "md.tpr", tmp_path / "md.xtc", 5000,
            start_ps=80.0, end_ps=100.0,
        )


def test_coordinate_analyses_do_not_repeat_time_filter_but_energy_does(tmp_path: Path) -> None:
    tpr, xtc, edr, index = _files(tmp_path)
    runner = RecordingRunner()
    options = _options(rmsd=True)
    options.update({"start_time_ns": 80, "end_time_ns": 100})
    run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        _groups(), options, runner,
    )
    rms_calls = [call for call in runner.calls if len(call) > 1 and call[1] == "rms"]
    energy_calls = [call for call in runner.calls if len(call) > 1 and call[1] == "energy"]
    assert rms_calls and all("-b" not in call and "-e" not in call for call in rms_calls)
    assert energy_calls and all("-b" in call and "-e" in call for call in energy_calls)


def _gro_line(resid: int, resname: str, atom: str, atomid: int) -> str:
    return f"{resid:5d}{resname:<5s}{atom:>5s}{atomid:5d}{0:8.3f}{0:8.3f}{0:8.3f}"


def test_buffers_and_ammonium_are_excluded_but_cofactor_and_override_remain(tmp_path: Path) -> None:
    names = ["ALA", "NH4", "TRIS", "GOL", "HEM", "LIG"]
    gro = tmp_path / "system.gro"
    gro.write_text(
        f"test\n{len(names)}\n"
        + "\n".join(
            _gro_line(index, name, "C", index)
            for index, name in enumerate(names, start=1)
        )
        + "\n  3.0 3.0 3.0\n",
        encoding="utf-8",
    )
    assert detect_ligand_resnames(gro) == ["HEM", "LIG"]
    assert detect_ligand_resnames(gro, include_resnames=["TRIS"]) == ["TRIS", "HEM", "LIG"]


def test_distance_selection_file_quotes_spaces_and_quotes(tmp_path: Path) -> None:
    path = write_distance_selection_file(
        tmp_path / "选择 文件.sel",
        'Protein main',
        ['Ligand "A"', "Ligand B"],
    )
    text = path.read_text(encoding="utf-8")
    assert text.splitlines()[0].startswith('"Protein main-Ligand \\"A\\"" ')
    assert not text.startswith("name ")
    assert 'group "Protein main"' in text
    assert 'group "Ligand \\"A\\""' in text
    assert 'group "Ligand B"' in text
    assert all(line.endswith(";") for line in text.splitlines())


def test_batch_xvg_is_split_by_legend_not_fixed_column(tmp_path: Path) -> None:
    source = tmp_path / "batch.xvg"
    source.write_text(
        '@ s0 legend "Protein-Ligand_B"\n'
        '@ s1 legend "Protein-Ligand_A"\n'
        "0 20 10\n1 21 11\n",
        encoding="utf-8",
    )
    targets = [tmp_path / "a.xvg", tmp_path / "b.xvg"]
    split_batch_xvg(source, ["Ligand_A", "Ligand_B"], targets)
    assert read_xvg(targets[0])["columns"][1] == [10.0, 11.0]
    assert read_xvg(targets[1])["columns"][1] == [20.0, 21.0]


def test_three_ligands_use_one_distance_and_one_mindist_scan(tmp_path: Path) -> None:
    tpr, xtc, _edr, index = _files(tmp_path)
    runner = RecordingRunner()
    result = run_standard_analyses(
        "gmx", tpr, xtc, tmp_path / "missing.edr", index,
        tmp_path / "analysis", _groups(),
        _options(distance=True, contacts=True,
                 geometry_analysis_trajectory=str(tmp_path / "md_center.xtc")), runner,
    )
    distance_calls = [call for call in runner.calls if len(call) > 1 and call[1] == "distance"]
    mindist_calls = [call for call in runner.calls if len(call) > 1 and call[1] == "mindist"]
    assert len(distance_calls) == 1
    assert len(mindist_calls) == 1
    assert result["distance_execution_mode"] == "batch"
    assert result["contact_execution_mode"] == "batch"
    stdin = runner.stdins[runner.calls.index(mindist_calls[0])]
    assert stdin == "1\n7\n8\n9\n"
    produced = {Path(item).name for item in result["produced"]}
    assert "receptor_ligands_minimum_distance.xvg" in produced
    assert "receptor_ligands_contact_count.xvg" in produced
    assert "receptor_ligand_l01_contact_count.xvg" in produced


def test_batch_failure_falls_back_without_aggregate_ligand_duplication(tmp_path: Path) -> None:
    tpr, xtc, _edr, index = _files(tmp_path)
    runner = RecordingRunner(batch_failure="distance")
    result = run_standard_analyses(
        "gmx", tpr, xtc, tmp_path / "missing.edr", index,
        tmp_path / "analysis", _groups(),
        _options(distance=True, geometry_analysis_trajectory=str(tmp_path / "md_center.xtc")), runner,
    )
    calls = [call for call in runner.calls if len(call) > 1 and call[1] == "distance"]
    assert len(calls) == 4  # one batch attempt + three independent ligands
    assert not any('"Ligand"' in " ".join(call) for call in calls[1:])
    assert result["distance_execution_mode"] == "per_ligand_fallback"
    assert result["batch_fallback_reasons"]


def test_mindist_batch_requires_both_outputs_before_success(tmp_path: Path) -> None:
    class MissingContactOutputRunner(RecordingRunner):
        def run(self, command, **kwargs):
            argv = [str(item) for item in command]
            if len(argv) > 1 and argv[1] == "mindist" and "-ng" in argv:
                self.calls.append(argv)
                self.stdins.append(kwargs.get("stdin"))
                outputs = list(kwargs.get("expected_outputs", ()))
                Path(outputs[0]).parent.mkdir(parents=True, exist_ok=True)
                Path(outputs[0]).write_text(
                    '@ s0 legend "Protein-Ligand_L01"\n'
                    '@ s1 legend "Protein-Ligand_L02"\n'
                    '@ s2 legend "Protein-Ligand_L03"\n'
                    "0 0.1 0.2 0.3\n",
                    encoding="utf-8",
                )
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            return super().run(command, **kwargs)

    tpr, xtc, _edr, index = _files(tmp_path)
    runner = MissingContactOutputRunner()
    result = run_standard_analyses(
        "gmx", tpr, xtc, tmp_path / "missing.edr", index,
        tmp_path / "analysis", _groups(),
        _options(contacts=True, geometry_analysis_trajectory=str(tmp_path / "md_center.xtc")), runner,
    )
    mindist_calls = [
        call for call in runner.calls if len(call) > 1 and call[1] == "mindist"
    ]
    assert len(mindist_calls) == 4
    assert result["contact_execution_mode"] == "per_ligand_fallback"
    assert any("contact_count" in reason for reason in result["batch_fallback_reasons"])


def test_batch_command_count_reduces_two_scans_for_three_ligands(tmp_path: Path) -> None:
    inputs = AnalysisInputs(
        topology=tmp_path / "md.tpr",
        trajectory=tmp_path / "md.xtc",
        coordinates=tmp_path / "system.gro",
        ligand_resnames=["L01", "L02", "L03"],
    )
    batch = estimate_analysis_command_count(
        inputs, ["distance", "contacts"],
        batch_distance=True, batch_contacts=True,
    )
    fallback = estimate_analysis_command_count(
        inputs, ["distance", "contacts"],
        batch_distance=False, batch_contacts=False,
    )
    assert fallback - batch == 4


class CapabilityRunner:
    def __init__(self, version: str = "GROMACS version: 2025.1") -> None:
        self.calls: list[list[str]] = []
        self.version = version

    def run(self, command, **_kwargs):
        argv = [str(item) for item in command]
        self.calls.append(argv)
        if "--version" in argv:
            text = self.version
        else:
            subcommand = argv[-1]
            text = {
                "distance": "-sf -oall",
                "mindist": "-ng -od -on",
                "hbond": "-num",
                "hbond-legacy": "-nomerge -nthreads",
            }.get(subcommand, "")
        return SimpleNamespace(returncode=0, stdout=text, stderr="")


def test_gromacs_feature_cache_hits_and_invalidates_on_executable_change(tmp_path: Path) -> None:
    gmx = tmp_path / "gmx.exe"
    gmx.write_bytes(b"first")
    cache = tmp_path / "capabilities.json"
    first_runner = CapabilityRunner()
    first = probe_analysis_features(str(gmx), first_runner, cache)
    assert len(first_runner.calls) == 16
    assert first["features"]["mindist_multiple_groups"] is True

    second_runner = CapabilityRunner()
    second = probe_analysis_features(str(gmx), second_runner, cache)
    assert second["cache_hit"] is True
    assert len(second_runner.calls) == 1

    gmx.write_bytes(b"changed executable")
    os.utime(gmx, None)
    third_runner = CapabilityRunner()
    third = probe_analysis_features(str(gmx), third_runner, cache)
    assert third["cache_hit"] is False
    assert len(third_runner.calls) == 16


def test_preprocessed_trajectory_disables_second_pbc_reconstruction(tmp_path: Path) -> None:
    tpr, xtc, edr, index = _files(tmp_path)
    reference = tmp_path / "analysis_reference.gro"
    geometry_reference = tmp_path / "geometry_reference.gro"
    heavy = tmp_path / "heavy_uniform.xtc"
    reference.write_bytes(b"reference")
    geometry_reference.write_bytes(b"geometry reference")
    heavy.write_bytes(b"heavy")
    runner = RecordingRunner()
    options = _options(
        rmsd=True,
        rmsf=True,
        gyration=True,
        hbond=True,
        distance=True,
        sasa=True,
        secondary_structure=True,
        pca=True,
        clustering=True,
        dccm=True,
        residue_contact_matrix=True,
    )
    features = dict(options["gromacs_analysis_features"])
    features.update({
        "dssp_command": True,
        "do_dssp_command": False,
        "pbc_disable_flags": {
            "rms": "-nopbc",
            "gyrate": "-normpbc",
            "hbond": "-normpbc",
            "distance": "-normpbc",
            "sasa": "-normpbc",
            "dssp": "-normpbc",
            "covar": "-nopbc",
            "cluster": "-nopbc",
        },
        "boolean_options": {
            name: {
                "pbc": {"toggle_supported": True, "default": True,
                        "positive_flag": "-pbc", "negative_flag": "-nopbc"},
                "rmpbc": {"toggle_supported": True, "default": True,
                          "positive_flag": "-rmpbc", "negative_flag": "-normpbc"},
            }
            for name in ("distance", "hbond", "sasa", "dssp")
        },
    })
    options["gromacs_analysis_features"] = features
    options["analysis_reference_structure"] = str(reference)
    options["geometry_analysis_trajectory"] = str(tmp_path / "md_center.xtc")
    options["geometry_reference_structure"] = str(geometry_reference)
    options["sasa_analysis_trajectory"] = str(tmp_path / "md_center.xtc")
    from analysis.sasa_surface import audit_sasa_surface
    surface_definition = audit_sasa_surface(
        index, required_ligand_groups=("Ligand_L01", "Ligand_L02", "Ligand_L03"),
    )
    options["sasa_spatial_definition"] = {
        "status": "VALID", "code": "PERIODIC_ASSEMBLY_VALID",
        "trajectory_role": "SASAAnalysisTrajectory", "fitting_applied": False,
        "box_preserved": True, "atom_order_preserved": True,
        "parent_role": "geometry", "parent_sha256": "g" * 64,
        "membership_sha256": surface_definition["surface_membership_sha256"],
        "surface_atom_count": surface_definition["surface_atom_count"],
        "component_atom_counts": {"Protein": 1, "Ligand_L01": 1, "Ligand_L02": 1, "Ligand_L03": 1},
        "anchor_components": [{"component_id": "Protein", "atom_indices": [1]}],
        "components": [
            {"component_id": "Ligand_L01", "atom_indices": [2]},
            {"component_id": "Ligand_L02", "atom_indices": [3]},
            {"component_id": "Ligand_L03", "atom_indices": [4]},
        ],
        "continuity_validation": {"status": "VALID", "jump_diagnostics": [
            {"frame": 1, "time_ps": 10.0, "component": name,
             "periodic_image_jump": False,
             "box_vectors_angstrom": [[30.0, 0, 0], [0, 30.0, 0], [0, 0, 30.0]],
             "raw_relative_displacement_angstrom": [0.1, 0, 0],
             "minimum_image_displacement_angstrom": [0.1, 0, 0]}
            for name in ("Ligand_L01", "Ligand_L02", "Ligand_L03")
        ]},
        "time_evidence": {"frame_count": 2, "time_axis_status": "strictly_increasing"},
        "internal_geometry_status": "VALID",
        "assembly_policy": {"status": "SUPPORTED", "policy": "multi_component_bound_complex"},
    }
    options["trajectory_role_evidence"] = {
        "SASAAnalysisTrajectory": {
            "role": "SASAAnalysisTrajectory", "path": str(tmp_path / "md_center.xtc"),
            "sha256": "s" * 64, "parent_role": "geometry", "parent_sha256": "g" * 64,
        },
    }
    options["heavy_analysis_trajectory"] = str(heavy)
    run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        _groups(), options, runner,
    )
    by_command: dict[str, list[list[str]]] = {}
    for call in runner.calls:
        if len(call) > 1:
            by_command.setdefault(call[1], []).append(call)
    assert all("-nopbc" in call for call in by_command["rms"])
    assert all("-normpbc" in call for call in by_command["gyrate"])
    assert all("-normpbc" in call for call in by_command["distance"])
    assert all("-pbc" in call for call in by_command["distance"])
    # V11 validates the materialized SASA trajectory identity before issuing
    # the command.  This legacy fixture intentionally supplies placeholder
    # hashes, so SASA fails closed instead of running a second PBC path.
    assert "sasa" not in by_command
    assert all(call[call.index("-f") + 1] == str(tmp_path / "md_center.xtc")
               for call in by_command["dssp"])
    assert all("-nopbc" in call for call in by_command["covar"])
    assert all("-nopbc" in call for call in by_command["cluster"])
    assert all(
        call[call.index("-s") + 1] == str(reference) and "-nofit" in call
        for call in by_command["rmsf"]
    )
    assert by_command["mdmat"][0][by_command["mdmat"][0].index("-s") + 1] == str(geometry_reference)
    assert by_command["mdmat"][0][by_command["mdmat"][0].index("-f") + 1] == str(tmp_path / "md_center.xtc")
    for command in ("covar", "anaeig", "cluster"):
        assert all(call[call.index("-f") + 1] == str(heavy) for call in by_command[command])


def test_missing_do_dssp_is_not_called_after_native_dssp_failure(tmp_path: Path) -> None:
    class DsspFailureRunner(RecordingRunner):
        def run(self, command, **kwargs):
            argv = [str(item) for item in command]
            if len(argv) > 1 and argv[1] == "dssp":
                self.calls.append(argv)
                self.stdins.append(kwargs.get("stdin"))
                return SimpleNamespace(returncode=1, stdout="", stderr="native failure")
            return super().run(command, **kwargs)

    tpr, xtc, edr, index = _files(tmp_path)
    runner = DsspFailureRunner()
    options = _options(secondary_structure=True)
    options["geometry_analysis_trajectory"] = str(tmp_path / "md_center.xtc")
    options["gromacs_analysis_features"] = {
        "dssp_command": True,
        "do_dssp_command": False,
        "pbc_disable_flags": {"dssp": "-normpbc"},
    }
    run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        _groups(), options, runner,
    )
    assert any(len(call) > 1 and call[1] == "dssp" for call in runner.calls)
    assert not any(len(call) > 1 and call[1] == "do_dssp" for call in runner.calls)


def test_repeated_pbc_failure_activates_coordinate_circuit_breaker(tmp_path: Path) -> None:
    class PbcFailureRunner(RecordingRunner):
        def run(self, command, **kwargs):
            argv = [str(item) for item in command]
            self.calls.append(argv)
            self.stdins.append(kwargs.get("stdin"))
            return SimpleNamespace(
                returncode=1,
                stdout="",
                stderr=(
                    "There are inconsistent shifts over periodic boundaries "
                    "in a molecule type consisting of 127744 atoms."
                ),
            )

    tpr, xtc, edr, index = _files(tmp_path)
    runner = PbcFailureRunner()
    options = _options(rmsd=True, gyration=True)
    result = run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        _groups(), options, runner,
    )
    coordinate_calls = [
        call for call in runner.calls
        if len(call) > 1 and call[1] in {"rms", "gyrate"}
    ]
    assert len(coordinate_calls) == 1
    assert sum("circuit breaker activated" in warning for warning in result["warnings"]) == 1


def test_analysis_plan_discloses_batch_and_fallback_tasks() -> None:
    plan = build_analysis_plan(
        inputs={"topology": "md.tpr", "trajectory": "md.xtc"},
        selected_analyses=["distance", "contacts"],
        ligand_groups=["Ligand_L01", "Ligand_L02", "Ligand_L03"],
        time_range_ns={"start": 80.0, "end": 100.0},
        sampling={"frame_stride": 5},
        capabilities={"features": {
            "distance_selection_file": True,
            "distance_all_output": True,
            "mindist_multiple_groups": True,
            "mindist_distance_output": True,
            "mindist_contact_output": True,
        }},
        estimated_command_count=12,
        generate_complex_only=False,
    )
    assert plan["version"] == __version__
    assert plan["workflow_version"] == __version__
    assert plan["time_range"] == {"start_ns": 80.0, "end_ns": 100.0}
    assert all(task["status"] == "pending" for task in plan["batch_tasks"])
    assert all(task["status"] == "standby" for task in plan["fallback_tasks"])
    assert not any(task["id"] == "complex_only_export" for task in plan["preprocessing_tasks"])


def test_figure_has_traceable_key_result_sidecars(tmp_path: Path) -> None:
    source = tmp_path / "analysis" / "rmsd" / "receptor_backbone.xvg"
    source.parent.mkdir(parents=True)
    source.write_text(
        '@ title "Backbone RMSD"\n'
        '@ xaxis  label "Time (ps)"\n'
        '@ yaxis  label "RMSD (nm)"\n'
        "0 0.10\n10 0.12\n20 0.14\n",
        encoding="utf-8",
    )
    insight = derive_figure_insight(source)
    files = write_figure_insight(source, tmp_path / "figures" / "rmsd")
    assert "平均 RMSD" in insight["key_result"]
    assert Path(files["json"]).is_file() and Path(files["markdown"]).is_file()
    markdown = Path(files["markdown"]).read_text(encoding="utf-8")
    assert "关键结果" in markdown and "不能仅凭单张曲线" in markdown
