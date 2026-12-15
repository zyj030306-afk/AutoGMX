from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

from analysis.commands import resolve_analysis_command
from analysis.scientific_validation import validate_scientific_evidence
from analysis.standard import run_standard_analyses
from analysis.standalone import ALL_ANALYSES


def test_resolved_command_carries_the_same_exact_flags_for_provenance() -> None:
    resolved = resolve_analysis_command(
        ["gmx", "covar", "-s", "md.tpr", "-f", "heavy.xtc"],
        pbc_disable_flag="-nopbc",
        coordinate_input=True,
        backend="gromacs-covar",
    )
    evidence = resolved.to_dict()
    assert resolved.argv == (
        "gmx", "covar", "-s", "md.tpr", "-f", "heavy.xtc", "-nopbc",
    )
    assert evidence["argv"] == list(resolved.argv)
    assert evidence["pbc_flag"] == "-nopbc"
    assert evidence["subcommand"] == "covar"


class _CommandRunner:
    def __init__(self):
        self.calls = []

    def run(
        self, command, *, cwd, stdin=None, required_inputs=(),
        expected_outputs=(), env=None, timeout=None, allow_failure=False,
    ):
        argv = [str(value) for value in command]
        self.calls.append(argv)
        Path(cwd).mkdir(parents=True, exist_ok=True)
        for item in expected_outputs:
            path = Path(item)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("@ xaxis label \"Time (ps)\"\n0 0.0\n1 0.1\n", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def test_runner_argv_and_provenance_argv_are_identical(tmp_path: Path) -> None:
    tpr = tmp_path / "md.tpr"
    xtc = tmp_path / "md.xtc"
    index = tmp_path / "index.ndx"
    for path in (tpr, xtc):
        path.write_bytes(b"fixture")
    index.write_text(
        "[ System ]\n1 2 3 4\n[ Protein ]\n1 2 3\n"
        "[ Backbone ]\n1 2\n[ C-alpha ]\n2\n[ Complex ]\n1 2 3 4\n",
        encoding="ascii",
    )
    groups = {
        "System": 0, "Protein": 1, "Nucleic": None,
        "Backbone": 2, "C-alpha": 3, "Complex": 4, "Ligand": None,
    }
    options = {name: False for name in ALL_ANALYSES}
    options.update({
        "rmsf": True,
        "trajectory_preprocessed_time_range": True,
        "analysis_reference_structure": str(tpr),
        "gromacs_analysis_features": {
            "pbc_disable_flags": {"rmsf": "-nopbc"},
        },
    })
    runner = _CommandRunner()
    result = run_standard_analyses(
        "gmx", tpr, xtc, None, index, tmp_path / "out", groups, options, runner,
    )
    command = next(call for call in runner.calls if call[1] == "rmsf")
    artifact = Path(result["produced"][0])
    provenance = result["provenance"][str(artifact)]
    recorded = provenance["parameters"]["actual_command"]["argv"]
    assert recorded == command
    assert "-nopbc" in recorded


def test_modern_to_legacy_hbond_fallback_is_suspect() -> None:
    result = validate_scientific_evidence(
        "hbond",
        {
            "parameters": {
                "backend": "legacy-subcommand",
                "gromacs_version": "2026.2",
                "semantic_fallback": True,
                "initial_backend": "modern-selection",
                "initial_failure_reason": "selection contains no recognized donors",
                "fallback_backend": "hbond-legacy",
                "fallback_result": "produced",
                "effective_geometry": {"backend": "legacy-subcommand", "resolved": True},
                "trajectory_role": "geometry", "minimum_image_pbc": True,
                "metric_pbc_policy": {
                    "trajectory_role": "geometry",
                    "measurement_pbc_policy": "backend_intrinsic_unverified",
                },
                "actual_command": {"argv": ["gmx", "hbond-legacy", "-f", "md_center.xtc"]},
            }
        },
    )
    assert result.code == "HBOND_BACKEND_SEMANTICS_WARNING"
    assert result.status.value == "SUSPECT"
    assert not result.allows_scientific_interpretation


def test_resolved_hbond_defaults_without_explicit_geometry_flags_are_suspect() -> None:
    result = validate_scientific_evidence(
        "hbond",
        {
            "parameters": {
                "backend": "modern-selection",
                "gromacs_version": "2026.2",
                "effective_geometry": {
                    "backend": "modern-selection", "resolved": True,
                    "distance_cutoff_nm": 0.35,
                },
                "geometry_flags_explicit": False,
                "geometry_flags": [],
                "trajectory_role": "geometry", "minimum_image_pbc": True,
                "metric_pbc_policy": {
                    "trajectory_role": "geometry", "measurement_pbc_policy": "enabled",
                    "minimum_image_policy": "enabled", "actual_flags": ["-pbc"],
                },
                "actual_command": {"argv": ["gmx", "hbond", "-f", "md_center.xtc", "-pbc"]},
            }
        },
    )
    assert result.code == "HBOND_DEFINITION_NOT_FROZEN"
    assert result.status.value == "SUSPECT"
    assert not result.allows_scientific_interpretation


def test_scientific_tool_argv_is_identical_to_each_output_provenance_argv(
    tmp_path: Path,
) -> None:
    tpr, xtc, edr, index = (tmp_path / name for name in (
        "md.tpr", "md_fit.xtc", "md.edr", "index.ndx",
    ))
    for path in (tpr, xtc, edr):
        path.write_bytes(b"input")
    geometry = tmp_path / "md_center.xtc"
    geometry.write_bytes(b"geometry")
    geometry_reference = tmp_path / "geometry_reference.gro"
    geometry_reference.write_bytes(b"geometry reference")
    index.write_text(
        "[ System ]\n1 2 3 4 5 6 7 8\n[ Protein ]\n1 2 3 4\n"
        "[ Backbone ]\n1 2\n[ C-alpha ]\n2\n[ Complex ]\n1 2 3 4 5 6\n"
        "[ Ligand ]\n5 6\n[ Ligand_LIG ]\n5 6\n"
        "[ Receptor_Heavy ]\n1 2 3\n[ Ligand_LIG_Heavy ]\n5 6\n"
        "[ Solute ]\n1 2 3 4 5 6\n[ Primary_Ligand ]\n5 6\n"
        "[ Selected_Complex ]\n1 2 3 4 5 6\n[ Molecular_Complex ]\n1 2 3 4 5 6\n"
        "[ Molecular_Complex_Cofactors ]\n[ SASA_Surface ]\n1 2 3 4 5 6\n",
        encoding="ascii",
    )
    groups = {
        "System": 0, "Protein": 1, "Nucleic": None, "Backbone": 2,
        "C-alpha": 3, "Complex": 4, "Ligand": 5, "Ligand_LIG": 6,
        "Receptor_Heavy": 7, "Ligand_LIG_Heavy": 8,
    }
    analysis_names = {
        "rmsd", "rmsf", "gyration", "hbond", "distance", "contacts",
        "sasa", "secondary_structure", "pca", "clustering", "dccm",
        "residue_contact_matrix",
    }
    options = {name: name in analysis_names for name in ALL_ANALYSES}
    from analysis.sasa_surface import audit_sasa_surface
    surface_definition = audit_sasa_surface(index, required_ligand_groups=("Ligand_LIG",))
    geometry_hash = hashlib.sha256(geometry.read_bytes()).hexdigest()
    options.update({
        "analysis_reference_structure": str(tpr),
        "geometry_analysis_trajectory": str(geometry),
        "geometry_reference_structure": str(geometry_reference),
        "sasa_analysis_trajectory": str(geometry),
        "sasa_spatial_definition": {
            "status": "VALID", "code": "PERIODIC_ASSEMBLY_VALID",
            "trajectory_role": "SASAAnalysisTrajectory", "fitting_applied": False,
            "box_preserved": True, "atom_order_preserved": True,
            "parent_role": "geometry", "parent_sha256": geometry_hash,
            "membership_sha256": surface_definition["surface_membership_sha256"],
            "surface_atom_count": surface_definition["surface_atom_count"],
            "component_atom_counts": {"Protein": 4, "Ligand_LIG": 2},
            "anchor_components": [{"component_id": "Protein", "atom_indices": [1, 2, 3, 4]}],
            "components": [{"component_id": "Ligand_LIG", "atom_indices": [5, 6]}],
            "continuity_validation": {"status": "VALID", "jump_diagnostics": [{
                "frame": 1, "time_ps": 10.0, "component": "Ligand_LIG", "periodic_image_jump": False,
                "box_vectors_angstrom": [[30.0, 0, 0], [0, 30.0, 0], [0, 0, 30.0]],
                "raw_relative_displacement_angstrom": [0.1, 0, 0],
                "minimum_image_displacement_angstrom": [0.1, 0, 0],
            }]},
            "time_evidence": {"frame_count": 2, "time_axis_status": "strictly_increasing"},
            "internal_geometry_status": "VALID",
            "assembly_policy": {"status": "SUPPORTED", "policy": "single_bound_complex"},
        },
        "trajectory_role_evidence": {
            "SASAAnalysisTrajectory": {
                "role": "SASAAnalysisTrajectory", "path": str(geometry),
                "sha256": "s" * 64, "parent_role": "geometry",
                "parent_sha256": geometry_hash,
            },
        },
        "heavy_analysis_trajectory": str(xtc),
        "heavy_analysis_sampling": {
            "frame_stride": 1,
            "actual_sampling": {
                "frame_count": 200,
                "time_axis_status": "OK",
                "actual_timestamps_ps": [float(index * 10) for index in range(200)],
            },
        },
        "gromacs_analysis_features": {
            "gromacs_version": "2026.2",
            "hbond_backend": "modern-selection",
            "hbond_legacy_available": True,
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
                "boolean_options": {
                    "m": {
                        "positive_flag": "-m", "negative_flag": "-nom",
                        "toggle_supported": True,
                    },
                },
            },
            "gyrate_backend": "modern", "gyrate_command": "gyrate",
            "dssp_command": True, "do_dssp_command": False,
            "pca_fit_flag": ["-nofit"],
            "pbc_disable_flags": {
                name: "-nopbc" for name in (
                    "rms", "rmsf", "gyrate", "hbond", "distance", "mindist",
                    "sasa", "dssp", "covar", "anaeig", "cluster", "mdmat",
                )
            },
            "boolean_options": {
                name: {
                    "pbc": {"toggle_supported": True, "default": True,
                            "positive_flag": "-pbc", "negative_flag": "-nopbc"},
                    **({"rmpbc": {"toggle_supported": True, "default": True,
                                   "positive_flag": "-rmpbc", "negative_flag": "-normpbc"}}
                       if name in ("distance", "hbond", "sasa") else {}),
                }
                for name in ("distance", "mindist", "hbond", "sasa", "dssp", "mdmat")
            },
        },
    })
    runner = _CommandRunner()
    result = run_standard_analyses(
        "gmx", tpr, xtc, edr, index, tmp_path / "all-analysis",
        groups, options, runner,
    )

    executed = {
        tuple(call) for call in runner.calls
        if len(call) > 1 and call[1] in {
            "rms", "rmsf", "gyrate", "distance", "mindist", "hbond",
            "hbond-legacy", "sasa", "dssp", "do_dssp", "covar",
            "anaeig", "cluster", "mdmat", "energy",
        }
    }
    recorded = {
        tuple(str(item) for item in command["argv"])
        for trace in result["provenance"].values()
        for command in (trace.get("parameters") or {}).get("command_attempts", [])
        if isinstance(command, dict) and command.get("argv")
    }
    assert executed
    assert executed <= recorded
    assert recorded <= executed
    modern_hbond = next(
        call for call in runner.calls
        if len(call) > 1 and call[1] == "hbond"
    )
    assert modern_hbond[modern_hbond.index("-cutoff") + 1] == "0.35"
    assert modern_hbond[modern_hbond.index("-hbr") + 1] == "0.35"
    assert modern_hbond[modern_hbond.index("-hba") + 1] == "30"
    for flag in ("-de", "-ae"):
        start = modern_hbond.index(flag) + 1
        assert list(modern_hbond[start:start + 2]) == ["N", "O"]
    assert "-nom" in modern_hbond
