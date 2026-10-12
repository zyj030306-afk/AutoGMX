"""Coordinates are not timestamps; numerical and confidence gates remain strict."""

from pathlib import Path

import numpy as np
import pytest

from analysis.artifact_manifest import ArtifactManifestWriter
from analysis.energy_landscape import LandscapeError, analyze_energy_landscape
from analysis.legacy_result_adapter import adapt_current_analysis
from analysis.plotting import parsed_xvg_scope, read_xvg, xvg_time_axis_label
from analysis.provenance import build_run_provenance
from analysis.result_model import AnalysisStatus
from analysis.scientific_report import analyze_figure
from analysis.scientific_validation import validate_scientific_evidence


REAL_HEADER = (
    '# Created by GROMACS - gmx anaeig, 2025.1\n'
    '@    title "2D projection of trajectory"\n'
    '@    xaxis  label "projection on eigenvector 1 (nm)"\n'
    '@    yaxis  label "projection on eigenvector 2 (nm)"\n'
    '@TYPE xy\n'
)
REAL_ROWS = "3.00797 1.19214\n3.32215 0.35292\n2.96985 0.98403\n3.32215 0.17053\n"


@pytest.mark.parametrize("label", [
    "projection on second eigenvector (nm)", "second eigenvector index",
    "nanosecondsquared coordinate", "PC1 (nm)", "Residue",
])
def test_coordinate_words_are_not_time_units(label):
    assert not xvg_time_axis_label(label)


@pytest.mark.parametrize("label", [
    "Time (ps)", "t (ns)", "t (fs)", "t (us)", "t (μs)", "t (µs)",
    "t (ms)", "t (s)", "t (second)", "seconds", "picosecond", "nanoseconds",
])
def test_declared_time_units_keep_strict_validation(tmp_path, label):
    path = projection(tmp_path, "0 1\n10 2\n5 3\n", f'@ xaxis label "{label}"\n')
    diagnostics = read_xvg(path)["diagnostics"]
    assert diagnostics["x_axis_semantics"] == "TIME"
    assert diagnostics["time_axis_status"] == "NON_MONOTONIC_TIME_AXIS"
    assert validate_scientific_evidence("xvg", diagnostics).status is AnalysisStatus.INVALID


def projection(tmp_path, rows=REAL_ROWS, header=REAL_HEADER):
    path = tmp_path / "pca" / "pc1_pc2.xvg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(header + rows, encoding="utf-8")
    return path


def test_real_gromacs_pair_is_not_a_time_axis(tmp_path):
    path = projection(tmp_path)
    before = path.read_bytes()
    data = read_xvg(path)
    diagnostics = data["diagnostics"]
    assert diagnostics["x_axis_semantics"] == "NON_TEMPORAL"
    assert diagnostics["axis_semantics_source"] == "xaxis_label"
    assert diagnostics["time_axis_status"] == "NOT_APPLICABLE"
    assert diagnostics["duplicate_timestamps"] == []
    assert data["columns"][0] == [3.00797, 3.32215, 2.96985, 3.32215]
    assert validate_scientific_evidence("xvg", diagnostics).status is AnalysisStatus.SUCCESS
    report = analyze_figure({"source": str(path)})
    assert report["analysis_warning"] == ""
    assert report["statistical_basis"] == "sampled_conformations"
    assert report["stability"] is None
    assert "由数值文件实测" not in report["figure_metadata"]["time_range"]["display"]
    assert path.read_bytes() == before


@pytest.mark.parametrize("spacing", [" ", "  ", "\t", "    "])
@pytest.mark.parametrize("label", ["PC1 (nm)", "Residue", "Eigenvector index", "Cluster #"])
def test_declared_non_time_axis_supports_xvg_whitespace(tmp_path, spacing, label):
    path = projection(
        tmp_path, "3 1\n1 2\n1 3\n",
        f'@ xaxis{spacing}label "{label}"\n',
    )
    data = read_xvg(path)
    assert data["xlabel"] == label
    assert data["diagnostics"]["time_axis_status"] == "NOT_APPLICABLE"


