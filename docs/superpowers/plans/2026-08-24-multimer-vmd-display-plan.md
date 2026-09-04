# Multimer VMD Display Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add automatically enabled, user-overridable multimer PBC processing to AutoGMX's complete-trajectory VMD workflow while retaining the full solvent/ion system.

**Architecture:** A topology-only detector reports the number of protein chains to the analysis GUI. The GUI freezes the user's multimer choice into the existing VMD worker, and the backend selects either the unchanged monomer pipeline or a new `whole → cluster(Complex) → center → fit` pipeline. Session signatures and manifests record the mode so expensive trajectory outputs are reused only when scientifically and operationally compatible.

**Tech Stack:** Python 3.9+, PySide6, MDAnalysis, GROMACS `gmx trjconv`, pytest.

## Global Constraints

- Detection of two or more protein chains defaults the checkbox on; users can turn it off.
- The cluster group is `Complex`: all protein chains plus all recognized ligands.
- Every conversion writes `System`; solvent and ions remain in the trajectory but do not participate in clustering.
- Multimer mode changes only VMD visualization artifacts, never original trajectories or scientific analysis inputs.
- Raw VMD mode never silently applies or ignores multimer processing; it warns before continuing without PBC correction.
- Multimer conversion preserves every stored trajectory frame and never adds `-skip` or `-dt`.
- Existing solvent/ion visibility, VMD frame-step, memory safety, autoplay, cancellation, and thread-safety behavior must remain intact.
- AutoGMX version becomes exactly `0.5.98` in all release identifiers.
- The source directory has no `.git`; do not initialize or mutate repository metadata without user approval. At each commit checkpoint, record changed files and run the named tests instead.

---

### Task 1: Topology-only protein-chain detection

**Files:**
- Modify: `analysis/vmd_integration.py`
- Create: `tests/test_vmd_multimer_v0598.py`

**Interfaces:**
- Produces: `ProteinChainDetection(count: int | None, source: str, warning: str | None)`.
- Produces: `detect_protein_chain_count(topology: Path) -> ProteinChainDetection`.
- Consumed by: Task 4 GUI input refresh.

- [ ] **Step 1: Write failing detector tests**

```python
def test_detects_two_protein_segments(monkeypatch, tmp_path):
    topology = tmp_path / "md.tpr"
    topology.write_bytes(b"tpr")
    monkeypatch.setitem(sys.modules, "MDAnalysis", fake_mda(
        protein_segments=("Protein_chain_A", "Protein_chain_B"),
        chain_ids=("A", "B"),
    ))
    result = detect_protein_chain_count(topology)
    assert result.count == 2
    assert result.source == "protein_segments"
    assert result.warning is None


def test_detector_falls_back_to_chain_ids(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "MDAnalysis", fake_mda(
        protein_segments=(), chain_ids=("A", "B"),
    ))
    result = detect_protein_chain_count(tmp_path / "md.tpr")
    assert result.count == 2
    assert result.source == "protein_chain_ids"


def test_detector_failure_is_nonfatal(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "MDAnalysis", failing_mda("unsupported TPR"))
    result = detect_protein_chain_count(tmp_path / "md.tpr")
    assert result.count is None
    assert result.source == "unavailable"
    assert "unsupported TPR" in result.warning
```

- [ ] **Step 2: Run the detector tests and verify failure**

Run: `py -m pytest tests/test_vmd_multimer_v0598.py -k detector -q`

Expected: FAIL because `ProteinChainDetection` and `detect_protein_chain_count` do not exist.

- [ ] **Step 3: Implement the detector**

```python
@dataclass(frozen=True)
class ProteinChainDetection:
    count: int | None
    source: str
    warning: str | None = None


def detect_protein_chain_count(topology: Path) -> ProteinChainDetection:
    try:
        import MDAnalysis as mda
        universe = mda.Universe(str(Path(topology).resolve()), topology_format="TPR")
        protein = universe.select_atoms("protein")
        if len(protein) == 0:
            return ProteinChainDetection(0, "protein_segments")
        segments = {
            str(segment.segid).strip()
            for segment in protein.segments
            if len(segment.atoms.select_atoms("protein")) > 0
        }
        segments.discard("")
        if segments:
            return ProteinChainDetection(len(segments), "protein_segments")
        chain_ids = {str(value).strip() for value in protein.chainIDs}
        chain_ids.discard("")
        if chain_ids:
            return ProteinChainDetection(len(chain_ids), "protein_chain_ids")
        return ProteinChainDetection(None, "unavailable", "TPR 未提供可区分的蛋白链标识。")
    except Exception as exc:  # topology detection is advisory
        return ProteinChainDetection(None, "unavailable", str(exc))
```

