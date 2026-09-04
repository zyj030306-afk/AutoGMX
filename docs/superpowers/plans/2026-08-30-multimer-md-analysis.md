# Multimer MD and Analysis Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add one persisted, user-overridable multimer mode that drives MD post-processing, automatic and standalone analysis, selected-residue metrics, big-thesis plots, animation, and VMD through the same all-protein-plus-all-ligand PBC aggregation workflow.

**Architecture:** Introduce a dependency-light multimer topology contract that produces stable per-chain, per-ligand, and `Multimer_Aggregate` atom groups. Preserve the existing `Complex` meaning, route one frozen `multimer_mode` through project and standalone requests, and make both numerical and viewer trajectory preparation consume the same `whole → cluster(Multimer_Aggregate) → mol-center → rot+trans fit` contract. Chain/component-specific analysis files eliminate cross-chain and cross-ligand plot connections.

**Tech Stack:** Python 3.11+, PySide6, MDAnalysis, GROMACS `trjconv`/`rms`/`rmsf`, NumPy, Matplotlib, PyYAML, pytest.

## Global Constraints

- Do not add inter-chain restraints, virtual bonds, distance restraints, or any force that keeps the multimer together.
- Do not overwrite, move, rename, or delete user TPR/XTC/EDR/PDB/GRO files.
- `Multimer_Aggregate` contains every selected protein chain and every selected ligand; solvent and ions remain in `System` but are excluded from aggregation.
- Preserve the existing `Complex = receptor + primary ligand` semantics.
- Multimer processing is exactly `whole → cluster(Multimer_Aggregate) → mol-center(Multimer_Aggregate) → rot+trans fit(Backbone)` with `System` as every output group.
- A failed multimer preparation must fail the requesting analysis; it must never fall back to monomer data or an old cache.
- A manual checkbox change wins over automatic detection until a new input structure or dataset is loaded.
- Existing monomer behavior and outputs remain backward compatible.
- Real-file acceptance is read-only and verifies before/after size, mtime, and SHA256.

---

## File Structure

- Create `analysis/multimer.py`: immutable topology/group contracts, TPR inspection, group fingerprinting, and index-group payload construction.
- Modify `workflow/system_builder.py`: emit project-built `Multimer_Aggregate`, per-chain, per-chain-backbone, and per-ligand atom groups without changing `Complex`.
- Modify `analysis/trajectory.py`: shared multimer/monomer PBC preparation contract.
- Modify `analysis/vmd_integration.py`: consume the shared group/pipeline contract and record the aggregate fingerprint.
- Modify `analysis/standalone.py` and `analysis/pipeline.py`: freeze and propagate `multimer_mode`, build/validate groups, and invalidate incompatible caches.
- Modify `analysis/standard.py`: add whole-multimer, per-chain, and per-ligand RMSD/RMSF tasks.
- Modify `analysis/plotting.py` and `analysis/big_thesis_plotting.py`: split legacy non-monotonic RMSF x ranges and preserve component boundaries.
- Modify `analysis/residue_workflow.py`: rename the viewer-only flag to the shared numerical `multimer_mode` contract.
- Modify `app/gui/main_window.py`: MD-page control, dataset draft persistence, batch freezing, worker wiring, and user-facing status.
- Modify `configs/default.yaml` and `workflow/config.py`: defaults, validation, and legacy migration.
- Add `tests/test_multimer_contract_v0602.py`, `tests/test_multimer_analysis_v0602.py`, and `tests/test_multimer_gui_v0602.py`.
- Update user/release documentation and version metadata for `0.6.02`.

---

### Task 1: Configuration, migration, and immutable multimer topology contract

**Files:**
- Create: `analysis/multimer.py`
- Modify: `configs/default.yaml`
- Modify: `workflow/config.py`
- Test: `tests/test_multimer_contract_v0602.py`

**Interfaces:**
- Produces: `MultimerAtomGroup(name: str, label: str, atom_indices: tuple[int, ...], kind: str, component_id: str | None)`.
- Produces: `MultimerTopology(protein_groups, protein_backbone_groups, ligand_groups, source, warning)` with `protein_chain_count`, `aggregate_indices`, and `aggregate_fingerprint` properties.
- Produces: `inspect_tpr_multimer(topology: Path, ligand_resnames: Sequence[str]) -> MultimerTopology`.
- Produces: `migrate_multimer_analysis_config(project_data: Mapping[str, Any], merged: MutableMapping[str, Any], *, topology: Path | None = None) -> None`.
- Consumes later: stable source values `structure-auto`, `tpr-auto`, `user`, `legacy-auto-migration`, `unavailable`.

- [ ] **Step 1: Write failing contract and migration tests**

