# 大论文 RMSD/RMSF 图实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 新增一个默认关闭、可独立运行的“大论文图”功能，为普通及所选氨基酸 RMSD/RMSF 额外生成高密度论文风格图，同时完全保留原有图片。

**Architecture:** 新建一个不依赖 Qt 的 `analysis.big_thesis_plotting` 模块，统一请求验证、全点/保峰取点、XVG/CSV 数据适配、样式、多格式保存、缓存和清单。主 GUI 只冻结“大论文图”选择并推导普通/所选残基数值依赖；`StandaloneAnalysisWorker` 在普通与残基数值完成后调用独立渲染器并原子合并摘要。

**Tech Stack:** Python 3.10+、PySide6、NumPy、Matplotlib、现有 GROMACS/XVG 管线、pytest/pytest-qt、PowerShell 发布脚本。

## Global Constraints

- 主功能名称固定为“`大论文图`”，GUI 标志固定为 `big_thesis_plots`。
- 主功能和四个子项目启动时全部关闭，且所有预设（包括 `all`）都不得开启主功能。
- 四个子项目固定为普通 RMSD、普通 RMSF、所选氨基酸 RMSD、所选氨基酸 RMSF，可独立组合。
- 单位模式固定为 `angstrom`、`nm`、`both`；默认 `angstrom`。
- 坐标轴和图例固定英文。
- 大论文图只作为额外输出；现有普通/所选残基图片、CSV、数值和缓存语义不得改变。
- 单条曲线不超过 100,000 个有限点时使用全部点，不平滑、不均匀抽稀。
- 超过 100,000 点时只使用保留局部最小/最大值的显示降采样；原始 XVG/CSV 不修改。
- 大论文图固定输出 PNG 600 dpi、TIFF 600 dpi、PDF 和 SVG。
- 固定根目录为 `<analysis_output>/big_thesis_plots`。
- 选择所选氨基酸子项目时仍只处理用户在独立残基列表中选择的 1–50 个残基。
- 原计划 `F:` 盘当前不可用；真实验收可使用用户提供且经兼容性验证的桌面 `md.tpr` 与 `dimer_check.xtc`，但必须如实记录回退。
- 原始 TPR、轨迹、坐标、EDR、CPT、NDX 和既有有效结果不得覆盖或删除。
- 当前目录没有有效 Git 元数据；只有 `.git` 恢复时才执行任务中的 commit，否则记录每个任务的改动文件，不初始化仓库。

---

## File Structure

- Create `analysis/big_thesis_plotting.py`: immutable request, unit handling, raw-point selection, thesis style, XVG/CSV adapters, rendering, cache, manifest and public workflow.
- Create `tests/test_big_thesis_plotting_v0601.py`: core sampling/style/unit/format, standard XVG and selected-residue CSV tests.
- Create `tests/test_big_thesis_workflow_v0601.py`: manifest/cache/partial failure and main worker merge tests.
- Create `tests/test_big_thesis_gui_v0601.py`: default-off controls, preset isolation, validation, dependency derivation and open-directory tests.
- Modify `app/gui/main_window.py`: GUI-only flag/settings, request freezing, dependency union, worker stage, merged summary, status and open button.
- Modify `tests/selected_residue_v0601_helpers.py`: add deterministic selected-residue CSV and big-thesis request builders.
- Modify `tests/test_release_v0601.py`: release identity includes the new flag/module.
- Rebuild `dist/final_v0601/AutoGMX-Source-v0.6.01-final.zip` and SHA-256 after all tests and real-data acceptance.

---

### Task 1: Immutable Request, Units, Raw-Point Selection, and Style Boundary

**Files:**
- Create: `analysis/big_thesis_plotting.py`
- Create: `tests/test_big_thesis_plotting_v0601.py`

**Interfaces:**
- Produces: `BIG_THESIS_SCHEMA_VERSION`, `BIG_THESIS_FORMATS`, `BIG_THESIS_COLORS`, `BigThesisPlotRequest`, `RenderPointRecord`, `select_render_points(x, y, max_points)`, `unit_variants(unit_mode)`, `big_thesis_style(warnings=None)`.
- Consumes later: `BigThesisPlotRequest` is passed unchanged from GUI to the main worker and renderer.

- [ ] **Step 1: Write failing request and unit tests**

```python
from pathlib import Path
import pytest

from analysis.big_thesis_plotting import (
    BigThesisPlotRequest,
    unit_variants,
)
from workflow.errors import ValidationError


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


def test_request_defaults_to_angstrom_and_freezes_paths(tmp_path):
    request = make_big_request(tmp_path)
    assert request.unit_mode == "angstrom"
    assert request.max_render_points == 100_000
    assert request.output_dir.is_absolute()
    assert unit_variants("angstrom") == ("angstrom",)
    assert unit_variants("nm") == ("nm",)
    assert unit_variants("both") == ("angstrom", "nm")


def test_request_requires_one_metric_and_valid_unit(tmp_path):
    with pytest.raises(ValidationError, match="至少选择一种大论文"):
        make_big_request(tmp_path, plot_standard_rmsd=False)
    with pytest.raises(ValidationError, match="单位"):
        make_big_request(tmp_path, unit_mode="dual")
    with pytest.raises(ValidationError, match="最大绘图点数"):
        make_big_request(tmp_path, max_render_points=1)
```

- [ ] **Step 2: Write failing all-point and peak-preserving tests**

```python
import numpy as np

from analysis.big_thesis_plotting import select_render_points


def test_all_finite_points_are_kept_without_smoothing():
    x = np.arange(10, dtype=float)
    y = np.asarray([0, 4, 1, 7, 2, 9, 3, 8, 2, 6], dtype=float)
    selected_x, selected_y, record = select_render_points(x, y, 100_000)
    np.testing.assert_array_equal(selected_x, x)
    np.testing.assert_array_equal(selected_y, y)
    assert record.sampling_method == "all_points"
    assert record.source_point_count == record.rendered_point_count == 10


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
    assert record.sampling_method == "minmax_envelope"


def test_style_context_does_not_leak():
    import matplotlib as mpl

    before = mpl.rcParams.copy()
    with big_thesis_style():
        assert mpl.rcParams["axes.grid"] is False
        assert mpl.rcParams["axes.linewidth"] == 1.6
    assert dict(mpl.rcParams) == dict(before)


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
```

- [ ] **Step 3: Run the new module tests and verify import failures**

Run:

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_big_thesis_plotting_v0601.py -q --basetemp=.pytest-task-big1 -p no:cacheprovider
```

Expected: collection fails because `analysis.big_thesis_plotting` does not exist.

- [ ] **Step 4: Implement the frozen contract and units**

```python
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from workflow.errors import ValidationError


BIG_THESIS_SCHEMA_VERSION = 1
BIG_THESIS_FORMATS = (".png", ".tiff", ".pdf", ".svg")
BIG_THESIS_COLORS = (
    "#111111", "#D62728", "#1F77B4",
    "#2CA02C", "#9467BD", "#FF7F0E",
)


