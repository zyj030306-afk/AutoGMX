# P450/Heme Coordination Classification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Correct P450/heme structural semantics so Fe–ligand coordination is never treated as heme-c thioether chemistry, while true non-Fe Cys–heme-carbon links and explicit HEC remain heme-c evidence.

**Architecture:** Add one dependency-free relation helper that classifies an atom pair from `AtomRecord` fields, then make both `workflow.heme` and `workflow.structure` consume it. Heme inspection will emit separate coordination and covalent records with backward-compatible legacy fields; structure validation will suppress only metal-coordination pairs from the polymer–ligand covalent FATAL path. Existing route, checkpoint, scientific-identity, and task-chain files remain untouched unless a regression demonstrates an interface contract needs an additive field.

**Tech Stack:** Python 3.10+, pytest, existing `AtomRecord`/PDB parser, JSON/Markdown reports; no new dependencies and no real external chemistry executables.

## Global Constraints

- `HEM FE ↔ CYS/CYX SG` is metal/axial coordination, not heme-c evidence and not a covalent crosslink.
- `HEM FE ↔ HIS NE2`, `MET S`, and O/N/S axial partners receive the same coordination treatment.
- Explicit `HEC` remains a strong heme-c suggestion.
- A `HEM`/`HEME` Cys/CYX thioether suggestion requires a non-Fe heme carbon paired with SG or sulfur element; do not hard-code a PDB-specific vinyl atom name list.
- Preserve existing JSON keys/API, checkpoint markers, scientific identity, `.cpt`/`.log`/`.edr`/`.xtc`/checkpoint metadata, completed outputs, resume, orphan reconciliation, Slurm, and route execution behavior.
- Do not infer oxidation state, spin, multiplicity, distal ligand, or other catalytic state from coordinates.
- Do not use string-suffix parsing of labels as the chemical decision source; use `AtomRecord` fields.
- Real CYP153A33/MCPB.py/Gaussian/CP2K/GROMACS execution is only reported if actually available; otherwise mark `NOT RUN`.
- The source tree has no Git metadata; do not fabricate commits.

## File Map and Interfaces

- Create `workflow/heme_relations.py`: pure `AtomRecord` pair predicates and serializable relation-record helpers; no I/O and no imports from `heme` or `structure`.
- Modify `workflow/heme.py:inspect_heme_centers`: classify CONECT pairs with the shared helper, emit `coordination_links`, preserve `covalent_crosslinks`, enrich both records with atom serial/name/element/residue fields, and infer heme type only from explicit HEC or true non-Fe C–S evidence.
- Modify `workflow/structure.py:validate_structure` and `blocking_structure_issues`: use the same pair classifier, add `coordination_links`, and leave true polymer–ligand covalent warnings/FATAL behavior intact.
- Inspect `workflow/heme_validation.py`, `workflow/heme_mcpb.py`, `workflow/heme_runner.py`, `workflow/p450/`, GUI/report code, and pipeline call sites for assumptions; make only additive compatibility updates if required.
- Create `tests/test_p450_heme_coordination_semantics_v0617.py`: synthetic HEM/HEC fixtures, exact Cys/His/true Cys–carbon relations, structure validation, routing, and geometry regression.
- Update `docs/reports/p450-v51-redox-consistency-verification.md` or add a dedicated report only after tests pass; record root cause, changed functions, before/after semantics, compatibility, and explicit `NOT RUN` boundaries.

---

### Task 1: Add failing relation and heme-detection regressions

**Files:**
- Create: `tests/test_p450_heme_coordination_semantics_v0617.py`
- Read-only reference: `workflow/components.py`, `workflow/heme.py`, `workflow/structure.py`

**Interfaces:**
- Consumes: `identify_components`, `inspect_heme_centers`, `validate_structure`, `blocking_structure_issues`.
- Produces: failing tests that specify the additive `coordination_links` schema and preserve legacy `covalent_crosslinks` behavior for true covalent links.

- [ ] **Step 1: Write the synthetic PDB helper and failing tests**

Use generic residue/chain IDs and coordinates, with the P450 geometry represented by four Fe–N distances, one SG at 2.251 Å, and `CONECT FE SG`. Assert the following before implementation:

```python
def test_fe_cys_is_axial_coordination_not_heme_c(tmp_path):
    pdb = _write_heme_with_partner(tmp_path / "p450.pdb", partner_resname="CYS", partner_atom="SG", partner_element="S", partner_distance=2.251, conect=True)
    atoms, components = identify_components(pdb)
    center = inspect_heme_centers(pdb, atoms, components)[0]
    assert center["heme_type_suggestion"] == "b"
    assert center["suggested_axial_ligands"] == ["A:CYS418:SG"]
    assert center["covalent_crosslinks"] == []
    assert center["coordination_links"][0]["heme_atom_name"] == "FE"
    assert center["coordination_links"][0]["partner_atom_name"] == "SG"
    assert center["coordination_links"][0]["distance_A"] == 2.251

def test_true_cys_heme_carbon_is_covalent_and_heme_c(tmp_path):
    pdb = _write_heme_with_partner(tmp_path / "hemec.pdb", partner_resname="CYS", partner_atom="SG", partner_element="S", partner_distance=1.82, heme_atom_name="C1", conect=True)
    atoms, components = identify_components(pdb)
    center = inspect_heme_centers(pdb, atoms, components)[0]
    assert center["heme_type_suggestion"] == "c"
    assert center["coordination_links"] == []
    assert center["covalent_crosslinks"][0]["heme_atom_name"] == "C1"

def test_explicit_hec_remains_heme_c(tmp_path):
    pdb = _write_heme_with_partner(tmp_path / "hec.pdb", heme_resname="HEC", partner_resname="ALA", partner_atom="CA", partner_element="C", partner_distance=2.8, conect=False)
    atoms, components = identify_components(pdb)
    assert inspect_heme_centers(pdb, atoms, components)[0]["heme_type_suggestion"] == "c"
```

Also add Fe–His coordination and structure-validator assertions:

```python
def test_fe_his_coordination_is_not_polymer_ligand_covalent_fatal(tmp_path):
    pdb = _write_heme_with_partner(tmp_path / "his.pdb", partner_resname="HIS", partner_atom="NE2", partner_element="N", partner_distance=2.10, conect=True)
    atoms, components = identify_components(pdb)
    report = validate_structure(pdb, components)
    assert report["covalent_crosslinks"] == []
    assert report["coordination_links"]
    assert not any("Possible covalent polymer" in item["message"] for item in report["issues"])
```

- [ ] **Step 2: Run the new tests to verify they fail for the current bug**

Run:

```powershell
python -m pytest -q -p no:cacheprovider --basetemp .pytest-p450-heme-semantics-red tests/test_p450_heme_coordination_semantics_v0617.py
```

Expected: failures showing current `heme_type_suggestion == "c"`, Fe–S in `covalent_crosslinks`, and the structure FATAL.

---

### Task 2: Implement shared atom-pair semantics

**Files:**
- Create: `workflow/heme_relations.py`
- Test: `tests/test_p450_heme_coordination_semantics_v0617.py`

**Interfaces:**
- Consumes: `AtomRecord`.
- Produces:
  - `is_metal_coordination_pair(left: AtomRecord, right: AtomRecord, heme_residues: frozenset[str] = HEME_RESIDUES) -> bool`
  - `is_heme_c_covalent_pair(left: AtomRecord, right: AtomRecord, heme_residues: frozenset[str] = HEME_RESIDUES) -> bool`
  - `relation_record(left: AtomRecord, right: AtomRecord, distance_A: float | None = None) -> dict[str, object]`

- [ ] **Step 1: Implement deterministic predicates**

The helper must normalize names/elements/residue names to uppercase and identify the heme-side atom by residue membership. A pair is coordination when exactly one side is a heme atom, that side is Fe, and the other side is an external N/O/S/C axial donor. A pair is heme-c covalent when exactly one side is a heme atom, the heme side is not Fe and is carbon, and the partner is CYS/CYX SG or sulfur element. It must not use labels, file access, or PDB-specific chain/residue IDs.

```python
def is_metal_coordination_pair(left, right, heme_residues=frozenset({"HEM", "HEME", "HEC"})):
    if (left.resname.upper() in heme_residues) == (right.resname.upper() in heme_residues):
        return False
    metal = left if left.resname.upper() in heme_residues else right
    partner = right if metal is left else left
    return (metal.element.upper() == "FE" or metal.name.upper() == "FE") and partner.element.upper() in {"N", "O", "S", "C"}

def is_heme_c_covalent_pair(left, right, heme_residues=frozenset({"HEM", "HEME", "HEC"})):
    if (left.resname.upper() in heme_residues) == (right.resname.upper() in heme_residues):
        return False
    heme = left if left.resname.upper() in heme_residues else right
    partner = right if heme is left else left
    partner_is_sulfur = partner.element.upper() == "S" or partner.name.upper() == "SG"
    return heme.element.upper() == "C" and heme.name.upper() != "FE" and partner.resname.upper() in {"CYS", "CYX"} and partner_is_sulfur
```

- [ ] **Step 2: Add predicate-level tests**

Test Fe–Cys, Fe–His, Fe–Met/O, true Cys–carbon, and false same-residue/non-Fe-non-carbon cases using `AtomRecord` instances. Run:

```powershell
python -m pytest -q -p no:cacheprovider --basetemp .pytest-p450-heme-relations tests/test_p450_heme_coordination_semantics_v0617.py -k 'pair or predicate'
```