def test_headerless_pair_report_does_not_invent_time_or_pollute_cache(tmp_path):
    path = projection(tmp_path, header='@ title "PC1/PC2 projection"\n')
    before = path.read_bytes()
    with parsed_xvg_scope() as cache:
        raw = read_xvg(path)
        report = analyze_figure({"source": str(path)})
        reread = read_xvg(path)
        assert cache.actual_parses == 1
        assert raw == reread
        assert raw["diagnostics"]["time_axis_status"] == "NON_MONOTONIC_TIME_AXIS"
    assert report["xvg_diagnostics"]["x_axis_semantics"] == "NON_TEMPORAL"
    assert report["xvg_diagnostics"]["axis_semantics_source"] == "pca_projection_columns"
    assert report["analysis_warning"] == ""
    assert report["xlabel"] == "PC1"
    assert report["ylabel"] == "PC2"
    assert "由数值文件实测" not in report["figure_metadata"]["time_range"]["display"]
    assert path.read_bytes() == before


@pytest.mark.parametrize("header", [
    '@ xaxis label "Time (ps)"\n',
    '@ xaxis  label "PC1 (nm)"\n',  # Wrong header cannot bypass the three-column contract.
    "",
])
@pytest.mark.parametrize("times", [(0, 10, 5), (0, 10, 10)])
def test_three_column_projection_time_errors_still_block(tmp_path, header, times):
    rows = "".join(f"{time} {pc1} {pc2}\n" for time, pc1, pc2 in zip(times, [3, 1, 2], [1, 2, 3]))
    path = projection(tmp_path, rows, header)
    report = analyze_figure({"source": str(path)})
    assert "scientific time axis is not strictly increasing" in report["analysis_warning"]
    assert validate_scientific_evidence("xvg", report["xvg_diagnostics"]).status is AnalysisStatus.INVALID
    with pytest.raises(LandscapeError, match="invalid primary scientific time axis"):
        analyze_energy_landscape(path, tmp_path / "bad_landscape")


@pytest.mark.parametrize("rows,code", [
    ("1 nan\n2 3\n", "NONFINITE_XVG_VALUE"),
    ("nan 1\n2 3\n", "NONFINITE_XVG_VALUE"),
    ("1 2\n3 4 5\n", "RAGGED_XVG_COLUMNS"),
    ("1 2\nnot numeric\n", "MALFORMED_XVG_ROW"),
])
def test_non_time_axes_preserve_numerical_rejection(tmp_path, rows, code):
    path = projection(tmp_path, rows)
    diagnostics = read_xvg(path)["diagnostics"]
    validation = validate_scientific_evidence("xvg", diagnostics)
    assert validation.status in {AnalysisStatus.INVALID, AnalysisStatus.SUSPECT}
    assert validation.code == code
    assert code in analyze_figure({"source": str(path)})["analysis_warning"]
    with pytest.raises(LandscapeError):
        analyze_energy_landscape(path, tmp_path / "bad_landscape")


def test_explicit_two_column_time_label_remains_strict(tmp_path):
    path = projection(tmp_path, "0 1\n10 2\n5 3\n", '@ xaxis label "Time (ps)"\n')
    assert read_xvg(path)["diagnostics"]["x_axis_semantics"] == "TIME"
    assert "NON_MONOTONIC_TIME_AXIS" in analyze_figure({"source": str(path)})["analysis_warning"]
    from analysis.plotting import free_energy_landscape

    with pytest.raises(ValueError, match="NON_MONOTONIC_TIME_AXIS"):
        free_energy_landscape(path, tmp_path / "invalid_time", 300.0)


@pytest.mark.parametrize("non_time_input", ["primary", "secondary"])
def test_paired_fel_requires_time_axes_on_both_inputs(tmp_path, non_time_input):
    primary = tmp_path / "rmsd.xvg"
    secondary = tmp_path / "rg.xvg"
    for name, path in [("primary", primary), ("secondary", secondary)]:
        label = "PC1 (nm)" if name == non_time_input else "Time (ps)"
        path.write_text(f'@ xaxis label "{label}"\n0 1\n10 2\n20 3\n')
    with pytest.raises(LandscapeError, match=f"invalid {non_time_input} scientific time axis"):
        analyze_energy_landscape(primary, tmp_path / "paired", second_xvg=secondary)


@pytest.mark.parametrize("status", ["NON_MONOTONIC_TIME_AXIS", "DUPLICATE_TIMESTAMPS", "STRICTLY_INCREASING"])
def test_conflicting_axis_evidence_cannot_clear_invalidity(status):
    validation = validate_scientific_evidence("xvg", {
        "x_axis_semantics": "NON_TEMPORAL", "time_axis_status": status,
    })
    assert validation.status is AnalysisStatus.INVALID