@dataclass(frozen=True)
class BigThesisPlotRequest:
    output_dir: Path
    standard_root: Path | None
    selected_residue_root: Path | None
    plot_standard_rmsd: bool = False
    plot_standard_rmsf: bool = False
    plot_selected_rmsd: bool = False
    plot_selected_rmsf: bool = False
    unit_mode: Literal["angstrom", "nm", "both"] = "angstrom"
    max_render_points: int = 100_000

    def __post_init__(self) -> None:
        for field_name in (
            "output_dir", "standard_root", "selected_residue_root"
        ):
            value = getattr(self, field_name)
            if value is not None:
                object.__setattr__(
                    self,
                    field_name,
                    Path(value).expanduser().resolve(strict=False),
                )
        for field_name in (
            "plot_standard_rmsd", "plot_standard_rmsf",
            "plot_selected_rmsd", "plot_selected_rmsf",
        ):
            object.__setattr__(self, field_name, bool(getattr(self, field_name)))
        if not any(
            (
                self.plot_standard_rmsd,
                self.plot_standard_rmsf,
                self.plot_selected_rmsd,
                self.plot_selected_rmsf,
            )
        ):
            raise ValidationError("请至少选择一种大论文 RMSD/RMSF 图。")
        if (self.plot_standard_rmsd or self.plot_standard_rmsf) and self.standard_root is None:
            raise ValidationError("普通 RMSD/RMSF 大论文图缺少标准分析数值目录。")
        if (self.plot_selected_rmsd or self.plot_selected_rmsf) and self.selected_residue_root is None:
            raise ValidationError("所选氨基酸大论文图缺少残基结果目录。")
        if self.unit_mode not in {"angstrom", "nm", "both"}:
            raise ValidationError("大论文图单位必须是 angstrom、nm 或 both。")
        if isinstance(self.max_render_points, bool):
            raise ValidationError("最大绘图点数必须是大于或等于 2 的整数。")
        try:
            max_points = int(self.max_render_points)
        except (TypeError, ValueError) as exc:
            raise ValidationError(
                "最大绘图点数必须是大于或等于 2 的整数。"
            ) from exc
        if max_points < 2:
            raise ValidationError("最大绘图点数必须是大于或等于 2 的整数。")
        object.__setattr__(self, "max_render_points", max_points)


@dataclass(frozen=True)
class RenderPointRecord:
    source_point_count: int
    rendered_point_count: int
    sampling_method: Literal["all_points", "minmax_envelope"]


def unit_variants(
    unit_mode: Literal["angstrom", "nm", "both"],
) -> tuple[Literal["angstrom", "nm"], ...]:
    variants = {
        "angstrom": ("angstrom",),
        "nm": ("nm",),
        "both": ("angstrom", "nm"),
    }
    try:
        return variants[unit_mode]
    except KeyError as exc:
        raise ValidationError("大论文图单位必须是 angstrom、nm 或 both。") from exc