```python
def test_multimer_topology_aggregates_all_chains_and_ligands(monkeypatch, tmp_path):
    topology = tmp_path / "md.tpr"
    topology.write_bytes(b"tpr")
    monkeypatch.setitem(sys.modules, "MDAnalysis", fake_universe(
        proteins={"C": (1, 2, 3), "D": (4, 5, 6)},
        backbones={"C": (1, 2), "D": (4, 5)},
        ligands={"L01:1": (7, 8), "L02:2": (9, 10)},
    ))
    result = inspect_tpr_multimer(topology, ("L01", "L02"))
    assert result.protein_chain_count == 2
    assert result.aggregate_indices == tuple(range(1, 11))
    assert [group.name for group in result.protein_groups] == [
        "Protein_Chain_1", "Protein_Chain_2",
    ]
    assert [group.name for group in result.ligand_groups] == [
        "Ligand_Component_1", "Ligand_Component_2",
    ]


def test_legacy_config_without_key_migrates_from_selected_proteins(tmp_path):
    raw = {"components": {"proteins": ["chain_c", "chain_d"]}, "analysis": {}}
    merged = {"components": dict(raw["components"]), "analysis": {"multimer_mode": False}}
    migrate_multimer_analysis_config(raw, merged)
    assert merged["analysis"] == {
        "multimer_mode": True,
        "multimer_detection_source": "legacy-auto-migration",
        "detected_protein_chain_count": 2,
    }


def test_explicit_false_is_never_overwritten_by_migration():
    raw = {
        "components": {"proteins": ["chain_c", "chain_d"]},
        "analysis": {"multimer_mode": False, "multimer_detection_source": "user"},
    }
    merged = copy.deepcopy(raw)
    migrate_multimer_analysis_config(raw, merged)
    assert merged["analysis"]["multimer_mode"] is False
    assert merged["analysis"]["multimer_detection_source"] == "user"
```

- [ ] **Step 2: Run the focused tests and confirm they fail**

Run:

```powershell
python -m pytest tests/test_multimer_contract_v0602.py -q
```

Expected: collection fails because `analysis.multimer` does not exist.

- [ ] **Step 3: Add configuration defaults and strict validation**

Add to `configs/default.yaml`:

```yaml
analysis:
  multimer_mode: false
  multimer_detection_source: unavailable
  detected_protein_chain_count: null
```

In `workflow/config.py`, validate the boolean, source enumeration, and non-negative-or-null count before other analysis options. Call migration with raw `project_data` before the merged default can hide a missing key.

```python
MULTIMER_SOURCES = {
    "structure-auto", "tpr-auto", "user", "legacy-auto-migration", "unavailable",
}

if not isinstance(analysis.get("multimer_mode", False), bool):
    raise ConfigurationError("analysis.multimer_mode must be true or false")
source = str(analysis.get("multimer_detection_source", "unavailable"))
if source not in MULTIMER_SOURCES:
    raise ConfigurationError("analysis.multimer_detection_source is invalid")
count = analysis.get("detected_protein_chain_count")
if count is not None and (isinstance(count, bool) or not isinstance(count, int) or count < 0):
    raise ConfigurationError("analysis.detected_protein_chain_count must be null or a non-negative integer")
```

- [ ] **Step 4: Implement `analysis/multimer.py`**

Use one-based indices for GROMACS and stable segment/residue ordering. Split repeated ligand residue names by individual residue so two copies never become one plotting component.

```python
@dataclass(frozen=True)
class MultimerAtomGroup:
    name: str
    label: str
    atom_indices: tuple[int, ...]
    kind: str
    component_id: str | None = None


@dataclass(frozen=True)
class MultimerTopology:
    protein_groups: tuple[MultimerAtomGroup, ...]
    protein_backbone_groups: tuple[MultimerAtomGroup, ...]
    ligand_groups: tuple[MultimerAtomGroup, ...]
    source: str
    warning: str | None = None

    @property
    def protein_chain_count(self) -> int:
        return len(self.protein_groups)

    @property
    def aggregate_indices(self) -> tuple[int, ...]:
        return tuple(dict.fromkeys(
            index
            for group in (*self.protein_groups, *self.ligand_groups)
            for index in group.atom_indices
        ))
```

Raise a descriptive `ValueError` if multimer use is requested but the aggregate is empty, contains no protein, or omits a detected protein chain. Detection failures return `source="unavailable"` plus a warning so the GUI can still allow a manual choice.

- [ ] **Step 5: Run focused tests**

Run:

```powershell
python -m pytest tests/test_multimer_contract_v0602.py -q
```

Expected: all tests pass.

- [ ] **Step 6: Commit Task 1**

```powershell
git add analysis/multimer.py configs/default.yaml workflow/config.py tests/test_multimer_contract_v0602.py
git commit -m "feat: define shared multimer topology contract"
```

If the source directory is still not a Git repository, record `SKIPPED: no .git directory` in the task log and continue without initializing Git.

---

### Task 2: Generate correct project and standalone index groups

**Files:**
- Modify: `workflow/system_builder.py`
- Modify: `analysis/standalone.py`
- Modify: `analysis/vmd_integration.py`
- Test: `tests/test_multimer_contract_v0602.py`
- Test: `tests/test_vmd_multimer_v0598.py`

**Interfaces:**
- Consumes: `MultimerTopology` from Task 1.
- Produces: NDX groups `Multimer_Aggregate`, `Protein_Chain_N`, `Protein_Chain_N_Backbone`, and `Ligand_Component_N`.
- Preserves: `Complex = receptor + primary ligand` and `All_Ligands`.

- [ ] **Step 1: Add failing project-index tests**

