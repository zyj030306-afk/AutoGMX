# AutoGMX Multi-Replica Equal-Weight Ensemble Analysis Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在不覆盖任何单重复结果的前提下，把 2 个及以上独立 MD 重复按相同时间窗、相同帧数和等权原则联合分析，并额外输出三条未经跨重复平均的 RMSD/RMSF 曲线、统一 PCA/聚类/FEL、逐重复后汇总的矩阵结果以及带重复边界映射的 VMD 轨迹。

**Architecture:** 保留 `analysis/pipeline.py` 现有“逐重复完整分析”主流程，新建聚焦于跨重复一致性、等权抽帧、联合统计与轨迹输出的 `analysis/ensemble.py`。联合阶段只消费已验证的 `analysis/replica_NNN` 结果和生产 TPR/XTC，不重新解释三个重复为连续轨迹；每个联合子步骤都使用 `CheckpointStore` 的独立输入指纹，写入 `analysis/ensemble/`、`plots/ensemble/` 和 `reports/ensemble_analysis.*`。

**Tech Stack:** Python 3.10+、GROMACS 2020+（现有命令包装）、MDAnalysis 2.7+、NumPy、SciPy、Matplotlib、PySide6、PyYAML、pytest。

## Global Constraints

- 目标版本固定为 `0.5.93`；保持 Python 3.10+ 与 GROMACS 2020+ 兼容。
- 三个独立重复等权，每个重复总权重相同；当前只接受 `analysis.replica_weighting: equal`。
- 联合轨迹不是连续 300 ns 动力学，禁止跨重复边界计算扩散、时间自相关、驻留时间或速率常数。
- 统计单位是独立重复，不把帧数冒充重复数；不得生成帧级伪置信区间。
- 单重复项目或 `analysis.combine_replicates: false` 时保持 0.5.92 行为。
- 不覆盖 `analysis/replica_NNN`、`plots/replica_NNN`、原始生产轨迹、项目配置或 `.cpt`。
- 用户停止时保留已完成联合子步骤；续跑仅复用输入和输出指纹均匹配的结果。
- 最终只新增一个 `dist/AutoGMX-Source-v0.5.93.zip` 与一个匹配的 `.sha256`；旧发布包不删除。
- 当前源码目录不是独立 Git 仓库，不初始化仓库、不伪造提交；每个任务以测试通过作为恢复检查点。

---

## File Structure

- Create `analysis/ensemble.py`: 联合输入模型、严格一致性检查、等权抽帧、原始曲线合图、联合轨迹、共同 PCA/聚类/FEL、DCCM/接触图/二级结构汇总、报告数据模型。
- Modify `analysis/pipeline.py`: 在所有单重复分析完成后调用联合阶段，接入 checkpoint、进度、ETA 和总报告，不再让旧 `analysis_ensemble` 标记同时承担联合构象分析。
- Modify `analysis/matrices.py`: 增加 Fisher-z DCCM 与同形矩阵等权汇总的最小纯函数。
- Modify `analysis/plotting.py`: 增加多重复原始轨迹叠加图、联合分布图、按 replica 着色的 PCA/FEL 图。
- Modify `analysis/vmd_integration.py`: 识别 `combined_equal_weight.xtc` 和 `replica_boundaries.json`，在 VMD 会话中显示重复边界说明。
- Modify `workflow/config.py`, `configs/default.yaml`, `config/workflow_template_standard.yaml`: 新字段默认值与严格验证。
- Modify `app/gui/main_window.py`: MD 配置页新增联合分析与合并轨迹复选框并持久化；分析状态显示联合子步骤和 ETA。
- Modify `workflow/reporting.py`, `README.md`, `MODIFICATION_NOTES.md`: 报告和用户文档明确统计单位与边界限制。
- Create `tests/test_ensemble_analysis_v0593.py`: 纯函数、联合阶段、恢复、图、轨迹映射和错误门槛测试。
- Modify `tests/test_md_state_machine_v0541.py`, `tests/test_config_mdp.py`, `tests/test_vmd_integration_v0540.py`: 集成回归。

---

### Task 1: Configuration, GUI and equal-frame contract

