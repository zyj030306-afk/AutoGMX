from __future__ import annotations

import math
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from analysis.pca_convergence import covariance_options_digest
from analysis.provenance import digest_json
from analysis.scientific_validation import validate_scientific_evidence
from analysis.standard import _cosine_content, _pca_eigenvalue_diagnostics
from analysis.pca_convergence import (
    build_anaeig_overlap_command,
    build_covariance_half_command,
    canonical_eigenvector_subspace_overlap,
    parse_gmx_anaeig_overlap,
    split_half_time_windows,
)


def _write_eigenvalues(path: Path, values: tuple[float, ...] = (8.0, 2.0, 1.0)) -> Path:
    path.write_text(
        "@ title \"Covariance eigenvalues\"\n"
        + "\n".join(f"{index} {value}" for index, value in enumerate(values, 1))
        + "\n",
        encoding="utf-8",
    )
    return path


def _write_projection(path: Path, rows: list[tuple[float, float, float]]) -> Path:
    path.write_text(
        "@ title \"PC1-PC2 projection\"\n"
        + "\n".join(f"{time:.9g} {pc1:.12g} {pc2:.12g}" for time, pc1, pc2 in rows)
        + "\n",
        encoding="utf-8",
    )
    return path


def test_pca_missing_projection_is_explicitly_insufficient(tmp_path: Path) -> None:
    diagnostics = _pca_eigenvalue_diagnostics(_write_eigenvalues(tmp_path / "eigenval.xvg"))

    assert diagnostics["cosine_content"]["status"] == "INSUFFICIENT_DATA"
    assert diagnostics["split_half_eigenvector_subspace_overlap"] == "INSUFFICIENT_DATA"
    assert diagnostics["split_half_eigenvector_subspace_overlap_status"] == "INSUFFICIENT_DATA"
    assert diagnostics["split_half_projection_orientation_similarity"] == "INSUFFICIENT_DATA"
    assert diagnostics["replica_eigenvector_subspace_overlap"] == "INSUFFICIENT_DATA"
    assert diagnostics["replica_eigenvector_subspace_overlap_status"] == "INSUFFICIENT_DATA"
    assert diagnostics["sampling_diagnostics"]["status"] == "INSUFFICIENT_DATA"
    assert diagnostics["PCAConfidenceAssessment"]["level"] == "INSUFFICIENT_DATA"


def test_high_pc1_cosine_content_forces_low_confidence(tmp_path: Path) -> None:
    eigenvalues = _write_eigenvalues(tmp_path / "eigenval.xvg")
    frame_count = 240
    rows = []
    for index in range(frame_count):
        reduced_time = index / (frame_count - 1)
        rows.append((
            float(index),
            math.cos(math.pi * reduced_time),
            0.25 * math.sin(13.0 * math.pi * reduced_time),
        ))
    projection = _write_projection(tmp_path / "pc1_pc2.xvg", rows)

    diagnostics = _pca_eigenvalue_diagnostics(eigenvalues, projection)

    assert diagnostics["cosine_content"]["status"] == "CALCULATED"
    assert diagnostics["cosine_content"]["pc1"] > 0.95
    assert diagnostics["PCAConfidenceAssessment"]["level"] == "LOW"
    assert diagnostics["PCAConfidenceAssessment"]["type"] == "AUTOGMX_HEURISTIC"
    assert any("cosine content" in reason for reason in diagnostics["confidence_reasons"])


def test_cosine_content_uses_actual_nonuniform_projection_times() -> None:
    times = np.array([0.0, 0.01, 0.07, 0.23, 0.51, 0.72, 1.0])
    coordinates = np.cos(np.pi * times)
    assert _cosine_content(coordinates, 1, times) > 0.99


def test_projection_orientation_is_not_reported_as_eigenvector_overlap(tmp_path: Path) -> None:
    eigenvalues = _write_eigenvalues(tmp_path / "eigenval.xvg", (9.0, 4.0, 1.0))
    rows = []
    for index in range(300):
        reduced_time = index / 299.0
        rows.append((
            float(index),
            math.sin(14.0 * math.pi * reduced_time) + 0.2 * math.sin(31.0 * math.pi * reduced_time),
            0.2 * math.cos(18.0 * math.pi * reduced_time),
        ))
    projection = _write_projection(tmp_path / "pc1_pc2.xvg", rows)

    diagnostics = _pca_eigenvalue_diagnostics(
        eigenvalues,
        projection,
        replica_eigenvectors=(
            [[1.0], [0.0], [0.0]],
            [[1.0], [0.0], [0.0]],
        ),
    )

    assert diagnostics["split_half_projection_orientation_similarity_details"]["status"] == "CALCULATED"
    assert diagnostics["split_half_projection_orientation_similarity_details"]["heuristic"] is True
    assert diagnostics["split_half_projection_orientation_similarity_details"]["not_eigenvector_subspace_overlap"] is True
    assert diagnostics["split_half_eigenvector_subspace_overlap_status"] == "INSUFFICIENT_DATA"
    assert diagnostics["sampling_diagnostics"]["frame_count"] == 300
    assert diagnostics["sampling_diagnostics"]["minimum_effective_sample_size"] > 1
    assert diagnostics["replica_eigenvector_subspace_overlap_status"] == "INSUFFICIENT_DATA"


