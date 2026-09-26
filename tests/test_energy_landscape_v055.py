"""Free-energy basin analysis: Boltzmann inversion, minima, frames (0.5.5)."""

from __future__ import annotations

import json

import numpy as np

from analysis.energy_landscape import (
    Basin,
    analyze_energy_landscape,
    boltzmann_free_energy,
    build_basins,
    find_minima,
    summarize_basins,
)


def _double_well(seed: int = 0, per_well: int = 1500):
    """Two Gaussian clusters -> a clear two-basin landscape."""
    rng = np.random.default_rng(seed)
    a = rng.normal(loc=(-2.0, -2.0), scale=0.35, size=(per_well, 2))
    b = rng.normal(loc=(2.0, 2.0), scale=0.35, size=(per_well, 2))
    points = np.concatenate([a, b], axis=0)
    return points[:, 0], points[:, 1]


def test_boltzmann_inversion_shifts_min_to_zero_and_masks_empty():
    x, y = _double_well()
    free_energy, xedges, yedges = boltzmann_free_energy(x, y, bins=40, temperature_K=300.0)
    assert free_energy.shape == (40, 40)
    assert xedges.size == 41 and yedges.size == 41
    finite = free_energy[np.isfinite(free_energy)]
    # 相对自由能：最深处为 0，其余非负；未采样 bin 记为 NaN。
    assert np.isclose(finite.min(), 0.0, atol=1e-9)
    assert finite.min() >= -1e-9
    assert np.isnan(free_energy).any()  # empty bins exist between the two wells


def test_find_minima_locates_two_wells():
    x, y = _double_well()
    free_energy, xedges, yedges = boltzmann_free_energy(x, y, bins=50, temperature_K=300.0)
    minima = find_minima(free_energy, xedges, yedges, max_minima=6)
    assert len(minima) >= 2
    # 最深的两个势阱应分别落在 (-2,-2) 与 (2,2) 附近。
    centers = [(cx, cy) for _, _, _, cx, cy in minima[:2]]
    near_neg = any(abs(cx + 2) < 1.0 and abs(cy + 2) < 1.0 for cx, cy in centers)
    near_pos = any(abs(cx - 2) < 1.0 and abs(cy - 2) < 1.0 for cx, cy in centers)
    assert near_neg and near_pos
    assert np.isclose(minima[0][0], 0.0, atol=1e-9)  # deepest basin ΔG == 0


def test_min_separation_suppresses_duplicate_centres():
    x, y = _double_well()
    free_energy, xedges, yedges = boltzmann_free_energy(x, y, bins=50)
    minima = find_minima(free_energy, xedges, yedges, min_separation=10.0, max_minima=6)
    # 间隔阈值大于两阱距离(≈5.66)时，只应保留一个中心。
    assert len(minima) == 1


def test_build_basins_populations_and_representative_frames():
    x, y = _double_well()
    times = np.arange(x.size, dtype=float) * 10.0  # ps
    free_energy, xedges, yedges = boltzmann_free_energy(x, y, bins=50)
    minima = find_minima(free_energy, xedges, yedges, max_minima=4)
    basins = build_basins(x, y, minima, times_ps=times)
    assert basins and all(isinstance(b, Basin) for b in basins)
    assert abs(sum(b.population for b in basins) - 1.0) < 0.02
    for basin in basins:
        assert 0 <= basin.representative_frame < x.size
        assert basin.representative_time_ps is not None
        # ΔG in kcal is the kJ value divided by 4.184.
        assert np.isclose(basin.delta_g_kcal_mol, basin.delta_g_kj_mol / 4.184, atol=1e-3)
    assert basins[0].rank == 1


def test_summarize_basins_text():
    assert "No distinct" in summarize_basins([], ("PC1", "PC2"))
    basin = Basin(1, -2.0, -2.0, 0.0, 0.0, 0.5, 3, 30.0)
    text = summarize_basins([basin], ("PC1", "PC2"))
    assert "geometric FEL basin" in text and "basin 1" in text


def test_analyze_energy_landscape_writes_summary(tmp_path):
    x, y = _double_well()
    xvg = tmp_path / "pc1_pc2.xvg"
    header = '@    title "2D projection"\n@    xaxis  label "PC1"\n@    yaxis  label "PC2"\n'
    body = "".join(f"{i * 10.0:.1f} {xi:.4f} {yi:.4f}\n" for i, (xi, yi) in enumerate(zip(x, y)))
    xvg.write_text(header + body, encoding="utf-8")

    summary = analyze_energy_landscape(
        xvg, tmp_path / "out" / "pc1_pc2_basins", temperature_K=300.0, bins=50,
    )
    assert summary["n_frames"] == x.size
    assert len(summary["basins"]) >= 2
    json_path = tmp_path / "out" / "pc1_pc2_basins.json"
    assert json_path.is_file()
    stored = json.loads(json_path.read_text(encoding="utf-8"))
    assert stored["coordinates"] == ["PC1", "PC2"]
    assert any(str(item).endswith(".npz") for item in summary["outputs"])