**Files:**
- Modify: `configs/default.yaml`
- Modify: `config/workflow_template_standard.yaml`
- Modify: `workflow/config.py`
- Modify: `app/gui/main_window.py`
- Test: `tests/test_ensemble_analysis_v0593.py`
- Test: `tests/test_config_mdp.py`

**Interfaces:**
- Produces: `ensemble_analysis_options(config: Mapping[str, Any]) -> dict[str, Any]` in `analysis/ensemble.py` in Task 2.
- Persists: `analysis.combine_replicates: bool`, `analysis.generate_combined_replica_trajectory: bool`, `analysis.replica_weighting: str`.
- Default rule: missing `combine_replicates` means `simulation.replicas >= 2`; explicitly saved `false` remains false.

- [ ] **Step 1: Write failing configuration tests**

```python
def test_multi_replica_defaults_to_equal_weight_ensemble() -> None:
    config = load_yaml(default_config_path())
    config["simulation"]["replicas"] = 3
    options = ensemble_analysis_options(config)
    assert options == {
        "enabled": True,
        "generate_combined_trajectory": True,
        "weighting": "equal",
    }

def test_invalid_replica_weighting_is_rejected() -> None:
    config = load_yaml(default_config_path())
    config["analysis"]["replica_weighting"] = "frames"
    with pytest.raises(ConfigurationError, match="replica_weighting"):
        validate_config(config, require_files=False)
```

- [ ] **Step 2: Run tests and confirm the missing interface/validation failures**

Run: `python -m pytest tests/test_ensemble_analysis_v0593.py tests/test_config_mdp.py -q`

Expected: FAIL because `analysis.ensemble` and the three configuration fields do not exist.

- [ ] **Step 3: Add defaults and strict validation**

Add to packaged defaults and the standard three-replica template:

```yaml
analysis:
  combine_replicates: true
  generate_combined_replica_trajectory: true
  replica_weighting: equal
```

Add to `validate_config`:

```python
analysis = config.get("analysis", {})
if not isinstance(analysis, Mapping):
    raise ConfigurationError("analysis must be a mapping")
if str(analysis.get("replica_weighting", "equal")).lower() != "equal":
    raise ConfigurationError("analysis.replica_weighting currently supports equal only")
```

- [ ] **Step 4: Add MD wizard controls and persistence**

Create two checkboxes near the replica count:

```python
self.combine_replicates = QCheckBox("等权联合分析多个重复")
self.combine_replicates.setChecked(self.replicas.value() >= 2)
self.generate_combined_replica_trajectory = QCheckBox("生成带重复边界的 VMD 合并轨迹")
self.generate_combined_replica_trajectory.setChecked(True)
self.generate_combined_replica_trajectory.setEnabled(self.combine_replicates.isChecked())
self.combine_replicates.toggled.connect(
    self.generate_combined_replica_trajectory.setEnabled
)
```

Persist without changing any MD parameters:

```python
config["analysis"].update({
    "combine_replicates": self.combine_replicates.isChecked(),
    "generate_combined_replica_trajectory": (
        self.generate_combined_replica_trajectory.isChecked()
        and self.combine_replicates.isChecked()
    ),
    "replica_weighting": "equal",
})
```

- [ ] **Step 5: Run focused configuration and Qt source tests**

Run: `python -m pytest tests/test_ensemble_analysis_v0593.py tests/test_config_mdp.py tests/test_qt_md_controls_v0537.py -q`

Expected: PASS; single-replica configuration remains valid and explicit `false` is preserved.

---

### Task 2: Ensemble manifest, identity validation and deterministic equal sampling

**Files:**
- Create: `analysis/ensemble.py`
- Modify: `analysis/__init__.py`
- Test: `tests/test_ensemble_analysis_v0593.py`

**Interfaces:**
- Produces `ReplicaAnalysisInput`, `FrameRecord`, `EnsemblePlan` dataclasses.
- Produces `ensemble_analysis_options(config)`, `build_ensemble_plan(project_root, config, summaries)`, `write_frame_map(plan, output)`.
- Consumes per-replica `analysis_sampling.json`, `processed/md_fit.xtc`, production TPR and `analysis_summary.json`.

- [ ] **Step 1: Write failing equal-frame and validation tests**

