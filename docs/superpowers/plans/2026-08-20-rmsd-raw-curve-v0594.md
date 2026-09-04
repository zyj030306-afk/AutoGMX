# AutoGMX 0.5.94 RMSD Raw-Curve Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make every RMSD time-series figure show only the raw RMSD curve with the approved labels while preserving three independent replica curves, all exports, numerical data, MD workflow, trajectories, and checkpoints.

**Architecture:** Keep the change in the two existing Matplotlib paths. `analysis.plotting.plot_xvg` detects RMSD inputs and selects a raw-only presentation profile; `analysis.ensemble.write_raw_rmsd_rmsf` passes the approved RMSD labels and legend location to the existing replica overlay helper. All parsing, CSV export, insight generation, MD orchestration, and checkpoint code remain untouched.

**Tech Stack:** Python 3.12, Matplotlib, pytest, standard-library ZIP/SHA256 tooling.

## Global Constraints

- Target version is exactly `0.5.94`.
- Single-trajectory title is `RMSD`; x-axis is `Time (ns)`; y-axis is `RMSD (nm)`; upper-left legend is `RMSD (nm)`.
- Single-trajectory RMSD shows one raw curve and no mean line, moving average, or statistics text box.
- Three-replica RMSD keeps three unaveraged curves with upper-left `Replica 1`, `Replica 2`, and `Replica 3` legend entries.
- Preserve PNG, SVG, PDF, TIFF, CSV, `.analysis.json`, and `.analysis.md` outputs.
- Do not change RMSD values, XVG inputs, MDP/TPR, MD commands, trajectories, `.cpt`, command checkpoints, or recovery behavior.
- The source tree has no usable Git metadata, so no commit steps can be executed.

---

### Task 1: Lock the approved RMSD presentation with failing tests

**Files:**
- Create: `tests/test_rmsd_raw_plot_v0594.py`
- Test: `tests/test_scientific_report_v0524.py`
- Test: `tests/test_ensemble_analysis_v0593.py`

**Interfaces:**
- Consumes: `analysis.plotting.plot_xvg(Path, Path) -> list[Path]`, `analysis.standalone.export_xvg_to_csv(Path, Path) -> Path | None`, and `analysis.ensemble.write_raw_rmsd_rmsf(Mapping[int, Path], Path) -> dict[str, Any]`.
- Produces: regression checks for exact labels, legend position, line counts, unchanged raw values, and retained exports.

- [ ] **Step 1: Add a deterministic XVG fixture and figure-capture helper**

```python
def _rmsd_xvg(path: Path, values: list[float]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '@ title "Backbone RMSD"\n'
        '@ xaxis  label "Time (ps)"\n'
        '@ yaxis  label "RMSD (nm)"\n'
        '@ s0 legend "Backbone"\n'
        + "\n".join(f"{index * 1000} {value:.8f}" for index, value in enumerate(values))
        + "\n",
        encoding="utf-8",
    )
    return path

def _capture_saves(monkeypatch: pytest.MonkeyPatch, module: object) -> list[tuple[Path, object]]:
    captured: list[tuple[Path, object]] = []
    original = module._save_figure
    def capture(fig: object, output_base: Path) -> list[Path]:
        captured.append((Path(output_base), fig.axes[0]))
        return original(fig, output_base)
    monkeypatch.setattr(module, "_save_figure", capture)
    return captured
```

- [ ] **Step 2: Add the single-trajectory raw-only regression test**

```python
def test_single_rmsd_plot_is_raw_only_with_exact_labels(tmp_path: Path, monkeypatch) -> None:
    values = [0.1 + index * 0.001 for index in range(60)]
    source = _rmsd_xvg(tmp_path / "analysis" / "rmsd" / "receptor_backbone.xvg", values)
    captured = _capture_saves(monkeypatch, plotting)
    outputs = plotting.plot_xvg(source, tmp_path / "figures" / "rmsd")
    ax = captured[0][1]
    assert ax.get_title() == "RMSD"
    assert ax.get_xlabel() == "Time (ns)"
    assert ax.get_ylabel() == "RMSD (nm)"
    assert len(ax.lines) == 1
    assert list(ax.lines[0].get_ydata()) == pytest.approx(values)
    assert list(ax.lines[0].get_xdata()) == pytest.approx(list(range(60)))
    assert [text.get_text() for text in ax.get_legend().get_texts()] == ["RMSD (nm)"]
    assert ax.get_legend()._loc == 2
    assert ax.texts == []
    assert {path.suffix for path in outputs} == {".png", ".svg", ".pdf", ".tiff"}
    assert all(path.is_file() and path.stat().st_size > 0 for path in outputs)
    assert (tmp_path / "figures" / "rmsd.analysis.json").is_file()
    assert (tmp_path / "figures" / "rmsd.analysis.md").is_file()
```

