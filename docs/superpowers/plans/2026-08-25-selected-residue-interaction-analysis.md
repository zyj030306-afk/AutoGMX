# Selected-Residue Interaction Analysis Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an opt-in numerical analysis of distances, contacts, and hydrogen bonds between only the protein residues explicitly selected by the user, while preserving the existing per-residue RMSD, RMSF, center-of-mass displacement, and dihedral analysis.

**Architecture:** Extend the immutable GUI snapshot and `ResidueDynamicsRequest` with one default-off interaction flag. A focused numerical module streams every stored frame from the already PBC-corrected trajectory and a separate plotting/output module writes auditable pairwise CSV, heatmaps, top-pair figures, cache evidence, and a report. The existing residue-dynamics orchestrator owns staging, cancellation, cache composition, and atomic publication; VMD remains display-only.

**Tech Stack:** Python 3.11+, PySide6, NumPy, MDAnalysis, Matplotlib, pytest, existing AutoGMX atomic-output and fingerprint helpers.

## Global Constraints

- The pairwise checkbox is unchecked by default and never causes all protein residues to be selected.
- Pair construction uses exactly the deduplicated union of checked table rows and valid manual expressions.
- Unselected protein residues, ligands, water, and ions never appear in interaction computations or rows.
- Existing selected-residue heavy-atom RMSD, RMSF, center-of-mass displacement, and `phi`/`psi`/`chi1`-`chi4` calculations always remain available.
- Contact means minimum heavy-atom distance `<= 0.45 nm`.
- A hydrogen bond requires donor-acceptor distance `<= 0.35 nm` and donor-hydrogen-acceptor angle `>= 150 degrees`.
- Missing explicit bonded hydrogens yields `unavailable`, never a false zero hydrogen-bond occupancy.
- Every stored trajectory frame is analyzed; VMD display frame step, colors, focus mode, and playback state are excluded from scientific cache signatures.
- Pair distances use the validated PBC-corrected full trajectory and minimum-image geometry; numerical analysis does not require VMD to be installed or open.
- Every finite angstrom value is derived as `nm * 10`; dual-unit plots derive both axes from the same nm series.
- The existing maximum of 50 selected residues remains, so at most 1,225 unordered pairs are analyzed.
- No new runtime dependency is added; use the installed NumPy, MDAnalysis, and Matplotlib APIs.
- Target the next source release as `0.6.00`; build a source ZIP only and do not build a Windows EXE.
- This extracted source tree has no `.git` metadata. Do not initialize a repository; replace commit steps with measured task checkpoints unless repository metadata is supplied later.

---

## File Structure

- Create `analysis/residue_interactions.py` — immutable pair request/result types, selected-pair construction, topology donor/acceptor typing, minimum-image distance/contact/hydrogen-bond frame streaming, summaries, and numeric validation.
- Create `analysis/residue_interaction_plotting.py` — pairwise CSV output, heatmaps, deterministic top-20 selection, publication-format plots, interaction report, nested manifest, fingerprints, and cache loading.
- Modify `analysis/residue_dynamics.py` — default-off request flag, combined cache state, optional interaction orchestration, warnings, manifest linking, and atomic promotion.
- Modify `app/gui/residue_focus.py` — default-off checkbox, enable/clear behavior, immutable snapshot flag, and validation text.
- Modify `app/gui/main_window.py` — pass the frozen flag to `ResidueDynamicsWorker`, expose progress/results, and avoid worker access to widgets.
- Create `tests/test_residue_interactions_v0600.py` — exact numerical geometry, selection isolation, PBC, missing-hydrogen, units, outputs, cache, cancellation, and plot-failure tests.
- Create `tests/test_residue_interactions_gui_v0600.py` — checkbox and immutable GUI/worker contract tests.
- Create `tests/test_residue_interactions_integration_v0600.py` — six-frame two-chain simulator joining existing per-residue analysis with optional pairwise results.
- Create `tests/test_release_v0600.py` — synchronized version, documentation, source archive, checksum, and required-file contracts.
- Modify `README.md`, `USER_GUIDE.md`, and `INSTALLATION.md` — user workflow, scientific definitions, output paths, warnings, and 0.6.00 installation guidance.
- Modify `version.py`, `pyproject.toml`, `app/__init__.py`, `workflow/__init__.py`, `packaging/installer.iss`, `packaging/installer.nsi`, and `packaging/build_release_archives.py` — synchronized 0.6.00 source-release metadata and discovery.
- Create `MODIFIED_FILES_V0600.md` and `PYTHON_TEST_REPORT_V0600.md` only after measured tests.

---

### Task 1: Default-off GUI option and immutable selection contract

**Files:**
- Modify: `app/gui/residue_focus.py:43-49,91-190,197-322,439-480`
- Create: `tests/test_residue_interactions_gui_v0600.py`

**Interfaces:**
- Consumes: `ResidueCatalog`, `ResidueCatalogEntry`, and the current table/manual union returned by `ResidueFocusPanel._selected_entries()`.
- Produces: `ResidueFocusSelection.analyze_interactions: bool`, `ResidueFocusPanel.interaction_checkbox: QCheckBox`, and snapshots that freeze the checkbox state on the GUI thread.

- [x] **Step 1: Write failing default-state and two-selection tests**

Add a two-residue catalog fixture and these behaviors to `tests/test_residue_interactions_gui_v0600.py`:

```python
def test_interaction_checkbox_is_default_off_and_requires_two_selected(qtbot):
    panel = ResidueFocusPanel()
    qtbot.addWidget(panel)
    panel.set_catalog(_catalog_two_chains())

    assert panel.interaction_checkbox.isChecked() is False
    assert panel.interaction_checkbox.isEnabled() is False

    panel.set_checked_keys(("residue:0", "residue:1"))
    assert panel.interaction_checkbox.isEnabled() is True
    assert panel.snapshot().analyze_interactions is False

    panel.interaction_checkbox.setChecked(True)
    snapshot = panel.snapshot()
    assert snapshot.analyze_interactions is True
    assert tuple(entry.key for entry in snapshot.entries) == (
        "residue:0", "residue:1"
    )


def test_falling_below_two_clears_only_interaction_option(qtbot):
    panel = ResidueFocusPanel()
    qtbot.addWidget(panel)
    panel.set_catalog(_catalog_two_chains())
    panel.set_checked_keys(("residue:0", "residue:1"))
    panel.interaction_checkbox.setChecked(True)

    panel.set_checked_keys(("residue:0",))

    assert panel.interaction_checkbox.isChecked() is False
    assert panel.interaction_checkbox.isEnabled() is False
    assert panel.analyze_button.isEnabled() is True
    assert panel.snapshot().analyze_interactions is False
```

Also assert `clear_catalog()` restores unchecked state and `set_busy(True)` disables the checkbox without changing a valid checked value.

- [x] **Step 2: Run the GUI tests and verify the contract is absent**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
.test-venv\Scripts\python.exe -m pytest tests/test_residue_interactions_gui_v0600.py -q
```

Expected: collection or assertion failure because `interaction_checkbox` and `analyze_interactions` do not exist.

- [x] **Step 3: Add the checkbox and frozen field**

Import `QCheckBox`. Append a defaulted field so existing positional construction remains source-compatible:

```python
@dataclass(frozen=True)
class ResidueFocusSelection:
    entries: tuple[ResidueCatalogEntry, ...]
    focus: ResidueFocusRequest | None
    reference: ReferenceFrameRequest
    errors: tuple[str, ...]
    analyze_interactions: bool = False
```

Create the widget below the reference controls:

```python
self.interaction_checkbox = QCheckBox(
    "分析所选氨基酸之间的距离、接触和氢键"
)
self.interaction_checkbox.setChecked(False)
self.interaction_checkbox.setToolTip(
    "默认关闭；开启后只计算当前明确选择的氨基酸两两之间的相互作用。"
)
layout.addWidget(self.interaction_checkbox)
```

In `_update_action_state()`, enable it only when the catalog is ready, the panel is not busy, there are at least two valid selected entries, and no selection errors exist. If the valid entry count falls below two, call `setChecked(False)` before disabling it. Include it in `clear_catalog()` and `set_busy()` behavior. Construct the snapshot with keywords:

```python
return ResidueFocusSelection(
    entries=entries,
    focus=focus,
    reference=reference,
    errors=errors,
    analyze_interactions=(
        len(entries) >= 2
        and not errors
        and self.interaction_checkbox.isChecked()
    ),
)
```

- [x] **Step 4: Run the new and existing panel tests**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
.test-venv\Scripts\python.exe -m pytest tests/test_residue_interactions_gui_v0600.py tests/test_residue_focus_gui_v0599.py -q
```

Expected: all tests pass; existing single-residue analysis remains executable and old snapshots default to no interactions.

- [x] **Step 5: Record Task 1 checkpoint**

Record changed files and exact pytest counts in this plan. Confirm `Test-Path .git` remains false and do not initialize Git.

**Task 1 checkpoint (2026-08-25):** modified `app/gui/residue_focus.py`
and created `tests/test_residue_interactions_gui_v0600.py`. The red test run
reported 5 expected failures before the checkbox existed. The implementation
adds the default-off checkbox, two-residue enable rule, below-two clearing,
busy-state preservation, clear reset, and frozen snapshot flag. The subagent
green run completed with `21 passed in 1.56s`; the independent root review
completed with `21 passed in 1.63s`. Python compilation passed. `.git` remains
absent and no repository was initialized.

---

### Task 2: Chain-safe pair construction and exact interaction geometry

**Files:**
- Create: `analysis/residue_interactions.py`
- Modify: `analysis/__init__.py`
- Create/extend: `tests/test_residue_interactions_v0600.py`

**Interfaces:**
- Consumes: `ResidueCatalog`, `ResidueCatalogEntry`, TPR atom order, processed trajectory, `WorkflowCancelled`, and `ValidationError`.
- Produces: `ResidueInteractionRequest`, `ResiduePair`, `ResidueInteractionResult`, `build_selected_pairs()`, `contact_from_minimum_distance()`, `hydrogen_bond_geometry_matches()`, and `analyze_selected_residue_interactions()`.

- [x] **Step 1: Write failing pair-isolation and threshold tests**

Create catalog entries whose duplicate `resid=45` values live on chains A and B and a third unselected residue. Add:

```python
def test_build_selected_pairs_uses_only_stable_selected_keys():
    catalog = _catalog_A45_B45_C90()
    pairs = build_selected_pairs(catalog, ("residue:0", "residue:1"))
    assert [(pair.first.key, pair.second.key) for pair in pairs] == [
        ("residue:0", "residue:1")
    ]
    assert "residue:2" not in repr(pairs)


@pytest.mark.parametrize(
    ("minimum_nm", "expected_contact"),
    [(0.449999, True), (0.45, True), (0.450001, False)],
)
def test_contact_threshold_is_inclusive(minimum_nm, expected_contact):
    assert contact_from_minimum_distance(minimum_nm, 0.45) is expected_contact


@pytest.mark.parametrize(
    ("distance_nm", "angle_deg", "expected"),
    [
        (0.35, 150.0, True),
        (0.350001, 150.0, False),
        (0.35, 149.999, False),
    ],
)
def test_hydrogen_bond_thresholds_are_inclusive(distance_nm, angle_deg, expected):
    assert hydrogen_bond_geometry_matches(
        distance_nm, angle_deg, distance_cutoff_nm=0.35, angle_cutoff_deg=150.0
    ) is expected
```

Test duplicate keys, missing keys, fewer than two keys, 51 selected residues, and a selected residue with no heavy atoms as explicit `ValidationError` cases.

- [x] **Step 2: Run the focused numerical tests and verify import failure**

Run:

```powershell
.test-venv\Scripts\python.exe -m pytest tests/test_residue_interactions_v0600.py -k "pair or threshold" -q
```