def _valid_split_overlap_evidence(root: Path, value: float = 0.95) -> dict[str, object]:
    root.mkdir(parents=True, exist_ok=True)
    tpr = root / "same.tpr"
    trajectory = root / "heavy.xtc"
    index = root / "index.ndx"
    first_eigenvectors = root / "first.trr"
    second_eigenvectors = root / "second.trr"
    tpr.write_bytes(b"fixture topology")
    trajectory.write_bytes(b"fixture heavy trajectory")
    mapping = [1, 2, 3]
    index.write_text("[ Backbone ]\n1 2 3\n", encoding="ascii")
    first_eigenvectors.write_bytes(b"first TRR fixture")
    second_eigenvectors.write_bytes(b"second TRR fixture")
    fit_hash = hashlib.sha256(tpr.read_bytes()).hexdigest()
    index_hash = hashlib.sha256(index.read_bytes()).hexdigest()
    atom_mapping_hash = digest_json({
        "index_group": "Backbone",
        "atom_indices_1_based": mapping,
    })
    trajectory_hash = hashlib.sha256(trajectory.read_bytes()).hexdigest()
    options_digest = covariance_options_digest(
        fit_reference_hash=fit_hash,
        fit_group="Backbone",
        measure_group="Backbone",
        atom_mapping_hash=atom_mapping_hash,
        mass_weighting=False,
        pbc_policy="AutoGMX preprocessing",
        fit_flags=["-nofit"],
        pbc_flag="-nopbc",
    )
    first = [
        "gmx", "covar", "-s", str(tpr), "-f", str(trajectory), "-n", str(index),
        "-v", str(first_eigenvectors), "-last", "2", "-b", "0", "-e", "99",
        "-nofit", "-nopbc",
    ]
    second = [
        "gmx", "covar", "-s", str(tpr), "-f", str(trajectory), "-n", str(index),
        "-v", str(second_eigenvectors), "-last", "2", "-b", "100", "-e", "199",
        "-nofit", "-nopbc",
    ]
    return {
        "type": "EigenvectorSubspaceOverlapEvidence",
        "source": "gmx covar TRR eigenvectors + NumPy SVD",
        "value": value,
        "same_fitting_structure": True,
        "fit_reference_hash": fit_hash,
        "fit_reference_path": str(tpr),
        "fit_group": "Backbone",
        "measure_group": "Backbone",
        "atom_mapping_hash": atom_mapping_hash,
        "atom_mapping_indices": mapping,
        "index_sha256": index_hash,
        "index_path": str(index),
        "effective_trajectory_sha256": trajectory_hash,
        "effective_trajectory_path": str(trajectory),
        "first_eigenvector_sha256": hashlib.sha256(first_eigenvectors.read_bytes()).hexdigest(),
        "second_eigenvector_sha256": hashlib.sha256(second_eigenvectors.read_bytes()).hexdigest(),
        "eigenvector_output": str(first_eigenvectors),
        "eigenvector2_output": str(second_eigenvectors),
        "mass_weighting": False,
        "number_of_modes": 2,
        "pbc_policy": "AutoGMX preprocessing",
        "covariance_fit_flags": ["-nofit"],
        "covariance_pbc_flag": "-nopbc",
        "covariance_options_digest": options_digest,
        "first_covariance_options_digest": options_digest,
        "second_covariance_options_digest": options_digest,
        "first_covariance_command": first,
        "second_covariance_command": second,
        "overlap_command": [
            "gmx", "anaeig", "-s", str(tpr), "-n", str(index),
            "-v", str(first_eigenvectors), "-v2", str(second_eigenvectors),
            "-first", "1", "-last", "2", "-over", "overlap.xvg",
        ],
        "number_of_modes": 2,
        "mode_indices": [1, 2],
        "native_gromacs_overlap_value": value,
        "native_gromacs_rounding_difference": 0.0,
        "native_gromacs_crosscheck": "PASS_WITHIN_XVG_0.001_RESOLUTION",
        "first_half_frames": 100,
        "second_half_frames": 100,
    }