```

- [ ] **Step 5: Implement deterministic finite-point selection**

```python
def select_render_points(x, y, max_points: int):
    x_values = np.asarray(x, dtype=float)
    y_values = np.asarray(y, dtype=float)
    if x_values.ndim != 1 or y_values.ndim != 1:
        raise ValidationError("大论文图曲线必须是一维数组。")
    if x_values.shape != y_values.shape:
        raise ValidationError("大论文图横纵坐标长度不一致。")
    finite = np.isfinite(x_values) & np.isfinite(y_values)
    x_values = x_values[finite]
    y_values = y_values[finite]
    source_count = int(x_values.size)
    if source_count == 0:
        raise ValidationError("大论文图曲线没有有限数据点。")
    if source_count <= max_points:
        return (
            x_values,
            y_values,
            RenderPointRecord(source_count, source_count, "all_points"),
        )

    interior = np.arange(1, source_count - 1, dtype=np.int64)
    pair_budget = max(0, (max_points - 2) // 2)
    bins = np.array_split(interior, pair_budget) if pair_budget else []
    selected = [0, source_count - 1]
    for bucket in bins:
        if bucket.size == 0:
            continue
        selected.extend(
            (
                int(bucket[np.argmin(y_values[bucket])]),
                int(bucket[np.argmax(y_values[bucket])]),
            )
        )
    indices = np.asarray(sorted(set(selected)), dtype=np.int64)
    if indices.size < max_points:
        remaining = np.setdiff1d(
            np.arange(source_count, dtype=np.int64), indices, assume_unique=True
        )
        needed = min(max_points - indices.size, remaining.size)
        if needed:
            fill = remaining[
                np.linspace(0, remaining.size - 1, needed, dtype=np.int64)
            ]
            indices = np.asarray(sorted(set(indices) | set(fill)), dtype=np.int64)
    if indices.size > max_points:
        indices = indices[:max_points]
        indices[-1] = source_count - 1
        indices = np.unique(indices)
    return (
        x_values[indices],
        y_values[indices],
        RenderPointRecord(source_count, int(indices.size), "minmax_envelope"),
    )
```

The implementation discards only nonfinite coordinate pairs, preserves the original point values and order, and never averages or synthesizes a y value.

- [ ] **Step 6: Implement a non-leaking style context**

```python
def _resolve_serif_font(warnings: list[str] | None) -> str:
    from matplotlib import font_manager

    for family in ("Times New Roman", "Times", "DejaVu Serif"):
        try:
            font_manager.findfont(family, fallback_to_default=False)
        except ValueError:
            continue
        if family == "DejaVu Serif" and warnings is not None:
            warnings.append(
                "系统未安装 Times New Roman/Times；大论文图已回退为 DejaVu Serif。"
            )
        return family
    if warnings is not None:
        warnings.append("系统未找到首选衬线字体；大论文图使用 Matplotlib 默认衬线字体。")
    return "serif"


@contextmanager
def big_thesis_style(warnings: list[str] | None = None):
    import matplotlib as mpl
    family = _resolve_serif_font(warnings)
    style = {
        "font.family": "serif",
        "font.serif": [family, "Times New Roman", "Times", "DejaVu Serif"],
        "font.weight": "bold",
        "axes.labelweight": "bold",
        "axes.titleweight": "bold",
        "axes.linewidth": 1.6,
        "axes.spines.top": True,
        "axes.spines.right": True,
        "axes.grid": False,
        "legend.frameon": False,
        "figure.facecolor": "white",
        "axes.facecolor": "white",
        "svg.fonttype": "none",
        "pdf.fonttype": 42,
    }
    with mpl.rc_context(style):
        yield
```

Every rendered axis must additionally call `tick_params(direction="out", width=1.4)` and set all spine widths to `1.6`.

- [ ] **Step 7: Run focused tests and compile**

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_big_thesis_plotting_v0601.py -q --basetemp=.pytest-task-big1-green -p no:cacheprovider
.\.test-venv\Scripts\python.exe -m py_compile analysis\big_thesis_plotting.py
```

- [ ] **Step 8: Commit only when Git is available**

```powershell
git add analysis/big_thesis_plotting.py tests/test_big_thesis_plotting_v0601.py
git commit -m "feat: add big thesis plot contract and sampling"
```

---

### Task 2: Standard RMSD/RMSF XVG Rendering

**Files:**
- Modify: `analysis/big_thesis_plotting.py`
- Modify: `tests/test_big_thesis_plotting_v0601.py`

**Interfaces:**
- Consumes: `BigThesisPlotRequest`, `analysis.plotting.read_xvg`, `select_render_points`, `unit_variants`, `big_thesis_style`.
- Produces: `render_standard_big_thesis(request, *, standard_sources=None, warnings, failed_outputs, cancelled) -> tuple[list[Path], list[dict[str, object]]]`, where `standard_sources` is `Mapping[Literal["rmsd", "rmsf"], tuple[Path, ...]] | None` and each failed output is `{"path": str, "error": str}`.

- [ ] **Step 1: Add a deterministic XVG fixture and failing discovery test**

```python
def write_xvg(path: Path, *, ylabel: str, values: list[tuple[float, float]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        '@ title "Backbone RMSD"',
        '@ xaxis  label "Time (ps)"',
        f'@ yaxis  label "{ylabel}"',
        '@ s0 legend "Backbone"',
        *[f"{x} {y}" for x, y in values],
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_standard_renderer_discovers_only_requested_metric(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "analysis.plotting._moving_average",
        lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError("大论文图不得调用平滑函数")
        ),
    )
    rmsd = write_xvg(
        tmp_path / "analysis" / "rmsd" / "receptor_backbone.xvg",
        ylabel="RMSD (nm)",
        values=[(0, 0.10), (1000, 0.12), (2000, 0.09)],
    )
    write_xvg(
        tmp_path / "analysis" / "rmsf" / "receptor_residue.xvg",
        ylabel="RMSF (nm)",
        values=[(1, 0.02), (2, 0.04)],
    )
    request = make_big_request(
        tmp_path, standard_root=tmp_path / "analysis"
    )
    paths, records = render_standard_big_thesis(
        request, warnings=[], failed_outputs=[], cancelled=None
    )
    assert {path.suffix for path in paths} == {".png", ".tiff", ".pdf", ".svg"}
    assert all("standard/rmsd/angstrom" in path.as_posix() for path in paths)
    assert records[0]["source"] == str(rmsd.resolve())
    assert records[0]["x_label"] == "Time (ns)"
    assert records[0]["y_label"] == "RMSD (Å)"
```

- [ ] **Step 2: Run the focused test and verify the missing function failure**

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_big_thesis_plotting_v0601.py::test_standard_renderer_discovers_only_requested_metric -q --basetemp=.pytest-task-big2-red -p no:cacheprovider
```

- [ ] **Step 3: Implement source discovery and unit conversion**

```python
def _standard_sources(request: BigThesisPlotRequest):
    root = request.standard_root
    if root is None:
        return ()
    requested = (
        ("rmsd", request.plot_standard_rmsd),
        ("rmsf", request.plot_standard_rmsf),
    )
    return tuple(
        (metric, path)
        for metric, enabled in requested
        if enabled
        for path in sorted((root / metric).rglob("*.xvg"))
        if path.is_file()
    )


def _standard_arrays(path: Path, metric: str, unit: str):
    parsed = read_xvg(path)
    columns = [np.asarray(column, dtype=float) for column in parsed["columns"]]
    if len(columns) < 2:
        raise ValidationError(f"{path} 没有可绘制的纵坐标列。")
    x = columns[0]
    if re.search(r"\bps\b|picoseconds?", str(parsed["xlabel"]), re.I):
        x = x / 1000.0
    factor = 10.0 if unit == "angstrom" else 1.0
    y_series = tuple(column * factor for column in columns[1:])
    symbol = "Å" if unit == "angstrom" else "nm"
    x_label = "Time (ns)" if metric == "rmsd" else "Residue"
    return parsed, x, y_series, x_label, f"{metric.upper()} ({symbol})"
```

`render_standard_big_thesis` uses an explicit `standard_sources` map when supplied. Directory discovery is only a direct-renderer fallback used by focused unit tests; the worker always builds the map from the current standard summary's `produced` list and filters paths whose resolved parent is inside exactly `<standard_root>/rmsd` or `<standard_root>/rmsf`. A regression fixture places `stale.xvg` in the directory but omits it from `produced`; assert no stale output or point record is created. Each scientific XVG remains a separate figure; the function converts ps to ns once and treats every y column as canonical nm before deriving either unit variant.

- [ ] **Step 4: Implement one thesis figure and independent format saves**

```python
def _save_big_thesis_formats(fig, output_base, warnings, failed_outputs, cancelled):
    outputs = []
    output_base.parent.mkdir(parents=True, exist_ok=True)
    for suffix in BIG_THESIS_FORMATS:
        if cancelled is not None and cancelled():
            raise WorkflowCancelled("大论文图生成已取消。")
        path = output_base.with_suffix(suffix)
        try:
            if suffix == ".png":
                fig.savefig(path, dpi=600, facecolor="white")
            elif suffix == ".tiff":
                try:
                    fig.savefig(
                        path, dpi=600, facecolor="white",
                        pil_kwargs={"compression": "tiff_lzw"},
                    )
                except Exception:
                    path.unlink(missing_ok=True)
                    fig.savefig(path, dpi=600, facecolor="white")
            else:
                fig.savefig(path, facecolor="white")
        except Exception as exc:
            path.unlink(missing_ok=True)
            failed_outputs.append({"path": str(path), "error": str(exc)})
            warnings.append(f"大论文图 {path.name} 保存失败：{exc}")
        else:
            outputs.append(path)
    return outputs
```

The figure uses one line per data column, `BIG_THESIS_COLORS`, line width `0.8`, no mean/moving-average line, the source title, English labels and legend only when at least one named series exists.

- [ ] **Step 5: Add format-isolation and point-record tests**

```python
def test_one_format_failure_keeps_other_formats(monkeypatch, tmp_path):
    from matplotlib.figure import Figure

    write_xvg(
        tmp_path / "analysis" / "rmsd" / "backbone.xvg",
        ylabel="RMSD (nm)",
        values=[(0, 0.10), (1000, 0.12), (2000, 0.09)],
    )
    original = Figure.savefig

    def fail_tiff(self, filename, *args, **kwargs):
        if Path(filename).suffix == ".tiff":
            raise OSError("forced TIFF failure")
        return original(self, filename, *args, **kwargs)

    monkeypatch.setattr(Figure, "savefig", fail_tiff)
    warnings, failed = [], []
    paths, records = render_standard_big_thesis(
        make_big_request(tmp_path, standard_root=tmp_path / "analysis"),
        warnings=warnings,
        failed_outputs=failed,
        cancelled=None,
    )
    assert {path.suffix for path in paths} == {".png", ".pdf", ".svg"}
    assert len(failed) == 1 and failed[0]["path"].endswith(".tiff")
    assert "forced TIFF failure" in failed[0]["error"]
    assert records[0]["source_point_count"] == 3
    assert records[0]["rendered_point_count"] == 3
    assert records[0]["sampling_method"] == "all_points"
```

- [ ] **Step 6: Run standard rendering tests**

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_big_thesis_plotting_v0601.py -q --basetemp=.pytest-task-big2-green -p no:cacheprovider
```

- [ ] **Step 7: Commit only when Git is available**

```powershell
git add analysis/big_thesis_plotting.py tests/test_big_thesis_plotting_v0601.py
git commit -m "feat: render standard big thesis RMSD and RMSF"
```

---

### Task 3: Selected-Residue RMSD/RMSF Rendering

**Files:**
- Modify: `analysis/big_thesis_plotting.py`
- Modify: `tests/test_big_thesis_plotting_v0601.py`
- Modify: `tests/selected_residue_v0601_helpers.py`

**Interfaces:**
- Consumes: selected-residue `data/selected_residue_timeseries.csv` and `data/selected_residue_rmsf.csv` written by `analysis.residue_dynamics`.
- Produces: `render_selected_residue_big_thesis(request, *, warnings, failed_outputs, cancelled) -> tuple[list[Path], list[dict[str, object]]]`.

- [ ] **Step 1: Add concrete selected-residue CSV builders**

```python
def write_selected_residue_csvs(tmp_path: Path) -> Path:
    import csv

    root = tmp_path / "selected_residues"
    data = root / "data"
    data.mkdir(parents=True, exist_ok=True)
    identities = (
        ("residue:10", "A", "SER", 10),
        ("residue:210", "B", "TYR", 210),
    )
    timeseries = []
    for key, chain, resname, resid in identities:
        for frame, (time_ns, rmsd_nm) in enumerate(
            ((0.0, 0.10), (1.0, 0.13), (2.0, 0.09))
        ):
            timeseries.append(
                {
                    "frame_index": frame,
                    "frame_number": frame + 1,
                    "time_ps": time_ns * 1000.0,
                    "time_ns": time_ns,
                    "residue_key": key,
                    "chain_label": chain,
                    "resname": resname,
                    "resid": resid,
                    "rmsd_nm": rmsd_nm,
                    "rmsd_angstrom": rmsd_nm * 10.0,
                }
            )
    rmsf = []
    for ordinal, (key, chain, resname, resid) in enumerate(identities):
        atom_values = ((ordinal * 100 + 4, "CA", 0.02), (ordinal * 100 + 8, "CB", 0.04))
        for atom_index, atom_name, rmsf_nm in atom_values:
            rmsf.append(
                {
                    "residue_key": key,
                    "chain_label": chain,
                    "resname": resname,
                    "resid": resid,
                    "atom_index": atom_index,
                    "atom_name": atom_name,
                    "row_type": "atom",
                    "rmsf_nm": rmsf_nm,
                    "rmsf_angstrom": rmsf_nm * 10.0,
                }
            )
        rmsf.append(
            {
                "residue_key": key,
                "chain_label": chain,
                "resname": resname,
                "resid": resid,
                "atom_index": "",
                "atom_name": "__RESIDUE_RMS__",
                "row_type": "residue_summary",
                "rmsf_nm": 0.03,
                "rmsf_angstrom": 0.30,
            }
        )

    def write_rows(path: Path, rows: list[dict[str, object]]) -> None:
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    for frame, time_ns in enumerate((0.0, 1.0, 2.0)):
        timeseries.append(
            {
                "frame_index": frame, "frame_number": frame + 1,
                "time_ps": time_ns * 1000.0, "time_ns": time_ns,
                "residue_key": "residue:stale", "chain_label": "Z",
                "resname": "GLY", "resid": 999,
                "rmsd_nm": 9.9, "rmsd_angstrom": 99.0,
            }
        )
    rmsf.append(
        {
            "residue_key": "residue:stale", "chain_label": "Z",
            "resname": "GLY", "resid": 999, "atom_index": 9999,
            "atom_name": "CA", "row_type": "atom",
            "rmsf_nm": 9.9, "rmsf_angstrom": 99.0,
        }
    )
    write_rows(data / "selected_residue_timeseries.csv", timeseries)
    write_rows(data / "selected_residue_rmsf.csv", rmsf)
    (root / "selection_manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 6,
                "status": "complete",
                "requested_metrics": ["rmsd", "rmsf"],
                "successful_metrics": ["rmsd", "rmsf"],
                "selected_keys": ["residue:10", "residue:210"],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return root
```

- [ ] **Step 2: Write failing combined/per-residue RMSD tests**

```python
def test_selected_rmsd_renders_combined_and_each_selected_residue(tmp_path):
    selected_root = write_selected_residue_csvs(tmp_path)
    request = make_big_request(
        tmp_path,
        plot_standard_rmsd=False,
        plot_selected_rmsd=True,
        selected_residue_root=selected_root,
    )
    paths, records = render_selected_residue_big_thesis(
        request, warnings=[], failed_outputs=[], cancelled=None
    )
    pngs = {path.relative_to(request.output_dir).as_posix() for path in paths if path.suffix == ".png"}
    assert "big_thesis_plots/selected_residues/rmsd/angstrom/combined/rmsd.png" in pngs
    assert any("by_residue/residue_10/rmsd.png" in value for value in pngs)
    assert any("by_residue/residue_210/rmsd.png" in value for value in pngs)
    assert {record["residue_key"] for record in records if record.get("scope") == "residue"} == {"residue:10", "residue:210"}
    assert all("residue_stale" not in value for value in pngs)
```

The helper deliberately writes `residue:stale` CSV rows but omits that key from `selection_manifest.json`; the test above proves that it produces no series, record or directory.

- [ ] **Step 3: Write failing RMSF atom-row and unit tests**

```python
def test_selected_rmsf_uses_atom_rows_real_indices_and_both_units(monkeypatch, tmp_path):
    from matplotlib.axes import Axes

    selected_root = write_selected_residue_csvs(tmp_path)
    csv_path = selected_root / "data" / "selected_residue_rmsf.csv"
    before = csv_path.read_bytes()
    plotted = []
    original = Axes.plot

    def capture(self, x, y, *args, **kwargs):
        plotted.append((np.asarray(x).copy(), np.asarray(y).copy()))
        return original(self, x, y, *args, **kwargs)

    monkeypatch.setattr(Axes, "plot", capture)
    request = make_big_request(
        tmp_path,
        plot_standard_rmsd=False,
        plot_selected_rmsf=True,
        selected_residue_root=selected_root,
        unit_mode="both",
    )
    paths, _records = render_selected_residue_big_thesis(
        request, warnings=[], failed_outputs=[], cancelled=None
    )
    relatives = {path.relative_to(request.output_dir).as_posix() for path in paths}
    assert any("/rmsf/nm/" in f"/{value}" for value in relatives)
    assert any("/rmsf/angstrom/" in f"/{value}" for value in relatives)
    assert any(np.array_equal(x, np.asarray([4.0, 8.0])) for x, _y in plotted)
    assert any(np.allclose(y, np.asarray([0.2, 0.4])) for _x, y in plotted)
    assert all(0.03 not in y for _x, y in plotted)
    assert csv_path.read_bytes() == before
```

- [ ] **Step 4: Implement strict CSV parsing and identities**

```python
def _read_selected_rows(path: Path, required: set[str]) -> list[dict[str, str]]:
    import csv

    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = set(reader.fieldnames or ())
        missing = sorted(required - fields)
        if missing:
            raise ValidationError(f"{path.name} 缺少列：{', '.join(missing)}")
        return [dict(row) for row in reader]


def _selected_contract(root: Path, metric: str) -> tuple[str, ...]:
    manifest_path = root / "selection_manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"所选氨基酸清单不可读：{manifest_path}") from exc
    if str(manifest.get("status", "")).lower() in {"failed", "cancelled", "running", ""}:
        raise ValidationError("所选氨基酸数值清单不是可复用的完成状态。")
    successful = tuple(str(value) for value in manifest.get("successful_metrics", ()))
    if metric not in successful:
        raise ValidationError(f"所选氨基酸清单没有成功的 {metric.upper()} 数值。")
    keys = tuple(str(value).strip() for value in manifest.get("selected_keys", ()))
    if not 1 <= len(keys) <= 50 or len(set(keys)) != len(keys) or any(not key for key in keys):
        raise ValidationError("所选氨基酸清单必须包含 1–50 个唯一残基键。")
    return keys


def _group_selected_rows(rows, *, metric: str, selected_keys: tuple[str, ...]):
    required = {"residue_key", "chain_label", "resname", "resid"}
    groups: dict[str, list[dict[str, str]]] = {}
    identities: dict[str, str] = {}
    allowed = set(selected_keys)
    for row in rows:
        if metric == "rmsf" and row["row_type"] != "atom":
            continue
        key = row["residue_key"].strip()
        if key not in allowed:
            continue
        groups.setdefault(key, []).append(row)
        identities[key] = f"{row['chain_label']} {row['resname']}{row['resid']}".strip()
    if not groups:
        raise ValidationError(f"所选氨基酸 {metric.upper()} 没有有限原始数据。")
    missing = [key for key in selected_keys if key not in groups]
    if missing:
        raise ValidationError(
            f"所选氨基酸 {metric.upper()} 缺少残基数据：{', '.join(missing)}"
        )
    return {key: groups[key] for key in selected_keys}, identities
```

RMSD calls `_read_selected_rows` with identity columns plus `time_ns/rmsd_nm`; RMSF calls it with identity columns plus `atom_index/row_type/rmsf_nm`. Both use `_selected_contract`, preserve its key order, ignore stale CSV keys outside that exact selection, and never scan unrelated residue directories.

- [ ] **Step 5: Implement combined and per-residue rendering**

```python
def _safe_residue_key(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip()).strip("._")
    if not cleaned:
        raise ValidationError("所选氨基酸键无法生成安全目录名。")
    return cleaned


def _selected_output_bases(root: Path, metric: str, unit: str, keys):
    yield root / "selected_residues" / metric / unit / "combined" / metric, tuple(keys)
    for key in keys:
        yield (
            root / "selected_residues" / metric / unit
            / "by_residue" / _safe_residue_key(key) / metric,
            (key,),
        )
```

For every yielded base, pass one series per listed key through `select_render_points` and the Task 2 format saver. RMSD takes `time_ns` for x and labels it `Time (ns)`; RMSF takes the unchanged numeric `atom_index` and labels it `Atom index`.

- [ ] **Step 6: Run selected-residue renderer and legacy plot tests**

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_big_thesis_plotting_v0601.py tests/test_selected_residue_metric_selection_v0601.py -q --basetemp=.pytest-task-big3 -p no:cacheprovider
```

Expected: new tests pass and existing nm/Å/dual selected-residue plots remain unchanged.

- [ ] **Step 7: Commit only when Git is available**

```powershell
git add analysis/big_thesis_plotting.py tests/test_big_thesis_plotting_v0601.py tests/selected_residue_v0601_helpers.py
git commit -m "feat: render selected-residue big thesis figures"
```

---

### Task 4: Manifest, Cache, Partial Failure, and Main Worker Stage

**Files:**
- Modify: `analysis/big_thesis_plotting.py`
- Modify: `app/gui/main_window.py`
- Create: `tests/test_big_thesis_workflow_v0601.py`

**Interfaces:**
- Produces: `run_big_thesis_plots(request, *, standard_sources=None, progress=None, cancelled=None) -> dict[str, object]`, with `progress: Callable[[str, float], None] | None` and `cancelled: Callable[[], bool] | None`.
- Extends: `StandaloneAnalysisWorker(inputs, output_dir, selection, start_ns, end_ns, gmx, language, animation_max_frames, animation_fps, max_analysis_frames, analysis_cpu_threads, generate_complex_only, *, residue_request=None, big_thesis_request=None, big_thesis_only=False)`.
- Summary contract: `summary["big_thesis_plots"]`, merged `plots`, merged `warnings`, atomic `analysis_summary.json`.

- [ ] **Step 1: Write failing manifest and cache tests**

```python
def test_manifest_cache_and_unit_only_rerender(tmp_path):
    source = write_xvg(
        tmp_path / "analysis" / "rmsd" / "backbone.xvg",
        ylabel="RMSD (nm)",
        values=[(0, 0.10), (1000, 0.12), (2000, 0.09)],
    )
    request = make_big_request(tmp_path, standard_root=tmp_path / "analysis")
    first = run_big_thesis_plots(request)
    assert first["status"] == "complete"
    assert len(first["plot_paths"]) == 4
    assert all((request.output_dir / value).is_file() for value in first["plot_paths"])
    manifest = json.loads(Path(first["manifest"]).read_text(encoding="utf-8"))
    assert manifest["input_fingerprints"]
    assert manifest["output_fingerprints"]
    assert manifest["point_records"][0]["source_point_count"] == 3
    second = run_big_thesis_plots(request)
    assert second["cache_hit"] is True

    source_mtime = source.stat().st_mtime_ns
    nm_request = dataclasses.replace(request, unit_mode="nm")
    third = run_big_thesis_plots(nm_request)
    assert third["cache_hit"] is False
    assert source.stat().st_mtime_ns == source_mtime

    rmsf = write_xvg(
        tmp_path / "analysis" / "rmsf" / "residue.xvg",
        ylabel="RMSF (nm)", values=[(1, 0.02), (2, 0.04)],
    )
    both_families = dataclasses.replace(
        request, plot_standard_rmsf=True, unit_mode="both"
    )
    run_big_thesis_plots(both_families)
    final = run_big_thesis_plots(
        dataclasses.replace(both_families, plot_standard_rmsf=False, unit_mode="nm")
    )
    root = request.output_dir / "big_thesis_plots"
    assert final["status"] == "complete"
    assert not (root / "standard" / "rmsd" / "angstrom").exists()
    assert not (root / "standard" / "rmsf").exists()
    assert rmsf.is_file()
```

- [ ] **Step 2: Write failing partial/all-failed tests**

```python
@pytest.mark.parametrize(
    ("failed_suffixes", "expected_status", "expected_successes"),
    [(({".tiff"}), "partial", 3), (set(BIG_THESIS_FORMATS), "failed", 0)],
)
def test_save_failures_are_isolated(
    monkeypatch, tmp_path, failed_suffixes, expected_status, expected_successes
):
    from matplotlib.figure import Figure

    write_xvg(
        tmp_path / "analysis" / "rmsd" / "backbone.xvg",
        ylabel="RMSD (nm)", values=[(0, 0.1), (1000, 0.2)],
    )
    original = Figure.savefig

    def controlled(self, filename, *args, **kwargs):
        if Path(filename).suffix in failed_suffixes:
            raise OSError("forced save failure")
        return original(self, filename, *args, **kwargs)

    monkeypatch.setattr(Figure, "savefig", controlled)
    result = run_big_thesis_plots(
        make_big_request(tmp_path, standard_root=tmp_path / "analysis")
    )
    assert result["status"] == expected_status
    assert len(result["plot_paths"]) == expected_successes
    assert len(result["failed_outputs"]) == len(failed_suffixes)
```

- [ ] **Step 3: Implement atomic manifest and cache identity**

```python
BIG_THESIS_RENDERER_REVISION = "big-thesis-v1"


def _atomic_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(temporary, path)


def _request_signature(request, input_records):
    payload = {
        "schema_version": BIG_THESIS_SCHEMA_VERSION,
        "renderer_revision": BIG_THESIS_RENDERER_REVISION,
        "plot_standard_rmsd": request.plot_standard_rmsd,
        "plot_standard_rmsf": request.plot_standard_rmsf,
        "plot_selected_rmsd": request.plot_selected_rmsd,
        "plot_selected_rmsf": request.plot_selected_rmsf,
        "unit_mode": request.unit_mode,
        "max_render_points": request.max_render_points,
        "inputs": input_records,
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest(), payload
```

`run_big_thesis_plots` obtains canonical input records with the existing `workflow.checkpoint.output_fingerprints`, accepts a cache only when the signature and every recorded output fingerprint match, renders standard then selected sources, and atomically writes the final status. On a cache miss it resolves the fixed root, verifies it is exactly `request.output_dir / "big_thesis_plots"`, and removes only that root's owned `standard` and `selected_residues` children before rendering. This deliberately removes stale units and cancelled families while never touching `figures`, the numeric `analysis` tree, the numeric `selected_residues` tree outside the big-thesis root, or source data.

- [ ] **Step 4: Write failing worker sequencing and merge test**

```python
def test_worker_runs_standard_residue_then_big_thesis(monkeypatch, tmp_path):
    import json
    from pathlib import Path
    from types import SimpleNamespace

    from analysis.big_thesis_plotting import BigThesisPlotRequest
    from app.gui.main_window import StandaloneAnalysisWorker
    from tests.selected_residue_v0601_helpers import make_workflow_request

    calls = []
    monkeypatch.setattr(
        "analysis.standalone.estimate_analysis_command_count",
        lambda *_a, **_k: 1,
    )
    monkeypatch.setattr(
        "analysis.standalone.estimate_analysis_operation_plan",
        lambda *_a, **_k: [],
    )
    monkeypatch.setattr(
        "analysis.standalone.run_standalone_analysis",
        lambda *_a, **_k: calls.append("standard") or {
            "plots": ["standard.png"],
            "csv_files": ["standard.csv"],
            "warnings": ["standard warning"],
        },
    )
    monkeypatch.setattr(
        "analysis.residue_workflow.run_selected_residue_workflow",
        lambda *_a, **_k: calls.append("residue") or {
            "status": "complete",
            "plot_paths": ["residue.png"],
            "csv_files": ["residue.csv"],
            "warnings": ["residue warning"],
        },
    )
    monkeypatch.setattr(
        "analysis.big_thesis_plotting.run_big_thesis_plots",
        lambda *_a, **_k: calls.append("big") or {
            "status": "complete",
            "plot_paths": ["big_thesis_plots/standard/rmsd/angstrom/rmsd.png"],
            "warnings": ["big warning"],
        },
    )
    worker = StandaloneAnalysisWorker(
        SimpleNamespace(),
        tmp_path,
        ["rmsd"],
        0.0,
        None,
        "gmx",
        "zh",
        180,
        20,
        5000,
        1,
        False,
        residue_request=make_workflow_request(tmp_path),
        big_thesis_request=BigThesisPlotRequest(
            output_dir=tmp_path,
            standard_root=tmp_path / "analysis",
            selected_residue_root=tmp_path / "selected_residues",
            plot_standard_rmsd=True,
        ),
    )
    emitted = []
    failures = []
    worker.finished.connect(emitted.append)
    worker.failed.connect(failures.append)

    worker.run()

    assert failures == []
    assert calls == ["standard", "residue", "big"]
    assert len(emitted) == 1
    summary = emitted[0]
    assert summary["big_thesis_plots"]["status"] == "complete"
    assert summary["plots"] == [
        "standard.png",
        "residue.png",
        "big_thesis_plots/standard/rmsd/angstrom/rmsd.png",
    ]
    assert summary["warnings"] == [
        "standard warning", "residue warning", "big warning"
    ]
    written = json.loads(
        (Path(tmp_path) / "analysis_summary.json").read_text(encoding="utf-8")
    )
    assert written == summary


@pytest.mark.parametrize(
    ("big_only", "expect_failure"), ((True, True), (False, False))
)
def test_all_big_thesis_failures_only_fail_an_exclusive_run(
    monkeypatch, tmp_path, big_only, expect_failure
):
    monkeypatch.setattr(
        "analysis.standalone.estimate_analysis_command_count", lambda *_a, **_k: 1
    )
    monkeypatch.setattr(
        "analysis.standalone.estimate_analysis_operation_plan", lambda *_a, **_k: []
    )
    monkeypatch.setattr(
        "analysis.standalone.run_standalone_analysis",
        lambda *_a, **_k: {"plots": ["standard.png"], "warnings": []},
    )
    monkeypatch.setattr(
        "analysis.big_thesis_plotting.run_big_thesis_plots",
        lambda *_a, **_k: {
            "status": "failed", "plot_paths": [],
            "failed_outputs": [{"path": "x.png", "error": "forced"}],
            "warnings": ["大论文图全部失败"],
        },
    )
    worker = StandaloneAnalysisWorker(
        SimpleNamespace(), tmp_path, ["rmsd"], 0.0, None, "gmx", "zh",
        180, 20, 5000, 1, False,
        big_thesis_request=BigThesisPlotRequest(
            output_dir=tmp_path,
            standard_root=tmp_path / "analysis",
            selected_residue_root=None,
            plot_standard_rmsd=True,
        ),
        big_thesis_only=big_only,
    )
    finished, failed = [], []
    worker.finished.connect(finished.append)
    worker.failed.connect(failed.append)
    worker.run()
    assert bool(failed) is expect_failure
    assert bool(finished) is not expect_failure
    if finished:
        assert finished[0]["big_thesis_plots"]["status"] == "failed"
```

- [ ] **Step 5: Extend the main worker**

Accept `big_thesis_request` and `big_thesis_only`. Calculate normalized progress spans from active stages with weights standard=70, selected residue=20, big thesis=10; omit inactive stages and renormalize to 100%. Run big thesis last. Build its standard source map only from the current normalized summary's `produced` XVG paths, then JSON-normalize and merge:

```python
summary["big_thesis_plots"] = safe_big
summary["plots"] = [
    *_analysis_summary_items(summary, "plots"),
    *_analysis_summary_items(safe_big, "plot_paths"),
]
summary["warnings"] = [
    *_analysis_summary_items(summary, "warnings"),
    *_analysis_summary_items(safe_big, "warnings"),
]
```

Add and test the exact previous-stage cleanup:

```python
def _without_previous_big_thesis_stage(summary):
    clean = dict(summary)
    nested = clean.pop("big_thesis_plots", None)
    if not isinstance(nested, dict):
        return clean, False
    suffix = _analysis_summary_items(nested, "plot_paths")
    aggregate = _analysis_summary_items(clean, "plots")
    if suffix and aggregate[-len(suffix):] == suffix:
        clean["plots"] = aggregate[:-len(suffix)]
    return clean, True


standard_sources = {"rmsd": [], "rmsf": []}
for raw in _analysis_summary_items(summary, "produced"):
    path = Path(str(raw)).expanduser().resolve()
    for metric in ("rmsd", "rmsf"):
        metric_root = (self.output_dir / "analysis" / metric).resolve()
        if path.suffix.lower() == ".xvg" and path.is_relative_to(metric_root):
            standard_sources[metric].append(path)
safe_big = run_big_thesis_plots(
    self.big_thesis_request,
    standard_sources={key: tuple(value) for key, value in standard_sources.items()},
    progress=big_progress,
    cancelled=lambda: stop_requested(analysis_stop_file),
)
if safe_big.get("status") == "failed" and self.big_thesis_only:
    raise ValueError("本次仅请求的大论文图全部生成失败。")
```

Call `_without_previous_big_thesis_stage` after `_without_previous_residue_stage` and before merging. A `partial` result always emits the merged summary; a `failed` result only fails the whole worker when `big_thesis_only` was frozen from the user's original main selections.

- [ ] **Step 6: Run workflow/worker regressions**

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_big_thesis_workflow_v0601.py tests/test_selected_residue_analysis_gui_v0601.py tests/test_analysis_worker_lifetime_v0529.py -q --basetemp=.pytest-task-big4 -p no:cacheprovider
```

- [ ] **Step 7: Commit only when Git is available**

```powershell
git add analysis/big_thesis_plotting.py app/gui/main_window.py tests/test_big_thesis_workflow_v0601.py
git commit -m "feat: orchestrate cached big thesis figures"
```

---

### Task 5: GUI Controls, Independent Dependency Derivation, and Open Button

**Files:**
- Modify: `app/gui/main_window.py`
- Create: `tests/test_big_thesis_gui_v0601.py`

**Interfaces:**
- Produces constants: `BIG_THESIS_FLAG = "big_thesis_plots"`, `BIG_THESIS_SUBPROJECTS`.
- Produces page methods: `_big_thesis_request(checked_flags, output_dir)`, `_big_thesis_standard_dependencies()`, `_big_thesis_residue_metrics()`, `_open_big_thesis_plots()`.

- [ ] **Step 1: Write default-off and preset-isolation tests**

```python
def test_big_thesis_controls_are_independent_and_default_off(monkeypatch):
    page = make_analysis_page(monkeypatch)
    assert "big_thesis_plots" in page._checks
    assert not page._checks["big_thesis_plots"].isChecked()
    assert all(not check.isChecked() for check in page.big_thesis_checks.values())
    assert page.big_thesis_unit.currentData() == "angstrom"


@pytest.mark.parametrize("preset", ("quick", "standard_paper", "enzyme", "protein_ligand", "protein_stability", "all"))
def test_presets_never_enable_big_thesis(monkeypatch, preset):
    page = make_analysis_page(monkeypatch)
    page._checks["big_thesis_plots"].setChecked(True)
    page._apply_preset(preset)
    assert not page._checks["big_thesis_plots"].isChecked()
```

- [ ] **Step 2: Write validation and dependency tests**

```python
def test_big_thesis_request_requires_a_subproject(monkeypatch, tmp_path):
    page = make_analysis_page(monkeypatch)
    page._checks["big_thesis_plots"].setChecked(True)
    with pytest.raises(ValueError, match="请至少选择一种大论文"):
        page._big_thesis_request({"big_thesis_plots"}, tmp_path)


def test_big_thesis_dependencies_are_independent_and_deduplicated(monkeypatch, tmp_path):
    page = make_analysis_page(monkeypatch)
    page._checks["big_thesis_plots"].setChecked(True)
    page.big_thesis_checks["standard_rmsf"].setChecked(True)
    page._checks["rmsf"].setChecked(True)
    assert page._big_thesis_standard_dependencies() == ("rmsf",)
    assert page._big_thesis_residue_metrics() == ()
    selection = list(dict.fromkeys(["rmsf", *page._big_thesis_standard_dependencies()]))
    assert selection == ["rmsf"]

    page.big_thesis_checks["standard_rmsf"].setChecked(False)
    page.big_thesis_checks["selected_rmsd"].setChecked(True)
    assert page._big_thesis_standard_dependencies() == ()
    assert page._big_thesis_residue_metrics() == ("rmsd",)
    page.big_thesis_unit.setCurrentIndex(page.big_thesis_unit.findData("both"))
    request = page._big_thesis_request({"big_thesis_plots"}, tmp_path)
    assert request.unit_mode == "both"

    ordinary = [
        flag for flag in page._selected_flags()
        if flag not in SELECTED_RESIDUE_ANALYSIS_FLAGS
        and flag != BIG_THESIS_FLAG
    ]
    assert BIG_THESIS_FLAG not in ordinary


def test_selected_big_thesis_requires_manual_residues(monkeypatch, tmp_path):
    page = make_analysis_page(monkeypatch)
    page._checks["big_thesis_plots"].setChecked(True)
    page.big_thesis_checks["selected_rmsd"].setChecked(True)
    with pytest.raises(ValueError, match="1.*50|残基"):
        page._selected_residue_workflow_request(
            page._selected_flags(),
            tmp_path,
            extra_metrics=page._big_thesis_residue_metrics(),
        )
```

- [ ] **Step 3: Add the GUI-only flag and settings block**

Add `"big_thesis_plots": "大论文图"` to `ANALYSIS_LABELS`, but never to `ALL_ANALYSES`/`PRESETS`. `_apply_preset` explicitly disables both selected-residue GUI flags and `big_thesis_plots`.

Create a checkable settings group below the responsive analysis checklist with four named `QCheckBox` values:

```python
BIG_THESIS_SUBPROJECTS = {
    "standard_rmsd": "普通 RMSD",
    "standard_rmsf": "普通 RMSF",
    "selected_rmsd": "所选氨基酸 RMSD",
    "selected_rmsf": "所选氨基酸 RMSF",
}


def _big_thesis_request(self, checked_flags, output_dir):
    if BIG_THESIS_FLAG not in set(checked_flags):
        return None
    enabled = {
        key: check.isChecked() for key, check in self.big_thesis_checks.items()
    }
    if not any(enabled.values()):
        raise ValueError("请至少选择一种大论文 RMSD/RMSF 图。")
    return BigThesisPlotRequest(
        output_dir=output_dir,
        standard_root=output_dir / "analysis",
        selected_residue_root=output_dir / "selected_residues",
        plot_standard_rmsd=enabled["standard_rmsd"],
        plot_standard_rmsf=enabled["standard_rmsf"],
        plot_selected_rmsd=enabled["selected_rmsd"],
        plot_selected_rmsf=enabled["selected_rmsf"],
        unit_mode=str(self.big_thesis_unit.currentData()),
    )
```

Add a unit combo with `("Å", "angstrom")`, `("nm", "nm")`, `("Å 和 nm 各一套", "both")`. The group is enabled only when the main flag is checked; child check states remain untouched when disabled.

- [ ] **Step 4: Derive and deduplicate prerequisites in `_run`**

```python
checked_flags = self._selected_flags()
big_request = self._big_thesis_request(checked_flags, output_dir)
big_thesis_only = bool(big_request) and set(checked_flags) == {BIG_THESIS_FLAG} and not interaction_requested
standard_extra = self._big_thesis_standard_dependencies() if big_request else ()
ordinary_selection = [
    flag
    for flag in checked_flags
    if flag not in SELECTED_RESIDUE_ANALYSIS_FLAGS
    and flag != BIG_THESIS_FLAG
]
selection = list(dict.fromkeys([*ordinary_selection, *standard_extra]))
residue_extra = self._big_thesis_residue_metrics() if big_request else ()
residue_request = self._selected_residue_workflow_request(
    checked_flags,
    output_dir,
    extra_metrics=residue_extra,
)
if not selection and residue_request is None and big_request is None:
    raise ValueError("至少选择一个分析项目。")
worker = StandaloneAnalysisWorker(
    inputs,
    output_dir,
    selection,
    start_ns,
    end_ns,
    gmx,
    language,
    animation_max_frames,
    animation_fps,
    max_analysis_frames,
    analysis_cpu_threads,
    generate_complex_only,
    residue_request=residue_request,
    big_thesis_request=big_request,
    big_thesis_only=big_thesis_only,
)
```

Inside `_selected_residue_workflow_request`, combine the four existing selected-residue checkboxes with `extra_metrics: tuple[str, ...] = ()`, then retain only values in `RESIDUE_DYNAMICS_METRICS` in that constant's stable order. The GUI checkbox state is never modified while deriving dependencies.

- [ ] **Step 5: Add completion status and safe open button**

Create “打开大论文图”, disabled initially. `_on_done` validates nested `plot_paths` against `<output>/big_thesis_plots`, the four allowed suffixes and actual files. Enable only when at least one exists. Show “大论文图部分失败” for `partial`; log the absolute root and successful/failed counts.

`_open_big_thesis_plots` verifies the fixed directory contains at least one allowed image before calling:

```python
QDesktopServices.openUrl(QUrl.fromLocalFile(str(big_thesis_root)))
```

- [ ] **Step 6: Run GUI and layout regressions**

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_big_thesis_gui_v0601.py tests/test_selected_residue_analysis_gui_v0601.py tests/test_qt_analysis_layout_v0535.py tests/test_analysis_worker_lifetime_v0529.py -q --basetemp=.pytest-task-big5 -p no:cacheprovider
```

- [ ] **Step 7: Commit only when Git is available**

```powershell
git add app/gui/main_window.py tests/test_big_thesis_gui_v0601.py
git commit -m "feat: expose independent big thesis figures"
```

---

### Task 6: Full Regression, Real-Trajectory Acceptance, Visual Check, and v0.6.01 Rebuild

**Files:**
- Modify: `tests/test_release_v0601.py`
- Verify: `version.py`, `app/__init__.py`, `pyproject.toml`
- Output: `dist/final_v0601/AutoGMX-Source-v0.6.01-final.zip`
- Output: `dist/final_v0601/AutoGMX-Source-v0.6.01-final.zip.sha256`

**Interfaces:**
- Consumes: all Task 1–5 public interfaces.
- Produces: final tested source package and real-data/visible evidence for big-thesis figures.

- [ ] **Step 1: Extend release identity smoke**

```python
def test_v0601_release_identity():
    version = importlib.import_module("version")
    app = importlib.import_module("app")
    project = tomllib.loads(
        (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    assert version.__version__ == "0.6.01"
    assert app.__version__ == "0.6.01"
    assert project["project"]["version"] == "0.6.01"
    app_source = (ROOT / "app" / "__init__.py").read_text(encoding="utf-8")
    assert re.findall(
        r'^\s+__version__\s*=\s*"([^"]+)"\s*$',
        app_source,
        flags=re.MULTILINE,
    ) == ["0.6.01"]
    main_window = (ROOT / "app" / "gui" / "main_window.py").read_text(encoding="utf-8")
    plotting = (ROOT / "analysis" / "big_thesis_plotting.py").read_text(encoding="utf-8")
    assert all(
        name in main_window
        for name in (
            "selected_residue_rmsd", "selected_residue_rmsf",
            "selected_residue_com", "selected_residue_dihedrals",
        )
    )
    assert '"big_thesis_plots": "大论文图"' in main_window
    assert "class BigThesisPlotRequest" in plotting
    assert "100_000" in plotting
```

- [ ] **Step 2: Run the complete relevant suite**

```powershell
$env:QT_QPA_PLATFORM='offscreen'
.\.test-venv\Scripts\python.exe -m pytest `
  tests/test_big_thesis_plotting_v0601.py `
  tests/test_big_thesis_workflow_v0601.py `
  tests/test_big_thesis_gui_v0601.py `
  tests/test_selected_residue_metric_selection_v0601.py `
  tests/test_selected_residue_analysis_gui_v0601.py `
  tests/test_residue_dynamics_v0599.py `
  tests/test_residue_focus_gui_v0599.py `
  tests/test_residue_focus_integration_v0599.py `
  tests/test_residue_interactions_v0600.py `
  tests/test_residue_interactions_gui_v0600.py `
  tests/test_residue_interactions_integration_v0600.py `
  tests/test_vmd_residue_focus_v0599.py `
  tests/test_vmd_multimer_gui_v0598.py `
  tests/test_qt_analysis_layout_v0535.py `
  tests/test_analysis_worker_lifetime_v0529.py `
  tests/test_analysis_upgrade_v0532.py `
  tests/test_figure_reporting_v0533.py `
  tests/test_ensemble_analysis_v0593.py `
  tests/test_release_v0601.py `
  -q --basetemp=.pytest-big-final -p no:cacheprovider
```

Expected: zero failures, crashes or unhandled Qt thread warnings.

- [ ] **Step 3: Create an isolated real-data acceptance directory**

First try the approved `F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.5.68\md_project\09_md`. If the drive is absent, record that fact and use:

```text
C:\Users\name is zyj\Desktop\md.tpr
C:\Users\name is zyj\Desktop\dimer_check.xtc
```

Verify topology/trajectory atom counts, readable frames and at least two protein chains before running. Create exactly one source-root directory named `_codex_accept_big_thesis_v0601_<timestamp>`; install no dependencies outside its `.venv` if the project test environment lacks MDAnalysis.

- [ ] **Step 4: Run ordinary and selected-residue Å acceptance**

Use the public workflows, not hand-written substitute plots:

- ordinary RMSD + RMSF big-thesis subprojects;
- select one protein residue from each of two detected chains;
- selected RMSD + RMSF big-thesis subprojects;
- `unit_mode="angstrom"`;
- set numeric workflows to `max_analysis_frames=0` so every stored trajectory frame is calculated;
- set only `BigThesisPlotRequest.max_render_points=100_000`; this cap may reduce rendered points but never numeric trajectory frames;
- do not smooth.

Verify:

```powershell
$manifest = Get-Content -LiteralPath "$accept\analysis_standalone\big_thesis_plots\big_thesis_plot_manifest.json" -Raw | ConvertFrom-Json
$manifest.status
$manifest.request.unit_mode
$manifest.point_records | Select-Object source_point_count,rendered_point_count,sampling_method
$manifest.plot_paths | ForEach-Object { Test-Path -LiteralPath (Join-Path "$accept\analysis_standalone" $_) }
```

Expected: status exactly `complete`; `failed_outputs` empty; unit `angstrom`; every listed output exists; each figure base has PNG/TIFF/PDF/SVG; selected residue keys equal exactly the two chosen keys; no smoothed series exists. Any `partial` result fails acceptance and must be fixed before packaging.

- [ ] **Step 5: Inspect one real RMSD and one real RMSF image**

Use local image inspection to confirm white background, no grid, four black spines, serif/bold English labels, black/red multi-series palette where applicable and visibly dense/jagged data. Then use Windows simulator/Computer Use on the final GUI to confirm:

- “大论文图” is visible and initially unchecked;
- four child choices are initially unchecked;
- unit defaults to Å and exposes nm/both;
- “打开大论文图” exists and starts disabled.

- [ ] **Step 6: Safely remove only acceptance artifacts**

```powershell
$sourceRoot = (Resolve-Path -LiteralPath '.').Path
$resolvedAccept = (Resolve-Path -LiteralPath $accept).Path
$leaf = Split-Path -Leaf $resolvedAccept
if (-not $resolvedAccept.StartsWith($sourceRoot + [IO.Path]::DirectorySeparatorChar)) {
    throw "验收目录不在源码根目录内：$resolvedAccept"
}
if (-not $leaf.StartsWith('_codex_accept_big_thesis_v0601_')) {
    throw "拒绝清理非验收目录：$resolvedAccept"
}
Remove-Item -LiteralPath $resolvedAccept -Recurse -Force
foreach ($original in @(
    'C:\Users\name is zyj\Desktop\md.tpr',
    'C:\Users\name is zyj\Desktop\dimer_check.xtc',
    'C:\Users\name is zyj\Desktop\IR-14_yintong_out_1.-6.5.complex.pdb'
)) {
    if (-not (Test-Path -LiteralPath $original -PathType Leaf)) {
        throw "原始测试文件缺失：$original"
    }
}
```

- [ ] **Step 7: Rebuild and verify the source archive**

```powershell
.\.test-venv\Scripts\python.exe packaging/build_release_archives.py --source-only
```

Copy the verified 0.6.01 source archive to `dist/final_v0601/AutoGMX-Source-v0.6.01-final.zip`, compute SHA-256, and reject an archive containing any path matching:

```text
.analysis_cache, analysis_standalone, big_thesis_plot_manifest.json,
_codex_accept, __pycache__, *.pyc, .test-venv, prior dist archives,
md.tpr, md.xtc, dimer_check.xtc, md.gro, md.edr
```

- [ ] **Step 8: Verify fresh extraction**

Extract to a temporary directory outside the archive tree and run:

```powershell
python -m pytest <verify-root>\tests\test_release_v0601.py -q -p no:cacheprovider
python -m py_compile <verify-root>\analysis\big_thesis_plotting.py <verify-root>\app\gui\main_window.py
```

Delete the extraction directory after success. Keep only final zip/SHA-256 and source changes.

- [ ] **Step 9: Commit only when Git is available**

```powershell
git add tests/test_release_v0601.py
git commit -m "release: verify big thesis plots in AutoGMX 0.6.01"
```

Do not add generated archives unless the repository explicitly tracks release binaries.

---

## Plan Self-Review Result

- Spec coverage: independent/default-off UI, four selectable families, Å/nm/both, English labels, isolated renderer, original plots unchanged, raw/peak-preserving points, four formats, current-run `produced` XVG filtering, selected-residue manifest/key validation, combined/per-residue outputs, stale-output removal, cache/manifest/partial failure, exclusive-run failure semantics, safe open button, all-frame real-data fallback, cleanup and release rebuild all have assigned tasks.
- Placeholder scan: the plan contains no `TBD`, `TODO`, illustrative ellipsis, comment-only test body, “similar to another task”, or deferred error-handling instruction. The only `...` token is Python's valid variable-length tuple type syntax.
- Type consistency: `BigThesisPlotRequest` field names are identical in Tasks 1–5; public workflow is consistently `run_big_thesis_plots`; nested summary key and root directory are consistently `big_thesis_plots`; GUI flag is consistently `big_thesis_plots`.
