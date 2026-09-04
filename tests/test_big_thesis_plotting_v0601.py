import json
import subprocess
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path

import numpy as np
import pytest

from analysis.big_thesis_plotting import (
    BIG_THESIS_COLORS,
    BigThesisPlotRequest,
    RenderPointRecord,
    big_thesis_style,
    render_selected_residue_big_thesis,
    render_standard_big_thesis,
    select_render_points,
    unit_variants,
)
from selected_residue_v0601_helpers import write_selected_residue_csvs
from workflow.errors import ValidationError, WorkflowCancelled


def make_big_request(tmp_path: Path, **changes) -> BigThesisPlotRequest:
    values = dict(
        output_dir=tmp_path / "analysis_standalone",
        standard_root=tmp_path / "analysis_standalone" / "analysis",
        selected_residue_root=(
            tmp_path / "analysis_standalone" / "selected_residues"
        ),
        plot_standard_rmsd=True,
    )
    values.update(changes)
    return BigThesisPlotRequest(**values)


def write_xvg(
    path: Path,
    *,
    title: str,
    xlabel: str,
    ylabel: str,
    rows: list[tuple[float, ...]],
    legends: tuple[str, ...] = (),
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f'@ title "{title}"',
        f'@ xaxis  label "{xlabel}"',
        f'@ yaxis  label "{ylabel}"',
        *[f'@ s{index} legend "{value}"' for index, value in enumerate(legends)],
        *[" ".join(str(value) for value in row) for row in rows],
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_request_defaults_to_angstrom_and_freezes_normalized_paths(tmp_path):
    request = make_big_request(tmp_path)

    assert request.unit_mode == "angstrom"
    assert request.max_render_points == 100_000
    assert request.output_dir == (
        tmp_path / "analysis_standalone"
    ).resolve(strict=False)
    assert request.standard_root == (
        tmp_path / "analysis_standalone" / "analysis"
    ).resolve(strict=False)
    assert request.selected_residue_root == (
        tmp_path / "analysis_standalone" / "selected_residues"
    ).resolve(strict=False)
    with pytest.raises(FrozenInstanceError):
        request.unit_mode = "nm"


def test_unit_variants_are_exact_and_reject_unknown_mode():
    assert unit_variants("angstrom") == ("angstrom",)
    assert unit_variants("nm") == ("nm",)
    assert unit_variants("both") == ("angstrom", "nm")
    with pytest.raises(ValidationError, match="单位"):
        unit_variants("dual")


def test_request_requires_one_metric_and_valid_unit(tmp_path):
    with pytest.raises(ValidationError, match="至少选择一种大论文"):
        make_big_request(tmp_path, plot_standard_rmsd=False)
    with pytest.raises(ValidationError, match="单位"):
        make_big_request(tmp_path, unit_mode="dual")
    with pytest.raises(ValidationError, match="最大绘图点数"):
        make_big_request(tmp_path, max_render_points=1)


def test_request_requires_the_source_root_for_each_metric_family(tmp_path):
    with pytest.raises(ValidationError, match="输出目录"):
        make_big_request(tmp_path, output_dir=None)
    with pytest.raises(ValidationError, match="标准分析数值目录"):
        make_big_request(tmp_path, standard_root=None)
    with pytest.raises(ValidationError, match="残基结果目录"):
        make_big_request(
            tmp_path,
            plot_standard_rmsd=False,
            plot_selected_rmsd=True,
            selected_residue_root=None,
        )


def test_all_finite_points_are_kept_without_smoothing():
    x = np.arange(10, dtype=float)
    y = np.asarray([0, 4, 1, 7, 2, 9, 3, 8, 2, 6], dtype=float)

    selected_x, selected_y, record = select_render_points(x, y, 100_000)

    np.testing.assert_array_equal(selected_x, x)
    np.testing.assert_array_equal(selected_y, y)
    assert record == RenderPointRecord(10, 10, "all_points")


def test_nonfinite_coordinate_pairs_are_discarded_before_counting():
    x = np.asarray([0.0, 1.0, np.nan, 3.0, 4.0])
    y = np.asarray([2.0, np.inf, 6.0, 8.0, 10.0])

    selected_x, selected_y, record = select_render_points(x, y, 100_000)

    np.testing.assert_array_equal(selected_x, [0.0, 3.0, 4.0])
    np.testing.assert_array_equal(selected_y, [2.0, 8.0, 10.0])
    assert record == RenderPointRecord(3, 3, "all_points")


def test_over_limit_selection_keeps_endpoints_and_real_extrema():
    x = np.arange(1000, dtype=float)
    y = np.sin(x / 7.0)
    y[221] = 12.0
    y[722] = -11.0

    selected_x, selected_y, record = select_render_points(x, y, 40)

    assert len(selected_x) <= 40
    assert selected_x[0] == 0.0 and selected_x[-1] == 999.0
    assert 12.0 in selected_y and -11.0 in selected_y
    assert set(selected_y) <= set(y)
    assert np.all(np.diff(selected_x) > 0)
    assert record == RenderPointRecord(1000, len(selected_x), "minmax_envelope")


def test_invalid_curve_data_is_rejected():
    with pytest.raises(ValidationError, match="一维数组"):
        select_render_points([[0.0, 1.0]], [[2.0, 3.0]], 100_000)
    with pytest.raises(ValidationError, match="长度不一致"):
        select_render_points([0.0], [1.0, 2.0], 100_000)
    with pytest.raises(ValidationError, match="没有有限数据点"):
        select_render_points([np.nan], [np.inf], 100_000)


def test_style_context_is_serif_and_does_not_leak():
    import matplotlib as mpl

    owned_keys = (
        "font.family",
        "font.serif",
        "font.weight",
        "axes.labelweight",
        "axes.titleweight",
        "axes.edgecolor",
        "axes.linewidth",
        "axes.spines.left",
        "axes.spines.right",
        "axes.spines.top",
        "axes.spines.bottom",
        "axes.grid",
        "legend.frameon",
        "figure.facecolor",
        "axes.facecolor",
        "svg.fonttype",
        "pdf.fonttype",
    )

    def owned_values():
        return {key: mpl.rcParams[key] for key in owned_keys}

    before = owned_values()
    polluted_style = {
        "axes.edgecolor": "magenta",
        "axes.spines.left": False,
        "axes.spines.bottom": False,
    }
    with mpl.rc_context(polluted_style):
        polluted = owned_values()
        with big_thesis_style():
            assert mpl.rcParams["font.family"] == ["serif"]
            assert mpl.rcParams["axes.grid"] is False
            assert mpl.rcParams["axes.edgecolor"] == "black"
            assert mpl.rcParams["axes.linewidth"] == 1.6
            for side in ("left", "right", "top", "bottom"):
                assert mpl.rcParams[f"axes.spines.{side}"] is True
        assert owned_values() == polluted
    assert owned_values() == before


def test_missing_times_font_falls_back_with_warning(monkeypatch):
    from matplotlib import font_manager

    def available(family, *, fallback_to_default=False):
        if family in {"Times New Roman", "Times"}:
            raise ValueError(family)
        return font_manager.FontProperties(family=family)

    monkeypatch.setattr(font_manager, "findfont", available)
    warnings = []
    with big_thesis_style(warnings):
        pass
    assert any("DejaVu Serif" in value for value in warnings)


def test_missing_times_new_roman_warns_when_falling_back_to_times(monkeypatch):
    from matplotlib import font_manager

    def available(family, *, fallback_to_default=False):
        if family == "Times New Roman":
            raise ValueError(family)
        return font_manager.FontProperties(family=family)

    monkeypatch.setattr(font_manager, "findfont", available)
    warnings = []
    with big_thesis_style(warnings):
        pass
    assert any("Times" in value for value in warnings)


def test_fresh_import_does_not_load_pyplot_or_qtagg_backend():
    project_root = Path(__file__).resolve().parents[1]
    code = (
        "import sys; "
        "import analysis.big_thesis_plotting; "
        "forbidden = {'matplotlib.pyplot', "
        "'matplotlib.backends.backend_qtagg'}; "
        "loaded = sorted(forbidden.intersection(sys.modules)); "
        "assert not loaded, loaded"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=project_root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def test_standard_renderer_discovers_requested_metric_and_saves_all_formats(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(
        "analysis.plotting._moving_average",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("大论文图不得调用平滑函数")
        ),
    )
    source = write_xvg(
        tmp_path / "analysis" / "rmsd" / "receptor_backbone.xvg",
        title="Backbone RMSD",
        xlabel="Time (ps)",
        ylabel="RMSD (nm)",
        rows=[(0.0, 0.10), (1000.0, 0.12), (2000.0, 0.09)],
        legends=("Backbone",),
    )
    write_xvg(
        tmp_path / "analysis" / "rmsf" / "must_not_render.xvg",
        title="Residue RMSF",
        xlabel="Residue",
        ylabel="RMSF (nm)",
        rows=[(8.0, 0.02), (12.0, 0.04)],
    )
    request = make_big_request(tmp_path, standard_root=tmp_path / "analysis")

    paths, records = render_standard_big_thesis(
        request, warnings=[], failed_outputs=[], cancelled=None
    )

    assert {path.suffix for path in paths} == {".png", ".tiff", ".pdf", ".svg"}
    assert all(path.is_file() for path in paths)
    assert all(
        "/standard/rmsd/angstrom/" in path.as_posix() for path in paths
    )
    assert len(records) == 1
    assert records[0] == {
        "source": str(source.resolve(strict=False)),
        "metric": "rmsd",
        "unit": "angstrom",
        "series_index": 0,
        "series_name": "Backbone",
        "x_label": "Time (ns)",
        "y_label": "RMSD (Å)",
            "source_point_count": 3,
            "rendered_point_count": 3,
            "sampling_method": "all_points",
            "segment_count": 1,
        }


def test_explicit_standard_sources_exclude_stale_xvg(monkeypatch, tmp_path):
    from matplotlib.figure import Figure

    current = write_xvg(
        tmp_path / "analysis" / "rmsd" / "current.xvg",
        title="Current RMSD",
        xlabel="Time (ps)",
        ylabel="RMSD (nm)",
        rows=[(0.0, 0.1), (1000.0, 0.2)],
    )
    stale = write_xvg(
        tmp_path / "analysis" / "rmsd" / "stale.xvg",
        title="Stale RMSD",
        xlabel="Time (ps)",
        ylabel="RMSD (nm)",
        rows=[(0.0, 9.1), (1000.0, 9.2)],
    )

    def lightweight_save(_self, filename, *_args, **_kwargs):
        Path(filename).write_bytes(b"test")

    monkeypatch.setattr(Figure, "savefig", lightweight_save)
    request = make_big_request(tmp_path, standard_root=tmp_path / "analysis")
    paths, records = render_standard_big_thesis(
        request,
        standard_sources={"rmsd": (current,), "rmsf": ()},
        warnings=[],
        failed_outputs=[],
        cancelled=None,
    )

    assert len(paths) == 4
    assert all(path.stem == "current" for path in paths)
    assert {record["source"] for record in records} == {
        str(current.resolve(strict=False))
    }
    assert stale.is_file()
    assert not any("stale" in path.name for path in paths)


def test_standard_renderer_uses_real_axes_exact_units_and_scientific_style(
    monkeypatch, tmp_path
):
    from matplotlib.figure import Figure

    rmsd = write_xvg(
        tmp_path / "analysis" / "rmsd" / "multi.xvg",
        title="Complex RMSD",
        xlabel="Time (ps)",
        ylabel="RMSD (nm)",
        rows=[
            (0.0, 0.10, 0.20),
            (1250.0, 0.13, 0.18),
            (2500.0, 0.09, 0.24),
        ],
        legends=("Protein", "Ligand"),
    )
    rmsf = write_xvg(
        tmp_path / "analysis" / "rmsf" / "residue.xvg",
        title="Residue RMSF",
        xlabel="Atom position",
        ylabel="RMSF (nm)",
        rows=[(8.0, 0.02), (13.0, 0.04), (21.0, 0.03)],
        legends=("Backbone",),
    )
    snapshots = {}

    def inspect_then_save(self, filename, *_args, **_kwargs):
        path = Path(filename)
        if path.suffix != ".png":
            path.write_bytes(b"test")
            return
        axes = self.axes[0]
        snapshots[(path.parent.parent.name, path.parent.name)] = {
            "x": [line.get_xdata().tolist() for line in axes.lines],
            "y": [line.get_ydata().tolist() for line in axes.lines],
            "colors": [line.get_color() for line in axes.lines],
            "widths": [line.get_linewidth() for line in axes.lines],
            "xlabel": axes.get_xlabel(),
            "ylabel": axes.get_ylabel(),
            "title": axes.get_title(),
            "grid": any(line.get_visible() for line in axes.get_xgridlines()),
            "spines": [
                (spine.get_visible(), spine.get_edgecolor(), spine.get_linewidth())
                for spine in axes.spines.values()
            ],
            "facecolor": axes.get_facecolor(),
            "legend": [text.get_text() for text in axes.get_legend().get_texts()]
            if axes.get_legend() is not None
            else None,
        }
        path.write_bytes(b"test")

    monkeypatch.setattr(Figure, "savefig", inspect_then_save)
    request = make_big_request(
        tmp_path,
        standard_root=tmp_path / "analysis",
        plot_standard_rmsf=True,
        unit_mode="both",
    )
    paths, records = render_standard_big_thesis(
        request,
        standard_sources={"rmsd": (rmsd,), "rmsf": (rmsf,)},
        warnings=[],
        failed_outputs=[],
        cancelled=None,
    )

    assert len(paths) == 16
    angstrom_rmsd = snapshots[("rmsd", "angstrom")]
    nm_rmsd = snapshots[("rmsd", "nm")]
    angstrom_rmsf = snapshots[("rmsf", "angstrom")]
    assert angstrom_rmsd["x"] == [[0.0, 1.25, 2.5], [0.0, 1.25, 2.5]]
    np.testing.assert_allclose(angstrom_rmsd["y"][0], [1.0, 1.3, 0.9])
    np.testing.assert_allclose(angstrom_rmsd["y"][1], [2.0, 1.8, 2.4])
    np.testing.assert_allclose(nm_rmsd["y"][0], [0.10, 0.13, 0.09])
    assert angstrom_rmsf["x"] == [[8.0, 13.0, 21.0]]
    np.testing.assert_allclose(angstrom_rmsf["y"][0], [0.2, 0.4, 0.3])
    assert angstrom_rmsd["xlabel"] == "Time (ns)"
    assert angstrom_rmsd["ylabel"] == "RMSD (Å)"
    assert angstrom_rmsf["xlabel"] == "Atom index"
    assert angstrom_rmsf["ylabel"] == "RMSF (Å)"
    assert angstrom_rmsd["title"] == "Complex RMSD"
    assert angstrom_rmsd["legend"] == ["Protein", "Ligand"]
    assert angstrom_rmsd["colors"] == list(BIG_THESIS_COLORS[:2])
    assert angstrom_rmsd["widths"] == [0.8, 0.8]
    assert angstrom_rmsd["grid"] is False
    assert angstrom_rmsd["facecolor"] == (1.0, 1.0, 1.0, 1.0)
    assert all(
        visible and color == (0.0, 0.0, 0.0, 1.0) and width == 1.6
        for visible, color, width in angstrom_rmsd["spines"]
    )
    assert len(records) == 6


def test_standard_renderer_splits_nonmonotonic_rmsf_without_losing_points(
    monkeypatch, tmp_path,
):
    from matplotlib.figure import Figure

    source = write_xvg(
        tmp_path / "analysis" / "rmsf" / "legacy_combined.xvg",
        title="Legacy combined-chain RMSF",
        xlabel="Residue",
        ylabel="RMSF (nm)",
        rows=[
            (1.0, 0.10),
            (2.0, 0.20),
            (3.0, 0.30),
            (1.0, 0.40),
            (2.0, 0.50),
        ],
        legends=("Protein",),
    )
    snapshots = []

    def inspect_then_save(self, filename, *_args, **_kwargs):
        path = Path(filename)
        if path.suffix == ".png":
            axes = self.axes[0]
            snapshots.append(
                {
                    "x": [line.get_xdata().tolist() for line in axes.lines],
                    "y": [line.get_ydata().tolist() for line in axes.lines],
                    "labels": [line.get_label() for line in axes.lines],
                }
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"test")

    monkeypatch.setattr(Figure, "savefig", inspect_then_save)
    request = make_big_request(
        tmp_path,
        standard_root=tmp_path / "analysis",
        plot_standard_rmsd=False,
        plot_standard_rmsf=True,
        unit_mode="nm",
    )
    paths, records = render_standard_big_thesis(
        request,
        standard_sources={"rmsf": (source,)},
        warnings=[],
        failed_outputs=[],
        cancelled=None,
    )

    assert paths
    assert snapshots[0]["x"] == [[1.0, 2.0, 3.0], [1.0, 2.0]]
    assert snapshots[0]["y"] == [[0.1, 0.2, 0.3], [0.4, 0.5]]
    assert snapshots[0]["labels"].count("Protein") == 1
    assert records[0]["segment_count"] == 2
    assert records[0]["source_point_count"] == 5
    assert records[0]["rendered_point_count"] == 5


def test_tiff_lzw_failure_falls_back_without_reporting_failure(
    monkeypatch, tmp_path
):
    from matplotlib.figure import Figure

    source = write_xvg(
        tmp_path / "analysis" / "rmsd" / "backbone.xvg",
        title="Backbone RMSD",
        xlabel="Time (ps)",
        ylabel="RMSD (nm)",
        rows=[(0.0, 0.1), (1000.0, 0.2)],
    )
    tiff_calls = []
    png_calls = []

    def compressed_fails(self, filename, *_args, **kwargs):
        path = Path(filename)
        if path.suffix == ".png":
            png_calls.append(dict(kwargs))
        if path.suffix == ".tiff":
            tiff_calls.append(dict(kwargs))
            if kwargs.get("pil_kwargs"):
                raise OSError("LZW unavailable")
        path.write_bytes(b"test")

    monkeypatch.setattr(Figure, "savefig", compressed_fails)
    warnings, failed = [], []
    paths, _records = render_standard_big_thesis(
        make_big_request(tmp_path, standard_root=tmp_path / "analysis"),
        standard_sources={"rmsd": (source,)},
        warnings=warnings,
        failed_outputs=failed,
        cancelled=None,
    )

    assert {path.suffix for path in paths} == {".png", ".tiff", ".pdf", ".svg"}
    assert len(png_calls) == 1 and png_calls[0]["dpi"] == 600
    assert len(tiff_calls) == 2
    assert tiff_calls[0]["dpi"] == 600
    assert tiff_calls[0]["pil_kwargs"] == {"compression": "tiff_lzw"}
    assert tiff_calls[1]["dpi"] == 600
    assert "pil_kwargs" not in tiff_calls[1]
    assert warnings == []
    assert failed == []


def test_all_tiff_saves_failing_keeps_other_formats(monkeypatch, tmp_path):
    from matplotlib.figure import Figure

    source = write_xvg(
        tmp_path / "analysis" / "rmsd" / "backbone.xvg",
        title="Backbone RMSD",
        xlabel="Time (ps)",
        ylabel="RMSD (nm)",
        rows=[(0.0, 0.1), (1000.0, 0.2), (2000.0, 0.15)],
    )

    def fail_tiff(self, filename, *_args, **_kwargs):
        path = Path(filename)
        if path.suffix == ".tiff":
            raise OSError("forced TIFF failure")
        path.write_bytes(b"test")

    monkeypatch.setattr(Figure, "savefig", fail_tiff)
    warnings, failed = [], []
    paths, records = render_standard_big_thesis(
        make_big_request(tmp_path, standard_root=tmp_path / "analysis"),
        standard_sources={"rmsd": (source,)},
        warnings=warnings,
        failed_outputs=failed,
        cancelled=None,
    )

    assert {path.suffix for path in paths} == {".png", ".pdf", ".svg"}
    assert len(failed) == 1
    assert set(failed[0]) == {"path", "error"}
    assert failed[0]["path"].endswith(".tiff")
    assert "forced TIFF failure" in failed[0]["error"]
    assert records[0]["source_point_count"] == 3
    assert records[0]["rendered_point_count"] == 3
    assert records[0]["sampling_method"] == "all_points"
    assert any("保存失败" in warning for warning in warnings)


def test_standard_source_failure_does_not_lose_other_source_successes(
    monkeypatch, tmp_path
):
    from matplotlib.figure import Figure

    missing = tmp_path / "analysis" / "rmsd" / "missing.xvg"
    valid = write_xvg(
        tmp_path / "analysis" / "rmsd" / "valid.xvg",
        title="Valid RMSD",
        xlabel="Time (ps)",
        ylabel="RMSD (nm)",
        rows=[(0.0, 0.1), (1000.0, 0.2)],
    )

    def lightweight_save(_self, filename, *_args, **_kwargs):
        Path(filename).write_bytes(b"test")

    monkeypatch.setattr(Figure, "savefig", lightweight_save)
    failed = []
    paths, records = render_standard_big_thesis(
        make_big_request(tmp_path, standard_root=tmp_path / "analysis"),
        standard_sources={"rmsd": (missing, valid)},
        warnings=[],
        failed_outputs=failed,
        cancelled=None,
    )

    assert len(paths) == 4
    assert len(records) == 1
    assert failed and set(failed[0]) == {"path", "error"}
    assert failed[0]["path"] == str(missing.resolve(strict=False))


def test_cancellation_is_checked_before_source_and_each_format(
    monkeypatch, tmp_path
):
    from matplotlib.figure import Figure

    source = write_xvg(
        tmp_path / "analysis" / "rmsd" / "backbone.xvg",
        title="Backbone RMSD",
        xlabel="Time (ps)",
        ylabel="RMSD (nm)",
        rows=[(0.0, 0.1), (1000.0, 0.2)],
    )
    request = make_big_request(tmp_path, standard_root=tmp_path / "analysis")
    with pytest.raises(WorkflowCancelled):
        render_standard_big_thesis(
            request,
            standard_sources={"rmsd": (source,)},
            warnings=[],
            failed_outputs=[],
            cancelled=lambda: True,
        )

    saved_suffixes = []

    def record_save(_self, filename, *_args, **_kwargs):
        path = Path(filename)
        saved_suffixes.append(path.suffix)
        path.write_bytes(b"test")

    monkeypatch.setattr(Figure, "savefig", record_save)
    checks = 0

    def cancel_before_second_format():
        nonlocal checks
        checks += 1
        return checks == 3

    with pytest.raises(WorkflowCancelled):
        render_standard_big_thesis(
            request,
            standard_sources={"rmsd": (source,)},
            warnings=[],
            failed_outputs=[],
            cancelled=cancel_before_second_format,
        )
    assert saved_suffixes == [".png"]


def test_both_units_continue_after_angstrom_figure_failure(
    monkeypatch, tmp_path
):
    from matplotlib.figure import Figure

    source = write_xvg(
        tmp_path / "analysis" / "rmsd" / "backbone.xvg",
        title="Backbone RMSD",
        xlabel="Time (ps)",
        ylabel="RMSD (nm)",
        rows=[(0.0, 0.1), (1000.0, 0.2), (2000.0, 0.15)],
    )
    original_subplots = Figure.subplots
    subplot_calls = 0

    def fail_first_figure(self, *args, **kwargs):
        nonlocal subplot_calls
        subplot_calls += 1
        if subplot_calls == 1:
            raise RuntimeError("forced angstrom figure failure")
        return original_subplots(self, *args, **kwargs)

    def lightweight_save(_self, filename, *_args, **_kwargs):
        Path(filename).write_bytes(b"test")

    monkeypatch.setattr(Figure, "subplots", fail_first_figure)
    monkeypatch.setattr(Figure, "savefig", lightweight_save)
    warnings, failed = [], []
    paths, records = render_standard_big_thesis(
        make_big_request(
            tmp_path,
            standard_root=tmp_path / "analysis",
            unit_mode="both",
        ),
        standard_sources={"rmsd": (source,)},
        warnings=warnings,
        failed_outputs=failed,
        cancelled=None,
    )

    assert len(paths) == 4
    assert {path.suffix for path in paths} == {".png", ".tiff", ".pdf", ".svg"}
    assert all(path.parent.name == "nm" for path in paths)
    assert len(records) == 1 and records[0]["unit"] == "nm"
    assert len(failed) == 1 and set(failed[0]) == {"path", "error"}
    assert Path(failed[0]["path"]).parent.name == "angstrom"
    assert Path(failed[0]["path"]).name == "backbone"
    assert "forced angstrom figure failure" in failed[0]["error"]
    assert any("angstrom" in warning for warning in warnings)
    assert subplot_calls == 2


def test_standard_rmsf_residue_axis_is_normalized_to_residue(
    monkeypatch, tmp_path
):
    from matplotlib.figure import Figure

    source = write_xvg(
        tmp_path / "analysis" / "rmsf" / "protein.xvg",
        title="Protein RMSF",
        xlabel="Residue index",
        ylabel="RMSF (nm)",
        rows=[(7.0, 0.02), (19.0, 0.04)],
    )

    def lightweight_save(_self, filename, *_args, **_kwargs):
        Path(filename).write_bytes(b"test")

    monkeypatch.setattr(Figure, "savefig", lightweight_save)
    paths, records = render_standard_big_thesis(
        make_big_request(
            tmp_path,
            standard_root=tmp_path / "analysis",
            plot_standard_rmsd=False,
            plot_standard_rmsf=True,
        ),
        standard_sources={"rmsf": (source,)},
        warnings=[],
        failed_outputs=[],
        cancelled=None,
    )

    assert len(paths) == 4
    assert len(records) == 1
    assert records[0]["x_label"] == "Residue"


def test_same_stem_in_different_metric_subdirectories_has_distinct_outputs(
    monkeypatch, tmp_path
):
    from matplotlib.figure import Figure

    first = write_xvg(
        tmp_path / "analysis" / "rmsd" / "protein" / "backbone.xvg",
        title="Protein Backbone RMSD",
        xlabel="Time (ps)",
        ylabel="RMSD (nm)",
        rows=[(0.0, 0.10), (1000.0, 0.12)],
    )
    second = write_xvg(
        tmp_path / "analysis" / "rmsd" / "complex" / "backbone.xvg",
        title="Complex Backbone RMSD",
        xlabel="Time (ps)",
        ylabel="RMSD (nm)",
        rows=[(0.0, 0.20), (1000.0, 0.24)],
    )

    def lightweight_save(_self, filename, *_args, **_kwargs):
        Path(filename).write_bytes(b"test")

    monkeypatch.setattr(Figure, "savefig", lightweight_save)
    request = make_big_request(tmp_path, standard_root=tmp_path / "analysis")
    paths, records = render_standard_big_thesis(
        request,
        standard_sources={"rmsd": (first, second)},
        warnings=[],
        failed_outputs=[],
        cancelled=None,
    )

    assert len(paths) == 8
    assert all(path.is_file() for path in paths)
    output_bases = {path.with_suffix("") for path in paths}
    assert len(output_bases) == 2
    assert {base.parent.name for base in output_bases} == {"protein", "complex"}
    thesis_root = (request.output_dir / "big_thesis_plots").resolve(strict=False)
    assert all(path.resolve(strict=False).is_relative_to(thesis_root) for path in paths)
    assert {record["source"] for record in records} == {
        str(first.resolve(strict=False)),
        str(second.resolve(strict=False)),
    }


def test_dotted_stems_in_same_directory_keep_full_distinct_basenames(
    monkeypatch, tmp_path
):
    from matplotlib.figure import Figure

    metric_root = tmp_path / "analysis" / "rmsd"
    first = write_xvg(
        metric_root / "foo.a.xvg",
        title="First RMSD",
        xlabel="Time (ps)",
        ylabel="RMSD (nm)",
        rows=[(0.0, 0.10), (1000.0, 0.12)],
    )
    second = write_xvg(
        metric_root / "foo.b.xvg",
        title="Second RMSD",
        xlabel="Time (ps)",
        ylabel="RMSD (nm)",
        rows=[(0.0, 0.20), (1000.0, 0.24)],
    )

    def lightweight_save(_self, filename, *_args, **_kwargs):
        Path(filename).write_bytes(b"test")

    monkeypatch.setattr(Figure, "savefig", lightweight_save)
    request = make_big_request(tmp_path, standard_root=tmp_path / "analysis")
    paths, _records = render_standard_big_thesis(
        request,
        standard_sources={"rmsd": (first, second)},
        warnings=[],
        failed_outputs=[],
        cancelled=None,
    )

    assert len(paths) == 8
    assert all(path.is_file() for path in paths)
    names = {path.name for path in paths}
    assert "foo.a.png" in names
    assert "foo.b.png" in names
    assert len({path.with_suffix("") for path in paths}) == 2


def _lightweight_save(_self, filename, *_args, **_kwargs):
    path = Path(filename)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"test")


def test_selected_rmsd_renders_manifest_order_combined_and_each_residue(
    monkeypatch,
    tmp_path,
):
    from matplotlib.figure import Figure

    monkeypatch.setattr(Figure, "savefig", _lightweight_save)
    selected_root = write_selected_residue_csvs(tmp_path)
    request = make_big_request(
        tmp_path,
        plot_standard_rmsd=False,
        plot_selected_rmsd=True,
        selected_residue_root=selected_root,
    )

    paths, records = render_selected_residue_big_thesis(
        request,
        warnings=[],
        failed_outputs=[],
        cancelled=None,
    )

    pngs = [
        path.relative_to(request.output_dir).as_posix()
        for path in paths
        if path.suffix == ".png"
    ]
    assert pngs == [
        "big_thesis_plots/selected_residues/rmsd/angstrom/combined/rmsd.png",
        "big_thesis_plots/selected_residues/rmsd/angstrom/by_residue/residue_10/rmsd.png",
        "big_thesis_plots/selected_residues/rmsd/angstrom/by_residue/residue_210/rmsd.png",
    ]
    combined = [record for record in records if record["scope"] == "combined"]
    per_residue = [record for record in records if record["scope"] == "residue"]
    assert [record["residue_key"] for record in combined] == [
        "residue:10",
        "residue:210",
    ]
    assert [record["residue_key"] for record in per_residue] == [
        "residue:10",
        "residue:210",
    ]
    assert all("residue_stale" not in value for value in pngs)
    assert len(paths) == 12


def test_selected_rmsf_uses_only_atom_rows_real_indices_and_exact_units(
    monkeypatch,
    tmp_path,
):
    from matplotlib.axes import Axes
    from matplotlib.figure import Figure

    selected_root = write_selected_residue_csvs(tmp_path)
    csv_path = selected_root / "data" / "selected_residue_rmsf.csv"
    before = csv_path.read_bytes()
    plotted: list[tuple[np.ndarray, np.ndarray]] = []
    original_plot = Axes.plot

    def capture(self, x, y, *args, **kwargs):
        plotted.append((np.asarray(x).copy(), np.asarray(y).copy()))
        return original_plot(self, x, y, *args, **kwargs)

    monkeypatch.setattr(Axes, "plot", capture)
    monkeypatch.setattr(Figure, "savefig", _lightweight_save)
    request = make_big_request(
        tmp_path,
        plot_standard_rmsd=False,
        plot_selected_rmsf=True,
        selected_residue_root=selected_root,
        unit_mode="both",
    )

    paths, records = render_selected_residue_big_thesis(
        request,
        warnings=[],
        failed_outputs=[],
        cancelled=None,
    )

    relatives = {path.relative_to(request.output_dir).as_posix() for path in paths}
    assert any("/rmsf/nm/" in f"/{value}" for value in relatives)
    assert any("/rmsf/angstrom/" in f"/{value}" for value in relatives)
    assert any(np.array_equal(x, np.asarray([4.0, 8.0])) for x, _y in plotted)
    assert any(np.array_equal(x, np.asarray([104.0, 108.0])) for x, _y in plotted)
    assert any(np.allclose(y, np.asarray([0.02, 0.04])) for _x, y in plotted)
    assert any(np.allclose(y, np.asarray([0.2, 0.4])) for _x, y in plotted)
    assert not any(np.any(np.isclose(y, 0.03)) for _x, y in plotted)
    assert not any(np.any(np.isclose(y, 0.3)) for _x, y in plotted)
    assert {record["x_label"] for record in records} == {"Atom index"}
    assert csv_path.read_bytes() == before
    assert len(paths) == 24


@pytest.mark.parametrize(
    ("manifest_change", "message"),
    [
        ({"schema_version": 999}, "schema_version 不兼容"),
        ({"analysis_revision": 999}, "analysis_revision 不兼容"),
        ({"status": "running"}, "可复用"),
        ({"requested_metrics": ["rmsf"]}, "没有请求 RMSD"),
        ({"successful_metrics": ["rmsf"]}, "没有成功的 RMSD"),
        (
            {"selected_keys": ["residue:10", "residue:missing"]},
            "residue:missing",
        ),
        ({"selected_keys": ["residue:10", "residue:10"]}, "唯一残基键"),
    ],
)
def test_selected_manifest_contract_failures_are_recorded_per_family(
    monkeypatch,
    tmp_path,
    manifest_change,
    message,
):
    from matplotlib.figure import Figure

    monkeypatch.setattr(Figure, "savefig", _lightweight_save)
    selected_root = write_selected_residue_csvs(tmp_path)
    manifest_path = selected_root / "selection_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.update(manifest_change)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    warnings: list[str] = []
    failed: list[dict[str, str]] = []

    paths, records = render_selected_residue_big_thesis(
        make_big_request(
            tmp_path,
            plot_standard_rmsd=False,
            plot_selected_rmsd=True,
            selected_residue_root=selected_root,
        ),
        warnings=warnings,
        failed_outputs=failed,
        cancelled=None,
    )

    assert paths == [] and records == []
    assert len(failed) == 1 and message in failed[0]["error"]
    assert warnings and message in warnings[0]


def test_missing_manifest_and_missing_required_csv_column_fail_safely(
    tmp_path,
):
    selected_root = write_selected_residue_csvs(tmp_path)
    manifest_path = selected_root / "selection_manifest.json"
    manifest_path.unlink()
    failed: list[dict[str, str]] = []
    paths, _ = render_selected_residue_big_thesis(
        make_big_request(
            tmp_path,
            plot_standard_rmsd=False,
            plot_selected_rmsd=True,
            selected_residue_root=selected_root,
        ),
        warnings=[],
        failed_outputs=failed,
    )
    assert paths == [] and "清单不可读" in failed[0]["error"]

    selected_root = write_selected_residue_csvs(tmp_path)
    source = selected_root / "data" / "selected_residue_timeseries.csv"
    source.write_text(
        source.read_text(encoding="utf-8").replace("time_ns,", "", 1),
        encoding="utf-8",
    )
    failed = []
    paths, _ = render_selected_residue_big_thesis(
        make_big_request(
            tmp_path,
            plot_standard_rmsd=False,
            plot_selected_rmsd=True,
            selected_residue_root=selected_root,
        ),
        warnings=[],
        failed_outputs=failed,
    )
    assert paths == [] and "time_ns" in failed[0]["error"]


def test_selected_identity_mismatch_fails_without_rendering(monkeypatch, tmp_path):
    from matplotlib.figure import Figure

    monkeypatch.setattr(Figure, "savefig", _lightweight_save)
    selected_root = write_selected_residue_csvs(tmp_path)
    source = selected_root / "data" / "selected_residue_timeseries.csv"
    text = source.read_text(encoding="utf-8")
    source.write_text(text.replace("residue:10,A,SER,10,0.13", "residue:10,X,SER,10,0.13", 1), encoding="utf-8")
    failed: list[dict[str, str]] = []
    paths, _ = render_selected_residue_big_thesis(
        make_big_request(
            tmp_path,
            plot_standard_rmsd=False,
            plot_selected_rmsd=True,
            selected_residue_root=selected_root,
        ),
        warnings=[],
        failed_outputs=failed,
    )
    assert paths == []
    assert "身份列不一致" in failed[0]["error"]


def test_selected_residue_keys_cannot_escape_output_root(monkeypatch, tmp_path):
    from matplotlib.figure import Figure

    monkeypatch.setattr(Figure, "savefig", _lightweight_save)
    selected_root = write_selected_residue_csvs(tmp_path)
    manifest_path = selected_root / "selection_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["selected_keys"][0] = "../residue:10"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    for filename in (
        "selected_residue_timeseries.csv",
        "selected_residue_rmsf.csv",
    ):
        path = selected_root / "data" / filename
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                "residue:10", "../residue:10"
            ),
            encoding="utf-8",
        )
    request = make_big_request(
        tmp_path,
        plot_standard_rmsd=False,
        plot_selected_rmsd=True,
        selected_residue_root=selected_root,
    )

    paths, _ = render_selected_residue_big_thesis(
        request,
        warnings=[],
        failed_outputs=[],
    )

    thesis_root = (request.output_dir / "big_thesis_plots").resolve(strict=False)
    assert paths
    assert all(path.resolve(strict=False).is_relative_to(thesis_root) for path in paths)
    assert all(".." not in path.relative_to(thesis_root).parts for path in paths)
    assert any("by_residue/residue_10/rmsd.png" in path.as_posix() for path in paths)