Expected: import failure because `analysis.residue_interactions` does not exist.

- [x] **Step 3: Define immutable public types and constants**

Implement these public interfaces:

```python
INTERACTION_ANALYSIS_REVISION = 1
CONTACT_CUTOFF_NM = 0.45
HBOND_DA_CUTOFF_NM = 0.35
HBOND_DHA_ANGLE_DEG = 150.0
MAX_INDIVIDUAL_PAIR_PLOTS = 20

@dataclass(frozen=True)
class ResidueInteractionRequest:
    topology: Path
    trajectory: Path
    catalog: ResidueCatalog
    selected_keys: tuple[str, ...]
    contact_cutoff_nm: float = CONTACT_CUTOFF_NM
    hbond_distance_cutoff_nm: float = HBOND_DA_CUTOFF_NM
    hbond_angle_cutoff_deg: float = HBOND_DHA_ANGLE_DEG

@dataclass(frozen=True)
class ResiduePair:
    key: str
    first: ResidueCatalogEntry
    second: ResidueCatalogEntry

@dataclass(frozen=True)
class ResidueInteractionResult:
    timeseries_rows: tuple[dict[str, object], ...]
    summary_rows: tuple[dict[str, object], ...]
    hydrogen_bond_rows: tuple[dict[str, object], ...]
    warnings: tuple[str, ...]
    metadata: dict[str, object]
```

`build_selected_pairs(catalog, selected_keys)` validates exact stable keys, preserves catalog residue-index order, rejects duplicates, enforces 2-50 entries, and returns `itertools.combinations(entries, 2)` with pair keys `<first.key>__<second.key>`.

- [x] **Step 4: Implement topology-backed donor/acceptor typing**

Use the actual MDAnalysis bond graph and explicit hydrogens. Canonicalize residue names through `RESNAME_ALIASES`. Candidate atom names are exactly:

```python
SIDECHAIN_DONORS = {
    "ARG": ("NE", "NH1", "NH2"), "ASN": ("ND2",),
    "CYS": ("SG",), "GLN": ("NE2",),
    "HIS": ("ND1", "NE2"), "LYS": ("NZ",),
    "SER": ("OG",), "THR": ("OG1",),
    "TRP": ("NE1",), "TYR": ("OH",),
}
SIDECHAIN_ACCEPTORS = {
    "ASN": ("OD1",), "ASP": ("OD1", "OD2"),
    "CYS": ("SG",), "GLN": ("OE1",),
    "GLU": ("OE1", "OE2"), "HIS": ("ND1", "NE2"),
    "MET": ("SD",), "SER": ("OG",),
    "THR": ("OG1",), "TYR": ("OH",),
}
```

Backbone `N` is a donor only when bonded to at least one explicit hydrogen.
Backbone `O` and `OXT` are acceptors. A histidine nitrogen bonded to an
explicit hydrogen is a donor and is removed from the acceptor set. Detect
hydrogens from topology element when available, otherwise mass `<= 2.0` and an
atom name beginning with `H` or a leading digit followed by `H`. Do not infer
hydrogen coordinates or bonds.

- [x] **Step 5: Write failing known-coordinate and PBC tests**

Build a small fake or in-memory MDAnalysis universe with two selected residues,
one explicit donor-hydrogen-acceptor geometry, and one unselected residue. Test:

```python
def test_known_frame_emits_distances_contact_and_one_hbond(tmp_path, monkeypatch):
    result = analyze_selected_residue_interactions(
        _request_for_known_geometry(tmp_path), progress=None, cancelled=None
    )
    row = result.timeseries_rows[0]
    assert row["pair_key"] == "residue:0__residue:1"
    assert row["minimum_distance_nm"] == pytest.approx(0.30)
    assert row["minimum_distance_angstrom"] == pytest.approx(3.0)
    assert row["contact"] is True
    assert row["hydrogen_bond_status"] == "available"
    assert row["hydrogen_bond_count"] == 1
    assert all("residue:2" not in repr(item) for item in result.timeseries_rows)


def test_minimum_image_prevents_split_dimer_distance_jump(tmp_path, monkeypatch):
    result = analyze_selected_residue_interactions(
        _request_with_positions_across_box_boundary(tmp_path),
        progress=None,
        cancelled=None,
    )
    distances = [row["minimum_distance_nm"] for row in result.timeseries_rows]
    assert distances == pytest.approx([0.20, 0.21, 0.19])
```

Also test a triclinic box, nonfinite coordinates with exact frame/pair context,
and cancellation after a bounded number of frames.

- [x] **Step 6: Implement every-frame minimum-image streaming**

Open `MDAnalysis.Universe(topology, trajectory)`, validate atom count and names
against the catalog, and stream every frame. Use `MDAnalysis.lib.distances.distance_array`
with `timestep.dimensions` for minimum heavy-atom distance. Build a residue
center from finite positive masses; otherwise use the geometric center once and
deduplicate the warning. Apply `MDAnalysis.lib.distances.minimize_vectors` to
the center-center displacement and the donor/hydrogen/acceptor vectors before
computing distances and the angle at hydrogen.

Convert MDAnalysis angstrom coordinates to canonical nm by dividing by 10.0,
then derive public angstrom fields by multiplying the stored nm value by 10.0.
Check cancellation at least once per frame and emit bounded progress with the
actual stored frame count.

- [x] **Step 7: Summarize and validate all rows**

For each pair, compute finite count, mean, standard deviation, minimum, maximum,
contact occupancy, and hydrogen-bond occupancy. Use `hydrogen_bond_status =
"unavailable"` and `NaN` occupancy when explicit topology hydrogens or bonds
cannot support evaluation. Reject negative/nonfinite distances, selected keys
outside the request, duplicate frame/pair rows, and any angstrom/nm mismatch.

- [x] **Step 8: Run the full numerical-core tests**

Run:

```powershell
.test-venv\Scripts\python.exe -m pytest tests/test_residue_interactions_v0600.py -k "not output and not plot and not cache" -q
```

Expected: all pair, chemistry, PBC, unit, cancellation, and validation tests pass.

- [x] **Step 9: Record Task 2 checkpoint**

Record exact tests and duration. Run `.test-venv\Scripts\python.exe -m compileall -q analysis` and record exit code 0; do not initialize Git.

**Task 2 checkpoint (2026-08-25):** created
`analysis/residue_interactions.py` and
`tests/test_residue_interactions_v0600.py`, and exported the focused public API
from `analysis/__init__.py`. The initial test collection failed because the new
module was absent. The completed core covers exact stable-key pairing,
inclusive thresholds, topology-bonded explicit hydrogens, donor/acceptor
typing, orthorhombic and triclinic minimum-image geometry, every-frame
distances/contacts/hydrogen bonds, missing-hydrogen unavailable semantics,
mass fallback, units, cancellation, and result validation. Independent review
found and fixed a false-availability edge case caused by unselected water
hydrogens; availability now inspects only atoms and internal bonds of selected
residues. The final focused core run completed with `28 passed in 0.70s`; old
residue-selection tests completed with `69 passed in 1.09s`; old residue
dynamics tests completed with `44 passed in 54.14s`; root combined review
completed with `72 passed in 48.46s`. Compilation passed. `.git` remains absent.

---

### Task 3: Pairwise CSV, publication plots, report, and nested cache

**Files:**
- Create: `analysis/residue_interaction_plotting.py`
- Modify: `analysis/residue_interactions.py`
- Extend: `tests/test_residue_interactions_v0600.py`

**Interfaces:**
- Consumes: validated `ResidueInteractionResult`, output directory, progress callback, and cancellation callback.
- Produces: `safe_pair_name()`, `write_residue_interaction_outputs()`, `plot_residue_interactions()`, `finalize_residue_interaction_outputs()`, `build_residue_interaction_signature()`, `load_valid_residue_interaction_cache()`, and `run_selected_residue_interactions()`.

- [x] **Step 1: Write failing output-schema and exact-unit tests**

Add tests that call the output writer with a two-pair result and assert these
files exist under `interactions/`:

```python
required = {
    "data/selected_pair_timeseries.csv",
    "data/selected_pair_summary.csv",
    "data/selected_pair_hydrogen_bonds.csv",
    "SELECTED_RESIDUE_INTERACTION_REPORT.md",
    "interaction_manifest.json",
}
assert required <= {
    path.relative_to(interaction_dir).as_posix()
    for path in interaction_dir.rglob("*") if path.is_file()
}
```

Read every finite distance row and assert:

```python
assert float(row["com_distance_angstrom"]) == pytest.approx(
    float(row["com_distance_nm"]) * 10.0
)
assert float(row["minimum_distance_angstrom"]) == pytest.approx(
    float(row["minimum_distance_nm"]) * 10.0
)
```

Assert unavailable hydrogen-bond occupancy serializes as blank/`NaN` plus an
explicit `hydrogen_bond_status`, never numeric zero.

- [x] **Step 2: Run output tests and verify the API is absent**

Run:

```powershell
.test-venv\Scripts\python.exe -m pytest tests/test_residue_interactions_v0600.py -k output -q
```

Expected: failure because the output API and files do not exist.

- [x] **Step 3: Implement atomic CSV, report, manifest, and fingerprints**

Use these stable CSV columns:

```python
PAIR_TIMESERIES_COLUMNS = (
    "pair_key", "first_key", "first_label", "second_key", "second_label",
    "frame_index", "frame_number", "time_ps", "time_ns",
    "com_distance_nm", "com_distance_angstrom",
    "minimum_distance_nm", "minimum_distance_angstrom",
    "contact", "hydrogen_bond_status", "hydrogen_bond_count",
)
PAIR_SUMMARY_COLUMNS = (
    "pair_key", "first_key", "first_label", "second_key", "second_label",
    "frame_count", "finite_count", "mean_minimum_distance_nm",
    "mean_minimum_distance_angstrom", "std_minimum_distance_nm",
    "std_minimum_distance_angstrom", "minimum_distance_nm",
    "minimum_distance_angstrom", "maximum_distance_nm",
    "maximum_distance_angstrom", "contact_occupancy",
    "hydrogen_bond_status", "hydrogen_bond_occupancy",
    "contact_cutoff_nm", "hbond_distance_cutoff_nm", "hbond_angle_cutoff_deg",
)
HYDROGEN_BOND_COLUMNS = (
    "pair_key", "frame_index", "frame_number", "time_ps", "time_ns",
    "donor_residue_key", "donor_atom_index", "donor_atom_name",
    "hydrogen_atom_index", "hydrogen_atom_name", "acceptor_residue_key",
    "acceptor_atom_index", "acceptor_atom_name", "distance_nm",
    "distance_angstrom", "angle_deg",
)
```

Write through sibling temporary files and `os.replace`. The nested manifest
records schema version, interaction revision, selected keys and atom indices,
thresholds, every-frame mode, frame count, input fingerprints, warnings,
outputs, and output fingerprints. The signature excludes VMD/display fields.

- [x] **Step 4: Write failing heatmap and top-20 tests**

Create 22 synthetic pairs with controlled standard deviations and assert:

```python
paths = plot_residue_interactions(result, interaction_dir)
top_dirs = sorted((interaction_dir / "plots" / "top_pairs").iterdir())
assert len(top_dirs) == 20
ranked = sorted(
    result.summary_rows,
    key=lambda row: (-float(row["std_minimum_distance_nm"]), row["pair_key"]),
)
assert {path.name for path in top_dirs} == {
    safe_pair_name(row["pair_key"]) for row in ranked[:20]
}
assert {
    "contact_occupancy_heatmap",
    "hydrogen_bond_occupancy_heatmap",
    "pair_mean_distance_nm",
    "pair_mean_distance_angstrom",
    "pair_mean_distance_dual_unit",
} <= {path.stem for path in paths}
```

