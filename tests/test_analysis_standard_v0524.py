"""Per-ligand and per-energy-term GROMACS analysis commands (0.5.24)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from analysis.standalone import ALL_ANALYSES
from analysis.standard import run_standard_analyses
from analysis.scientific_validation import validate_scientific_evidence


class _Runner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.envs: list[dict[str, str]] = []

    def run(self, command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(),
            env=None, timeout=None, allow_failure=False):
        self.calls.append([str(item) for item in command])
        self.envs.append(dict(env or {}))
        for output in expected_outputs:
            path = Path(output)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("0 0.1\n1 0.2\n", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def _inputs(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    paths = tuple(tmp_path / name for name in ("md.tpr", "md_fit.xtc", "md.edr", "index.ndx"))
    for path in paths:
        path.write_bytes(b"x")
    (tmp_path / "md_center.xtc").write_bytes(b"geometry")
    return paths  # type: ignore[return-value]


def _relative_ligand_options(tmp_path: Path, options: dict[str, object]) -> Path:
    import hashlib

    trajectory = tmp_path / "receptor_relative_ligand.xtc"
    trajectory.write_bytes(b"synthetic receptor-relative trajectory")
    digest = hashlib.sha256(trajectory.read_bytes()).hexdigest()
    options["receptor_relative_ligand_trajectory"] = str(trajectory)
    options["trajectory_role_evidence"] = {
        "ReceptorRelativeLigandTrajectory": {
            "role": "ReceptorRelativeLigandTrajectory", "path": str(trajectory),
            "sha256": digest, "time_axis_status": "strictly_increasing",
        },
    }
    options["ligand_image_definition"] = {
        "status": "VALID", "trajectory_role": "ReceptorRelativeLigandTrajectory",
        "image_anchor": "Protein", "mapping_policy": "continuous minimum-image displacement",
        "pocket_tether": False,
        "continuity_validation": {"status": "VALID", "periodic_image_jump_frames_corrected": {"LIG": 1}},
    }
    return trajectory


def test_each_detected_ligand_gets_separate_rmsd(tmp_path: Path) -> None:
    tpr, xtc, edr, index = _inputs(tmp_path)
    runner = _Runner()
    options = {name: False for name in ALL_ANALYSES}
    options["rmsd"] = True
    relative = _relative_ligand_options(tmp_path, options)
    result = run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        {
            "Protein": 1, "Nucleic": None, "Backbone": 2, "C-alpha": 3,
            "Complex": 4, "Ligand": 5, "Ligand_LIG": 6, "Ligand_SUB": 7,
        },
        options, runner,
    )
    names = {Path(item).name for item in result["produced"]}
    assert "ligand_lig_after_protein_fit.xvg" in names
    assert "ligand_sub_after_protein_fit.xvg" in names
    assert "ligand_after_protein_fit.xvg" not in names  # aggregate would duplicate both scans
    ligand_commands = [
        call for call in runner.calls if len(call) > 1 and call[1] == "rms"
        and "_after_protein_fit" in " ".join(call).casefold()
    ]
    assert ligand_commands
    assert all(call[call.index("-f") + 1] == str(relative) for call in ligand_commands)


def test_ligand_positional_rmsf_uses_receptor_relative_trajectory(tmp_path: Path) -> None:
    tpr, xtc, edr, index = _inputs(tmp_path)
    runner = _Runner()
    options = {name: False for name in ALL_ANALYSES}
    options["rmsf"] = True
    relative = _relative_ligand_options(tmp_path, options)
    result = run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        {"Protein": 1, "Backbone": 2, "Ligand_LIG": 3}, options, runner,
    )
    command = next(
        call for call in runner.calls
        if len(call) > 1 and call[1] == "rmsf" and "ligand_lig_positional_atoms.xvg" in " ".join(call)
    )
    assert command[command.index("-f") + 1] == str(relative)
    output = next(path for path in result["produced"] if path.endswith("ligand_lig_positional_atoms.xvg"))
    trace = result["provenance"][output]
    assert trace["parameters"]["trajectory_role"] == "ReceptorRelativeLigandTrajectory"
    assert "positional RMSF" in trace["metric"]


def test_invalid_ligand_image_blocks_positional_rmsf(tmp_path: Path) -> None:
    tpr, xtc, edr, index = _inputs(tmp_path)
    runner = _Runner()
    options = {name: False for name in ALL_ANALYSES}
    options["rmsf"] = True
    _relative_ligand_options(tmp_path, options)
    options["ligand_image_definition"] = {
        **options["ligand_image_definition"],
        "status": "INVALID", "code": "PERIODIC_IMAGE_MAPPING_AMBIGUOUS",
    }
    result = run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        {"Protein": 1, "Backbone": 2, "Ligand_LIG": 3}, options, runner,
    )
    ligand = next(
        item for item in result["analysis_outcomes"]
        if item["analysis"] == "rmsf" and item["target"].endswith("_positional_atoms")
    )
    assert ligand["status"] == "invalid"
    assert ligand["scientific_validation"]["code"] == "LIGAND_POSITIONAL_RMSF_PBC_INVALID"
    assert not any(
        len(call) > 1 and call[1] == "rmsf"
        and "_positional_atoms.xvg" in " ".join(call)
        for call in runner.calls
    )


def test_thermodynamic_terms_are_extracted_independently(tmp_path: Path) -> None:
    tpr, xtc, edr, index = _inputs(tmp_path)
    runner = _Runner()
    options = {name: False for name in ALL_ANALYSES}
    result = run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        {
            "Protein": 1, "Nucleic": None, "Backbone": 2, "C-alpha": 3,
            "Complex": 4, "Ligand": None,
        },
        options, runner,
    )
    thermodynamic = {
        Path(item).name for item in result["produced"]
        if Path(item).parent.name == "thermodynamics"
    }
    assert thermodynamic == {
        "temperature.xvg", "pressure.xvg", "density.xvg", "potential_energy.xvg",
        "total_energy.xvg", "kinetic_energy.xvg", "volume.xvg", "conserved_energy.xvg",
    }
    energy_calls = [call for call in runner.calls if len(call) > 1 and call[1] == "energy"]
    assert len(energy_calls) == 8


class _HbondRunner(_Runner):
    def __init__(self, new_error: str) -> None:
        super().__init__()
        self.new_error = new_error

    def run(self, command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(),
            env=None, timeout=None, allow_failure=False):
        argv = [str(item) for item in command]
        if len(argv) > 1 and argv[1] == "hbond":
            self.calls.append(argv)
            self.envs.append(dict(env or {}))
            return SimpleNamespace(returncode=1, stdout="", stderr=self.new_error)
        return super().run(
            command, cwd=cwd, stdin=stdin, required_inputs=required_inputs,
            expected_outputs=expected_outputs, env=env, timeout=timeout,
            allow_failure=allow_failure,
        )


def test_hbond_without_element_evidence_retries_legacy(tmp_path: Path) -> None:
    tpr, xtc, edr, index = _inputs(tmp_path)
    runner = _HbondRunner("group has no donors AND has no acceptors! Nothing to be done.")
    options = {name: False for name in ALL_ANALYSES}
    options.update({"hbond": True, "analysis_cpu_threads": 2,
                    "geometry_analysis_trajectory": str(tmp_path / "md_center.xtc")})
    result = run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        {
            "Protein": 1, "Nucleic": None, "Backbone": 2, "C-alpha": 3,
            "Complex": 4, "Ligand": 5, "Ligand_L01": 6,
        },
        options, runner,
    )
    hbond_calls = [call for call in runner.calls if len(call) > 1 and call[1].startswith("hbond")]
    assert [call[1] for call in hbond_calls] == ["hbond", "hbond-legacy"]
    assert any("inspect TPR element metadata" in warning for warning in result["warnings"])
    assert result["analysis_cpu_threads"] == 2
    assert all(env.get("OMP_NUM_THREADS") == "2" for env in runner.envs)


def test_hbond_legacy_fallback_disables_merge_and_uses_cpu_threads(tmp_path: Path) -> None:
    tpr, xtc, edr, index = _inputs(tmp_path)
    runner = _HbondRunner("new selection implementation failed")
    options = {name: False for name in ALL_ANALYSES}
    options.update({
        "hbond": True,
        "geometry_analysis_trajectory": str(tmp_path / "md_center.xtc"),
        "analysis_cpu_threads": 3,
        "gromacs_analysis_features": {
            "hbond_backend": "modern-selection",
            "hbond_legacy_available": True,
            "hbond_legacy_nomerge": True,
            "hbond_legacy_nthreads": True,
            "hbond_geometry": {
                "backend": "modern-selection", "resolved": True,
                "distance_cutoff_nm": 0.35, "neighbor_search_cutoff_nm": 0.35,
                "angle_cutoff_degrees": 30.0, "angle_convention": "A-D-H",
                "donor_elements": ["N", "O"], "acceptor_elements": ["N", "O"],
                "merge_duplicate_donor_acceptor_pairs": False,
                "help_options": {
                    "cutoff": "-cutoff <real> (0.35)",
                    "hbr": "-hbr <real> (0.35)",
                    "hba": "-hba <real> (30)",
                    "de": "-de <string> (N O)",
                    "ae": "-ae <string> (N O)",
                },
            },
            "hbond_legacy_geometry": {
                "backend": "legacy-subcommand", "resolved": True,
                "distance_cutoff_nm": 0.35, "angle_cutoff_degrees": 30.0,
                "angle_convention": "H-D-A", "distance_definition": "donor-acceptor",
                "nitrogen_acceptors": True,
                "merge_duplicate_donor_acceptor_pairs": True,
                "help_options": {
                    "r": "-r <real> (0.35)", "a": "-a <real> (30)",
                },
                "boolean_options": {
                    "da": {"positive_flag": "-da", "negative_flag": "-noda", "toggle_supported": True},
                    "nitacc": {"positive_flag": "-nitacc", "negative_flag": "-nonitacc", "toggle_supported": True},
                    "merge": {"positive_flag": "-merge", "negative_flag": "-nomerge", "toggle_supported": True},
                },
            },
        },
    })
    result = run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "analysis",
        {
            "Protein": 1, "Nucleic": None, "Backbone": 2, "C-alpha": 3,
            "Complex": 4, "Ligand": 5, "Ligand_L01": 6,
        },
        options, runner,
    )
    legacy = next(call for call in runner.calls if len(call) > 1 and call[1] == "hbond-legacy")
    assert legacy[legacy.index("-r") + 1] == "0.35"
    assert legacy[legacy.index("-a") + 1] == "30"
    assert "-da" in legacy and "-nitacc" in legacy
    assert "-nomerge" in legacy
    assert legacy[legacy.index("-nthreads") + 1] == "3"
    outcome = next(item for item in result["analysis_outcomes"] if item["analysis"] == "hbond")
    parameters = outcome["provenance"]["parameters"]
    assert parameters["semantic_fallback"] is True
    assert parameters["initial_backend"] == "modern-selection"
    assert parameters["fallback_backend"] == "hbond-legacy"
    assert parameters["geometry_flags_explicit"] is True
    assert parameters["merge_policy"] == "explicit AutoGMX no-merge fallback policy"
    validation = validate_scientific_evidence("hbond", outcome["provenance"])
    assert validation.code == "HBOND_BACKEND_SEMANTICS_WARNING"
    assert validation.status.value == "SUSPECT"