```python
def test_equal_sampling_uses_smallest_available_frame_count() -> None:
    indices = equal_frame_indices([11, 8, 5], max_frames=7)
    assert [len(item) for item in indices] == [5, 5, 5]
    assert indices[0][0] == 0 and indices[0][-1] == 10
    assert indices[2] == [0, 1, 2, 3, 4]

def test_atom_identity_difference_blocks_ensemble() -> None:
    with pytest.raises(ValidationError, match="atom identity"):
        validate_atom_identities([
            [(1, "ALA", "N"), (1, "ALA", "CA")],
            [(1, "ALA", "N"), (1, "GLY", "CA")],
        ])
```

- [ ] **Step 2: Run tests and verify failures**

Run: `python -m pytest tests/test_ensemble_analysis_v0593.py -q`

Expected: FAIL with missing functions.

- [ ] **Step 3: Implement immutable data contracts**

```python
@dataclass(frozen=True)
class ReplicaAnalysisInput:
    replica: int
    topology: Path
    trajectory: Path
    energy: Path
    analysis_root: Path
    summary: Path

@dataclass(frozen=True)
class FrameRecord:
    combined_frame: int
    replica: int
    replica_frame: int
    original_time_ps: float
    display_time_ps: float
    trajectory: str

@dataclass(frozen=True)
class EnsemblePlan:
    replicas: tuple[ReplicaAnalysisInput, ...]
    frame_indices: tuple[tuple[int, ...], ...]
    frame_times_ps: tuple[tuple[float, ...], ...]
    frames_per_replica: int
    reference_structure: Path
    fit_selection: str
```

- [ ] **Step 4: Implement deterministic index selection and option migration**

```python
def equal_frame_indices(frame_counts: Sequence[int], max_frames: int) -> list[list[int]]:
    if not frame_counts or min(frame_counts) < 2:
        raise ValidationError("Each replica needs at least two frames")
    target = min(frame_counts)
    if max_frames > 0:
        target = min(target, max_frames)
    return [
        [round(i * (count - 1) / (target - 1)) for i in range(target)]
        for count in frame_counts
    ]

def ensemble_analysis_options(config: Mapping[str, Any]) -> dict[str, Any]:
    replicas = max(1, int(config.get("simulation", {}).get("replicas", 1)))
    analysis = config.get("analysis", {})
    enabled = bool(analysis.get("combine_replicates", replicas >= 2))
    return {
        "enabled": enabled and replicas >= 2,
        "generate_combined_trajectory": bool(
            analysis.get("generate_combined_replica_trajectory", True)
        ),
        "weighting": str(analysis.get("replica_weighting", "equal")).lower(),
    }
```

- [ ] **Step 5: Implement atom/time/group consistency checks and manifest output**

Use MDAnalysis to read atom tuples `(resid, resname, name)` and trajectory times. Require identical tuple order, a shared configured time window, the same fit/index group, finite monotonically increasing times, and at least two valid frames per replica. Prefer `06_em/em.gro` only when its atom identity exactly matches the production topology; otherwise use replica 1's validated analysis reference and record the fallback reason.

Write `ensemble_manifest.json` with original frame counts, selected indices, common frame count, equal `1/N` weights, selected time window, common reference and input fingerprints. Write `frame_replica_map.csv` with this exact header:

```text
combined_frame,replica,replica_frame,original_time_ps,display_time_ps,trajectory
```

- [ ] **Step 6: Run focused tests**

Run: `python -m pytest tests/test_ensemble_analysis_v0593.py -q`

Expected: PASS for unequal frame counts, two-frame minimum, exact boundary mapping, atom order mismatch and time-window mismatch.

---

### Task 3: Raw per-replica RMSD/RMSF overlays and scalar ensemble statistics

**Files:**
- Modify: `analysis/ensemble.py`
- Modify: `analysis/plotting.py`
- Test: `tests/test_ensemble_analysis_v0593.py`

**Interfaces:**
- Produces `plot_raw_replica_curves(series, output_base, *, x_label, y_label, title)`.
- Produces `aggregate_replica_metrics(replica_roots, output_dir, plots_dir) -> dict[str, Any]`.
- Outputs `rmsd_replicas_raw.csv/png/pdf/svg/tiff`, `rmsf_replicas_raw.csv/png/pdf/svg/tiff`, `aggregate_metrics.csv` and per-metric overlay/distribution figures.