def test_true_split_half_overlap_requires_two_covariance_eigenvector_sets(tmp_path: Path) -> None:
    eigenvalues = _write_eigenvalues(tmp_path / "eigenval.xvg")
    projection = _write_projection(
        tmp_path / "pc1_pc2.xvg",
        [(float(i), math.sin(i / 9), math.cos(i / 11)) for i in range(200)],
    )
    diagnostics = _pca_eigenvalue_diagnostics(
        eigenvalues, projection,
        split_half_eigenvector_subspace_overlap=_valid_split_overlap_evidence(
            tmp_path / "fit-evidence"
        ),
    )
    assert diagnostics["split_half_eigenvector_subspace_overlap_status"] == "CALCULATED"
    assert diagnostics["split_half_eigenvector_subspace_overlap"] == 0.95
    incompatible = _valid_split_overlap_evidence(
        tmp_path / "incompatible-fit-evidence"
    )
    incompatible["same_fitting_structure"] = False
    rejected = _pca_eigenvalue_diagnostics(
        eigenvalues, projection,
        split_half_eigenvector_subspace_overlap=incompatible,
    )
    assert rejected["split_half_eigenvector_subspace_overlap_status"] == "INSUFFICIENT_DATA"


def test_canonical_eigenvector_overlap_uses_full_precision_bases() -> None:
    first = np.eye(4, dtype=float)[:2]
    rotated_in_same_plane = np.array([[0.0, 1.0, 0.0, 0.0], [-1.0, 0.0, 0.0, 0.0]])
    orthogonal_plane = np.eye(4, dtype=float)[2:]

    assert canonical_eigenvector_subspace_overlap(
        first, rotated_in_same_plane,
    )["value"] == pytest.approx(1.0)
    assert canonical_eigenvector_subspace_overlap(
        first, orthogonal_plane,
    )["value"] == pytest.approx(0.0)


def test_replica_subspace_overlap_requires_compatible_metadata(tmp_path: Path) -> None:
    eigenvalues = _write_eigenvalues(tmp_path / "eigenval.xvg")
    bare_vectors = (
        [[1.0], [0.0], [0.0]],
        [[1.0], [0.0], [0.0]],
    )
    no_metadata = _pca_eigenvalue_diagnostics(
        eigenvalues, replica_eigenvectors=bare_vectors,
    )
    assert no_metadata["replica_eigenvector_subspace_overlap_status"] == "INSUFFICIENT_DATA"

    common = {
        "fit_reference_hash": "a" * 64,
        "fit_group": "Backbone",
        "measure_group": "Backbone",
        "atom_mapping_hash": "b" * 64,
        "mass_weighting": False,
        "number_of_modes": 2,
        "pbc_policy": "AutoGMX preprocessing",
        "covariance_options_digest": "c" * 64,
    }
    compatible = _pca_eigenvalue_diagnostics(
        eigenvalues,
        replica_eigenvectors=(
            {**common, "vectors": [[1.0, 0.0], [0.0, 1.0], [0.0, 0.0]]},
            {**common, "vectors": [[1.0, 0.0], [0.0, 1.0], [0.0, 0.0]]},
        ),
    )
    assert compatible["replica_eigenvector_subspace_overlap_status"] == "CALCULATED"
    assert compatible["replica_eigenvector_subspace_overlap"] == 1.0


def test_shared_pca_basis_allows_projection_comparison_without_claiming_subspace_overlap(
    tmp_path: Path,
) -> None:
    eigenvalues = _write_eigenvalues(tmp_path / "eigenval.xvg")
    first = _write_projection(
        tmp_path / "replica1.xvg",
        [(float(i), math.sin(i / 5), math.cos(i / 7)) for i in range(100)],
    )
    second = _write_projection(
        tmp_path / "replica2.xvg",
        [(float(i), math.sin(i / 5), math.cos(i / 7)) for i in range(100)],
    )
    diagnostics = _pca_eigenvalue_diagnostics(
        eigenvalues,
        replica_projection_paths=(first, second),
        shared_pca_basis_id="shared-basis-sha256",
    )
    assert diagnostics["replica_shared_basis_projection_similarity"]["status"] == "CALCULATED"
    assert diagnostics["replica_shared_basis_projection_similarity"]["shared_pca_basis_id"] == "shared-basis-sha256"
    assert diagnostics["replica_eigenvector_subspace_overlap_status"] == "INSUFFICIENT_DATA"