```python
def test_project_index_keeps_complex_primary_only_and_aggregate_all_ligands(tmp_path):
    groups = write_project_analysis_index_for_test(
        tmp_path,
        receptor=(1, 2, 3, 4, 5, 6),
        protein_components=((1, 2, 3), (4, 5, 6)),
        primary_ligand=(7, 8),
        all_ligands=((7, 8), (9, 10)),
        solvent=(11, 12),
    )
    assert groups["Complex"] == (1, 2, 3, 4, 5, 6, 7, 8)
    assert groups["Multimer_Aggregate"] == tuple(range(1, 11))
    assert not set(groups["Multimer_Aggregate"]) & {11, 12}
```

Update viewer fixtures so `_viewer_groups()` supplies `Multimer_Aggregate`, and change expectations from group `9`/`Complex` to the new group number/name.

- [ ] **Step 2: Run tests and verify the missing group failure**

Run:

```powershell
python -m pytest tests/test_multimer_contract_v0602.py tests/test_vmd_multimer_v0598.py -q
```

Expected: failures reference missing `Multimer_Aggregate` or the old `Complex` stdin.

- [ ] **Step 3: Emit project groups without changing `Complex`**

In the topology-metadata block of `workflow/system_builder.py`, retain:

```python
extra_atom_groups["Complex"] = receptor + ligand
```

Then add stable component groups and the all-ligand aggregate:

```python
aggregate = list(dict.fromkeys([*receptor, *all_ligands]))
extra_atom_groups["Multimer_Aggregate"] = aggregate
for position, identifier in enumerate(roles["proteins"], 1):
    atoms = component_groups.get(identifier, [])
    extra_atom_groups[f"Protein_Chain_{position}"] = atoms
    extra_atom_groups[f"Protein_Chain_{position}_Backbone"] = [
        index for index in atoms if final_atoms[index - 1]["name"] in {"N", "CA", "C"}
    ]
for position, identifier in enumerate(roles["ligands"], 1):
    extra_atom_groups[f"Ligand_Component_{position}"] = component_groups.get(identifier, [])
```

Keep atom order stable and de-duplicate every generated union.

- [ ] **Step 4: Inject TPR-derived groups for standalone analysis and VMD**

Before `write_analysis_index`, inspect the TPR with Task 1 and pass its one-based atoms through `extra_atom_groups`. Always write `Multimer_Aggregate` when a valid protein aggregate exists, even if the current checkbox is off, so switching modes does not require altering user inputs.

```python
topology_groups = inspect_tpr_multimer(inputs.topology, inputs.ligand_resnames)
extra_atom_groups = {
    group.name: list(group.atom_indices)
    for group in (
        *topology_groups.protein_groups,
        *topology_groups.protein_backbone_groups,
        *topology_groups.ligand_groups,
    )
}
extra_atom_groups["Multimer_Aggregate"] = list(topology_groups.aggregate_indices)
```

If the user supplies an NDX, validate that its aggregate membership fingerprint matches the topology-derived union; write a run-owned augmented NDX instead of modifying the supplied file.

- [ ] **Step 5: Run focused index and existing VMD tests**

Run:

```powershell
python -m pytest tests/test_multimer_contract_v0602.py tests/test_vmd_multimer_v0598.py tests/test_standalone_analysis_v055.py -q
```

Expected: all tests pass; `Complex` assertions remain unchanged and viewer tests use `Multimer_Aggregate`.

- [ ] **Step 6: Commit Task 2**

```powershell
git add workflow/system_builder.py analysis/standalone.py analysis/vmd_integration.py tests/test_multimer_contract_v0602.py tests/test_vmd_multimer_v0598.py
git commit -m "fix: aggregate every multimer chain and ligand"
```

Skip and log the commit if Git is unavailable.

---

### Task 3: Share the multimer PBC pipeline between numerical analysis and VMD

**Files:**
- Modify: `analysis/trajectory.py`
- Modify: `analysis/vmd_integration.py`
- Test: `tests/test_multimer_analysis_v0602.py`
- Test: `tests/test_trajectory_preprocess_v0524.py`
- Test: `tests/test_vmd_multimer_v0598.py`

**Interfaces:**
- Produces: `MULTIMER_PBC_PIPELINE = "whole -> cluster(Multimer_Aggregate) -> mol-center -> rot+trans fit"` in `analysis.trajectory`.
- Changes: `preprocess_trajectory(..., multimer_mode: bool = False, aggregate_group: str = "Multimer_Aggregate")`.
- Changes: `prepare_full_viewer_trajectory(..., multimer_mode: bool = False, aggregate_group: str = "Multimer_Aggregate")`.
- Returns: `whole` and `clustered` paths only in multimer mode; `nojump` only in monomer mode.

- [ ] **Step 1: Write failing command-order and no-fallback tests**

```python
def test_numerical_multimer_preprocess_uses_four_stage_pipeline(tmp_path):
    runner = RecordingRunner()
    result = preprocess_trajectory(
        "gmx", tpr(tmp_path), xtc(tmp_path), ndx(tmp_path), tmp_path / "processed",
        groups_with_multimer(), runner, multimer_mode=True, frame_stride=5,
        start_ps=1000.0, end_ps=5000.0,
    )
    commands = [call.argv for call in runner.calls]
    assert command_modes(commands) == ["whole", "cluster", "mol-center", "fit", "dump"]
    assert runner.calls[1].stdin == f"{groups_with_multimer()['Multimer_Aggregate']}\n0\n"
    assert runner.calls[2].stdin == f"{groups_with_multimer()['Multimer_Aggregate']}\n0\n"
    assert all("nojump" not in command for command in commands)
    assert "-skip" in commands[0] and all("-skip" not in command for command in commands[1:])
    assert {"whole", "clustered", "centered", "fitted", "reference"} <= result.keys()


def test_multimer_missing_aggregate_never_falls_back(tmp_path):
    with pytest.raises(ValueError, match="Multimer_Aggregate"):
        preprocess_trajectory(
            "gmx", tpr(tmp_path), xtc(tmp_path), ndx(tmp_path), tmp_path / "processed",
            groups_without_multimer(), RecordingRunner(), multimer_mode=True,
        )
```

