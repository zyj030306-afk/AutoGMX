# Selected-Residue VMD and Dynamics Analysis Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add chain-safe selection of up to 50 amino acids, live two-mode VMD focusing, and reproducible per-residue RMSD/RMSF/displacement/`φ/ψ/χ1–χ4` analysis with nm, Å, and dual-unit figures.

**Architecture:** A new topology-backed residue catalog is the single source of truth for GUI selection, VMD atom-index representations, and numerical analysis. A plain-data state/ack protocol updates only the AutoGMX-owned VMD representations without reloading coordinates, while a separate streaming MDAnalysis backend aligns every stored frame and exports traceable numerical and graphical results. The existing `AnalysisPage` composes a focused Qt panel and immutable workers; display-only changes never invalidate or rerun the GROMACS trajectory pipeline.

**Tech Stack:** Python 3.10+, PySide6, MDAnalysis 2.7+, NumPy, pandas/csv, Matplotlib, VMD Tcl, GROMACS, pytest.

**Scope check:** The catalog, VMD focus, and numerical analysis remain one plan because all three must use the same immutable residue keys and atom indices; delivering them independently would recreate the chain-ambiguity failure this feature is designed to prevent. Each task below still ends in an independently testable checkpoint.

## Global Constraints

- The approved design is `docs/superpowers/specs/2026-08-24-selected-residue-vmd-analysis-design.md`; implementation must not silently narrow it.
- Select residues by TPR residue/atom indices, not GRO chain fields or unqualified VMD `resid` expressions.
- Accept at most 50 selected residues; reject ambiguous chain-free identifiers.
- Live VMD refresh interval is 500 ms and uses non-executable `selected_residues.state` plus `selected_residues.ack` files with schema, token, and revision validation.
- Live updates preserve the active frame, animation state, view transform, trajectory, user-created representations, solvent atoms, and ligand visibility.
- Chain-safe focus is supported only for processed sessions whose `System` atom order matches the TPR; raw VMD mode must explain why it cannot apply focus safely.
- Numerical analysis uses every stored frame; VMD `frame_step` remains display-only.
- Alignment target is the chosen reference frame and the fit group order is Backbone → Receptor → Solute.
- Distance calculations use nm canonically and export exact Å values using `1 nm = 10 Å`.
- Every distance metric produces nm-only, Å-only, and linked dual-unit figures; dihedrals use degrees and export raw plus unwrapped series.
- Figures use the existing SVG/PDF/600-dpi TIFF/300-dpi PNG publication pipeline.
- Display colors/mode do not enter the numerical cache signature; selection, reference, coordinate input, fit group, and analysis revision do.
- Original TPR/trajectory/energy/checkpoint files and existing scientific outputs are never overwritten.
- Public version becomes exactly `0.5.99` in all release identifiers.
- This extracted source has no `.git`; do not initialize Git. Replace each commit checkpoint with a changed-file/test-result record.

---

## File Structure

### New focused modules

- `analysis/residue_selection.py` — immutable residue/dihedral catalog, TPR extraction, manual-expression parsing, chain ambiguity validation.
- `analysis/vmd_residue_focus.py` — focus state/ack serialization, atomic writes, session token handling, Tcl polling fragment, live-apply helpers.
- `analysis/residue_dynamics.py` — reference resolution, streaming alignment, RMSD/displacement/RMSF/dihedral computation, CSV/manifest/cache output.
- `analysis/residue_dynamics_plotting.py` — nm/Å/dual-axis figures, angle figures, report generation.
- `app/gui/residue_focus.py` — reusable `ResidueFocusPanel`; it owns widgets only and exposes immutable requests through signals/methods.

### Existing integration files

- `analysis/vmd_integration.py` — render focus Tcl, initialize focus files, write focus metadata into session manifests, keep display fields out of the processing signature.
- `app/gui/main_window.py` — catalog and dynamics workers, panel wiring, processed/raw launch behavior, busy state, logs, current-VMD acknowledgement.
- `packaging/build_release_archives.py` — include new modules/tests/design/plan/release records.
- `README.md`, `USER_GUIDE.md`, `version.py`, `pyproject.toml`, `packaging/installer.iss`, `packaging/installer.nsi` — documentation and version synchronization.

### New regression modules

- `tests/test_residue_selection_v0599.py`
- `tests/test_vmd_residue_focus_v0599.py`
- `tests/test_residue_dynamics_v0599.py`
- `tests/test_residue_focus_gui_v0599.py`
- `tests/test_release_v0599.py`

---

### Task 1: Topology-backed residue catalog and expression parser

**Files:**
- Create: `analysis/residue_selection.py`
- Create: `tests/test_residue_selection_v0599.py`
- Read compatibility patterns from: `analysis/vmd_integration.py:60-110`

**Interfaces:**
- Produces: `DihedralDefinition(name: str, atom_indices: tuple[int, int, int, int])`.
- Produces: `ResidueCatalogEntry(key, chain_label, segid, chain_id, resid, insertion_code, resname, residue_index, atom_indices, heavy_atom_indices, atom_names, atom_masses, dihedrals)`.
- Produces: `ResidueCatalog(entries, topology_atom_count, chain_source, warning)`.
- Produces: `ResidueSelectionResolution(entries, errors)`.
- Produces: `build_residue_catalog(topology: Path) -> ResidueCatalog`.
- Produces: `parse_residue_expression(expression: str, catalog: ResidueCatalog) -> ResidueSelectionResolution`.
- Consumed by: Tasks 2, 3, and 5.

- [x] **Step 1: Write catalog and ambiguity tests**

Create fixtures with two chains that both contain resid 45, plus one unique resid 101:

```python
def _entry(index: int, chain: str, resid: int, resname: str = "TYR"):
    return ResidueCatalogEntry(
        key=f"residue:{index}", chain_label=chain, segid=chain,
        chain_id=chain, resid=resid, insertion_code="", resname=resname,
        residue_index=index, atom_indices=(index * 2, index * 2 + 1),
        heavy_atom_indices=(index * 2,), atom_names=("CA", "H"),
        atom_masses=(12.011, 1.008), dihedrals=(),
    )


def test_unqualified_duplicate_resid_is_rejected():
    catalog = ResidueCatalog(
        entries=(_entry(0, "A", 45), _entry(1, "B", 45)),
        topology_atom_count=4, chain_source="segid", warning=None,
    )
    result = parse_residue_expression("45", catalog)
    assert result.entries == ()
    assert "A:45" in result.errors[0]
    assert "B:45" in result.errors[0]


def test_qualified_ranges_resolve_only_requested_chain():
    catalog = _catalog(
        _entry(0, "A", 45), _entry(1, "A", 46),
        _entry(2, "B", 45), _entry(3, "B", 101),
    )
    result = parse_residue_expression("A:45-46; B:101", catalog)
    assert [item.key for item in result.entries] == [
        "residue:0", "residue:1", "residue:3",
    ]
    assert result.errors == ()
```