- [ ] **Step 1: Write failing RMSD/RMSF plot tests**

```python
def test_raw_rmsd_and_rmsf_keep_three_independent_curves(tmp_path: Path) -> None:
    outputs = write_raw_rmsd_rmsf(_three_replica_xvgs(tmp_path), tmp_path / "plots")
    rmsd = read_xvg(Path(outputs["rmsd_csv"]))
    rmsf = read_xvg(Path(outputs["rmsf_csv"]))
    assert len(rmsd["columns"]) == 4
    assert len(rmsf["columns"]) == 4
    assert "mean" not in Path(outputs["rmsd_csv"]).read_text(encoding="utf-8").lower()
    assert "mean" not in Path(outputs["rmsf_csv"]).read_text(encoding="utf-8").lower()
```

- [ ] **Step 2: Implement aligned-by-X multi-series CSV and Nature-style overlays**

The raw RMSD plot uses each replica's original time axis in ns. The raw RMSF plot uses the common residue/atom index and rejects mismatched axes instead of interpolating residues. Do not draw a cross-replica mean on either raw plot. Reuse `COLORBLIND`, `_publication_style` and `_save_figure`.

- [ ] **Step 3: Implement replica-level scalar statistics**

For RMSD, gyration, SASA, H-bond, distance, contacts and EDR terms, calculate each replica's time-series mean first. Then write across-replica arithmetic mean, sample SD, min/max and an exploratory 95% Student-t interval only when at least three independent replicas exist. Store `n_replicas`; never use the number of frames as `n`.

```python
record = {
    "metric": metric,
    "n_replicas": len(values),
    "replica_means": values,
    "mean": statistics.fmean(values),
    "sample_standard_deviation": statistics.stdev(values),
    "exploratory_t95": [lower, upper],
}
```

- [ ] **Step 4: Run figure and statistics tests**

Run: `python -m pytest tests/test_ensemble_analysis_v0593.py tests/test_figure_reporting_v0533.py -q`

Expected: PASS; raw figures contain exactly one line per replica and no mean curve; `n_replicas == 3` in aggregate statistics.

---

### Task 4: Common-reference trajectory, VMD session and boundary mapping

**Files:**
- Modify: `analysis/ensemble.py`
- Modify: `analysis/vmd_integration.py`
- Test: `tests/test_ensemble_analysis_v0593.py`
- Test: `tests/test_vmd_integration_v0540.py`

**Interfaces:**
- Produces `write_equal_weight_trajectory(plan, output_xtc, mapping_csv, boundaries_json, runner) -> dict[str, str]`.
- Produces `prepare_ensemble_vmd_session(...)` or extends the existing session renderer with optional `replica_boundaries`.

- [ ] **Step 1: Write failing mapping and VMD tests**

```python
def test_combined_trajectory_map_round_trips_replica_boundaries(tmp_path: Path) -> None:
    result = write_equal_weight_trajectory(_plan(tmp_path), ...)
    rows = list(csv.DictReader(Path(result["frame_map"]).open(encoding="utf-8")))
    assert [int(row["replica"]) for row in rows] == [1, 1, 2, 2, 3, 3]
    boundaries = json.loads(Path(result["boundaries"]).read_text(encoding="utf-8"))
    assert boundaries["segments"][1]["start_frame"] == 2
    assert boundaries["continuous_dynamics"] is False
```

- [ ] **Step 2: Write exact equal-frame XTC with common-reference alignment**

Load each fitted/PBC-corrected trajectory independently. Align the configured Backbone/C-alpha selection to the same validated reference with Kabsch rotation, then write selected full-system frames to one XTC. Assign monotonically increasing display times solely for viewer compatibility; retain original time in `frame_replica_map.csv`.

The output `replica_boundaries.json` must contain:

```json
{
  "schema_version": 1,
  "continuous_dynamics": false,
  "warning": "Replica boundaries are not physical time-continuity points.",
  "segments": [
    {"replica": 1, "start_frame": 0, "end_frame": 999,
     "display_start_ps": 0.0, "display_end_ps": 9990.0}
  ]
}
```

- [ ] **Step 3: Extend the VMD Tcl session**