- [ ] **Step 2: Run the tests and confirm the old monomer command sequence**

Run:

```powershell
python -m pytest tests/test_multimer_analysis_v0602.py tests/test_trajectory_preprocess_v0524.py tests/test_vmd_multimer_v0598.py -q
```

Expected: new multimer numerical tests fail; existing monomer tests pass.

- [ ] **Step 3: Centralize constants and extend `preprocess_trajectory`**

Validate `type(multimer_mode) is bool`. In multimer mode, apply time/skip flags only to the initial `whole` command, use the aggregate for both `cluster` and center input, and output `System` every time. Do not create `md_nojump.xtc` in multimer mode.

```python
if multimer_mode:
    whole = output_dir / "md_whole.xtc"
    clustered = output_dir / "md_cluster.xtc"
    run_whole_with_bounds(...)
    run_cluster(whole, clustered, groups[aggregate_group], groups["System"])
    run_mol_center(clustered, centered, groups[aggregate_group], groups["System"])
    fit_input = centered
else:
    run_mol_center_with_bounds(...)
    run_nojump(...)
    fit_input = nojump
```

- [ ] **Step 4: Make VMD import the same constants and aggregate name**

Remove the VMD-local `MULTIMER_PBC_PIPELINE`, import it from `analysis.trajectory`, and change every manifest field from `Complex` to `Multimer_Aggregate`. Keep full-frame behavior by leaving `frame_stride=1`, no `-skip`, and no `-dt`.

- [ ] **Step 5: Run focused trajectory tests**

Run:

```powershell
python -m pytest tests/test_multimer_analysis_v0602.py tests/test_trajectory_preprocess_v0524.py tests/test_vmd_integration_v0540.py tests/test_vmd_multimer_v0598.py -q
```

Expected: all tests pass.

- [ ] **Step 6: Commit Task 3**

```powershell
git add analysis/trajectory.py analysis/vmd_integration.py tests/test_multimer_analysis_v0602.py tests/test_trajectory_preprocess_v0524.py tests/test_vmd_multimer_v0598.py
git commit -m "feat: share multimer PBC preprocessing"
```

Skip and log the commit if Git is unavailable.

---

### Task 4: Add the MD-project control and persist one authoritative mode

**Files:**
- Modify: `app/gui/main_window.py`
- Test: `tests/test_multimer_gui_v0602.py`

**Interfaces:**
- Produces: `ProjectPage.md_multimer_mode: QCheckBox`.
- Produces: `ProjectPage._md_multimer_user_override: bool`.
- Produces: `_refresh_md_multimer_detection(*, reset_override: bool) -> None`.
- Persists: `config["analysis"]["multimer_mode"]`, source, and detected count.

- [ ] **Step 1: Write failing offscreen MD-page tests**

```python
def test_md_page_auto_checks_two_protein_chains_and_user_cancel_sticks(project_page):
    project_page.receptor_components = [protein_component("C"), protein_component("D")]
    project_page._refresh_md_multimer_detection(reset_override=True)
    assert project_page.md_multimer_mode.isChecked() is True
    project_page.md_multimer_mode.setChecked(False)
    project_page._refresh_md_multimer_detection(reset_override=False)
    assert project_page.md_multimer_mode.isChecked() is False
    assert project_page._md_multimer_user_override is True


def test_md_page_saved_config_freezes_multimer_mode(project_page, valid_project_inputs):
    project_page.md_multimer_mode.setChecked(True)
    config = create_config_without_launch(project_page, valid_project_inputs)
    assert config["analysis"]["multimer_mode"] is True
    assert config["analysis"]["multimer_detection_source"] == "user"
```

- [ ] **Step 2: Run the GUI tests and confirm missing-control failures**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
python -m pytest tests/test_multimer_gui_v0602.py -q
```

Expected: `ProjectPage` has no `md_multimer_mode`.

- [ ] **Step 3: Add the MD-page checkbox and status**

Place the control with simulation/trajectory options, not inside the VMD box preview. Use exact user-facing text:

```python
self.md_multimer_mode = QCheckBox("多聚体体系（全部蛋白链＋配体聚合）")
self.md_multimer_mode.setToolTip(
    "不增加链间约束；只控制 MD 后处理、自动分析和 VMD 的 PBC 聚合。"
)
self.md_multimer_status = QLabel("尚未识别蛋白链。")
self._md_multimer_user_override = False
```

Connect `toggled` to a handler that marks user override only when the change is not inside an automatic-update guard.

- [ ] **Step 4: Wire component scanning and config persistence**

After `_scan()` sets `receptor_components`, call `_refresh_md_multimer_detection(reset_override=True)`. Count only `component.kind == "protein"`; nucleic-acid components do not trigger protein multimer mode. Save explicit values in both `_workflow_preview_config()` and final project creation so the graph preview and written YAML cannot diverge.

```python
config["analysis"].update({
    "multimer_mode": self.md_multimer_mode.isChecked(),
    "multimer_detection_source": (
        "user" if self._md_multimer_user_override else "structure-auto"
    ),
    "detected_protein_chain_count": protein_chain_count,
})
```

- [ ] **Step 5: Run MD-page and existing project tests**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
python -m pytest tests/test_multimer_gui_v0602.py tests/test_manual_project_and_layout_v0535.py tests/test_config_mdp.py -q
```