Expected: PASS after Task 1 fixtures are present and the helper is implemented.

---

### Task 3: Correct heme inspection and report schema additively

**Files:**
- Modify: `workflow/heme.py:inspect_heme_centers`
- Inspect for compatibility: `workflow/heme_validation.py`, `workflow/heme_mcpb.py`, `workflow/heme_runner.py`, `app/gui/heme_panel.py`, `app/gui/main_window.py`
- Test: `tests/test_p450_heme_coordination_semantics_v0617.py`, `tests/test_heme_workflow_v0565.py`, `tests/test_heme_route_runner_v0591.py`

**Interfaces:**
- Consumes: shared relation predicates and `AtomRecord` records.
- Produces: existing `heme_type_suggestion`, `axial_candidates`, `suggested_axial_ligands`, and `covalent_crosslinks`; additive `coordination_links` and richer relation dictionaries containing `heme_atom`, `heme_serial`, `heme_atom_name`, `heme_element`, `partner`, `partner_serial`, `partner_atom_name`, `partner_element`, `partner_resname`, and `distance_A`.

- [ ] **Step 1: Replace the broad Cys crosslink inference**

For every inter-component CONECT pair, compute its distance and append exactly one of `coordination_links` or `covalent_crosslinks`. Use `is_heme_c_covalent_pair` for heme-c evidence; never infer type from `partner_resname` alone. Keep `HEC` as a strong explicit suggestion, otherwise default `HEM`/`HEME` to `b` unless at least one true heme-c covalent pair exists.

- [ ] **Step 2: Preserve axial candidates and enhance explicit coordination**

Keep the distance-based 1.5–3.0 Å candidates and stable sorting. If a CONECT Fe–partner pair is present, include it in `coordination_links` even if the partner is not among the first two suggestions; do not fill catalytic state fields from geometry.

- [ ] **Step 3: Run heme regressions**

```powershell
python -m pytest -q -p no:cacheprovider --basetemp .pytest-p450-heme-inspect tests/test_heme_workflow_v0565.py tests/test_heme_route_runner_v0591.py tests/test_p450_heme_coordination_semantics_v0617.py
```

Expected: all existing heme route tests and new coordination/type tests pass.

---

### Task 4: Correct structure validation without disabling true covalent checks

**Files:**
- Modify: `workflow/structure.py:validate_structure`, `workflow/structure.py:blocking_structure_issues`
- Test: `tests/test_p450_heme_coordination_semantics_v0617.py`, `tests/test_components.py`

**Interfaces:**
- Consumes: the same pair predicates and relation record helper as `workflow.heme`.
- Produces: existing `covalent_crosslinks` list/API, additive `coordination_links` list, and unchanged FATAL behavior for true polymer–ligand covalent CONECT records.

- [ ] **Step 1: Classify each CONECT pair once**

Skip Fe coordination pairs from `covalent_crosslinks`; append a serializable coordination record to `coordination_links`. For all other polymer/non-polymer pairs, retain the current covalent string and FATAL issue behavior. Deduplicate undirected pairs so a repeated `CONECT` line does not duplicate evidence.

- [ ] **Step 2: Add true-covalent and compatibility tests**

Assert true Cys–heme-carbon still appears in `covalent_crosslinks` and still produces the polymer–ligand FATAL, while Fe–Cys and Fe–His appear only in `coordination_links` and do not produce that FATAL. Assert `blocking_structure_issues` returns no polymer-crosslink blocker for coordination and still returns one for true covalent linkage.

- [ ] **Step 3: Run structure tests**

```powershell
python -m pytest -q -p no:cacheprovider --basetemp .pytest-p450-structure-semantics tests/test_components.py tests/test_p450_heme_coordination_semantics_v0617.py
```

---

### Task 5: Verify routing and task-chain compatibility

**Files:**
- Inspect: `workflow/heme_mcpb.py`, `workflow/heme_runner.py`, `workflow/heme_validation.py`, `workflow/p450/`, `workflow/pipeline.py`, GUI heme panel/report paths.
- Modify only if required: additive schema handling for `coordination_links`; no checkpoint deletion or identity migration.
- Test: `tests/test_heme_route_plan_v0591.py`, `tests/test_heme_route_runner_v0591.py`, `tests/test_heme_qmmm_v0591.py`, `tests/test_p450_v51_heme_integration.py`, new semantics tests.

**Interfaces:**
- Consumes: heme reports containing both relation lists.
- Produces: HEM/HEME/HEC remain excluded from ordinary ACPYPE/GAFF/GAFF2 selection; forcefield-template/MCPB/QM/MM routes continue to use the same center IDs and checkpoint workspaces.

- [ ] **Step 1: Search all consumers**

Run:

```powershell
rg -n "covalent_crosslinks|coordination_links|heme_type_suggestion|axial_candidates|HEM|HEME|HEC|CONECT|partner_resname|FE" workflow/heme.py workflow/structure.py workflow/heme_validation.py workflow/heme_mcpb.py workflow/heme_runner.py workflow/p450 app tests
```

Confirm no second `CYS/CYX + HEM -> c` rule remains and no consumer assumes `covalent_crosslinks` contains Fe coordination.

- [ ] **Step 2: Add route regression**

Use existing route fixtures to assert HEM/HEME/HEC are still rejected as ordinary ligands and still enter heme-specific routes. Verify `coordination_links` is persisted in `heme_workflow.json` without changing `p450_identity_digest` or checkpoint payload shape.

- [ ] **Step 3: Run route/checkpoint regressions**

```powershell
python -m pytest -q -p no:cacheprovider --basetemp .pytest-p450-route-semantics tests/test_heme_route_plan_v0591.py tests/test_heme_route_runner_v0591.py tests/test_heme_qmmm_v0591.py tests/test_p450_v51_heme_integration.py tests/test_p450_checkpoint_invalidation_v0617.py tests/test_crash_recovery_v0617.py tests/test_p450_heme_coordination_semantics_v0617.py
```

Expected: PASS; no scientific identity/checkpoint migration is needed because the new report field is not added to the P450 identity projection.

---

### Task 6: Compile, full regression, and scientific report

**Files:**
- Modify: `docs/reports/p450-v51-redox-consistency-verification.md`
- Optional: `docs/releases/v0.6.17.md` only if its current verification wording becomes stale.

- [ ] **Step 1: Compile workflow code**

```powershell
python -m compileall workflow
```

Record the exit code and any warnings exactly.

- [ ] **Step 2: Run required focused suites**

```powershell
python -m pytest -q -p no:cacheprovider --basetemp .pytest-p450-final-heme tests/test_heme_workflow_v0565.py tests/test_heme_route_runner_v0591.py tests/test_p450_v51_heme_integration.py tests/test_p450_heme_coordination_semantics_v0617.py
```

- [ ] **Step 3: Run the complete suite**

```powershell
python -m pytest -q -p no:cacheprovider --basetemp .pytest-p450-full-heme
```

If it cannot run, record `NOT RUN` and the concrete blocker; never label it PASS.

- [ ] **Step 4: Write the final report**

Record root causes for `heme.py` and `structure.py`, changed functions, before/after CYP153A33 semantics, Fe identity, proximal ligand, Fe–S and four Fe–N distances from the synthetic/real fixture, coordination/covalent records, PASS/FAIL/SKIP/NOT RUN counts, and compatibility answers for checkpoint/resume, scientific identity, old YAML, heme JSON, GUI, and MCPB/QM/MM routes.

- [ ] **Step 5: Rebuild only after all tests and report updates**

Run the source and Linux archive builders, reopen/verify their manifests and checksums, and report the resulting paths and SHA-256 values. Do not delete or rewrite user project outputs.

---

## Self-review checklist

- [ ] No production rule infers heme-c from Fe–Cys/Fe–His or from a label suffix.
- [ ] HEC remains heme-c; HEM/HEME true non-Fe Cys–carbon remains covalent/heme-c.
- [ ] Fe coordination is present in `coordination_links` and absent from `covalent_crosslinks`.
- [ ] Structure FATAL is suppressed only for metal coordination, not true covalent links.
- [ ] Ordinary ACPYPE/GAFF routing remains blocked for all heme residues.
- [ ] No checkpoint, scientific-identity, task-chain, runtime, or completed-output deletion/change occurred.
- [ ] Required tests and external-tool boundaries are explicitly reported.

## Execution record

- [x] Task 1: Added failing synthetic P450/HEC/true-covalent/structure regressions; the pre-fix run reproduced the heme-c suggestion and polymer–ligand FATAL.
- [x] Task 2: Added `workflow.heme_relations` and shared atom-pair predicates.
- [x] Task 3: Split heme `coordination_links` from `covalent_crosslinks`, enriched relation records, and preserved axial geometry.
- [x] Task 4: Updated structure validation with coordination exclusion, true-covalent retention, and undirected CONECT deduplication.
- [x] Task 5: Verified GUI/report persistence, ordinary-ligand exclusion, route tests, checkpoint tests, and crash-recovery tests.
- [x] Task 6: `compileall` passed; expanded phase suite passed 116 tests; full-suite result and the isolated unrelated VMD/Tcl rerun are recorded in `docs/reports/p450-heme-coordination-classification-v0617.md`.
- [x] Final packaging: source ZIP and optimized alias reopened with manifest/hash verification; Linux TAR.GZ reopened with path filtering and checksum verification.
