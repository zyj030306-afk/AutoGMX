"""DCCM covariance normalization and XPM matrix parsing (0.5.5)."""

from __future__ import annotations

import numpy as np

from analysis.matrices import (
    dccm_from_covariance, dccm_summary, parse_xpm_matrix, read_gmx_ascii_covariance,
)


def _synthetic_covariance(seed: int = 0):
    """Three residues: 0 and 1 move together, 2 moves opposite to 0."""
    rng = np.random.default_rng(seed)
    frames = 500
    base = rng.normal(size=(frames, 3))          # residue-0 displacement (x,y,z)
    noise = 0.05 * rng.normal(size=(frames, 3))
    coords = np.concatenate([base, base + noise, -base + noise], axis=1)  # (frames, 9)
    return np.cov(coords, rowvar=False)          # (9, 9)


def test_dccm_diagonal_is_one_and_bounded():
    dccm = dccm_from_covariance(_synthetic_covariance())
    assert dccm.shape == (3, 3)
    assert np.allclose(np.diag(dccm), 1.0, atol=1e-9)
    assert dccm.max() <= 1.0 + 1e-9 and dccm.min() >= -1.0 - 1e-9
    assert np.allclose(dccm, dccm.T, atol=1e-9)


def test_dccm_recovers_correlation_signs():
    dccm = dccm_from_covariance(_synthetic_covariance())
    assert dccm[0, 1] > 0.9          # residues 0 and 1 are positively correlated
    assert dccm[0, 2] < -0.9         # residue 2 is anti-correlated with residue 0


def test_dccm_summary_descriptors():
    summary = dccm_summary(dccm_from_covariance(_synthetic_covariance()))
    assert summary["residues"] == 3
    assert summary["max_positive_correlation"] > 0.9
    assert summary["max_anticorrelation"] < -0.9
    assert 0.0 <= summary["mean_absolute_correlation"] <= 1.0


def test_read_gmx_ascii_covariance_roundtrip(tmp_path):
    matrix = np.arange(36, dtype=float).reshape(6, 6)  # 3N x 3N with N=2
    path = tmp_path / "covar.dat"
    path.write_text("\n".join(" ".join(f"{v:.6f}" for v in row) for row in matrix), encoding="utf-8")
    loaded = read_gmx_ascii_covariance(path)
    assert loaded.shape == (6, 6)
    assert np.allclose(loaded, matrix)


def test_parse_xpm_matrix(tmp_path):
    xpm = tmp_path / "mean.xpm"
    xpm.write_text(
        '/* XPM */\n'
        '/* title: "mean distance" */\n'
        'static char *gromacs[] = {\n'
        '"3 2 2 1",\n'
        '"A  c #000000 /* "0.0" */",\n'
        '"B  c #FFFFFF /* "1.0" */",\n'
        '"ABA",\n'
        '"BAB",\n'
        '};\n',
        encoding="utf-8",
    )
    matrix = parse_xpm_matrix(xpm)
    assert matrix.shape == (2, 3)
    # Rows are flipped so the last XPM data row becomes row 0.
    assert np.array_equal(matrix, np.array([[1.0, 0.0, 1.0], [0.0, 1.0, 0.0]]))