Add tests for whitespace, comma union, inverted ranges, unknown chains, unknown residues, duplicate tokens, Unicode/full-width punctuation rejection, and 51 selected residues.

- [x] **Step 2: Run the new tests and verify the expected import failure**

Run: `.test-venv\Scripts\python.exe -m pytest tests/test_residue_selection_v0599.py -q`

Expected: collection fails because `analysis.residue_selection` does not exist.

- [x] **Step 3: Implement immutable public types and the parser**

Use exact public names and deterministic ordering:

```python
from dataclasses import dataclass
from pathlib import Path

MAX_SELECTED_RESIDUES = 50


@dataclass(frozen=True)
class DihedralDefinition:
    name: str
    atom_indices: tuple[int, int, int, int]


@dataclass(frozen=True)
class ResidueCatalogEntry:
    key: str
    chain_label: str
    segid: str
    chain_id: str
    resid: int
    insertion_code: str
    resname: str
    residue_index: int
    atom_indices: tuple[int, ...]
    heavy_atom_indices: tuple[int, ...]
    atom_names: tuple[str, ...]
    atom_masses: tuple[float | None, ...]
    dihedrals: tuple[DihedralDefinition, ...]


@dataclass(frozen=True)
class ResidueCatalog:
    entries: tuple[ResidueCatalogEntry, ...]
    topology_atom_count: int
    chain_source: str
    warning: str | None = None


@dataclass(frozen=True)
class ResidueSelectionResolution:
    entries: tuple[ResidueCatalogEntry, ...]
    errors: tuple[str, ...]


def parse_residue_expression(
    expression: str, catalog: ResidueCatalog,
) -> ResidueSelectionResolution:
    selected: dict[str, ResidueCatalogEntry] = {}
    errors: list[str] = []
    text = str(expression).strip()
    if not text:
        return ResidueSelectionResolution((), ())
    for clause in text.split(";"):
        clause = clause.strip()
        if not clause:
            errors.append("存在空的链选择段。")
            continue
        chain, separator, body = clause.partition(":")
        if not separator:
            chain, body = "", chain
        chain = chain.strip()
        for token in body.split(","):
            match = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", token)
            if match is None:
                errors.append(f"无法识别残基范围：{token.strip() or '<空>'}")
                continue
            start = int(match.group(1))
            end = int(match.group(2) or start)
            if end < start:
                errors.append(f"残基范围起点大于终点：{token.strip()}")
                continue
            for resid in range(start, end + 1):
                matches = tuple(
                    item for item in catalog.entries
                    if item.resid == resid and (
                        not chain or item.chain_label.casefold() == chain.casefold()
                    )
                )
                if len(matches) == 1:
                    selected[matches[0].key] = matches[0]
                elif not matches:
                    errors.append(f"未找到残基：{chain + ':' if chain else ''}{resid}")
                else:
                    choices = ", ".join(
                        f"{item.chain_label}:{item.resid}" for item in matches
                    )
                    errors.append(f"残基 {resid} 不唯一，必须指定链：{choices}")
    entries = tuple(sorted(selected.values(), key=lambda item: item.residue_index))
    if len(entries) > MAX_SELECTED_RESIDUES:
        errors.append(f"最多选择 {MAX_SELECTED_RESIDUES} 个残基；当前为 {len(entries)} 个。")
    return ResidueSelectionResolution(entries, tuple(errors))
```

The implementation must return no executable selection if any parser error exists. Keep successfully parsed entries in the resolution so the GUI can highlight what was understood, but execution checks `errors == ()`.

- [x] **Step 4: Run parser tests until all pass**

Run: `.test-venv\Scripts\python.exe -m pytest tests/test_residue_selection_v0599.py -k "expression or range or ambiguous or limit" -q`

Expected: all parser tests pass.

- [x] **Step 5: Write fake-MDAnalysis catalog extraction tests**

Monkeypatch a fake `MDAnalysis.Universe` whose protein residues expose atom indices, names, masses, segids, chain IDs, and bonds/fragments. Assert:

```python
def test_catalog_uses_atom_indices_and_chain_specific_keys(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "MDAnalysis", fake_two_chain_universe())
    catalog = build_residue_catalog(tmp_path / "md.tpr")
    assert catalog.topology_atom_count == 16
    assert [(r.chain_label, r.resid, r.key) for r in catalog.entries] == [
        ("A", 45, "residue:0"), ("B", 45, "residue:1"),
    ]
    assert catalog.entries[0].atom_indices != catalog.entries[1].atom_indices
```

Cover segment labels, chain-ID fallback, `Protein-N` fragment fallback, no protein, missing masses, and parser failure converted to a nonfatal catalog warning.

- [x] **Step 6: Implement catalog extraction and explicit dihedral mappings**

Use atom names, never positional guesses. Define these exact standard side-chain atom-name tuples:

```python
CHI_ATOMS = {
    "ARG": (("N","CA","CB","CG"), ("CA","CB","CG","CD"),
            ("CB","CG","CD","NE"), ("CG","CD","NE","CZ")),
    "ASN": (("N","CA","CB","CG"), ("CA","CB","CG","OD1")),
    "ASP": (("N","CA","CB","CG"), ("CA","CB","CG","OD1")),
    "CYS": (("N","CA","CB","SG"),),
    "GLN": (("N","CA","CB","CG"), ("CA","CB","CG","CD"),
            ("CB","CG","CD","OE1")),
    "GLU": (("N","CA","CB","CG"), ("CA","CB","CG","CD"),
            ("CB","CG","CD","OE1")),
    "HIS": (("N","CA","CB","CG"), ("CA","CB","CG","ND1")),
    "ILE": (("N","CA","CB","CG1"), ("CA","CB","CG1","CD1")),
    "LEU": (("N","CA","CB","CG"), ("CA","CB","CG","CD1")),
    "LYS": (("N","CA","CB","CG"), ("CA","CB","CG","CD"),
            ("CB","CG","CD","CE"), ("CG","CD","CE","NZ")),
    "MET": (("N","CA","CB","CG"), ("CA","CB","CG","SD"),
            ("CB","CG","SD","CE")),
    "PHE": (("N","CA","CB","CG"), ("CA","CB","CG","CD1")),
    "PRO": (("N","CA","CB","CG"), ("CA","CB","CG","CD")),
    "SER": (("N","CA","CB","OG"),),
    "THR": (("N","CA","CB","OG1"),),
    "TRP": (("N","CA","CB","CG"), ("CA","CB","CG","CD1")),
    "TYR": (("N","CA","CB","CG"), ("CA","CB","CG","CD1")),
    "VAL": (("N","CA","CB","CG1"),),
}
RESNAME_ALIASES = {
    "HID":"HIS", "HIE":"HIS", "HIP":"HIS", "HSD":"HIS",
    "HSE":"HIS", "HSP":"HIS", "CYM":"CYS", "CYX":"CYS",
    "ASH":"ASP", "GLH":"GLU", "LYN":"LYS",
}
```