Expected: all tests pass.

- [ ] **Step 6: Commit Task 4**

```powershell
git add app/gui/main_window.py tests/test_multimer_gui_v0602.py
git commit -m "feat: add persisted multimer MD option"
```

Skip and log the commit if Git is unavailable.

---

### Task 5: Freeze and propagate multimer mode through automatic, standalone, batch, and residue workflows

**Files:**
- Modify: `analysis/pipeline.py`
- Modify: `analysis/standalone.py`
- Modify: `analysis/residue_workflow.py`
- Modify: `app/gui/main_window.py`
- Test: `tests/test_multimer_analysis_v0602.py`
- Test: `tests/test_multimer_gui_v0602.py`
- Test: `tests/test_selected_residue_analysis_gui_v0601.py`

**Interfaces:**
- Changes: `run_standalone_analysis(..., multimer_mode: bool = False)`.
- Changes: `_analysis_cache_signature(..., multimer_mode: bool, aggregate_fingerprint: str | None)`.
- Changes: `StandaloneAnalysisWorker(..., multimer_mode: bool, ...)`.
- Changes: `SelectedResidueWorkflowRequest.multimer_mode: bool`.
- Changes: `AnalysisDatasetDraft.multimer_mode`, detection count/source, and manual-override state.
- Changes: `AnalysisBatchJob.multimer_mode`, detection count/source, and aggregate fingerprint.

- [ ] **Step 1: Write failing propagation and cache tests**

```python
def test_standalone_multimer_mode_reaches_preprocessor(monkeypatch, inputs, tmp_path):
    seen = {}
    monkeypatch.setattr("analysis.standalone.preprocess_trajectory", lambda *a, **kw: seen.update(kw) or fitted_outputs(tmp_path))
    run_standalone_analysis(inputs, tmp_path / "out", ["rmsd"], multimer_mode=True, runner=FakeRunner())
    assert seen["multimer_mode"] is True


def test_cache_signature_separates_monomer_and_multimer(inputs):
    mono = analysis_signature_for_test(inputs, multimer_mode=False, aggregate_fingerprint=None)
    multi = analysis_signature_for_test(inputs, multimer_mode=True, aggregate_fingerprint="abc123")
    assert mono != multi


def test_batch_job_freezes_dataset_multimer_value(analysis_page, dimer_dataset):
    analysis_page._dataset_drafts[dimer_dataset.dataset_id].multimer_mode = True
    jobs = analysis_page._build_batch_plan()
    analysis_page.multimer_mode.setChecked(False)
    assert jobs[0].multimer_mode is True
```

- [ ] **Step 2: Run focused tests and verify missing arguments**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
python -m pytest tests/test_multimer_analysis_v0602.py tests/test_multimer_gui_v0602.py tests/test_selected_residue_analysis_gui_v0601.py -q
```

Expected: new keyword/field assertions fail.

- [ ] **Step 3: Propagate project automatic analysis mode**

In `analysis/pipeline.py`, freeze once before preprocessing:

```python
multimer_mode = bool(config.get("analysis", {}).get("multimer_mode", False))
processed = preprocess_trajectory(
    gmx, tpr, xtc, index, analysis_root / "processed", groups, runner,
    frame_stride=int(sampling.get("frame_stride", 1)),
    start_ps=start_ps,
    end_ps=end_ps,
    generate_complex_only=bool(analysis_options.get("generate_complex_only_trajectory", False)),
    multimer_mode=multimer_mode,
)
analysis_options["multimer_mode"] = multimer_mode
```

- [ ] **Step 4: Propagate standalone and batch mode**

Rename the existing checkbox to `multimer_mode` and change its label/tooltip to the approved analysis-and-VMD wording. Add mode/count/source to `AnalysisDatasetDraft`, save them in `_save_current_dataset_draft()`, restore them in `_set_current_dataset()`, and freeze them into every `AnalysisBatchJob`. Pass the job field—not the live checkbox—to `StandaloneAnalysisWorker`.

The worker passes `multimer_mode` into ordinary analysis and verifies the optional selected-residue request has the identical value before launching either stage.

- [ ] **Step 5: Update selected-residue request naming and reuse checks**

Replace `viewer_multimer_mode` with `multimer_mode` in `SelectedResidueWorkflowRequest`, `ResidueDynamicsWorker`, session-signature calls, and summaries. Keep a read-only compatibility property only if an existing serialized manifest needs it; new output must use `multimer_mode`.

- [ ] **Step 6: Bump analysis cache schema and record provenance**

Set `ANALYSIS_CACHE_SCHEMA = 2`. Include `multimer_mode`, `aggregate_group="Multimer_Aggregate"`, aggregate fingerprint, and the imported pipeline constant in the payload. Add the same fields to `analysis_plan.json` and `analysis_summary.json`.

- [ ] **Step 7: Run focused propagation tests**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
python -m pytest tests/test_multimer_analysis_v0602.py tests/test_multimer_gui_v0602.py tests/test_selected_residue_analysis_gui_v0601.py tests/test_analysis_batch_v0601.py -q
```