When boundary metadata is supplied, load `combined_equal_weight.xtc`, print each segment and set the VMD window title/status text to “equal-weight replica ensemble; boundaries are not continuous dynamics”. Do not change raw or per-replica VMD paths.

- [ ] **Step 4: Run trajectory and VMD tests**

Run: `python -m pytest tests/test_ensemble_analysis_v0593.py tests/test_vmd_integration_v0540.py -q`

Expected: PASS; any combined frame can be mapped back to a replica, original frame and original time.

---

### Task 5: Unified PCA, clustering and free-energy landscape

**Files:**
- Modify: `analysis/ensemble.py`
- Modify: `analysis/plotting.py`
- Test: `tests/test_ensemble_analysis_v0593.py`

**Interfaces:**
- Produces `run_unified_conformational_analysis(plan, output_dir, plots_dir) -> dict[str, Any]`.
- Outputs `pca/projections.csv`, `pca/model.npz`, `clustering/assignments.csv`, `clustering/populations.csv`, `free_energy_landscape/fel.npz` plus plots.

- [ ] **Step 1: Write failing common-model tests**

```python
def test_unified_pca_keeps_replica_labels_and_one_basis(tmp_path: Path) -> None:
    result = run_unified_conformational_analysis(_synthetic_plan(tmp_path), ...)
    rows = list(csv.DictReader(Path(result["pca_projection_csv"]).open(encoding="utf-8")))
    assert {int(row["replica"]) for row in rows} == {1, 2, 3}
    model = np.load(result["pca_model"])
    assert model["components"].shape[0] >= 2
    assert model["fit_count"] == 6
```

- [ ] **Step 2: Implement one equal-weight PCA model**

Flatten common Backbone/C-alpha coordinates after common-reference alignment. Fit one centered SVD model to the concatenated equal-frame matrix, save mean/components/eigenvalues, and project all frames while preserving `replica`, `original_time_ps` and `combined_frame`.

- [ ] **Step 3: Implement deterministic unified clustering**

Use SciPy `kmeans2` on standardized PC1/PC2 coordinates with a fixed seed derived from the ensemble input fingerprint. Choose `k` in `2..min(8, sqrt(n_frames))` using the best finite silhouette score. Write total occupancy and per-replica occupancy so no long trajectory receives extra weight.

- [ ] **Step 4: Implement FEL on the common projection**

Build a two-dimensional equal-weight histogram of PC1/PC2 and calculate `F = -kBT ln(P/Pmax)`. Save replica-colored projections and a common landscape; label it “sampling conformational probability landscape, not binding free energy”.

- [ ] **Step 5: Run unified-model tests**

Run: `python -m pytest tests/test_ensemble_analysis_v0593.py tests/test_energy_landscape_v055.py -q`

Expected: PASS; PCA is fit once, every output frame has a replica label, and cluster populations sum to one globally and within each replica.

---

### Task 6: DCCM, residue-contact and secondary-structure aggregation

**Files:**
- Modify: `analysis/matrices.py`
- Modify: `analysis/ensemble.py`
- Test: `tests/test_ensemble_analysis_v0593.py`
- Test: `tests/test_analysis_matrices_v055.py`

**Interfaces:**
- Produces `fisher_z_mean_dccm(matrices)`, `equal_mean_matrices(matrices)`.
- Produces `aggregate_replica_matrices(replica_summaries, output_dir, plots_dir) -> dict[str, Any]`.

- [ ] **Step 1: Write failing Fisher-z and shape tests**

```python
def test_dccm_is_fisher_z_averaged_per_replica() -> None:
    matrices = [np.array([[1.0, 0.5], [0.5, 1.0]]),
                np.array([[1.0, 0.0], [0.0, 1.0]]),
                np.array([[1.0, -0.5], [-0.5, 1.0]])]
    merged = fisher_z_mean_dccm(matrices)
    assert merged[0, 1] == pytest.approx(0.0, abs=1e-12)
    assert np.allclose(np.diag(merged), 1.0)

def test_matrix_shape_difference_is_rejected() -> None:
    with pytest.raises(ValueError, match="shape"):
        equal_mean_matrices([np.zeros((2, 2)), np.zeros((3, 3))])
```

- [ ] **Step 2: Implement DCCM aggregation**