Build `phi`/`psi` only from adjacent residues belonging to the same resolved chain/fragment. Build each `chiN` only when all named atoms exist exactly once. Heavy atoms are those whose element is not H, falling back to `not atom.name.upper().startswith("H")` when element data are unavailable.

- [x] **Step 7: Run the complete catalog suite**

Run: `.test-venv\Scripts\python.exe -m pytest tests/test_residue_selection_v0599.py -q`

Expected: all tests pass; no real TPR is required.

- [x] **Step 8: Record Task 1 checkpoint**

Record changed files and exact test count in the plan execution log. Do not initialize Git.

**Task 1 checkpoint (2026-08-24):** changed `analysis/residue_selection.py`
and `tests/test_residue_selection_v0599.py`; independent verification completed with
`69 passed in 0.69s` plus successful `compileall`. The only warning was an existing
Windows permission warning for `.pytest_cache`; no Git operation was performed.

---

### Task 2: Safe VMD focus state protocol and Tcl live updates

**Files:**
- Create: `analysis/vmd_residue_focus.py`
- Modify: `analysis/vmd_integration.py:925-1025,1160-1400`
- Create: `tests/test_vmd_residue_focus_v0599.py`
- Modify: `tests/test_vmd_visibility_autoplay_v0597.py`
- Modify: `tests/test_vmd_multimer_v0598.py`

**Interfaces:**
- Consumes: `ResidueCatalogEntry` from Task 1.
- Produces: `FocusGroup(key, color_id, atom_indices)`.
- Produces: `ResidueFocusRequest(mode, groups)` where mode is `"context"` or `"selected_only"`.
- Produces: `FocusAck(token, revision, frame, representation_count)`.
- Produces: `initialize_focus_session(session_dir, focus) -> dict[str, object]`.
- Produces: `update_focus_state(session_dir, focus) -> int` returning the requested revision.
- Produces: `read_focus_ack(session_dir) -> FocusAck | None`.
- Produces: `render_focus_tcl() -> str`.
- Modifies: `render_vmd_tcl(components, *, trajectory_type="xtc", replica_boundaries=None, frame_step=1, show_solvent_and_ions=False, multimer_mode=False, residue_focus_enabled=False) -> str`.
- Modifies: `prepare_vmd_session` by adding keyword-only `viewer_residue_focus: ResidueFocusRequest | None = None` without changing existing defaults.
- Consumed by: Task 5.

- [x] **Step 1: Write failing state serialization and validation tests**

```python
def test_focus_state_is_plain_data_and_round_trips(tmp_path):
    focus = ResidueFocusRequest(
        mode="context",
        groups=(FocusGroup("residue:3", 1, (10, 11, 12)),),
    )
    meta = initialize_focus_session(tmp_path, focus)
    text = (tmp_path / "selected_residues.state").read_text("ascii")
    assert "source" not in text.lower()
    assert "eval" not in text.lower()
    assert meta["focus_mode"] == "context"
    assert meta["focus_revision"] == 1
    assert meta["focus_token"] not in {"", None}


@pytest.mark.parametrize("bad", [
    "mode context; exec calc", "group 1 2 x", "revision -1",
    "token not-hex", "schema 99",
])
def test_invalid_state_rows_are_rejected(bad, tmp_path):
    path = tmp_path / "selected_residues.state"
    path.write_text("AUTOGMX_RESIDUE_FOCUS 1\n" + bad + "\n", "ascii")
    with pytest.raises(FocusStateError):
        parse_focus_state(path)
```

Also test revision increments, atomic temp cleanup, token mismatch, atom index sorting/de-duplication, index `< 0`, invalid mode, empty groups, and 51 groups.

- [x] **Step 2: Run the state tests and verify failure**

Run: `.test-venv\Scripts\python.exe -m pytest tests/test_vmd_residue_focus_v0599.py -k state -q`

Expected: import failure because `analysis.vmd_residue_focus` does not exist.

- [x] **Step 3: Implement the protocol types and atomic writers**

Use this fixed wire format:

```text
AUTOGMX_RESIDUE_FOCUS 1
token <64-lowercase-hex>
revision <positive-integer>
mode context|selected_only
group <color-id-0-to-31> <space-separated-nonnegative-atom-indices>
```

The acknowledgement format is:

```text
AUTOGMX_RESIDUE_FOCUS_ACK 1
token <64-lowercase-hex>
revision <positive-integer>
frame <nonnegative-integer>
representations <nonnegative-integer>
```

Implement exact types and atomic replacement:

```python
@dataclass(frozen=True)
class FocusGroup:
    key: str
    color_id: int
    atom_indices: tuple[int, ...]


@dataclass(frozen=True)
class ResidueFocusRequest:
    mode: str
    groups: tuple[FocusGroup, ...]


def _atomic_write_ascii(path: Path, text: str) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="ascii", newline="\n")
    temporary.replace(path)
```

Generate the token with `secrets.token_hex(32)`. The state parser accepts only the exact header, one token/revision/mode, 1–50 group rows, integers in range, and no extra rows.

- [x] **Step 4: Run state tests**

Run: `.test-venv\Scripts\python.exe -m pytest tests/test_vmd_residue_focus_v0599.py -k state -q`

Expected: all state tests pass.

- [x] **Step 5: Write failing Tcl fragment tests**

Assert the generated session contains:

```python
def test_focus_tcl_polls_plain_state_without_executing_it():
    script = render_vmd_tcl(_components(), residue_focus_enabled=True)
    assert "selected_residues.state" in script
    assert "selected_residues.ack" in script
    assert "after 500 autogmx_focus_poll" in script
    assert "source $autogmx_focus_state" not in script
    assert "eval" not in script
    assert "mol showrep" in script
    assert "mol modselect" in script
    assert "mol modmaterial" in script


def test_focus_update_does_not_reset_animation_or_view():
    fragment = render_focus_tcl()
    assert "animate goto" not in fragment
    assert "display resetview" not in fragment
```