Expected: all tests pass.

- [ ] **Step 8: Commit Task 5**

```powershell
git add analysis/pipeline.py analysis/standalone.py analysis/residue_workflow.py app/gui/main_window.py tests/test_multimer_analysis_v0602.py tests/test_multimer_gui_v0602.py tests/test_selected_residue_analysis_gui_v0601.py
git commit -m "feat: propagate multimer mode through analysis"
```

Skip and log the commit if Git is unavailable.

---

### Task 6: Produce chain- and ligand-resolved RMSD/RMSF and safe plots

**Files:**
- Modify: `analysis/standard.py`
- Modify: `analysis/plotting.py`
- Modify: `analysis/big_thesis_plotting.py`
- Modify: `analysis/scientific_report.py`
- Test: `tests/test_multimer_analysis_v0602.py`
- Test: `tests/test_big_thesis_plotting_v0601.py`

**Interfaces:**
- Consumes: `options["multimer_mode"]`, `groups["Multimer_Aggregate"]`, `Protein_Chain_N(_Backbone)`, and `Ligand_Component_N`.
- Produces: stable XVG names under `analysis/rmsd/multimer/`, `analysis/rmsd/by_chain/`, `analysis/rmsd/by_ligand/`, and matching RMSF directories.
- Produces: `split_nonmonotonic_x(x, *series) -> tuple[tuple[np.ndarray, ...], ...]` for legacy combined sources.

- [ ] **Step 1: Write failing analysis-expansion tests**

```python
def test_multimer_rmsd_expands_to_whole_chains_and_ligands(tmp_path):
    runner = RecordingRunner()
    result = run_standard_analyses(
        "gmx", tpr(tmp_path), xtc(tmp_path), None, ndx(tmp_path), tmp_path,
        multimer_groups(), {"rmsd": True, "multimer_mode": True}, runner,
    )
    names = {Path(path).name for path in result["rmsd"]}
    assert {"multimer.xvg", "chain_1.xvg", "chain_2.xvg", "ligand_1.xvg", "ligand_2.xvg"} <= names
    chain_calls = [call for call in runner.calls if "chain_" in " ".join(call.argv)]
    assert all(call.fit_group == call.measure_group for call in chain_calls)


def test_rmsf_legacy_chain_reset_is_split_without_synthetic_values():
    segments = split_nonmonotonic_x(
        np.array([1, 2, 3, 1, 2]), np.array([0.1, 0.2, 0.3, 0.4, 0.5])
    )
    assert [segment[0].tolist() for segment in segments] == [[1, 2, 3], [1, 2]]
    assert sum(len(segment[0]) for segment in segments) == 5
```

- [ ] **Step 2: Run focused tests and verify only legacy outputs exist**

Run:

```powershell
python -m pytest tests/test_multimer_analysis_v0602.py tests/test_big_thesis_plotting_v0601.py -q
```

Expected: chain/component outputs and split helper are missing.

- [ ] **Step 3: Expand standard RMSD only when requested and enabled**

Keep existing standard specs unchanged. When `multimer_mode` is true, append:

```python
specs.append(("multimer/multimer", "Backbone", "Multimer_Aggregate"))
for name in sorted_group_names(groups, "Protein_Chain_", suffix="_Backbone"):
    position = name.removeprefix("Protein_Chain_").removesuffix("_Backbone")
    specs.append((f"by_chain/chain_{position}", name, name))
for name in sorted_group_names(groups, "Ligand_Component_"):
    position = name.removeprefix("Ligand_Component_")
    specs.append((f"by_ligand/ligand_{position}", "Backbone", name))
```

Per-chain self-fit reports internal folding stability; ligand RMSD remains receptor-backbone-fitted so translation out of the pocket is not hidden.

- [ ] **Step 4: Expand RMSF by component**

Run each `Protein_Chain_N` and `Ligand_Component_N` as a separate GROMACS selection and write separate XVGs. Do not put two components into one RMSF x series. Attach group name, label, fit selection, and measured selection to provenance.

- [ ] **Step 5: Add safe legacy segmentation to both renderers**

Split before every `x[i] <= x[i-1]` boundary. Plot each segment with the same color and only one legend label. Do not interpolate, smooth, average, sort, or synthesize points. Increment `BIG_THESIS_RENDERER_REVISION` and record segment counts in the manifest.

- [ ] **Step 6: Update scientific report language**

For multimer outputs, state that whole-multimer RMSD reflects tertiary plus quaternary changes, while per-chain self-fit RMSD reflects internal conformation. Explicitly say that high whole-multimer RMSD alone is not evidence of dissociation.

- [ ] **Step 7: Run plotting and standard-analysis tests**

Run:

```powershell
python -m pytest tests/test_multimer_analysis_v0602.py tests/test_big_thesis_plotting_v0601.py tests/test_big_thesis_workflow_v0601.py tests/test_rmsd_raw_plot_v0594.py -q
```