def test_pca_validator_uses_nested_actual_command_and_confidence() -> None:
    mismatch = validate_scientific_evidence(
        "pca",
        {
            "parameters": {
                "mass_weighted": True,
                "mwa_flag": "-mwa",
                "tool_fit_flag": [],
                "covariance_pbc_flag": None,
                "actual_command": {
                    "subcommand": "covar",
                    "mass_weighted": False,
                    "fit_flag": [],
                    "pbc_flag": None,
                },
            },
        },
    )
    assert mismatch.code == "PCA_MASS_WEIGHTING_MISMATCH"

    low = validate_scientific_evidence(
        "pca",
        {
            "parameters": {
                "mass_weighted": False,
                "tool_fit_flag": [],
                "covariance_pbc_flag": None,
                "actual_command": {
                    "subcommand": "covar",
                    "mass_weighted": False,
                    "fit_flag": [],
                    "pbc_flag": None,
                },
                "diagnostics": {
                    "PCAConfidenceAssessment": {
                        "level": "LOW",
                        "reasons": ["high cosine content"],
                    },
                },
            },
        },
    )
    assert low.code == "PCA_LOW_CONFIDENCE"


def test_fel_inherits_low_or_insufficient_pca_confidence() -> None:
    for level in ("LOW", "INSUFFICIENT_DATA"):
        result = validate_scientific_evidence(
            "fel",
            {"PCAConfidenceAssessment": {"level": level}},
        )
        assert result.code == "FEL_LOW_CONFIDENCE"
        assert result.status.value == "SUSPECT"


def test_time_split_uses_midgap_to_avoid_duplicate_boundary_frames() -> None:
    windows = split_half_time_windows([0.0, 10.0, 30.0, 40.0, 80.0])
    assert windows["status"] == "CALCULATED"
    assert windows["split_boundary_ps"] == 20.0
    assert windows["first_half"]["frame_count"] == 2
    assert windows["second_half"]["frame_count"] == 3
    assert windows["inclusive_filters_nonoverlapping"] is True
    assert split_half_time_windows([0.0, 0.0, 1.0, 2.0])["status"] == "INVALID_TIME_AXIS"


def test_gmx_anaeig_overlap_parser_uses_the_final_numeric_subspace_value(tmp_path: Path) -> None:
    output = tmp_path / "overlap.xvg"
    output.write_text('@ title "Subspace overlap"\n1 0.4\n2 0.7\n', encoding="utf-8")
    parsed = parse_gmx_anaeig_overlap(output, expected_modes=2)
    assert parsed["status"] == "CALCULATED"
    assert parsed["value"] == 0.7
    assert parsed["xpm_color_quantization"] is False

    output.write_text('1 1.2\n', encoding="utf-8")
    assert parse_gmx_anaeig_overlap(output, expected_modes=1)["status"] == "INVALID_OVERLAP"
    output.write_text('1 0.4\n3 0.7\n', encoding="utf-8")
    assert parse_gmx_anaeig_overlap(output, expected_modes=2)["status"] == "INCOMPATIBLE_OVERLAP_SERIES"


def test_covariance_half_commands_share_inputs_and_options_but_use_disjoint_windows(
    tmp_path: Path,
) -> None:
    common = dict(
        gmx="gmx", tpr=tmp_path / "md.tpr", trajectory=tmp_path / "heavy.xtc",
        index=tmp_path / "index.ndx", fit_flags=["-nofit"],
        mass_weighting_flag=["-mwa"], pbc_flag="-nopbc",
        last_mode=2,
    )
    first = build_covariance_half_command(
        **common,
        eigenvalue_output=tmp_path / "first-eigenval.xvg",
        eigenvector_output=tmp_path / "first-eigenvec.trr",
        start_ps=0.0, end_ps=99.5,
    )
    second = build_covariance_half_command(
        **common,
        eigenvalue_output=tmp_path / "second-eigenval.xvg",
        eigenvector_output=tmp_path / "second-eigenvec.trr",
        start_ps=100.5, end_ps=200.0,
    )
    def definition(command):
        result = []
        index = 0
        while index < len(command):
            if command[index] in {"-o", "-v", "-b", "-e"}:
                index += 2
            else:
                result.append(command[index])
                index += 1
        return result

    assert definition(first) == definition(second)
    assert first[first.index("-last") + 1] == "2"
    assert first[first.index("-b"):] == ["-b", "0", "-e", "99.5"]
    assert second[second.index("-b"):] == ["-b", "100.5", "-e", "200"]
    overlap = build_anaeig_overlap_command(
        "gmx", common["tpr"], common["index"],
        tmp_path / "first-eigenvec.trr", tmp_path / "second-eigenvec.trr",
        tmp_path / "overlap.xvg",
    )
    assert overlap[1] == "anaeig"
    assert "-over" in overlap and "-inpr" not in overlap
    assert overlap[overlap.index("-v"):overlap.index("-first")] == [
        "-v", str(tmp_path / "first-eigenvec.trr"),
        "-v2", str(tmp_path / "second-eigenvec.trr"),
    ]