Add text-level tests for token/schema/revision checks, numeric `index` selection construction, background Cartoon visibility, selected Opaque reps, ligand reps untouched, and acknowledgement write.

- [x] **Step 6: Implement `render_focus_tcl` and integrate it after ordinary representations**

The fragment must:

```tcl
set autogmx_focus_state [file join [file dirname [info script]] selected_residues.state]
set autogmx_focus_ack [file join [file dirname [info script]] selected_residues.ack]
set autogmx_focus_last_revision 0

proc autogmx_focus_poll {} {
    # Open as data, split lines, validate fixed regexes, and return on any error.
    # Hide/delete only rep IDs stored in ::autogmx_focus_repids.
    # Use "index <digits>" for each validated group.
    # Toggle only ::autogmx_focus_background_repid for context/selected_only.
    # Atomically write ack, update last revision, then schedule the next poll.
    after 500 autogmx_focus_poll
}
after 500 autogmx_focus_poll
```

Extend the existing representation helper to accept a material parameter while retaining `Opaque` as the default. Store the original protein Cartoon rep ID as the focus background ID; in context mode set material `Transparent`, and in selected-only mode hide that rep. Never enumerate or delete reps not recorded by AutoGMX.

- [x] **Step 7: Add session initialization and manifest fields**

When `viewer_residue_focus` is provided in processed mode:

- validate all indices against `components["atom_count"]`;
- create state/empty ack before Tcl;
- record `viewer_residue_focus_enabled`, `viewer_residue_focus_mode`, selected keys, atom-index SHA-256, token, revision, state path, and ack path;
- pass `residue_focus_enabled=True` to Tcl rendering.

Do not add focus mode/selection to `_session_signature`; focused and unfocused launches must reuse the same `viewer_full.xtc`. In raw mode, raise `VmdIntegrationError` with the approved chain-safety explanation.

- [x] **Step 8: Run focused VMD and legacy regressions**

Run:

```powershell
.test-venv\Scripts\python.exe -m pytest tests/test_vmd_residue_focus_v0599.py tests/test_vmd_visibility_autoplay_v0597.py tests/test_vmd_multimer_v0598.py -q
```

Expected: all pass; a changed focus selection causes zero recorded GROMACS commands when the processed cache is valid.

- [x] **Step 9: Record Task 2 checkpoint**

Record files and exact tests. Do not initialize Git.

**Task 2 checkpoint (2026-08-24):** created `analysis/vmd_residue_focus.py`
and `tests/test_vmd_residue_focus_v0599.py`, and integrated the optional focus
controller into `analysis/vmd_integration.py` plus existing VMD regressions.
Final independent verification: `36 passed` in the Task 2 suite and `123 passed`
across all VMD-related regressions. Python/Tcl wire symmetry, bounded reads, cache
stability, raw-mode refusal, and data-only Tcl polling all passed review.

---

### Task 3: Streaming residue-dynamics numerical core

**Files:**
- Create: `analysis/residue_dynamics.py`
- Create: `tests/test_residue_dynamics_v0599.py`

**Interfaces:**
- Consumes: `ResidueCatalog`, `ResidueCatalogEntry`, and their dihedral definitions from Task 1.
- Produces: `ReferenceFrameRequest(mode: str = "first", value: float | None = None)`.
- Produces: `ResidueDynamicsRequest(topology, trajectory, catalog, selected_keys, reference, output_dir)`.
- Produces: `ResolvedReference(frame_index, frame_number, time_ps, requested_mode, requested_value, mapping_error_ps)`.
- Produces: `ResidueDynamicsResult(reference, alignment_group, timeseries_rows, rmsf_rows, warnings, metadata)`.
- Produces: `resolve_reference_frame(times_ps, request) -> ResolvedReference`.
- Produces: `calculate_dihedral_degrees(points) -> float`.
- Produces: `analyze_selected_residues(request, *, progress=None, cancelled=None) -> ResidueDynamicsResult`.
- Consumed by: Tasks 4 and 5.

- [x] **Step 1: Write pure reference, Kabsch, distance, and angle tests**

```python
def test_time_reference_uses_nearest_and_ties_choose_earlier():
    got = resolve_reference_frame(
        np.array([0.0, 1000.0, 2000.0]),
        ReferenceFrameRequest("time_ns", 1.5),
    )
    assert got.frame_index == 1
    assert got.frame_number == 2
    assert got.time_ps == 1000.0
    assert got.mapping_error_ps == 500.0


def test_known_dihedral_and_unwrap_crossing():
    angle = calculate_dihedral_degrees(np.array([
        [1.,0.,0.], [0.,0.,0.], [0.,1.,0.], [0.,1.,1.],
    ]))
    assert angle == pytest.approx(90.0)
    assert unwrap_degrees(np.array([170., 179., -179., -170.])).tolist() == pytest.approx(
        [170., 179., 181., 190.]
    )
```

Add invalid frame/time tests, all-NaN angle behavior, degenerate bond geometry, and Kabsch recovery of a known rigid rotation/translation.

- [x] **Step 2: Run pure tests and verify failure**

Run: `.test-venv\Scripts\python.exe -m pytest tests/test_residue_dynamics_v0599.py -k "reference or dihedral or kabsch" -q`

Expected: import failure.

- [x] **Step 3: Implement types and pure numerical helpers**

Use NumPy SVD for a proper rotation, including reflection correction:

```python
def kabsch_transform(mobile: np.ndarray, reference: np.ndarray):
    mobile_center = mobile.mean(axis=0)
    reference_center = reference.mean(axis=0)
    covariance = (mobile - mobile_center).T @ (reference - reference_center)
    left, _singular, right_t = np.linalg.svd(covariance)
    correction = np.eye(3)
    correction[-1, -1] = np.sign(np.linalg.det(left @ right_t)) or 1.0
    rotation = left @ correction @ right_t
    translation = reference_center - mobile_center @ rotation
    return rotation, translation
```

Calculate dihedrals with normalized plane normals and `atan2`; return NaN for zero-length central bonds or normals. Resolve frame numbers as 1-based and time input as ns converted to ps before nearest-frame comparison.

- [x] **Step 4: Run pure numerical tests**

Run: `.test-venv\Scripts\python.exe -m pytest tests/test_residue_dynamics_v0599.py -k "reference or dihedral or kabsch" -q`

Expected: all pass.

- [x] **Step 5: Write synthetic multi-frame metric tests**

Build a fake Universe/trajectory with a rigidly moving backbone and one residue whose side chain moves by exactly 1 Å after alignment. Assert:

```python
def test_rigid_motion_is_removed_and_local_motion_is_measured(fake_universe, tmp_path):
    result = analyze_selected_residues(_request(tmp_path), progress=None)
    rows = [row for row in result.timeseries_rows if row["residue_key"] == "residue:3"]
    assert rows[0]["rmsd_nm"] == pytest.approx(0.0)
    assert rows[1]["com_displacement_nm"] == pytest.approx(0.1)
    assert rows[1]["com_displacement_angstrom"] == pytest.approx(1.0)
```

Add tests for mass-weighted COM, massless geometry fallback warning, atom-name/index mapping, all stored frames visited, Backbone/Receptor/Solute fallback, per-atom RMSF, residue RMSF `sqrt(mean(atom_rmsf²))`, phi/psi/chi columns, absent angles, cancellation, and 50-residue operation.

- [x] **Step 6: Implement streaming analysis**

Implementation order:

1. Open `MDAnalysis.Universe(topology, trajectory)` without `in_memory=True`.
2. Read frame times in a first light pass and resolve the reference.
3. Capture reference fit coordinates and reference selected-heavy coordinates.
4. Stream all frames; for each frame:
   - check cancellation;
   - calculate Kabsch using the selected fit group;
   - transform only required atoms;
   - calculate one long-format row per residue;
   - calculate raw angles from the four catalog atom indices;
   - update per-atom Welford mean/M2 for RMSF;
   - emit bounded progress.
5. After streaming, calculate RMSF and unwrap each angle independently.

Use Å coordinates from MDAnalysis, divide distances by 10 for canonical nm, then multiply the same nm values by 10 for exported Å. Reject nonfinite or mismatched coordinates with the exact frame/residue identifier.

Timeseries row keys must be:

```python
{
  "frame_index", "frame_number", "time_ps", "time_ns",
  "residue_key", "chain_label", "resname", "resid",
  "rmsd_nm", "rmsd_angstrom",
  "com_displacement_nm", "com_displacement_angstrom",
  "phi_deg", "phi_unwrapped_deg", "psi_deg", "psi_unwrapped_deg",
  "chi1_deg", "chi1_unwrapped_deg", "chi2_deg", "chi2_unwrapped_deg",
  "chi3_deg", "chi3_unwrapped_deg", "chi4_deg", "chi4_unwrapped_deg",
}
```

RMSF rows carry atom identity plus `rmsf_nm`, `rmsf_angstrom`, and a final summary row with `atom_name="__RESIDUE_RMS__"`.

- [x] **Step 7: Run the complete numerical suite**

Run: `.test-venv\Scripts\python.exe -m pytest tests/test_residue_dynamics_v0599.py -q`

Expected: all synthetic numerical tests pass with no GROMACS/VMD dependency.

- [x] **Step 8: Record Task 3 checkpoint**

Record files and exact tests. Do not initialize Git.

**Task 3 checkpoint (2026-08-24):** changed `analysis/residue_dynamics.py`
and `tests/test_residue_dynamics_v0599.py`; independent scientific review passed
after rank-safe alignment fallback, finite reference-time conversion, and explicit
dihedral availability metadata were added. Final verification: `31 passed in 0.62s`.

---

### Task 4: CSV, cache, nm/Å/dual-unit plots, and report

**Files:**
- Modify: `analysis/residue_dynamics.py`
- Create: `analysis/residue_dynamics_plotting.py`
- Modify: `tests/test_residue_dynamics_v0599.py`
- Read helpers from: `analysis/plotting.py:110-140`

**Interfaces:**
- Consumes: `ResidueDynamicsResult` from Task 3.
- Produces: `write_residue_dynamics_outputs(result, output_dir) -> dict[str, object]`.
- Produces: `plot_residue_dynamics(result, plots_dir) -> list[Path]`.
- Produces: `load_valid_residue_dynamics_cache(output_dir, signature) -> dict | None`.
- Produces: `run_residue_dynamics(request, *, progress=None, cancelled=None) -> dict[str, object]` as the GUI-facing orchestration API.
- Consumed by: Task 5.

- [x] **Step 1: Write failing output and unit-conversion tests**

```python
def test_csv_contains_exact_nm_and_angstrom_pairs(tmp_path):
    summary = write_residue_dynamics_outputs(_known_result(), tmp_path)
    rows = list(csv.DictReader(Path(summary["timeseries_csv"]).open(encoding="utf-8")))
    for row in rows:
        assert float(row["rmsd_angstrom"]) == pytest.approx(float(row["rmsd_nm"]) * 10)
        assert float(row["com_displacement_angstrom"]) == pytest.approx(
            float(row["com_displacement_nm"]) * 10
        )


def test_each_distance_metric_has_nm_angstrom_and_dual_figures(tmp_path):
    paths = plot_residue_dynamics(_known_result(), tmp_path)
    stems = {path.stem for path in paths if path.suffix == ".png"}
    assert {"rmsd_nm", "rmsd_angstrom", "rmsd_dual_unit"} <= stems
    assert {"com_displacement_nm", "com_displacement_angstrom",
            "com_displacement_dual_unit"} <= stems
```

Also assert SVG/PDF/TIFF/PNG output, RMSF three-unit variants, raw/unwrapped angle figures, combined and per-residue plots, manifest/report paths, and no linear angle mean claim.

- [x] **Step 2: Run output tests and verify failure**

Run: `.test-venv\Scripts\python.exe -m pytest tests/test_residue_dynamics_v0599.py -k "csv or plot or report or cache" -q`

Expected: missing functions/modules.

- [x] **Step 3: Implement long-format CSV and the three distance figure variants**

Use the existing publication context and `_save_figure`. For dual units, draw one curve and link the right axis:

```python
secondary = axis.secondary_yaxis(
    "right",
    functions=(lambda nm: nm * 10.0, lambda angstrom: angstrom / 10.0),
)
secondary.set_ylabel("Distance (Å)")
```

Do not plot a second converted curve. Use deterministic color assignment by residue key and include chain/resname/resid in labels. Split files into `plots/combined/` and `plots/by_residue/<safe-key>/`.

- [x] **Step 4: Implement angle figures and the Chinese report**

For each available angle, create raw `[-180,180)` and unwrapped time-series figures. Calculate circular mean and resultant length with sine/cosine components, never arithmetic mean. The Markdown report lists:

- input paths and fingerprints;
- exact selection and atom indices;
- reference request and resolved frame/time;
- fit group and frame count;
- all output links;
- missing-angle/mass fallback warnings;
- interpretation boundary that local motion alone does not prove function or stability.

- [x] **Step 5: Implement cache signature and fingerprint validation**