Expected: all tests pass and every source point survives segmentation.

- [ ] **Step 8: Commit Task 6**

```powershell
git add analysis/standard.py analysis/plotting.py analysis/big_thesis_plotting.py analysis/scientific_report.py tests/test_multimer_analysis_v0602.py tests/test_big_thesis_plotting_v0601.py
git commit -m "feat: add multimer-resolved RMSD and RMSF"
```

Skip and log the commit if Git is unavailable.

---

### Task 7: Finalize VMD manifests, reports, GUI copy, and failure behavior

**Files:**
- Modify: `analysis/vmd_integration.py`
- Modify: `analysis/plan.py`
- Modify: `analysis/batch_analysis.py`
- Modify: `app/gui/main_window.py`
- Modify: `USER_GUIDE.md`
- Modify: `MODIFICATION_NOTES.md`
- Test: `tests/test_vmd_multimer_v0598.py`
- Test: `tests/test_vmd_multimer_gui_v0598.py`
- Test: `tests/test_multimer_gui_v0602.py`

**Interfaces:**
- Produces manifest fields: `multimer_mode`, `multimer_cluster_group`, `multimer_aggregate_fingerprint`, `detected_protein_chain_count`, `multimer_detection_source`, and `pbc_pipeline`.
- Produces batch-detail fields with the same frozen values.
- Preserves raw-VMD opt-in warning and solvent/ion visibility control.

- [ ] **Step 1: Write failing manifest and no-fallback tests**

```python
def test_processed_vmd_manifest_records_new_aggregate(tmp_path, monkeypatch):
    session = prepare_vmd_session(
        session_inputs(tmp_path), tmp_path / "analysis", gmx="gmx",
        runner=RecordingRunner(), viewer_multimer_mode=True,
        detected_protein_chain_count=2, multimer_detection_source="tpr-auto",
        enforce_disk_space=False,
    )
    assert session["multimer_cluster_group"] == "Multimer_Aggregate"
    assert session["multimer_aggregate_fingerprint"]
    assert "cluster(Multimer_Aggregate)" in session["signature_payload"]["pbc_pipeline"]


def test_failed_multimer_preprocess_does_not_render_big_thesis(worker):
    worker.run_standard = raises(ValueError("cluster failed"))
    worker.run_big_thesis = recorder()
    worker.run()
    assert worker.run_big_thesis.calls == []
```

- [ ] **Step 2: Run the focused tests**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
python -m pytest tests/test_vmd_multimer_v0598.py tests/test_vmd_multimer_gui_v0598.py tests/test_multimer_gui_v0602.py -q
```

Expected: old manifests still say `Complex` and GUI copy still says VMD-only.

- [ ] **Step 3: Update session schema and strict cache identity**

Increment `VMD_SESSION_SCHEMA` and `VMD_PROCESSING_REVISION`. Include the aggregate fingerprint in `_session_signature`; do not migrate an old multimer cache that used `Complex`. Monomer cache migration remains allowed only under the existing exact-output-fingerprint rules.

- [ ] **Step 4: Update plans, summaries, and batch reports**

Put frozen mode, count, source, aggregate name, aggregate fingerprint, and pipeline in `analysis_plan.json`, `analysis_summary.json`, per-dataset batch details, and batch HTML/JSON. A failed item records the multimer failure and subsequent combinations continue.

- [ ] **Step 5: Update GUI state and copy**

Use one checkbox and one status label for numerical analysis and VMD. Keep the raw-mode confirmation, but change text to say raw mode bypasses the shared multimer analysis/viewer preprocessing. Busy-state disabling must cover ordinary analysis, selected-residue analysis, VMD preparation, and batch execution.

- [ ] **Step 6: Update user documentation**

Document the new group, four-step flow, no-restraint boundary, all-ligand inclusion, solvent/ion retention, per-chain RMSD meaning, and the need for distance/contact evidence before claiming dissociation.

- [ ] **Step 7: Run VMD, GUI, batch, and documentation tests**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
python -m pytest tests/test_vmd_multimer_v0598.py tests/test_vmd_multimer_gui_v0598.py tests/test_multimer_gui_v0602.py tests/test_analysis_batch_v0601.py tests/test_selected_residue_analysis_gui_v0601.py -q
```

Expected: all tests pass.

- [ ] **Step 8: Commit Task 7**

```powershell
git add analysis/vmd_integration.py analysis/plan.py analysis/batch_analysis.py app/gui/main_window.py USER_GUIDE.md MODIFICATION_NOTES.md tests/test_vmd_multimer_v0598.py tests/test_vmd_multimer_gui_v0598.py tests/test_multimer_gui_v0602.py
git commit -m "docs: expose unified multimer workflow"
```

Skip and log the commit if Git is unavailable.

---

### Task 8: Version, release validation, complete regression, and read-only real-data acceptance

**Files:**
- Modify: `version.py`
- Modify: `pyproject.toml`
- Modify: `app/__init__.py`
- Modify: `workflow/__init__.py`
- Modify: `packaging/installer.iss`
- Modify: `packaging/installer.nsi`
- Modify: `packaging/build_release_archives.py`
- Create: `MODIFIED_FILES_V0602.md`
- Create: `PYTHON_TEST_REPORT_V0602.md`
- Create: `tests/test_release_v0602.py`
- Modify: `tests/test_release_v0600.py`