Convert every replica covariance to DCCM first with existing `dccm_from_covariance`. Clip off-diagonal `r` to `[-0.999999, 0.999999]`, apply `arctanh`, average equally, apply `tanh`, then restore diagonal to 1. This never reads across an artificial trajectory boundary.

- [ ] **Step 3: Implement contact and DSSP occupancy aggregation**

Parse each same-shape residue distance/contact matrix and secondary-structure output independently, convert each to per-replica occupancy/fraction, then average the three occupancy matrices/tables. Reject residue-axis mismatches and report missing optional analyses without deleting successful single-replica data.

- [ ] **Step 4: Run matrix regressions**

Run: `python -m pytest tests/test_ensemble_analysis_v0593.py tests/test_analysis_matrices_v055.py -q`

Expected: PASS; DCCM uses Fisher-z, and contact/DSSP values are means of replica occupancies rather than pooled-frame counts.

---

### Task 7: Pipeline integration, checkpoints, progress/ETA and reporting

**Files:**
- Modify: `analysis/pipeline.py`
- Modify: `workflow/reporting.py`
- Modify: `app/gui/main_window.py`
- Test: `tests/test_ensemble_analysis_v0593.py`
- Modify: `tests/test_md_state_machine_v0541.py`
- Modify: `tests/test_resume_recovery_v0571.py`

**Interfaces:**
- Produces `run_ensemble_analysis(project_root, config, summaries, runner, checkpoints, progress) -> dict[str, Any]`.
- `progress(message: str, completed_steps: int, total_steps: int, metadata: Mapping[str, Any])` writes `ensemble_progress.json` atomically.
- Uses checkpoint names `ensemble_manifest`, `ensemble_raw_curves`, `ensemble_trajectory`, `ensemble_conformations`, `ensemble_matrices`, `ensemble_report`.

- [ ] **Step 1: Write failing enable/disable and recovery tests**

```python
def test_pipeline_runs_ensemble_after_all_replica_summaries(monkeypatch, tmp_path: Path) -> None:
    calls = []
    monkeypatch.setattr(analysis_pipeline, "run_ensemble_analysis",
                        lambda *args, **kwargs: calls.append("ensemble") or {"status": "complete"})
    result = analysis_pipeline.analyze_project(...three_replicas...)
    assert calls == ["ensemble"]
    assert result["ensemble_analysis"]["status"] == "complete"

def test_changed_frame_limit_invalidates_only_ensemble_steps(tmp_path: Path) -> None:
    first = _run_ensemble(tmp_path, max_frames=100)
    second = _run_ensemble(tmp_path, max_frames=50)
    assert _replica_markers_unchanged(tmp_path)
    assert second["manifest"]["frames_per_replica"] == 50
```

- [ ] **Step 2: Integrate after independent replica analysis**

Rename the current scalar-only final marker to `analysis_replica_summary` for new projects while retaining recovery support for old `analysis_ensemble`. Call the new ensemble stage only after all validated replica summaries exist. When disabled, return the existing scalar summary unchanged.

- [ ] **Step 3: Add atomic progress and calibrated ETA**

Write progress fields:

```json
{
  "status": "running",
  "phase": "ensemble",
  "current_step": "unified_pca",
  "steps_completed": 3,
  "steps_total": 6,
  "replicas_processed": 3,
  "replicas_total": 3,
  "elapsed_seconds": 42.1,
  "estimated_remaining_seconds": 31.5,
  "eta_confidence": "medium"
}
```

Estimate remaining time from completed weighted substeps; never let displayed progress move backward. On cancellation write `status: cancelled`, keep valid checkpoints and let a resume begin at the first missing or invalid child marker.

- [ ] **Step 4: Generate ensemble reports**

Write `reports/ensemble_analysis.json` and `.md` containing per-replica time windows/frame counts/weights, raw RMSD/RMSF links, scalar statistics, PCA/cluster/FEL summaries, matrix summaries, MM/PBSA replica-level aggregation, convergence warnings and the non-continuity warning. Extend `workflow/reporting.py` to link these reports when present.

- [ ] **Step 5: Surface the ensemble phase in the GUI**