- [ ] **Step 3: Add CSV preservation and non-RMSD scope checks**

```python
def test_rmsd_csv_keeps_source_numbers(tmp_path: Path) -> None:
    values = [0.11, 0.22, 0.33]
    source = _rmsd_xvg(tmp_path / "analysis" / "rmsd" / "receptor_backbone.xvg", values)
    csv_path = export_xvg_to_csv(source, tmp_path / "data" / "rmsd.csv")
    rows = list(csv.reader(csv_path.open(encoding="utf-8")))
    assert [float(row[1]) for row in rows[1:]] == pytest.approx(values)

def test_non_rmsd_plot_keeps_existing_statistics_layers(tmp_path: Path, monkeypatch) -> None:
    source = _rmsd_xvg(tmp_path / "gyration" / "receptor.xvg", [0.1 + i * 0.001 for i in range(60)])
    source.write_text(source.read_text(encoding="utf-8").replace("RMSD", "Radius of gyration"), encoding="utf-8")
    captured = _capture_saves(monkeypatch, plotting)
    plotting.plot_xvg(source, tmp_path / "figures" / "gyration")
    ax = captured[0][1]
    assert len(ax.lines) == 3
    assert any(text.get_text().startswith("Key result") for text in ax.texts)
```

- [ ] **Step 4: Add the three-replica exact-presentation test**

```python
def test_three_replica_rmsd_keeps_three_raw_curves_and_exact_labels(tmp_path: Path, monkeypatch) -> None:
    roots = {}
    for replica in (1, 2, 3):
        root = tmp_path / f"replica_{replica:03d}"
        roots[replica] = root
        _rmsd_xvg(root / "rmsd" / "receptor_backbone.xvg", [0.1 * replica, 0.2 * replica])
        _rmsd_xvg(root / "rmsf" / "receptor_residue.xvg", [0.1 * replica, 0.2 * replica])
    captured = _capture_saves(monkeypatch, ensemble)
    result = ensemble.write_raw_rmsd_rmsf(roots, tmp_path / "plots")
    ax = next(ax for base, ax in captured if base.name == "rmsd_replicas_raw")
    assert ax.get_title() == "RMSD"
    assert ax.get_xlabel() == "Time (ns)"
    assert ax.get_ylabel() == "RMSD (nm)"
    assert len(ax.lines) == 3
    assert [line.get_label() for line in ax.lines] == ["Replica 1", "Replica 2", "Replica 3"]
    assert ax.get_legend()._loc == 2
    assert all(Path(result["rmsd"][kind]).is_file() for kind in (
        "png", "svg", "pdf", "tiff", "csv", "analysis_json", "analysis_markdown"
    ))
```

- [ ] **Step 5: Run the new tests and confirm they fail for presentation mismatches**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_rmsd_raw_plot_v0594.py -q
```

Expected: FAIL because 0.5.93 still draws mean/moving-average/statistics layers and uses older labels.

### Task 2: Implement the smallest RMSD-only plotting change

**Files:**
- Modify: `analysis/plotting.py:300`
- Modify: `analysis/ensemble.py:159`
- Modify: `analysis/ensemble.py:297`

**Interfaces:**
- Consumes: parsed XVG path and metadata already returned by `read_xvg`.
- Produces: unchanged `plot_xvg` and `write_raw_replica_curves` return types; one optional `legend_loc: str = "best"` keyword on the replica helper.

- [ ] **Step 1: Detect RMSD once inside `plot_xvg`**

```python
is_rmsd = (
    "rmsd" in {part.casefold() for part in path.parts}
    or "rmsd" in path.stem.casefold()
    or "rmsd" in data["ylabel"].casefold()
)
```

- [ ] **Step 2: Reuse the existing raw line and gate only derived visual layers**

For RMSD, set the single-series label to `RMSD (nm)`. Keep the existing raw `ax.plot`. Wrap only `ax.axhline`, `_moving_average`, its smoothed `ax.plot`, and the `ax.text` statistics box in `if not is_rmsd`.

- [ ] **Step 3: Apply exact RMSD labels and legend**

```python
if is_rmsd:
    ax.set_xlabel("Time (ns)")
    ax.set_ylabel("RMSD (nm)")
    ax.set_title("RMSD")
    ax.legend(loc="upper left", frameon=False, fontsize=6)
else:
    ax.set_xlabel(xlabel)
    ax.set_ylabel(data["ylabel"])
    ax.set_title(title or data["title"])
```

Do not change `derive_figure_insight`, `write_figure_insight`, `_time_axis`, `_save_figure`, or CSV code.

- [ ] **Step 4: Scope the three-replica legend location through one optional parameter**

```python
def write_raw_replica_curves(..., legend_loc: str = "best") -> dict[str, str]:
    ...
    ax.legend(frameon=False, ncol=min(3, len(series)), loc=legend_loc)
