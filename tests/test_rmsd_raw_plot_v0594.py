"""Raw-only RMSD presentation regressions for AutoGMX 0.5.94."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from analysis import ensemble, plotting
from analysis.standalone import export_xvg_to_csv


def _xvg(
    path: Path,
    values: list[float],
    *,
    title: str = "Backbone RMSD",
    ylabel: str = "RMSD (nm)",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'@ title "{title}"\n'
        '@ xaxis  label "Time (ps)"\n'
        f'@ yaxis  label "{ylabel}"\n'
        '@ s0 legend "Backbone"\n'
        + "\n".join(
            f"{index * 1000} {value:.8f}"
            for index, value in enumerate(values)
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def _capture_saves(
    monkeypatch: pytest.MonkeyPatch,
    module: object,
) -> list[tuple[Path, object]]:
    captured: list[tuple[Path, object]] = []
    original = getattr(module, "_save_figure")

    def capture(fig: object, output_base: Path) -> list[Path]:
        captured.append((Path(output_base), fig.axes[0]))
        return original(fig, output_base)

    monkeypatch.setattr(module, "_save_figure", capture)
    return captured


def test_single_rmsd_plot_is_raw_only_with_exact_labels(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    values = [0.1 + index * 0.001 for index in range(60)]
    source = _xvg(
        tmp_path / "analysis" / "rmsd" / "receptor_backbone.xvg",
        values,
    )
    captured = _capture_saves(monkeypatch, plotting)

    outputs = plotting.plot_xvg(source, tmp_path / "figures" / "rmsd")

    ax = captured[0][1]
    assert ax.get_title() == "RMSD"
    assert ax.get_xlabel() == "Time (ns)"
    assert ax.get_ylabel() == "RMSD (nm)"
    assert len(ax.lines) == 1
    assert list(ax.lines[0].get_ydata()) == pytest.approx(values)
    assert list(ax.lines[0].get_xdata()) == pytest.approx(list(range(60)))
    assert [text.get_text() for text in ax.get_legend().get_texts()] == [
        "RMSD (nm)"
    ]
    assert ax.get_legend()._loc == 2  # Matplotlib's upper-left location code.
    assert len(ax.texts) == 0
    assert {path.suffix for path in outputs} == {".png", ".svg", ".pdf", ".tiff"}
    assert all(path.is_file() and path.stat().st_size > 0 for path in outputs)
    assert (tmp_path / "figures" / "rmsd.analysis.json").is_file()
    assert (tmp_path / "figures" / "rmsd.analysis.md").is_file()


def test_rmsd_csv_keeps_source_numbers(tmp_path: Path) -> None:
    values = [0.11, 0.22, 0.33]
    source = _xvg(
        tmp_path / "analysis" / "rmsd" / "receptor_backbone.xvg",
        values,
    )

    csv_path = export_xvg_to_csv(source, tmp_path / "data" / "rmsd.csv")

    assert csv_path is not None
    with csv_path.open(encoding="utf-8") as handle:
        rows = list(csv.reader(handle))
    assert [float(row[1]) for row in rows[1:]] == pytest.approx(values)


def test_non_rmsd_plot_keeps_existing_statistics_layers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _xvg(
        tmp_path / "analysis" / "gyration" / "receptor.xvg",
        [0.1 + index * 0.001 for index in range(60)],
        title="Radius of gyration",
        ylabel="Radius of gyration (nm)",
    )
    captured = _capture_saves(monkeypatch, plotting)

    plotting.plot_xvg(source, tmp_path / "figures" / "gyration")

    ax = captured[0][1]
    assert len(ax.lines) == 3
    assert any(text.get_text().startswith("Key result") for text in ax.texts)


def test_three_replica_rmsd_keeps_three_raw_curves_and_exact_labels(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    roots: dict[int, Path] = {}
    for replica in (1, 2, 3):
        root = tmp_path / f"replica_{replica:03d}"
        roots[replica] = root
        _xvg(
            root / "rmsd" / "receptor_backbone.xvg",
            [0.1 * replica, 0.2 * replica],
        )
        _xvg(
            root / "rmsf" / "receptor_residue.xvg",
            [0.1 * replica, 0.2 * replica],
            title="Receptor RMSF",
            ylabel="RMSF (nm)",
        )
    captured = _capture_saves(monkeypatch, ensemble)

    result = ensemble.write_raw_rmsd_rmsf(roots, tmp_path / "plots")

    ax = next(ax for base, ax in captured if base.name == "rmsd_replicas_raw")
    assert ax.get_title() == "RMSD"
    assert ax.get_xlabel() == "Time (ns)"
    assert ax.get_ylabel() == "RMSD (nm)"
    assert len(ax.lines) == 3
    assert [line.get_label() for line in ax.lines] == [
        "Replica 1", "Replica 2", "Replica 3",
    ]
    assert list(ax.lines[0].get_xdata()) == pytest.approx([0.0, 1.0])
    assert list(ax.lines[0].get_ydata()) == pytest.approx([0.1, 0.2])
    assert ax.get_legend()._loc == 2  # Matplotlib's upper-left location code.
    assert all(
        Path(result["rmsd"][kind]).is_file()
        for kind in (
            "png", "svg", "pdf", "tiff", "csv",
            "analysis_json", "analysis_markdown",
        )
    )