@pytest.mark.parametrize("diagnostics", [
    {"x_axis_semantics": "TIME", "time_axis_status": "NOT_APPLICABLE"},
    {"time_axis_status": "NOT_APPLICABLE"},
    {"x_axis_semantics": "NON_TEMPORAL", "time_axis_status": "NOT_APPLICABLE",
     "duplicate_timestamps": [10]},
])
def test_non_time_exemption_requires_consistent_evidence(diagnostics):
    validation = validate_scientific_evidence("xvg", diagnostics)
    assert validation.status is AnalysisStatus.INVALID
    assert validation.code == "XVG_AXIS_SEMANTICS_MISMATCH"


def test_basin_values_and_missing_time_stay_unchanged(tmp_path):
    from analysis.energy_landscape import boltzmann_free_energy

    path = projection(tmp_path)
    before = path.read_bytes()
    summary = analyze_energy_landscape(path, tmp_path / "basins", bins=3)
    assert summary["n_frames"] == 4
    assert all(b["representative_time_ps"] is None for b in summary["basins"])
    coordinates = np.array([list(map(float, row.split())) for row in REAL_ROWS.splitlines()])
    expected, _xe, _ye = boltzmann_free_energy(coordinates[:, 0], coordinates[:, 1], bins=3)
    npz_path = next(Path(p) for p in summary["outputs"] if str(p).endswith(".npz"))
    with np.load(npz_path) as saved:
        np.testing.assert_array_equal(saved["free_energy"], expected)
    assert path.read_bytes() == before


def frozen_chain(root, path, *, low_confidence=False):
    for name in ("input.tpr", "source.xtc", "analysis.xtc"):
        (root / name).write_bytes(name.encode())
    provenance = build_run_provenance(
        root=root, project_id="axis-regression", workflow_version="test",
        analysis_version="test", tpr=Path("input.tpr"),
        source_trajectory=Path("source.xtc"), analysis_trajectory=Path("analysis.xtc"),
        system_atom_count=10, object_registry={}, execution_id="axis-test",
    )
    outcomes, traces = [], {}
    for analysis in ("pca", "free_energy_landscape", "free_energy_basins"):
        artifact = path if analysis == "pca" else root / analysis / "result.json"
        if analysis != "pca":
            artifact.parent.mkdir()
            artifact.write_text("{}")
        target = "pc1-pc2-projection"
        outcome_id = f"{analysis}:{target}"
        outcomes.append(dict(id=outcome_id, analysis=analysis, target=target,
                             status="produced", outputs=[str(artifact)]))
        traces[str(artifact)] = dict(
            analysis=analysis, outcome_id=outcome_id, status="produced",
            output=str(artifact), metric="test", unit="nm", selection={"measure": target},
        )
        if analysis == "pca" and low_confidence:
            traces[str(artifact)]["parameters"] = {
                "diagnostics": {"PCAConfidenceAssessment": {"level": "LOW"}},
            }
    return adapt_current_analysis(
        root, standard={"analysis_outcomes": outcomes, "provenance": traces},
        provenance=provenance, artifacts=ArtifactManifestWriter(root, provenance),
    ).freeze()


def test_valid_pair_no_longer_blocks_frozen_fel_chain(tmp_path):
    snapshot = frozen_chain(tmp_path, projection(tmp_path))
    assert all(r.status is AnalysisStatus.SUCCESS for r in snapshot.results)


def test_axis_fix_does_not_clear_pca_low_confidence(tmp_path):
    snapshot = frozen_chain(tmp_path, projection(tmp_path), low_confidence=True)
    pca = snapshot.get("pca_projection::pc1-pc2-projection")
    assert pca.status is AnalysisStatus.SUSPECT
    assert any(w.code == "PCA_LOW_CONFIDENCE" for w in pca.warnings)
    assert all(r.status is not AnalysisStatus.SUCCESS for r in snapshot.results)


def test_invalid_three_column_time_still_blocks_frozen_fel_chain(tmp_path):
    snapshot = frozen_chain(tmp_path, projection(tmp_path, "0 1 2\n10 2 3\n5 3 4\n"))
    assert snapshot.get("pca_projection::pc1-pc2-projection").status is AnalysisStatus.INVALID
    assert snapshot.get("free_energy_landscape::pc1-pc2-projection").status is AnalysisStatus.BLOCKED
    assert snapshot.get("free_energy_basins::pc1-pc2-projection").status is AnalysisStatus.BLOCKED