Create `RESIDUE_DYNAMICS_REVISION = 1`. Hash a canonical JSON payload containing topology/trajectory fingerprints, ordered selected keys, reference request and resolved reference, fit group, every-frame mode, and revision. Validate every output fingerprint before reuse. Do not include focus display mode, colors, transparency, VMD frame step, or solvent initial visibility.

When a request adds residues to an otherwise identical cache, keep validated rows/plots for existing residue keys, analyze only missing keys, then atomically rewrite combined CSV/plots/manifest. A removed residue creates a new filtered combined result but does not delete prior per-residue directories.

- [x] **Step 6: Run all numerical/output/cache tests**

Run: `.test-venv\Scripts\python.exe -m pytest tests/test_residue_dynamics_v0599.py -q`

Expected: all pass; all generated distance rows satisfy the factor-of-ten invariant.

- [x] **Step 7: Record Task 4 checkpoint**

Record files, test count, and sample output tree. Do not initialize Git.

**Task 4 checkpoint (2026-08-24):** extended `analysis/residue_dynamics.py`,
created `analysis/residue_dynamics_plotting.py`, and extended
`tests/test_residue_dynamics_v0599.py`. Final independent review passed with
`42 passed in 48.08s`, including incremental add/remove cache probes, exact
nm/Å conversion, circular-statistics edge cases, four publication formats,
partial-plot failure preservation, and atomic promotion.

---

### Task 5: Focus panel, immutable workers, and AnalysisPage integration

**Files:**
- Create: `app/gui/residue_focus.py`
- Modify: `app/gui/main_window.py:5580-5710,5840-5905,6200-6290,6340-6785`
- Create: `tests/test_residue_focus_gui_v0599.py`
- Modify: `tests/test_vmd_multimer_gui_v0598.py`
- Modify: `tests/test_vmd_visibility_gui_v0597.py`
- Modify: `tests/test_vmd_progress_thread_safety_v0595.py`

**Interfaces:**
- Consumes: catalog/parser from Task 1, focus request/state APIs from Task 2, `run_residue_dynamics` from Task 4.
- Produces: `ResidueFocusSelection(entries, focus, reference, errors)` immutable GUI snapshots, with `reference` using Task 3's `ReferenceFrameRequest`.
- Produces: `ResidueFocusPanel(QWidget)` with signals `applyRequested`, `openRequested`, `analyzeRequested`.
- Produces panel methods: `set_catalog`, `clear_catalog`, `snapshot`, `set_busy`, `set_live_status`.
- Produces workers: `ResidueCatalogWorker`, `ResidueDynamicsWorker`.
- Modifies: `VmdSessionWorker` to receive a frozen `ResidueFocusRequest | None`.

- [x] **Step 1: Write failing panel behavior tests**

```python
def test_table_and_manual_expression_form_a_deduplicated_union(qtbot):
    panel = ResidueFocusPanel()
    panel.set_catalog(_catalog_A45_A46_B45())
    panel.set_checked_keys(("residue:0",))
    panel.manual_input.setText("A:46")
    snapshot = panel.snapshot()
    assert [entry.key for entry in snapshot.entries] == ["residue:0", "residue:1"]


def test_ambiguous_input_disables_all_execution_buttons(qtbot):
    panel = ResidueFocusPanel()
    panel.set_catalog(_catalog_A45_A46_B45())
    panel.manual_input.setText("45")
    assert "必须指定链" in panel.validation_label.text()
    assert not panel.apply_button.isEnabled()
    assert not panel.open_button.isEnabled()
    assert not panel.analyze_button.isEnabled()
```

Add tests for search filtering without losing checks, selected-only/context modes, first/frame/time references, maximum 50, no topology, clearing inputs, busy disable, and signals carrying no QWidget.

- [x] **Step 2: Run GUI tests and verify import failure**

Run: `.test-venv\Scripts\python.exe -m pytest tests/test_residue_focus_gui_v0599.py -q`

Expected: import failure because `app.gui.residue_focus` does not exist.

- [x] **Step 3: Implement the focused panel as a separate widget**

Use `QTreeWidget` with five columns and check states, a search `QLineEdit`, manual `QLineEdit`, validation `QLabel`, two-mode `QComboBox`, reference `QComboBox`, frame `QSpinBox`, time `QDoubleSpinBox`, and three `QPushButton`s. The panel must not import `AnalysisPage` or start threads.

`snapshot()` must:

1. copy checked keys;
2. parse manual text;
3. return errors without executable entries if parsing fails;
4. build `FocusGroup`s from catalog atom indices with deterministic VMD color IDs;
5. freeze reference mode/value;
6. return only immutable dataclasses.

Use this exact snapshot type:

```python
@dataclass(frozen=True)
class ResidueFocusSelection:
    entries: tuple[ResidueCatalogEntry, ...]
    focus: ResidueFocusRequest | None
    reference: ReferenceFrameRequest
    errors: tuple[str, ...]
```

- [x] **Step 4: Run panel-only tests**

Run: `.test-venv\Scripts\python.exe -m pytest tests/test_residue_focus_gui_v0599.py -k panel -q`

Expected: panel tests pass offscreen.

- [x] **Step 5: Write failing worker and AnalysisPage wiring tests**

Verify source and runtime behavior:

```python
def test_vmd_worker_receives_frozen_focus_without_widget_access():
    worker_source = _section("class VmdSessionWorker", "class AnalysisPage")
    assert "viewer_residue_focus" in worker_source
    assert "ResidueFocusPanel" not in worker_source
    assert ".snapshot()" not in worker_source


def test_raw_mode_contains_explicit_chain_safety_refusal():
    startup = _section(
        "    def _start_vmd_session(self, mode: str",
        "    @Slot(str, float)\n    def _on_vmd_progress",
    )
    assert "重点氨基酸的链特异显示仅支持处理后的 VMD 会话" in startup
    assert "原始结构可能不保留与 TPR 一致的链和原子顺序" in startup
    assert "return" in startup
```

Add tests that a newly selected TPR starts one catalog thread, stale catalog results are ignored by topology fingerprint, catalog errors are nonfatal to ordinary analysis, busy state disables the panel, and cancellation does not leave a running worker reference.

- [x] **Step 6: Implement catalog and dynamics workers**

`ResidueCatalogWorker.run()` calls only `build_residue_catalog(topology)` and emits the topology fingerprint with the result. `AnalysisPage` applies it only if the current TPR fingerprint still matches.

`ResidueDynamicsWorker.run()` receives frozen paths, selected entries, reference, multimer mode, GROMACS path, and output directory. It:

1. calls `prepare_vmd_session` with `mode="processed"` and the frozen `viewer_residue_focus`, without calling `launch_vmd_session`, to obtain/reuse full `viewer_full.xtc`;
2. calls `run_residue_dynamics`;
3. emits progress through Qt signals;
4. checks the existing stop marker;
5. returns the summary or a clear cancelled/failed signal.

- [x] **Step 7: Wire the panel into AnalysisPage**

Add the panel below the existing multimer status. On file discovery/clear, refresh/clear its catalog. Wire:

- `openRequested` → `_start_vmd_session("processed", focus_snapshot=snapshot)`;
- the existing processed VMD button → use current valid focus snapshot when nonempty;
- `applyRequested` → `update_focus_state`, then a `QTimer` poll of `read_focus_ack` with a 5-second timeout;
- `analyzeRequested` → start `ResidueDynamicsWorker` into `analysis_standalone/selected_residues`;
- raw button with nonempty focus → show the approved explanation and do not silently discard selection.

Do not block the GUI while waiting for an ack. Do not use Python lambdas that update widgets from worker threads. Extend `_set_analysis_busy` so all focus controls and buttons disable during incompatible work.

- [x] **Step 8: Run GUI/thread/VMD focused regressions**

Run:

```powershell
.test-venv\Scripts\python.exe -m pytest tests/test_residue_focus_gui_v0599.py tests/test_vmd_residue_focus_v0599.py tests/test_vmd_multimer_gui_v0598.py tests/test_vmd_visibility_gui_v0597.py tests/test_vmd_progress_thread_safety_v0595.py -q
```

Expected: all pass with `QT_QPA_PLATFORM=offscreen`; no worker reads a QWidget.

- [x] **Step 9: Record Task 5 checkpoint**

Record files and exact tests. Do not initialize Git.

**Task 5 checkpoint (2026-08-24):** created `app/gui/residue_focus.py`
and `tests/test_residue_focus_gui_v0599.py`, and integrated immutable catalog,
focus, acknowledgement, and numerical workers through `app/gui/main_window.py`.
The final GUI/VMD/legacy regression set completed with `118 passed`; the
catalog and numerical layers completed with `111 passed`; an additional
layout/startup/worker-lifecycle set completed with `15 passed`; `compileall`
completed with exit code 0. Independent review confirmed topology fingerprint,
active-session signature, replica-continuity, representation-name, exact ack,
and ordinary processed-mode fallback safeguards. No Git operation was performed.

---

### Task 6: Cross-feature cache, simulator, cancellation, and compatibility regressions

**Files:**
- Create: `tests/test_residue_focus_integration_v0599.py`
- Modify: `tests/test_vmd_residue_focus_v0599.py`
- Modify: `tests/test_residue_dynamics_v0599.py`
- Modify: `tests/test_residue_focus_gui_v0599.py`
- Modify: `tests/test_vmd_memory_safety_v0596.py`
- Modify: `tests/test_vmd_visibility_autoplay_v0597.py`

**Interfaces:**
- Consumes all Tasks 1–5 interfaces.
- Produces no new public API; this task closes cross-module failure modes.

- [x] **Step 1: Add an end-to-end simulated topology/trajectory test**

Use a fake two-chain MDAnalysis Universe with duplicate resid 45 and six known frames. Select `B:45`, prepare a processed cached session, live-update from context to selected-only, and run numerical analysis. Assert:

- only chain B atom indices appear in focus state;
- switching mode records zero GROMACS calls;
- VMD script retains autoplay and multimer output;
- six numerical frames are analyzed even when VMD frame step is 3;
- nm/Å CSV values and all three figure variants exist.

- [x] **Step 2: Add cache and corruption tests**

Cover:

- display-only focus changes rewrite state/Tcl but not `viewer_full.xtc`;
- changed selected keys invalidate numerical cache only;
- changed reference frame invalidates numerical cache;
- corrupt focus state/ack does not affect the playing trajectory;
- corrupt numerical CSV/output fingerprint forces recomputation;
- 0.5.98 VMD processing-revision-2 monomer/multimer caches remain reusable when scientifically compatible;
- residue focus never enables revision-1 unsafe multimer migration.

- [x] **Step 3: Add cancellation and partial-plot tests**

Cancel during frame streaming and assert no final manifest is promoted. Force one plot save to fail and assert CSV remains, status is `numeric_complete_plots_partial`, warning contains the failing path, and cache is not reported fully complete.

- [x] **Step 4: Run the integrated simulator set**

Run:

```powershell
.test-venv\Scripts\python.exe -m pytest tests/test_residue_selection_v0599.py tests/test_vmd_residue_focus_v0599.py tests/test_residue_dynamics_v0599.py tests/test_residue_focus_gui_v0599.py tests/test_vmd_memory_safety_v0596.py tests/test_vmd_visibility_autoplay_v0597.py -q
```

Expected: all pass; record exact counts and duration.

- [x] **Step 5: Compile modified Python packages**

Run:

```powershell
.test-venv\Scripts\python.exe -m compileall -q analysis app tests
```

Expected: exit 0.

- [x] **Step 6: Record Task 6 checkpoint**

Record simulator evidence, test count, compilation result, and files. Do not initialize Git.

**Task 6 checkpoint (2026-08-24):** created
`tests/test_residue_focus_integration_v0599.py` as an independent cross-module
simulator. It covers duplicate `A:45`/`B:45` topology entries, six stored
frames, processed multimer VMD focus, live context-to-selected-only updates,
display-only cache reuse, numerical selection/reference/fingerprint cache
invalidation, corrupt state/ack isolation, second-pass cancellation, partial
plot publication, 0.5.98 revision-2 monomer/multimer reuse, and rejection of
revision-1 multimer migration even when residue focus is requested. The
integrated Task 6 command completed with `214 passed in 90.33s`; `.test-venv\Scripts\python.exe -m compileall -q analysis app tests`
completed with exit code 0. No Git operation was performed.

---

### Task 7: Version 0.5.99, user documentation, and release contracts

**Files:**
- Modify: `version.py`
- Modify: `pyproject.toml`
- Modify: `packaging/installer.iss`
- Modify: `packaging/installer.nsi`
- Modify: `packaging/build_release_archives.py`
- Modify: `README.md`
- Modify: `USER_GUIDE.md`
- Create: `tests/test_release_v0599.py`
- Modify: `tests/test_release_v0598.py` to retain only historical-record checks
- Create after measured tests: `MODIFIED_FILES_V0599.md`
- Create after measured tests: `PYTHON_TEST_REPORT_V0599.md`

**Interfaces:**
- Produces synchronized public version `0.5.99`.
- Produces source archive discovery for every new module, test, design, plan, and release record.