When `ensemble_progress.json` exists, the analysis/MD monitoring panel displays `联合分析 · <current_step>`, percent, processed replicas and numeric ETA. The VMD action chooses `analysis/ensemble/combined_equal_weight.xtc` only when its manifest and boundary file validate; otherwise it retains existing per-replica selection behavior.

- [ ] **Step 6: Run integration and resume tests**

Run: `python -m pytest tests/test_ensemble_analysis_v0593.py tests/test_md_state_machine_v0541.py tests/test_resume_recovery_v0571.py -q`

Expected: PASS; old projects gain only the new ensemble stage, and existing single-replica results/checkpoints remain unchanged.

---

### Task 8: Documentation, version 0.5.93, full validation and release

**Files:**
- Modify: `README.md`
- Modify: `MODIFICATION_NOTES.md`
- Modify: `version.py`
- Modify: `workflow/__init__.py`
- Modify: `pyproject.toml`
- Modify: packaging metadata files found by the existing release-version tests
- Create: `dist/AutoGMX-Source-v0.5.93.zip`
- Create: `dist/AutoGMX-Source-v0.5.93.zip.sha256`

**Interfaces:**
- Release version must resolve to `0.5.93` from every code and packaging source.
- Archive SHA file format remains `<lowercase sha256>  AutoGMX-Source-v0.5.93.zip`.

- [ ] **Step 1: Update user documentation**

Replace the obsolete README statement that multi-replica mode analyzes only replica 1. Document the three GUI options, output tree, equal-weight frame rule, raw RMSD/RMSF plots, VMD boundary mapping, resume behavior and prohibited cross-boundary interpretations.

- [ ] **Step 2: Record the release note**

Prepend a `0.5.93` section stating that the feature changes post-processing only; it does not change force fields, MDP, TPR, integration, trajectories, checkpoints or MD numerical results.

- [ ] **Step 3: Synchronize version sources and run version tests**

Run: `python -m pytest tests/test_release_version_sync.py -q`

Expected: PASS with every source reporting `0.5.93`.

- [ ] **Step 4: Compile the complete Python tree**

Run: `python -m compileall -q .`

Expected: exit code 0; no syntax or encoding errors.

- [ ] **Step 5: Run focused and full regression suites**

Run: `python -m pytest tests/test_ensemble_analysis_v0593.py tests/test_md_state_machine_v0541.py tests/test_analysis_matrices_v055.py tests/test_vmd_integration_v0540.py tests/test_resume_recovery_v0571.py -q`

Run: `python -m pytest -q`

Expected: all tests pass; no skipped failure caused by the new feature.

- [ ] **Step 6: Build exactly one new release archive and verify it**

Use the repository's existing source-release script if present; otherwise use PowerShell `Compress-Archive` with the same top-level layout as 0.5.92. Exclude `__pycache__`, `.pytest_cache`, temporary outputs, existing `dist/*.zip`, user projects, trajectories and `.cpt` files. Compute SHA256 with `Get-FileHash`, write the matching `.sha256`, extract to a temporary directory and rerun version/import smoke tests from the extracted copy.

- [ ] **Step 7: Final artifact audit**

Verify that the only 0.5.93 deliverables are:

```text
dist/AutoGMX-Source-v0.5.93.zip
dist/AutoGMX-Source-v0.5.93.zip.sha256
```

Report the archive size, SHA256, compile count, focused test count and full pytest count.

---

## Self-Review Record

- Spec coverage: configuration, equal time/frame rules, atom identity, raw RMSD/RMSF, scalar statistics, combined VMD trajectory, PCA/clustering/FEL, DCCM, contact/DSSP, MM/PBSA replica aggregation, checkpoints, stop/resume, progress/ETA, reports and release are each assigned to a task.
- Placeholder scan: no deferred placeholders, unspecified error handling or undefined neighboring interface remains.
- Type consistency: `EnsemblePlan` is produced in Task 2 and consumed in Tasks 4–5; all progress callbacks and output directory names are consistent with the design spec.
- Scientific consistency: all joint coordinate analyses use equal frames and one shared model; DCCM/contact/DSSP are calculated per replica first; raw RMSD/RMSF never gain a cross-replica mean line.
- Compatibility: explicit disable and single-replica branches are tested; 0.5.92 checkpoints and outputs are only read/adopted after validation and are never overwritten.