For one plotted pair, require `com_distance_nm`, `com_distance_angstrom`,
`com_distance_dual_unit`, `minimum_distance_nm`,
`minimum_distance_angstrom`, `minimum_distance_dual_unit`, and
`contact_and_hbond_state` in PNG/PDF/SVG/TIFF. Ties must sort by stable pair key.

- [x] **Step 5: Implement plotting without duplicating numerical data**

Use one nm NumPy series for the nm, angstrom, and linked dual-unit axes. Produce
contact-occupancy and hydrogen-bond-occupancy square heatmaps over selected
residues; unavailable hydrogen-bond cells are masked and labeled unavailable.
Generate overall mean-distance nm, angstrom, and dual-unit figures. Rank
individual pairs by descending finite standard deviation of minimum heavy-atom
distance, then ascending stable pair key, and plot the first 20.

Use the existing publication conventions: PNG 300 dpi, TIFF 600 dpi, plus PDF
and SVG. Close every Matplotlib figure in `finally`, check cancellation between
saves, and collect failed plot paths as warnings while leaving numeric outputs
valid.

- [x] **Step 6: Implement nested cache loading and partial-plot status**

`load_valid_residue_interaction_cache(output_dir, signature)` returns `None`
unless the manifest status is `complete`, every fingerprint matches, every row
belongs to the selected set, frame/pair cardinality is valid, and all finite
unit pairs pass the factor-of-ten check. A plot save failure finalizes status
`numeric_complete_plots_partial`, retains CSV/report, lists each failed path,
and is never considered a complete cache hit.

Add the orchestration boundary used by Task 4:

```python
def run_selected_residue_interactions(
    request: ResidueInteractionRequest,
    output_dir: Path,
    *,
    progress: ProgressCallback | None = None,
    cancelled: CancelledCallback | None = None,
) -> dict[str, object]:
    """Analyze, plot, fingerprint, cache, and atomically publish interactions."""
```

It computes the request signature before streaming, returns a validated complete
cache when possible, otherwise writes to a sibling staging directory, invokes
the numerical core and plotter, finalizes the nested manifest, promotes the
directory atomically, and returns relocated absolute summary paths.

- [x] **Step 7: Run all interaction output/cache tests**

Run:

```powershell
.test-venv\Scripts\python.exe -m pytest tests/test_residue_interactions_v0600.py -q
```

Expected: all numerical, output, plot, unit, fingerprint, corruption, and
partial-plot tests pass.

- [x] **Step 8: Record Task 3 checkpoint**

Record exact test count/duration and a sample output tree. Do not initialize Git.

**Task 3 checkpoint (2026-08-25):** created
`analysis/residue_interaction_plotting.py` and extended
`analysis/residue_interactions.py` plus
`tests/test_residue_interactions_v0600.py`. The red run failed because the new
plotting module did not exist. The completed layer writes the three atomic CSV
files, Chinese report, nested manifest/signatures/fingerprints, contact and
hydrogen-bond heatmaps, mean-distance and deterministic top-20 pair plots in
nm/angstrom/dual units and four publication formats, complete/partial statuses,
strict cache validation, and atomic directory promotion. Review corrected the
heatmap diagonal so uncomputed self-pairs are masked and labeled `—` rather than
misrepresented as 100%; off-diagonal unavailable hydrogen-bond cells remain
masked and labeled `N/A`. The final subagent run completed with
`33 passed in 9.96s`; root review completed with `33 passed in 8.87s`.
Compilation passed, Task 3 temporary directories were removed, and `.git`
remains absent.

---

### Task 4: Compose optional interactions with existing residue dynamics

**Files:**
- Modify: `analysis/residue_dynamics.py:99-137,1175-1253,1383-1608,1888-1955,2023-2158`
- Extend: `tests/test_residue_dynamics_v0599.py`
- Extend: `tests/test_residue_interactions_v0600.py`

**Interfaces:**
- Consumes: `ResidueDynamicsRequest`, existing validated per-residue cache, and Task 3 interaction run/output/cache APIs.
- Produces: `ResidueDynamicsRequest.analyze_interactions: bool = False` and a combined summary/manifest with an `interactions` record.

- [x] **Step 1: Write failing default-off orchestration tests**

Add:

```python
def test_default_request_never_invokes_pairwise_analysis(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        "analysis.residue_interactions.analyze_selected_residue_interactions",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    summary = run_residue_dynamics(_request(tmp_path, analyze_interactions=False))
    assert calls == []
    assert summary["interactions"]["requested"] is False
    manifest = json.loads(Path(summary["manifest"]).read_text(encoding="utf-8"))
    assert manifest["interactions"] == {"requested": False, "status": "not_requested"}


def test_enabled_request_uses_only_request_selected_keys(tmp_path, monkeypatch):
    captured = []
    monkeypatch.setattr(
        "analysis.residue_dynamics.run_selected_residue_interactions",
        lambda request, **kwargs: captured.append(request) or _interaction_summary(),
    )
    request = _request(
        tmp_path,
        selected_keys=("residue:0", "residue:2"),
        analyze_interactions=True,
    )
    run_residue_dynamics(request)
    assert captured[0].selected_keys == ("residue:0", "residue:2")
```

- [x] **Step 2: Run orchestration tests and verify the request field is absent**

Run:

```powershell
.test-venv\Scripts\python.exe -m pytest tests/test_residue_dynamics_v0599.py tests/test_residue_interactions_v0600.py -k "default_request or enabled_request" -q
```

Expected: failure because `ResidueDynamicsRequest` has no `analyze_interactions` field.

- [x] **Step 3: Add the frozen flag and separate cache identities**

Append:

```python
analyze_interactions: bool = False
```

to `ResidueDynamicsRequest` and normalize it with `bool()` in `__post_init__`.
Keep the existing per-residue signature unchanged. Add a combined request
payload containing:

```python
"interactions": {
    "requested": request.analyze_interactions,
    "analysis_revision": INTERACTION_ANALYSIS_REVISION,
    "contact_cutoff_nm": CONTACT_CUTOFF_NM,
    "hbond_distance_cutoff_nm": HBOND_DA_CUTOFF_NM,
    "hbond_angle_cutoff_deg": HBOND_DHA_ANGLE_DEG,
}
```

The manifest stores both `per_residue_request_payload` and
`combined_request_payload`. A full cache return requires the combined payload
and, when requested, a valid nested interaction cache. A matching per-residue
payload may reuse existing RMSD/RMSF/displacement/dihedral outputs while the
missing interaction layer runs.

- [x] **Step 4: Integrate staged interaction calculation and output linking**

After existing numeric per-residue output is valid inside the staging
directory, build `ResidueInteractionRequest` with the same topology, processed
trajectory, catalog, and exact selected keys. Call
`run_selected_residue_interactions(interaction_request, staging / "interactions",
progress=interaction_progress, cancelled=cancelled)`. Prefix progress text with
`所选残基相互作用` and map it into the remaining progress interval. Merge nested
warnings without duplicating them.

The main manifest receives:

```python
"interactions": {
    "requested": True,
    "status": interaction_summary["status"],
    "signature": interaction_summary["signature"],
    "manifest": "interactions/interaction_manifest.json",
    "report": "interactions/SELECTED_RESIDUE_INTERACTION_REPORT.md",
    "pair_count": interaction_summary["pair_count"],
    "outputs": interaction_summary["outputs"],
}
```

Include nested files in the main output fingerprints. With the checkbox off,
do not call the interaction code and write only `requested=False` plus
`status=not_requested` in the current manifest/report. A previously retained
`interactions/` directory is not listed as a current-run output when disabled.

- [x] **Step 5: Add combined cancellation, cache-toggle, and warning tests**

Verify these transitions:

1. off -> off: complete per-residue cache hit, zero pair calls;
2. off -> on: per-residue rows reused, one pairwise pass;
3. on -> on: both caches reused;
4. on -> off: zero pair calls, current manifest says not requested;
5. changed selected keys with on: pair cache invalidated and output contains only new keys;
6. changed VMD display mode/step: neither numerical cache invalidated;
7. missing hydrogens: main status remains complete with a scoped warning and unavailable hydrogen-bond state;
8. cancellation during pair streaming: no final main manifest is promoted.

- [x] **Step 6: Run combined residue-dynamics tests**

Run:

```powershell
.test-venv\Scripts\python.exe -m pytest tests/test_residue_dynamics_v0599.py tests/test_residue_interactions_v0600.py -q
```

Expected: all old per-residue behavior and all new opt-in/cache behavior pass.

- [x] **Step 7: Record Task 4 checkpoint**

Record exact tests, cache-transition evidence, and compilation result. Do not initialize Git.

**Task 4 checkpoint (2026-08-25):** modified
`analysis/residue_dynamics.py`, `tests/test_residue_dynamics_v0599.py`, and
`tests/test_residue_interactions_v0600.py`. The red run produced the expected
two failures because `ResidueDynamicsRequest` did not yet accept the optional
flag. The completed orchestration keeps the per-residue identity separate from
the combined identity; handles off/off, off/on, on/on, on/off, changed
selection, and display-only changes; passes only exact selected keys; merges
nested manifests, reports, output fingerprints, warnings, and cancellation;
and never reports a partial interaction result as a complete public cache hit.
Disabling the option removes interaction files from the current staged result
and current manifest. The subagent combined run completed with
`86 passed in 57.02s`; root review completed with `86 passed in 57.64s`.
Compilation passed, staging directories were absent, and `.git` remains absent.

---

### Task 5: Worker, progress, and AnalysisPage integration

**Files:**
- Modify: `app/gui/main_window.py:5694-5935,7740-7884`
- Extend: `tests/test_residue_interactions_gui_v0600.py`
- Extend: `tests/test_residue_focus_gui_v0599.py`

**Interfaces:**
- Consumes: `ResidueFocusSelection.analyze_interactions` and `ResidueDynamicsRequest.analyze_interactions`.
- Produces: `ResidueDynamicsWorker.analyze_interactions`, frozen GUI-to-worker transfer, interaction-aware progress, and output logging.

- [x] **Step 1: Write failing immutable-worker wiring tests**

Use source inspection plus an offscreen runtime probe:

```python
def test_analysis_page_passes_frozen_interaction_flag_to_worker():
    source = _method_source(AnalysisPage, "_start_residue_dynamics")
    assert "analyze_interactions=selected.analyze_interactions" in source


def test_worker_builds_request_without_accessing_widgets():
    source = _class_source(ResidueDynamicsWorker)
    assert "self.analyze_interactions" in source
    assert "analyze_interactions=self.analyze_interactions" in source
    assert "interaction_checkbox" not in source
    assert ".snapshot()" not in source
```

Also instantiate the worker with `analyze_interactions=True` and assert the
stored field is a plain bool.

- [x] **Step 2: Run GUI/worker tests and verify failure**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
.test-venv\Scripts\python.exe -m pytest tests/test_residue_interactions_gui_v0600.py tests/test_residue_focus_gui_v0599.py -q
```

Expected: the new wiring assertions fail.

- [x] **Step 3: Pass the flag through AnalysisPage and the worker**

Add keyword-only `analyze_interactions: bool` to `ResidueDynamicsWorker.__init__`,
store `self.analyze_interactions = bool(analyze_interactions)`, and set the new
request field at line 5912. In `_start_residue_dynamics`, pass:

```python
analyze_interactions=selected.analyze_interactions,
```

No worker method may reference `ResidueFocusPanel`, `QCheckBox`, or any widget.

- [x] **Step 4: Make progress and completion text explicit**

Keep existing reference resolution. When interaction analysis is requested,
show `正在分析所选氨基酸之间的距离、接触和氢键` during its phase. On completion,
log nested interaction manifest, report, pair count, plot count, warnings, and
cache reuse. Use the final live status:

```python
"所选残基的 RMSD、RMSF、质心位移、二面角及已勾选的残基间相互作用分析已生成。"
```

When not requested, retain the existing completion text and do not imply that
interaction analysis ran.

- [x] **Step 5: Run thread-safety and legacy GUI regressions**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
.test-venv\Scripts\python.exe -m pytest tests/test_residue_interactions_gui_v0600.py tests/test_residue_focus_gui_v0599.py tests/test_vmd_progress_thread_safety_v0595.py tests/test_vmd_multimer_gui_v0598.py tests/test_vmd_visibility_gui_v0597.py -q
```

