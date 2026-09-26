from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import MDAnalysis as mda
import numpy as np
from MDAnalysis.coordinates.TRR import TRRWriter

from analysis.standard import run_standard_analyses
from analysis.standalone import ALL_ANALYSES
from analysis.scientific_report import _pca_confidence_report_lines


class _PCAOverlapRunner:
    def __init__(self):
        self.calls: list[list[str]] = []

    def run(
        self, command, *, cwd, stdin=None, required_inputs=(),
        expected_outputs=(), env=None, timeout=None, allow_failure=False,
    ):
        argv = [str(value) for value in command]
        self.calls.append(argv)
        Path(cwd).mkdir(parents=True, exist_ok=True)
        for raw in expected_outputs:
            path = Path(raw)
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.name == "split_half_overlap.xvg":
                path.write_text("1 0.5\n2 1.0\n", encoding="utf-8")
            elif path.name == "pc1_pc2.xvg":
                path.write_text(
                    '@ title "PC1-PC2"\n'
                    + "\n".join(f"{i} {i / 100:.5f} {(i % 11) / 20:.5f}" for i in range(200))
                    + "\n",
                    encoding="utf-8",
                )
            elif path.name.endswith("eigenval.xvg"):
                path.write_text("@ title \"Eigenvalues\"\n1 8\n2 4\n3 1\n", encoding="utf-8")
            elif path.suffix.casefold() == ".trr":
                _write_eigenvector_fixture(path)
            else:
                path.write_bytes(b"fixture binary")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def _write_eigenvector_fixture(path: Path) -> None:
    universe = mda.Universe.empty(4, trajectory=True)
    timestep = universe.trajectory.ts
    frames = [
        (-1, np.zeros((4, 3))),
        (0, np.zeros((4, 3))),
        (1, np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]])),
        (2, np.array([[0.0, 1.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]])),
    ]
    with TRRWriter(str(path), n_atoms=4) as writer:
        for step, positions in frames:
            timestep.positions = positions
            timestep.data["step"] = step
            writer.write(universe)


def test_pca_split_half_runs_two_covars_then_numeric_anaeig_over(tmp_path: Path) -> None:
    tpr = tmp_path / "md.tpr"
    fitted = tmp_path / "md_fit.xtc"
    heavy = tmp_path / "heavy.xtc"
    edr = tmp_path / "md.edr"
    index = tmp_path / "index.ndx"
    reference = tmp_path / "analysis_reference.gro"
    for path in (tpr, fitted, heavy, edr, reference):
        path.write_bytes(b"input")
    index.write_text(
        "[ System ]\n1 2 3 4 5 6\n[ Protein ]\n1 2 3 4 5 6\n"
        "[ Backbone ]\n1 2 3 4\n[ C-alpha ]\n2 4\n[ Complex ]\n1 2 3 4 5 6\n",
        encoding="ascii",
    )
    groups = {
        "System": 0, "Protein": 1, "Backbone": 2,
        "C-alpha": 3, "Complex": 4,
    }
    options = {name: False for name in ALL_ANALYSES}
    options.update({
            "pca": True,
            "pbc_pipeline": "whole -> nojump -> mol-center -> rot+trans fit",
        "trajectory_preprocessed_time_range": True,
        "analysis_reference_structure": str(reference),
        "heavy_analysis_trajectory": str(heavy),
        "heavy_analysis_sampling": {
            "frame_stride": 1,
            "actual_sampling": {
                "frame_count": 200,
                "time_axis_status": "OK",
                "actual_timestamps_ps": [float(i * 10) for i in range(200)],
            },
        },
        "pca_overlap_modes": 2,
        "gromacs_analysis_features": {
            "pca_fit_flag": ["-nofit"],
            "pbc_disable_flags": {"covar": "-nopbc"},
        },
    })
    runner = _PCAOverlapRunner()

    result = run_standard_analyses(
        "gmx", tpr, fitted, edr, index, tmp_path / "analysis",
        groups, options, runner,
    )

    covar_calls = [call for call in runner.calls if len(call) > 1 and call[1] == "covar"]
    half_calls = [call for call in covar_calls if "-b" in call and "-e" in call]
    overlap_calls = [call for call in runner.calls if len(call) > 1 and call[1] == "anaeig" and "-over" in call]
    assert len(covar_calls) == 3  # full spectrum plus each time half
    assert len(half_calls) == 2
    assert len(overlap_calls) == 1
    for call in half_calls:
        assert call[call.index("-s") + 1] == str(tpr)
        assert "-nofit" in call
        assert "-nopbc" in call
    for call in overlap_calls:
        assert call[call.index("-s") + 1] == str(tpr)
    first_end = float(half_calls[0][half_calls[0].index("-e") + 1])
    second_start = float(half_calls[1][half_calls[1].index("-b") + 1])
    assert first_end == second_start
    times = [float(i * 10) for i in range(200)]
    first_times = [time for time in times if time <= first_end]
    second_times = [time for time in times if time >= second_start]
    assert not set(first_times).intersection(second_times)
    assert len(first_times) + len(second_times) == len(times)
    diagnostics = result["pca_diagnostics"]
    assert diagnostics["split_half_eigenvector_subspace_overlap_status"] == "CALCULATED"
    evidence = diagnostics["split_half_eigenvector_subspace_overlap_details"]["evidence"]
    assert evidence["same_fitting_structure"] is True
    assert evidence["fit_group"] == evidence["measure_group"] == "Backbone"
    assert evidence["actual_command"]["argv"] == overlap_calls[0]
    assert evidence["source"] == "gmx covar TRR eigenvectors + NumPy SVD"
    assert evidence["xpm_color_quantization"] is False
    assert evidence["native_gromacs_crosscheck"] == "PASS_WITHIN_XVG_0.001_RESOLUTION"
    assert diagnostics["PCAConfidenceAssessment"]["type"] == "AUTOGMX_HEURISTIC"


def test_pca_report_lines_expose_raw_metrics_and_heuristic_label() -> None:
    lines = _pca_confidence_report_lines({
        "PCAConfidenceAssessment": {
            "type": "AUTOGMX_HEURISTIC",
            "policy_version": "v0.6.19-pca-confidence-v1",
            "level": "LOW",
            "raw_metrics": {
                "pc1_variance_fraction": 0.25,
                "split_half_eigenvector_subspace_overlap_status": "INSUFFICIENT_DATA",
                "minimum_effective_sample_size": 4.0,
            },
        }
    })
    joined = "\n".join(lines)
    assert "AUTOGMX_HEURISTIC" in joined
    assert "not universal convergence criteria" in joined
    assert "pc1_variance_fraction" in joined
    assert "Projection orientation similarity is a heuristic" in joined