- [ ] **Step 4: Run detector tests**

Run: `py -m pytest tests/test_vmd_multimer_v0598.py -k detector -q`

Expected: PASS for two segments, one segment, chain-ID fallback, no protein, and parser failure.

- [ ] **Step 5: Record checkpoint**

Record changed files: `analysis/vmd_integration.py`, `tests/test_vmd_multimer_v0598.py`.

---

### Task 2: Dedicated full-frame multimer trajectory pipeline

**Files:**
- Modify: `analysis/trajectory.py`
- Modify: `tests/test_vmd_integration_v0540.py`
- Modify: `tests/test_vmd_multimer_v0598.py`

**Interfaces:**
- Modifies: `prepare_full_viewer_trajectory(gmx: str, tpr: Path, trajectory: Path, index: Path, output_dir: Path, groups: Mapping[str, int | None], runner: CommandRunner, *, multimer_mode: bool = False) -> dict[str, Path]`.
- Monomer result retains `centered`, `nojump`, `fitted`, `structure`, and `index`.
- Multimer result provides `whole`, `clustered`, `centered`, `fitted`, `structure`, and `index`.
- Consumed by: Task 3 session preparation.

- [ ] **Step 1: Add failing command-sequence tests**

```python
def test_multimer_viewer_pipeline_clusters_complex_and_keeps_system(tmp_path):
    tpr = tmp_path / "topol.tpr"
    xtc = tmp_path / "md.xtc"
    index = tmp_path / "index.ndx"
    for path in (tpr, xtc, index):
        path.write_bytes(b"input")
    runner = RecordingRunner(_gro_text())
    outputs = prepare_full_viewer_trajectory(
        "gmx", tpr, xtc, index, tmp_path / "session",
        {"System": 0, "Complex": 8, "Solute": 1, "Backbone": 5, "Receptor": 3},
        runner, multimer_mode=True,
    )
    commands = [call[0] for call in runner.calls]
    assert len(commands) == 5
    assert [next(value for value in command if value in {"whole", "cluster", "mol", "rot+trans"})
            for command in commands[:4]] == ["whole", "cluster", "mol", "rot+trans"]
    assert runner.calls[1][1]["stdin"] == "8\n0\n"
    assert all("-skip" not in command and "-dt" not in command for command in commands)
    assert all("nojump" not in command for command in commands)
    assert outputs["clustered"].name == "viewer_cluster.xtc"


def test_existing_monomer_pipeline_is_unchanged(tmp_path):
    # Existing v0.5.97 assertion remains exact: four commands and separate nojump/fit.
```

- [ ] **Step 2: Run trajectory tests and verify failure**

Run: `py -m pytest tests/test_vmd_integration_v0540.py tests/test_vmd_multimer_v0598.py -k "viewer_pipeline or complete_viewer" -q`

Expected: FAIL because `multimer_mode` is not accepted.

- [ ] **Step 3: Implement the multimer branch**

```python
def prepare_full_viewer_trajectory(
    gmx: str,
    tpr: Path,
    trajectory: Path,
    index: Path,
    output_dir: Path,
    groups: Mapping[str, int | None],
    runner: CommandRunner,
    *,
    multimer_mode: bool = False,
) -> dict[str, Path]:
    if type(multimer_mode) is not bool:
        raise ValueError("多聚体显示选项必须是布尔值。")
    # Resolve System, Complex, and fit groups once.
    whole = intermediate / "viewer_whole.xtc"
    clustered = intermediate / "viewer_cluster.xtc"
    centered = intermediate / "viewer_center.xtc"
    runner.run(
        [gmx, "trjconv", "-s", str(tpr), "-f", str(trajectory),
         "-n", str(index), "-o", str(whole), "-pbc", "whole"],
        cwd=output_dir,
        stdin=f"{system_group}\n",
        required_inputs=[tpr, trajectory, index],
        expected_outputs=[whole],
    )
    runner.run(
        [gmx, "trjconv", "-s", str(tpr), "-f", str(whole),
         "-n", str(index), "-o", str(clustered), "-pbc", "cluster"],
        cwd=output_dir,
        stdin=f"{center_group}\n{system_group}\n",
        required_inputs=[tpr, whole, index],
        expected_outputs=[clustered],
    )
    runner.run(
        [gmx, "trjconv", "-s", str(tpr), "-f", str(clustered),
         "-n", str(index), "-o", str(centered), "-pbc", "mol",
         "-center", "-ur", "compact"],
        cwd=output_dir,
        stdin=f"{center_group}\n{system_group}\n",
        required_inputs=[tpr, clustered, index],
        expected_outputs=[centered],
    )
    # Reuse the existing fit and first-frame export commands.
```