def test_selected_metric_and_unit_failures_do_not_lose_other_successes(
    monkeypatch,
    tmp_path,
):
    import analysis.big_thesis_plotting as plotting_module
    from matplotlib.figure import Figure

    monkeypatch.setattr(Figure, "savefig", _lightweight_save)
    selected_root = write_selected_residue_csvs(tmp_path)
    rmsd_source = selected_root / "data" / "selected_residue_timeseries.csv"
    rmsd_source.write_text("bad_header\nvalue\n", encoding="utf-8")
    original = plotting_module._render_selected_output

    def fail_angstrom(*args, **kwargs):
        if kwargs["unit"] == "angstrom":
            raise RuntimeError("forced angstrom failure")
        return original(*args, **kwargs)

    monkeypatch.setattr(plotting_module, "_render_selected_output", fail_angstrom)
    warnings: list[str] = []
    failed: list[dict[str, str]] = []
    paths, records = render_selected_residue_big_thesis(
        make_big_request(
            tmp_path,
            plot_standard_rmsd=False,
            plot_selected_rmsd=True,
            plot_selected_rmsf=True,
            selected_residue_root=selected_root,
            unit_mode="both",
        ),
        warnings=warnings,
        failed_outputs=failed,
    )

    assert paths and all("/rmsf/nm/" in path.as_posix() for path in paths)
    assert records and {record["metric"] for record in records} == {"rmsf"}
    assert any("缺少列" in item["error"] for item in failed)
    assert sum("forced angstrom failure" in item["error"] for item in failed) == 3
    assert any("RMSD" in warning for warning in warnings)


def test_selected_reusable_partial_numeric_status_and_cancellation(
    monkeypatch,
    tmp_path,
):
    from matplotlib.figure import Figure

    monkeypatch.setattr(Figure, "savefig", _lightweight_save)
    selected_root = write_selected_residue_csvs(tmp_path)
    manifest_path = selected_root / "selection_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["status"] = "numeric_complete_plots_partial"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    request = make_big_request(
        tmp_path,
        plot_standard_rmsd=False,
        plot_selected_rmsd=True,
        selected_residue_root=selected_root,
    )
    paths, _ = render_selected_residue_big_thesis(
        request,
        warnings=[],
        failed_outputs=[],
    )
    assert paths
    with pytest.raises(WorkflowCancelled):
        render_selected_residue_big_thesis(
            request,
            warnings=[],
            failed_outputs=[],
            cancelled=lambda: True,
        )
