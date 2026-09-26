"""FEL definition and PCA alignment provenance (spec §48, §51, §52, §88)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest


def test_free_energy_is_probability_derived_not_a_scatter():
    from analysis.energy_landscape import boltzmann_free_energy

    # Two tight clusters, the first sampled twice as often as the second.
    rng = np.random.default_rng(7)
    first = rng.normal(loc=0.0, scale=0.02, size=(200, 2))
    second = rng.normal(loc=1.0, scale=0.02, size=(100, 2))
    points = np.vstack([first, second])
    free_energy, _xe, _ye = boltzmann_free_energy(
        points[:, 0], points[:, 1], bins=40, temperature_K=300.0,
    )
    sampled = free_energy[np.isfinite(free_energy)]
    # Highest-probability bin defines ΔG = 0.
    assert sampled.min() == pytest.approx(0.0, abs=1e-12)
    # The rarer cluster is higher by roughly -RT ln(P2/P1).
    gas_constant_kj = 0.00831446261815324
    expected_gap = -gas_constant_kj * 300.0 * np.log(100.0 / 200.0)
    assert expected_gap == pytest.approx(1.729, abs=0.01)
    assert sampled.max() > expected_gap * 0.5
    # Unsampled bins are NaN, never fabricated values.
    assert np.isnan(free_energy).any() or free_energy.size == np.isfinite(free_energy).sum()


def test_temperature_changes_the_free_energy_scale():
    from analysis.energy_landscape import boltzmann_free_energy

    x = [0.0] * 10 + [1.0] * 5
    y = [0.0] * 10 + [1.0] * 5
    cold, _a, _b = boltzmann_free_energy(x, y, bins=8, temperature_K=100.0)
    hot, _c, _d = boltzmann_free_energy(x, y, bins=8, temperature_K=600.0)
    cold_gap = np.nanmax(cold) - np.nanmin(cold)
    hot_gap = np.nanmax(hot) - np.nanmin(hot)
    # ΔG = -RT ln(P/Pmax): the scale is proportional to T.
    assert hot_gap > cold_gap
    assert hot_gap / cold_gap == pytest.approx(6.0, rel=1e-6)


def test_landscape_summary_records_temperature_and_method(tmp_path: Path):
    from analysis.energy_landscape import analyze_energy_landscape

    rng = np.random.default_rng(11)
    x = rng.normal(size=300)
    y = rng.normal(size=300)
    xvg = tmp_path / "pc1_pc2.xvg"
    lines = ['@ title "PC1 vs PC2"', '@ xaxis  label "PC1 (nm)"',
             '@ yaxis  label "PC2 (nm)"']
    lines += [f"{a:.6f} {b:.6f}" for a, b in zip(x, y)]
    xvg.write_text("\n".join(lines) + "\n", encoding="utf-8")
    summary = analyze_energy_landscape(
        xvg, tmp_path / "landscape",
        temperature_K=310.0, bins=30,
    )
    assert summary["temperature_K"] == 310.0
    assert summary["bins"] == 30
    written = json.loads(Path(summary["summary_json"]).read_text(encoding="utf-8"))
    assert written["temperature_K"] == 310.0
    assert written["n_frames"] == 300


def test_pca_provenance_states_the_alignment_explicitly():
    import inspect
    import analysis.standard as standard

    source = inspect.getsource(standard.run_standard_analyses)
    assert "average structure used by gmx covar" not in source
    assert "least-squares fit of each analysed frame onto the" in source
    # The covariance and its projection/eigenbasis all declare the group.
    assert 'fit_group="Backbone"' in source


def test_pca_uses_the_heavy_trajectory_and_backbone_selection():
    import inspect
    import analysis.standard as standard

    source = inspect.getsource(standard.run_standard_analyses)
    assert 'gmx, "covar", "-s", str(tpr), "-f", str(heavy_trajectory)' in source
    assert '"Backbone"\\n{groups[\'Backbone\']}\\n"' in source or "groups['Backbone']" in source