```

The RMSD call in `write_raw_rmsd_rmsf` passes:

```python
title="RMSD", x_label="Time (ns)", y_label="RMSD (nm)",
time_axis=True, legend_loc="upper left",
```

RMSF retains the default `best` placement and all existing behavior.

- [ ] **Step 5: Run focused plotting and ensemble tests**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_rmsd_raw_plot_v0594.py tests\test_scientific_report_v0524.py tests\test_analysis_upgrade_v0532.py tests\test_ensemble_analysis_v0593.py -q
```

Expected: PASS.

### Task 3: Synchronize 0.5.94 release metadata and documentation

**Files:**
- Modify: `version.py`
- Modify: `pyproject.toml`
- Modify: `app/__init__.py`
- Modify: `workflow/__init__.py`
- Modify: `packaging/installer.iss`
- Modify: `packaging/installer.nsi`
- Modify: `packaging/build_release_archives.py`
- Modify: `README.md`
- Modify: `USER_GUIDE.md`
- Modify: `INSTALLATION.md`
- Modify: `MODIFICATION_NOTES.md`
- Create: `MODIFIED_FILES_V0594.md`
- Create after final tests: `PYTHON_TEST_REPORT_V0594.md`

**Interfaces:**
- Consumes: existing single-source version imports and source-archive builder.
- Produces: synchronized 0.5.94 identifiers and inclusion of the two new top-level release records.

- [ ] **Step 1: Replace only current/fallback release identifiers with `0.5.94`**

Update the six runtime/package defaults in `version.py`, `pyproject.toml`, both package fallback versions, and both installer fallback versions/comments. Do not rewrite historical 0.5.93 spec, plan, test names, or history sections.

- [ ] **Step 2: Add concise current-version documentation**

Add a 0.5.94 section to README, user guide, installation guide, and modification notes stating the exact labels, raw-only single curve, preserved three-replica curves/exports, and unchanged numerical/MD/checkpoint behavior. Change current download examples to `AutoGMX-Source-v0.5.94.zip`; retain the 0.5.93 history section.

- [ ] **Step 3: Add the modified-file manifest and include release records in packaging**

`MODIFIED_FILES_V0594.md` lists the two runtime plotting files, the new regression test, version/package/docs files, spec, plan, and release records. Add `MODIFIED_FILES_V0594.md` and `PYTHON_TEST_REPORT_V0594.md` to `SOURCE_FILES` directly after the v0.5.93 manifest entry.

- [ ] **Step 4: Run version and packaging tests**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_installer_layer_v055.py tests\test_packaging_fusion_v055.py tests\test_deploy_layer_v055.py -q
```

Expected: PASS with project, app, workflow, source builder, and installer metadata resolving to 0.5.94.

### Task 4: Full verification and reviewed source release

**Files:**
- Create: `PYTHON_TEST_REPORT_V0594.md`
- Create: `dist/AutoGMX-Source-v0.5.94.zip`
- Create: `dist/AutoGMX-Source-v0.5.94.zip.sha256`

**Interfaces:**
- Consumes: the complete 0.5.94 source tree and archive builder.
- Produces: one verified source ZIP and matching lowercase SHA256 record.

- [ ] **Step 1: Compile the source tree**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m compileall -q analysis app config configs environment installer packaging tests virtualization workflow *.py
```

Expected: exit code 0.

- [ ] **Step 2: Run the complete test suite**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest -q
```

Expected: all tests pass. Record the exact passed/skipped/warning counts and elapsed time in `PYTHON_TEST_REPORT_V0594.md`.

- [ ] **Step 3: Render and visually inspect a deterministic RMSD PNG**

Use only the selected Python/Matplotlib backend to generate a sample through `plot_xvg`. Inspect the resulting PNG for one raw line, exact title/axes, unobscured curve, and upper-left legend.

- [ ] **Step 4: Build and internally verify the source archive**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' packaging\build_release_archives.py --source-only
```

Expected outputs:

```text
dist/AutoGMX-Source-v0.5.94.zip
dist/AutoGMX-Source-v0.5.94.zip.sha256
```

The builder must re-open the archive and validate the top-level prefix, manifest version, unique entries, sizes, per-file hashes, and deflate compression.

- [ ] **Step 5: Independently verify SHA256 and packaged regression tests**

Recalculate SHA256 with `Get-FileHash`, compare it byte-for-byte with the `.sha256` record, extract the ZIP to a temporary directory, and run the focused 0.5.94 regression/version/packaging tests from the extracted tree. The extracted tests must pass without reading files from the development source tree.