Keep the current v0.5.97 monomer command block behind `if not multimer_mode`. Put the shown whole/cluster/center block behind the `else`; then execute the shared fit and dump blocks with `centered` as their input.

- [ ] **Step 4: Run trajectory tests**

Run: `py -m pytest tests/test_vmd_integration_v0540.py tests/test_vmd_multimer_v0598.py -k "viewer_pipeline or complete_viewer" -q`

Expected: PASS; monomer remains four commands, multimer is five commands, and every output selection is `System`.

- [ ] **Step 5: Record checkpoint**

Record changed files: `analysis/trajectory.py`, `tests/test_vmd_integration_v0540.py`, `tests/test_vmd_multimer_v0598.py`.

---

### Task 3: Session signatures, cache migration, manifests, and Tcl reporting

**Files:**
- Modify: `analysis/vmd_integration.py`
- Modify: `tests/test_vmd_visibility_autoplay_v0597.py`
- Modify: `tests/test_vmd_memory_safety_v0596.py`
- Modify: `tests/test_vmd_multimer_v0598.py`

**Interfaces:**
- Modifies: `_session_signature(inputs, *, gmx, mode, viewer_multimer_mode=False)`.
- Modifies: `render_vmd_tcl(components, *, trajectory_type="xtc", replica_boundaries=None, frame_step=1, show_solvent_and_ions=False, multimer_mode=False)`.
- Modifies: `prepare_vmd_session(inputs, output_dir, *, gmx, runner, installation=None, progress=None, mode="processed", enforce_disk_space=True, viewer_frame_step=1, viewer_frame_step_source="manual", viewer_show_solvent_and_ions=False, viewer_multimer_mode=False, detected_protein_chain_count=None, multimer_detection_source="unavailable")`.
- Produces manifest fields defined in the approved design.

- [ ] **Step 1: Write failing session and cache tests**

```python
def test_signature_tracks_multimer_mode(tmp_path):
    normal, normal_payload = _session_signature(
        inputs, gmx="gmx", mode="processed", viewer_multimer_mode=False,
    )
    multimer, multimer_payload = _session_signature(
        inputs, gmx="gmx", mode="processed", viewer_multimer_mode=True,
    )
    assert normal != multimer
    assert normal_payload["pbc_pipeline"] == "whole-center -> nojump -> rot+trans fit"
    assert multimer_payload["pbc_pipeline"] == "whole -> cluster(Complex) -> mol-center -> rot+trans fit"


def test_multimer_manifest_records_detection_and_cluster_group(tmp_path, monkeypatch):
    result = prepare_vmd_session(
        inputs, output, gmx="gmx", runner=runner,
        viewer_multimer_mode=True,
        detected_protein_chain_count=2,
        multimer_detection_source="protein_segments",
        enforce_disk_space=False,
    )
    assert result["viewer_multimer_mode"] is True
    assert result["detected_protein_chain_count"] == 2
    assert result["multimer_cluster_group"] == "Complex"


```

In the same test module, construct one valid revision-one manifest from the first monomer run. Assert a second monomer run performs zero commands and rewrites it to revision two. Then restore the revision-one fixture, request `viewer_multimer_mode=True`, and assert five conversion commands run and `reused` is false.

- [ ] **Step 2: Run session tests and verify failure**

Run: `py -m pytest tests/test_vmd_visibility_autoplay_v0597.py tests/test_vmd_memory_safety_v0596.py tests/test_vmd_multimer_v0598.py -k "signature or cache or manifest or multimer" -q`

Expected: FAIL on missing arguments, fields, and processing revision.

- [ ] **Step 3: Implement mode-aware signatures and manifests**

```python
MONOMER_PBC_PIPELINE = "whole-center -> nojump -> rot+trans fit"
MULTIMER_PBC_PIPELINE = "whole -> cluster(Complex) -> mol-center -> rot+trans fit"
VMD_PROCESSING_REVISION = 2


payload["viewer_multimer_mode"] = viewer_multimer_mode
payload["pbc_pipeline"] = (
    MULTIMER_PBC_PIPELINE
    if mode == "processed" and viewer_multimer_mode
    else MONOMER_PBC_PIPELINE if mode == "processed" else "raw"
)
```

Pass the frozen mode into `prepare_full_viewer_trajectory`. Build `output_paths` from the keys actually present so multimer mode never expects `outputs["nojump"]`. Pass `multimer_mode` into `render_vmd_tcl`, and add:

```tcl
puts "AutoGMX VMD multimer display: on"
```

- [ ] **Step 4: Implement guarded revision-one migration**

Before comparing old and new signature payloads:

```python
if (
    old_comparable.get("vmd_processing_revision") == 1
    and new_comparable.get("vmd_processing_revision") == 2
    and new_comparable.get("viewer_multimer_mode") is False
    and "viewer_multimer_mode" not in old_comparable
):
    old_comparable["vmd_processing_revision"] = 2
    old_comparable["viewer_multimer_mode"] = False
    migrated_from_processing_revision = 1
```

Accept this normalization only after validating the stored old signature and all output fingerprints. Do not normalize when the requested mode is multimer. Rewrite the manifest with revision 2 after safe migration.

- [ ] **Step 5: Run backend regressions**

Run: `py -m pytest tests/test_vmd_integration_v0540.py tests/test_vmd_visibility_autoplay_v0597.py tests/test_vmd_memory_safety_v0596.py tests/test_vmd_multimer_v0598.py -q`

Expected: PASS, including solvent visibility reuse without trajectory reprocessing.

- [ ] **Step 6: Record checkpoint**

Record changed files: `analysis/vmd_integration.py`, `analysis/trajectory.py`, and the four VMD test modules.

---

### Task 4: Analysis GUI detection, override, worker wiring, and raw warning

**Files:**
- Modify: `app/gui/main_window.py`
- Create: `tests/test_vmd_multimer_gui_v0598.py`
- Modify: `tests/test_vmd_visibility_gui_v0597.py`
- Modify: `tests/test_vmd_progress_thread_safety_v0595.py`

**Interfaces:**
- Consumes: `detect_protein_chain_count(topology)` from Task 1.
- Passes frozen values to `VmdSessionWorker`: `viewer_multimer_mode`, `detected_protein_chain_count`, and `multimer_detection_source`.
- Produces GUI members: `vmd_multimer_mode` and `vmd_multimer_status`.

- [ ] **Step 1: Write failing GUI wiring tests**

```python
def test_multimer_controls_are_wired_through_worker():
    assert 'QCheckBox("多聚体显示（保持全部蛋白链和配体聚合）")' in GUI_SOURCE
    assert "self.vmd_multimer_mode.setEnabled(not busy)" in GUI_SOURCE
    assert "viewer_multimer_mode" in WORKER_SOURCE
    assert "self.vmd_multimer_mode.isChecked()" in STARTUP_SOURCE


def test_two_detected_chains_default_on(monkeypatch, qtbot, page, inputs):
    monkeypatch.setattr(
        "analysis.vmd_integration.detect_protein_chain_count",
        lambda _path: ProteinChainDetection(2, "protein_segments"),
    )
    page._inputs = inputs
    page._refresh_multimer_detection()
    assert page.vmd_multimer_mode.isChecked() is True
    assert "检测到 2 条蛋白链" in page.vmd_multimer_status.text()


def test_raw_mode_contains_explicit_multimer_warning():
    assert "原始轨迹不会聚合多聚体" in STARTUP_SOURCE
    assert "原始模式不会执行多聚体聚合或 PBC 修复" in STARTUP_SOURCE
    assert "multimer_mode = False" in STARTUP_SOURCE
```

- [ ] **Step 2: Run GUI tests and verify failure**

Run: `py -m pytest tests/test_vmd_multimer_gui_v0598.py tests/test_vmd_visibility_gui_v0597.py tests/test_vmd_progress_thread_safety_v0595.py -q`

Expected: FAIL because controls and worker fields are absent.

- [ ] **Step 3: Add GUI controls and refresh helper**

```python
self.vmd_multimer_mode = QCheckBox("多聚体显示（保持全部蛋白链和配体聚合）")
self.vmd_multimer_mode.setChecked(False)
self.vmd_multimer_mode.setToolTip(
    "只修正周期性边界下的 VMD 视觉显示，不改变分析结果，也不能证明多聚体保持结合。"
)
self.vmd_multimer_status = QLabel("尚未检测蛋白链数量。")
self.vmd_multimer_status.setObjectName("Hint")
```

Add `_refresh_multimer_detection()` and call it after `discover_inputs` and when clearing files. The helper sets the default once per newly selected topology; normal checkbox clicks remain user-controlled.

- [ ] **Step 4: Freeze values before starting the thread**

```python
multimer_mode = self.vmd_multimer_mode.isChecked()
chain_count = self._vmd_protein_chain_detection.count
detection_source = self._vmd_protein_chain_detection.source
```

Pass those plain values through `VmdSessionWorker.__init__` into `prepare_vmd_session`; never read widgets from `run()`.