- [x] **Step 1: Write the failing release test**

Copy the 0.5.98 contract and assert:

```python
def test_all_current_version_identifiers_are_v0599():
    assert version.__version__ == "0.5.99"
    assert app.__version__ == "0.5.99"
    assert workflow.__version__ == "0.5.99"
    assert project["project"]["version"] == "0.5.99"
    assert 'AppVersion "0.5.99"' in installer_iss
    assert '!define APP_VERSION "0.5.99"' in installer_nsi


def test_v0599_source_archive_reserves_all_new_files():
    required = {
        "analysis/residue_selection.py",
        "analysis/vmd_residue_focus.py",
        "analysis/residue_dynamics.py",
        "analysis/residue_dynamics_plotting.py",
        "app/gui/residue_focus.py",
        "MODIFIED_FILES_V0599.md",
        "PYTHON_TEST_REPORT_V0599.md",
    }
    assert required <= set(archives.SOURCE_FILES)
```

- [x] **Step 2: Run the release test and verify failure**

Run: `.test-venv\Scripts\python.exe -m pytest tests/test_release_v0599.py -q`

Expected: fails on 0.5.98 identifiers and missing release records.

- [x] **Step 3: Synchronize version identifiers and archive discovery**

Set all current identifiers to `0.5.99`. Preserve 0.5.98 historical records and archives. Add every new source/test/design/plan path to the source archive discovery contract.

- [x] **Step 4: Update README and USER_GUIDE**

Document exact syntax `A:45,67-72; B:101`, table union behavior, duplicate-chain rejection, 50-residue limit, processed-only chain safety, context/selected-only display, live apply behavior, reference modes, metrics, angle caveats, nm/Å/dual plots, output directory, and the fact that visualization/metrics do not prove function or stability.

- [x] **Step 5: Run focused release and documentation tests**

Run:

```powershell
.test-venv\Scripts\python.exe -m pytest tests/test_release_v0599.py tests/test_release_v0598.py tests/test_residue_focus_gui_v0599.py -q
```

Expected: only the deliberate missing `MODIFIED_FILES_V0599.md` / `PYTHON_TEST_REPORT_V0599.md` check may fail before measured reports are written.

- [x] **Step 6: Record Task 7 pre-report checkpoint**

Record exact result; do not create test claims before running the complete suite.

**Task 7 pre-report checkpoint (2026-08-24):** synchronized all current and
fallback version identifiers to `0.5.99`, documented the selected-residue
workflow and installation path, strengthened source-archive discovery and
verification contracts, and retained 0.5.98 as historical evidence only. The
final focused release audit completed with `6 passed, 1 failed in 2.40s`; the
only failure was the deliberately absent measured V0599 release records. No
release report or archive was created before the complete suite, and no Git
operation was performed.

---

### Task 8: Complete regression, release records, source archive, and remote real-data acceptance

**Files:**
- Create/update: `MODIFIED_FILES_V0599.md`
- Create/update: `PYTHON_TEST_REPORT_V0599.md`
- Produce: `dist/AutoGMX-Source-v0.5.99.zip`
- Produce: `dist/AutoGMX-Source-v0.5.99.zip.sha256`

**Interfaces:**
- Consumes completed implementation and tests.
- Produces measured release evidence and user-deliverable archive.

- [x] **Step 1: Run the complete pre-report Python suite**

Run: `.test-venv\Scripts\python.exe -m pytest -q`

Expected: either all pass or exactly the deliberate missing-report contract fails. Record exact pass/fail/skip/subtest counts and duration; investigate any other failure before proceeding.

- [x] **Step 2: Write release records from actual evidence**

`MODIFIED_FILES_V0599.md` lists every changed/created source, test, design, plan, documentation, version, and packaging file with its role. `PYTHON_TEST_REPORT_V0599.md` records environment versions, focused commands/results, simulator evidence, complete pre-report result, and explicit scope limitations. Do not claim remote acceptance before it runs.

- [x] **Step 3: Run report-present release and complete suites**

Run:

```powershell
.test-venv\Scripts\python.exe -m pytest tests/test_release_v0599.py -q
.test-venv\Scripts\python.exe -m pytest -q
```

Expected: zero failures. Update the report with exact final counts/duration, then rerun `tests/test_release_v0599.py` once more.

- [x] **Step 4: Build and independently verify source-only archive**

Run:

```powershell
.test-venv\Scripts\python.exe packaging/build_release_archives.py --source-only
Get-FileHash -Algorithm SHA256 dist\AutoGMX-Source-v0.5.99.zip
Get-Content dist\AutoGMX-Source-v0.5.99.zip.sha256
```

Expected: internal archive verification passes; independently computed hash equals the sidecar. Do not build a Windows EXE.

- [x] **Step 5: Transfer/unpack through the user's established remote workflow**

Use the existing UU remote GUI/file-transfer workflow only with the user-provided target. Do not use Windows terminal UI automation. Keep the current 0.5.98 installation and test data intact; place 0.5.99 beside it.

- [x] **Step 6: Run real two-chain selection and live-VMD acceptance**

Using the existing remote dimer project:

1. Open 0.5.99 AnalysisPage and select the project.
2. Confirm two protein chains and the residue table populate.
3. Choose a resid duplicated across chains via table and `B:<resid>` manual syntax.
4. Launch processed VMD and confirm only the requested chain's residue is highlighted.
5. Let animation advance, capture current frame, apply the other display mode, and confirm frame/view/playback do not reset.
6. Confirm ligand remains visible and solvent atoms remain present/independently toggleable.
7. Run selected-residue dynamics with first-frame, explicit-frame, and time-ns reference modes on a bounded selection.
8. Open output CSV/figures through GUI and verify nm, Å, dual-unit, RMSF, raw angle, and unwrapped angle outputs.
9. Spot-check one finite row satisfies Å = nm × 10.
10. Read VMD/conversion/analysis logs and record warnings separately from failures.

- [x] **Step 7: Update the test report with remote evidence**

Record remote AutoGMX/VMD versions, project path, selected residue identifiers, loaded frame count, focus revision/ack, analysis frame count, generated output count, warnings, and whether each acceptance item passed. Do not include passwords, device credentials, or personal identifiers.

- [x] **Step 8: Rebuild the archive after the final report update**

Run the source-only build and SHA-256 verification again because the report content changed. Record final absolute ZIP path, byte size, and hash.

- [x] **Step 9: Final checkpoint**

Report feature outcome, automated and remote results, final archive/hash, any nonblocking scientific warnings, and that no Git commit exists because the extracted source has no repository metadata.