Expected: all tests pass and no worker reads a QWidget.

- [x] **Step 6: Record Task 5 checkpoint**

Record files and exact GUI/thread test counts. Do not initialize Git.

**Task 5 checkpoint (2026-08-25):** modified
`app/gui/main_window.py`, `tests/test_residue_interactions_gui_v0600.py`, and
`tests/test_residue_focus_gui_v0599.py`. The red run exposed two expected
wiring/completion failures. The GUI now freezes the checkbox state once,
passes a plain bool through `ResidueDynamicsWorker` into
`ResidueDynamicsRequest`, and never lets a worker access a widget or snapshot.
Progress and completion text distinguish requested and unrequested interaction
analysis, and logs expose the nested manifest, report, pair/plot counts, cache
state, and warnings. The focused subagent run completed with
`25 passed in 2.36s`; the wider GUI/thread/VMD set completed with
`37 passed in 2.34s`; root review completed with `37 passed in 2.30s`.
Compilation passed, Task 5 temporary directories were removed, and `.git`
remains absent.

---

### Task 6: Cross-feature simulator and full scientific regression

**Files:**
- Create: `tests/test_residue_interactions_integration_v0600.py`
- Extend: `tests/test_residue_focus_integration_v0599.py`
- Extend: `tests/test_residue_interactions_v0600.py`

**Interfaces:**
- Consumes: complete GUI snapshot, processed trajectory preparation, per-residue runner, interaction runner, and combined manifest.
- Produces: no new public API; this task closes PBC, selection-isolation, caching, cancellation, and compatibility failure modes.

- [x] **Step 1: Add a two-chain six-frame end-to-end simulator**

Create duplicate `A:45`/`B:45`, selected `B:45` plus `B:46`, and unselected
`A:45`. Generate six known frames with a box-boundary crossing and explicit
donor/hydrogen/acceptor atoms. Run once with interactions off and once on.
Assert:

```python
assert off_manifest["interactions"]["status"] == "not_requested"
assert not (off_output / "interactions").exists()
assert on_manifest["interactions"]["status"] == "complete"
assert on_manifest["frame_count"] == 6
assert on_interaction_manifest["frame_count"] == 6
assert set(pair_csv_first_keys | pair_csv_second_keys) == {
    "residue:1", "residue:2"
}
assert "residue:0" not in pair_csv_text
```

Verify the existing per-residue CSV still contains both selected residues and
all six frames even when a simulated VMD display step is 3.

- [x] **Step 2: Add real output relationship checks**

Read every generated pair CSV row and assert exact nm/angstrom relationships.
Open images with Pillow or Matplotlib and require nonzero dimensions for both
occupancy heatmaps, all three mean-distance unit figures, and one top-pair
distance/state group. Require output fingerprints to validate after a second
run.

- [x] **Step 3: Add corruption, cancellation, and compatibility probes**

Cover corrupt interaction CSV, corrupt nested manifest, changed threshold,
changed selected keys, plot-only failure, missing explicit hydrogen, and
cancellation after per-residue outputs but before pairwise completion. Confirm
0.5.99 processed VMD revision-2 caches remain reusable when their trajectory
and multimer processing signatures are scientifically compatible; no VMD
representation/state file participates in interaction cache identity.