**Interfaces:**
- Produces: consistent release identity `0.6.02`.
- Produces: final ZIP and `.sha256` sidecar under `dist/final_v0602/`.
- Consumes: all Task 1–7 tests and the three user-supplied real files.

- [ ] **Step 1: Write the failing release identity test**

```python
def test_v0602_release_identity():
    assert version.__version__ == "0.6.02"
    assert app.__version__ == "0.6.02"
    assert workflow.__version__ == "0.6.02"
    assert project["project"]["version"] == "0.6.02"
    assert required_multimer_files.issubset(archive_paths)
```

Require the new module, three test files, specification, plan, modification list, and test report.

- [ ] **Step 2: Run the release test and confirm version failures**

Run:

```powershell
python -m pytest tests/test_release_v0602.py -q
```

Expected: current `0.6.01` identities fail.

- [ ] **Step 3: Bump all version identities and package inputs**

Change every authoritative version/default to `0.6.02`. Add `MODIFIED_FILES_V0602.md`, `PYTHON_TEST_REPORT_V0602.md`, the new spec, plan, module, and tests to release expectations. Keep the historical `0.6.00` test version-agnostic in the same manner as the existing `0.6.01` release work.

- [ ] **Step 4: Run focused multimer and release tests**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
python -m pytest tests/test_multimer_contract_v0602.py tests/test_multimer_analysis_v0602.py tests/test_multimer_gui_v0602.py tests/test_release_v0602.py -q
```

Expected: all tests pass.

- [ ] **Step 5: Compile and run the full suite**

Run:

```powershell
python -m compileall analysis app workflow tests
python -m pytest -q
```

Expected: compile succeeds; all tests pass except documented privilege-dependent junction/symlink skips.

- [ ] **Step 6: Record user-file fingerprints before validation**

Run a read-only fingerprint command for:

```text
C:\Users\name is zyj\Desktop\md.tpr
C:\Users\name is zyj\Desktop\dimer_check.xtc
C:\Users\name is zyj\Desktop\IR-14_yintong_out_1.-6.5.complex.pdb
```

Record absolute path, size, last-write time, and SHA256 in the test report. Do not place outputs beside the user files.

- [ ] **Step 7: Run real-data acceptance into a dedicated project-owned temporary directory**

Use the installed/configured GROMACS runtime to discover the three files as one dataset, confirm two protein chains, build `Multimer_Aggregate`, and run only the minimum preprocessing plus RMSD/RMSF needed to validate the pipeline. The output directory must be a new child of the source tree test area, never the Desktop and never the remote MD project.

Acceptance assertions:

```text
detected_protein_chain_count = 2
multimer_mode = true
multimer_cluster_group = Multimer_Aggregate
pbc_pipeline = whole -> cluster(Multimer_Aggregate) -> mol-center -> rot+trans fit
all protein-chain and ligand component groups are non-empty
System atom count is unchanged across prepared structure/trajectory
```

If local GROMACS is unavailable, perform the same run on the user's UU-remote machine through the application UI without terminal automation, and retain the generated manifests/logs for inspection.

- [ ] **Step 8: Verify user-file fingerprints after acceptance**

Recompute size, mtime, and SHA256. Require exact equality with Step 6. Any mismatch is a release blocker.

- [ ] **Step 9: Build and independently validate the final source ZIP**

Run the existing source release builder, place the reviewed archive and checksum in `dist/final_v0602/`, and re-open the ZIP to verify one top-level directory, no duplicate/path-traversal/link entries, exact manifest sizes/hashes, and exclusion of user MD data.

- [ ] **Step 10: Write the final test report**

Record focused/full counts, compile result, skipped-test reasons, real-data assertions, before/after fingerprints, ZIP size, and ZIP SHA256 in `PYTHON_TEST_REPORT_V0602.md`. Do not claim the PBC fix proves the dimer remains bound.

- [ ] **Step 11: Commit Task 8**

```powershell
git add version.py pyproject.toml app/__init__.py workflow/__init__.py packaging/installer.iss packaging/installer.nsi packaging/build_release_archives.py MODIFIED_FILES_V0602.md PYTHON_TEST_REPORT_V0602.md tests/test_release_v0602.py tests/test_release_v0600.py
git commit -m "release: prepare AutoGMX 0.6.02"
```

Skip and log the commit if Git is unavailable.

---

## Plan Self-Review

- Spec coverage: MD UI, automatic detection, manual cancellation, config migration, all-protein/all-ligand aggregation, solvent/ion retention, numerical/VMD parity, selected residues, big-thesis plots, cache identity, per-chain/per-ligand outputs, no-fallback errors, batch freezing, release, and real-file read-only validation are each assigned to a task.
- Completeness scan: every task contains concrete code, commands, expected failures, and expected passing results.
- Type consistency: `multimer_mode` is the canonical boolean; `MultimerTopology.aggregate_fingerprint` and group name `Multimer_Aggregate` are used consistently by index generation, trajectory preparation, cache signatures, manifests, and reports.
- Scope: no restraints or new physical MD model are introduced; all changes serve multimer recognition, PBC processing, analysis correctness, and reporting.