- [ ] **Step 5: Add explicit raw-mode warning**

```python
if mode == "raw" and multimer_mode:
    answer = QMessageBox.question(
        self,
        "原始轨迹不会聚合多聚体",
        "原始模式不会执行多聚体聚合或 PBC 修复；请使用“准备完整轨迹并用 VMD 打开”获得稳定显示。仍要打开原始轨迹吗？",
        QMessageBox.Yes | QMessageBox.No,
        QMessageBox.No,
    )
    if answer != QMessageBox.Yes:
        return
    multimer_mode = False
```

For the existing equal-weight ensemble raw override, set `multimer_mode=False` and append an explicit log line instead of showing an unnecessary second prompt.

- [ ] **Step 6: Run GUI and thread-safety regressions**

Run: `py -m pytest tests/test_vmd_multimer_gui_v0598.py tests/test_vmd_visibility_gui_v0597.py tests/test_vmd_progress_thread_safety_v0595.py tests/test_vmd_memory_safety_v0596.py -q`

Expected: PASS; controls disable while busy, worker receives immutable values, and old solvent/animation controls remain correct.

- [ ] **Step 7: Record checkpoint**

Record changed files: `app/gui/main_window.py` and the GUI/thread test modules.

---

### Task 5: Version 0.5.98, user documentation, full regression, and release records

**Files:**
- Modify: `version.py`
- Modify: `pyproject.toml`
- Modify: `packaging/installer.iss`
- Modify: `packaging/installer.nsi`
- Modify: `README.md`
- Modify: `USER_GUIDE.md`
- Modify: `packaging/build_release_archives.py`
- Create: `tests/test_release_v0598.py`
- Create: `MODIFIED_FILES_V0598.md`
- Create: `PYTHON_TEST_REPORT_V0598.md`

**Interfaces:**
- Produces one synchronized public version: `0.5.98`.
- Produces release-source records discoverable by `packaging.build_release_archives.source_paths()`.

- [ ] **Step 1: Copy and update the release-contract test**

```python
def test_all_current_version_identifiers_are_v0598():
    installer_iss = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8")
    installer_nsi = (ROOT / "packaging" / "installer.nsi").read_text(encoding="utf-8")
    assert version.__version__ == "0.5.98"
    assert app.__version__ == "0.5.98"
    assert workflow.__version__ == "0.5.98"
    assert project["project"]["version"] == "0.5.98"
    assert 'AppVersion "0.5.98"' in installer_iss
    assert '!define APP_VERSION "0.5.98"' in installer_nsi
```

- [ ] **Step 2: Run the release test and verify failure**

Run: `py -m pytest tests/test_release_v0598.py -q`

Expected: FAIL because files still advertise 0.5.97.

- [ ] **Step 3: Synchronize version identifiers and user docs**

Set all release identifiers to `0.5.98`. Add a concise README and user-guide section explaining automatic detection, manual override, `Complex` clustering, retained solvent/ions, and the raw-mode warning.

- [ ] **Step 4: Run focused VMD tests**

Run: `py -m pytest tests/test_vmd_integration_v0540.py tests/test_vmd_memory_safety_v0596.py tests/test_vmd_visibility_autoplay_v0597.py tests/test_vmd_visibility_gui_v0597.py tests/test_vmd_progress_thread_safety_v0595.py tests/test_vmd_multimer_v0598.py tests/test_vmd_multimer_gui_v0598.py tests/test_release_v0598.py -q`

Expected: PASS.

- [ ] **Step 5: Run the complete Python test suite**

Run: `py -m pytest -q`

Expected: PASS. If platform-specific tests skip due unavailable optional tools, record exact skip counts and reasons.

- [ ] **Step 6: Write release records from actual results**

`MODIFIED_FILES_V0598.md` lists every modified/created source and test file with its role. `PYTHON_TEST_REPORT_V0598.md` records the exact Python executable, test commands, pass/fail/skip counts, and timestamp; do not claim tests that were not run.

- [ ] **Step 7: Verify source-archive contract**

Run: `py -m pytest tests/test_release_v0598.py -q`

Expected: PASS and both v0.5.98 release records are included by `source_paths()`.

- [ ] **Step 8: Build source archive and checksum**

Run: `py packaging/build_release_archives.py`

Expected: a v0.5.98 source ZIP and matching SHA-256 in the configured release output. Do not build or install the Windows EXE unless separately requested or required by the existing release command.

- [ ] **Step 9: Final checkpoint**

Record the complete changed-file list, focused/full test results, archive path, byte size, and SHA-256. Because this extracted source has no Git metadata, report that no commit was created.