- [x] **Step 4: Run the integrated selected-residue suite**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
.test-venv\Scripts\python.exe -m pytest tests/test_residue_selection_v0599.py tests/test_residue_dynamics_v0599.py tests/test_residue_focus_gui_v0599.py tests/test_residue_focus_integration_v0599.py tests/test_residue_interactions_v0600.py tests/test_residue_interactions_gui_v0600.py tests/test_residue_interactions_integration_v0600.py -q
```

Expected: all pass; no unselected key appears, and all full-frame/unit/cache
assertions hold.

- [x] **Step 5: Compile modified packages**

Run:

```powershell
.test-venv\Scripts\python.exe -m compileall -q analysis app tests
```

Expected: exit code 0.

- [x] **Step 6: Record Task 6 checkpoint**

Record simulator geometry, test count/duration, and compilation result. Do not initialize Git.

**Task 6 checkpoint (2026-08-25):** created
`tests/test_residue_interactions_integration_v0600.py` and extended
`tests/test_residue_focus_integration_v0599.py`, without changing product
source. The six-frame simulator contains two chains, duplicate residue number
45, exactly selected `residue:1`/`residue:2`, an unselected `residue:0`, a box
crossing, explicit donor hydrogen, and known contact/hydrogen-bond geometry. It
proves off/on behavior, existing per-residue metrics, every stored frame,
selected-only rows, continuous 0.40-to-0.20 nm minimum distance, exact unit
conversion, readable real PNGs, corruption/threshold/selection invalidation,
missing-hydrogen unavailable state, partial plotting, cancellation, display
state exclusion, and 0.5.99 revision-2 monomer/multimer cache compatibility.
The focused run completed with `5 passed, 8 deselected in 60.19s`; the subagent
integrated suite completed with `193 passed in 146.56s`; root review completed
with `193 passed in 117.49s`. Compilation passed, six dedicated temporary
directories were removed, no staging remained, and `.git` remains absent.

---

### Task 7: Documentation, 0.6.00 source release, and real-data acceptance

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
- Create: `tests/test_release_v0600.py`
- Create after measured tests: `MODIFIED_FILES_V0600.md`
- Create after measured tests: `PYTHON_TEST_REPORT_V0600.md`
- Produce: `dist/AutoGMX-Source-v0.6.00.zip`
- Produce: `dist/AutoGMX-Source-v0.6.00.zip.sha256`

**Interfaces:**
- Consumes: complete implementation and measured local/remote evidence.
- Produces: synchronized 0.6.00 metadata, source-only archive, checksum, user documentation, and acceptance report.

- [x] **Step 1: Write the failing 0.6.00 release contract**

Copy the current release-contract structure and assert all current identifiers
equal `0.6.00`. Require these paths in source discovery:

```python
REQUIRED_RELEASE_PATHS = {
    "analysis/residue_interactions.py",
    "analysis/residue_interaction_plotting.py",
    "tests/test_residue_interactions_v0600.py",
    "tests/test_residue_interactions_gui_v0600.py",
    "tests/test_residue_interactions_integration_v0600.py",
    "tests/test_release_v0600.py",
    "docs/superpowers/specs/2026-08-25-selected-residue-interaction-analysis-design.md",
    "docs/superpowers/plans/2026-08-25-selected-residue-interaction-analysis.md",
    "MODIFIED_FILES_V0600.md",
    "PYTHON_TEST_REPORT_V0600.md",
}
```

Require README/guide text for the default-off checkbox, exact selected-only
scope, old per-residue metrics, both thresholds, missing-hydrogen unavailable
state, nm/angstrom/dual figures, heatmaps, and `interactions/` output directory.

- [x] **Step 2: Run the release test and verify expected failures**

Run:

```powershell
.test-venv\Scripts\python.exe -m pytest tests/test_release_v0600.py -q
```

Expected: failures on 0.5.99 identifiers, missing documentation, and absent
measured release records.

- [x] **Step 3: Synchronize version and source-archive discovery**

Set current/fallback version identifiers and both installer definitions to
`0.6.00`. Add the two modules, three feature tests, release test, design, plan,
and eventual measured reports to `SOURCE_FILES`. Preserve all 0.5.99 files as
historical evidence.

- [x] **Step 4: Update user documentation**

Document this exact flow:

1. load TPR/trajectory and wait for the chain-safe residue table;
2. choose 1-50 residues by table/manual union;
3. leave the new interaction checkbox off for only RMSD/RMSF/displacement/angles;
4. select at least two residues and opt in for pair distance/contact/hydrogen bonds;
5. click `分析选中残基变化`;
6. inspect existing per-residue output plus optional `interactions/data`, `interactions/plots`, and interaction report.

State both cutoffs, all stored frames, PBC-corrected input, selected-only scope,
missing-hydrogen semantics, top-20 plot rule, and the boundary that these
descriptive metrics alone do not prove binding, function, or stability.

- [x] **Step 5: Run complete pre-report tests**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
.test-venv\Scripts\python.exe -m pytest -q
```

Expected: all implementation tests pass; only deliberate missing-report
release assertions may fail. Investigate any other failure before writing
release records.

- [x] **Step 6: Write measured release records and rerun all tests**

Create `MODIFIED_FILES_V0600.md` from actual changed paths and
`PYTHON_TEST_REPORT_V0600.md` from actual commands, counts, durations,
environment, scientific limitations, and simulator evidence. Then run:

```powershell
.test-venv\Scripts\python.exe -m pytest tests/test_release_v0600.py -q
.test-venv\Scripts\python.exe -m pytest -q
```

Expected: zero failures. Update only measured values, then rerun the release
test once after the report update.

- [x] **Step 7: Build and independently verify the source-only archive**

Run:

```powershell
.test-venv\Scripts\python.exe packaging/build_release_archives.py --source-only
Get-FileHash -Algorithm SHA256 dist\AutoGMX-Source-v0.6.00.zip
Get-Content dist\AutoGMX-Source-v0.6.00.zip.sha256
```

Expected: archive verification passes, computed SHA-256 equals the sidecar,
and ZIP inspection reports zero `.exe` entries. Do not invoke either Windows
EXE builder.

- [x] **Step 8: Run real two-chain remote acceptance through the established GUI workflow**

Keep existing versions and original MD files. Install 0.6.00 beside them and
use the established remote dimer project. Select exactly two chain-safe
residues. Run once with the interaction checkbox off and assert no current-run
interaction outputs. Run again with it on and verify:

- existing RMSD, RMSF, center-of-mass displacement, and dihedral outputs remain;
- pair CSV contains exactly the two selected stable keys and all 10,001 stored frames;
- no unselected residue, ligand, water, or ion appears;
- contact and hydrogen-bond summary/report status is explicit;
- nm, angstrom, dual-unit figures and both heatmaps open correctly;
- one finite CSV distance satisfies angstrom = nm times 10;
- PBC-corrected pair distance has no box-length jump;
- VMD need not be launched for calculation;
- warnings and failures are recorded separately.

Do not automate a remote terminal, PowerShell, CMD, batch file, remote Codex, or
remote ChatGPT. Use only the established graphical application and file-transfer
workflow. Preserve original TPR/XTC/GRO/PDB/EDR/CPT files and formal results.

- [ ] **Step 9: Update evidence, rebuild, verify, transfer, and clean temporary files**

Add exact remote results to `PYTHON_TEST_REPORT_V0600.md`, rebuild the archive,
recompute SHA-256, rerun `tests/test_release_v0600.py`, and transfer the final
ZIP/sidecar under unambiguous `-final` remote names. Remove only temporary test,
staging, and transfer-copy files after confirming the final transfer. Keep
source, reports, original simulation inputs, old versions, formal analysis
outputs, and canonical ZIP/sidecar.

- [ ] **Step 10: Record final checkpoint**

Report exact local tests, real-data result, warnings, archive absolute path,
byte size, SHA-256, remote target, cleanup result, zero archive EXEs, and that no
Git commit exists because the extracted source has no repository metadata.
