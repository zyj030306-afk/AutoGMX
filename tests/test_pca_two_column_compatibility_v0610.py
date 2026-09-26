from pathlib import Path

import numpy as np

from analysis.energy_landscape import analyze_energy_landscape
from analysis.plotting import plot_pca_projection


def _write_two_column_xvg(path: Path) -> None:
    rng = np.random.default_rng(7)
    points = np.concatenate([
        rng.normal((-2.0, -2.0), 0.25, size=(250, 2)),
        rng.normal((2.0, 2.0), 0.25, size=(250, 2)),
    ])
    path.write_text(
        '@ title "PC1/PC2 projection"\n'
        + "".join(f"{x:.6f} {y:.6f}\n" for x, y in points),
        encoding="utf-8",
    )


def test_two_column_pca_projection_is_plotted_without_rewriting_xvg(tmp_path):
    xvg = tmp_path / "pc1_pc2.xvg"
    _write_two_column_xvg(xvg)
    before = xvg.read_bytes()

    outputs = plot_pca_projection(xvg, tmp_path / "figures" / "pc1_pc2")

    assert outputs
    assert all(Path(item).is_file() for item in outputs)
    assert xvg.read_bytes() == before


def test_two_column_pca_supports_free_energy_basins_without_fake_times(tmp_path):
    xvg = tmp_path / "pc1_pc2.xvg"
    _write_two_column_xvg(xvg)

    summary = analyze_energy_landscape(
        xvg, tmp_path / "analysis" / "pc1_pc2_basins", bins=35,
    )

    assert summary["n_frames"] == 500
    assert summary["basins"]
    assert all(item["representative_time_ps"] is None for item in summary["basins"])


def test_three_column_pca_projection_remains_supported(tmp_path):
    xvg = tmp_path / "pc1_pc2.xvg"
    xvg.write_text("0 -1 -2\n10 1 2\n", encoding="utf-8")
    outputs = plot_pca_projection(xvg, tmp_path / "figures" / "pc1_pc2")
    assert outputs
