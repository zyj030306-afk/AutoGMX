# AutoGMX v0.6.17 P450/Heme Coordination Classification Fix

Date: 2026-09-20  
Source tree: `C:\Users\name is zyj\Desktop\school\postgraduate\Royal Jelly acid\codex\.autogmx-v0611-source-133104`

## A. Root cause

### `workflow/heme.py`

`inspect_heme_centers()` treated every inter-component `CONECT` involving a
Cys/CYX residue as heme-c evidence. Consequently, the chemically distinct
`HEM:FE ↔ CYS:SG` relationship was serialized as `covalent_crosslinks` and
promoted a normal P450 heme b center to the suggestion `c`.

### `workflow/structure.py`

`validate_structure()` classified every polymer/non-polymer `CONECT` pair as a
possible covalent crosslink. The same Fe–S coordination therefore produced the
blocking message `Possible covalent polymer–ligand CONECT`, even though no
polymer–heme covalent bond was present.

## B. Changed files

| File | Function/area | Change | Reason |
| --- | --- | --- | --- |
| `workflow/heme_relations.py` | `is_metal_coordination_pair`, `is_heme_c_covalent_pair`, `classify_heme_pair`, `relation_record` | Added deterministic, I/O-free atom-pair semantics based on `AtomRecord` fields | One chemical rule is shared by heme inspection and structure validation |
| `workflow/heme.py` | `inspect_heme_centers`, Markdown report rendering | Fe–external CONECT pairs go to `coordination_links`; only non-Fe Cys/CYX sulfur–heme-carbon pairs go to `covalent_crosslinks`; relation records are atom-explicit | Separate axial metal coordination from heme-c thioether evidence |
| `workflow/structure.py` | `validate_structure`, `write_validation_report` | Excludes only metal coordination from polymer–ligand covalent FATAL; adds `coordination_links` and additive `covalent_crosslink_records`; deduplicates undirected CONECT pairs | Preserve true covalent detection and old string-list API |
| `app/gui/heme_panel.py` | detected-center display | Shows explicit coordination and covalent-link evidence separately | Prevent GUI users from conflating Fe coordination with covalent chemistry |
| `tests/test_p450_heme_coordination_semantics_v0617.py` | New regression suite | Covers Fe–Cys, Fe–His, Fe–Met/O predicates, explicit HEC, true Cys–heme-carbon, structure blocking, routing, report persistence, and geometry | Lock the scientific semantics and compatibility contract |

`workflow/heme_validation.py`, `workflow/heme_mcpb.py`, `workflow/heme_runner.py`,
and `workflow/p450/` were inspected. They consume confirmed center fields and
route evidence, not the old crosslink inference, so no route/checkpoint rewrite
was needed.

## C. Before / after

### Before

```text
CYP153A33
HEM:FE ↔ CYS418:SG
→ covalent_crosslink
→ heme c
→ Possible covalent polymer–ligand CONECT (FATAL)
```

### After

```text
CYP153A33
HEM:FE ↔ CYS418:SG
→ metal/axial coordination
→ heme b
→ not in covalent_crosslinks
→ no polymer–ligand covalent FATAL from this pair
```

`HEC` remains a strong explicit heme-c suggestion. For `HEM`/`HEME`, heme-c
evidence requires an explicit non-Fe heme carbon connected to Cys/CYX sulfur;
Fe–Cys, Fe–His, Fe–Met, and Fe–O are never heme-c evidence.

## D. CYP153A33 geometry regression output

The supplied `cyp153a33.pdb` file is not present in this source tree. The new
synthetic regression reproduces the reported identifiers and geometry so the
classification contract is testable without hard-coding those values in
production code:

```yaml
heme_type_suggestion: b
iron:
  label: B:HEM1:FE
  serial: 8465
suggested_axial_ligands:
  - A:CYS418:SG
coordination_links:
  - metal_atom: B:HEM1:FE
    partner: A:CYS418:SG
    distance_A: 2.251
    is_metal_coordination: true
    is_covalent_crosslink: false
covalent_crosslinks: []
porphyrin_nitrogens:
  - B:HEM1:NA: 2.003
  - B:HEM1:NB: 2.019
  - B:HEM1:ND: 1.989
  - B:HEM1:NC: 2.050
```

Real `cyp153a33.pdb` execution: **NOT RUN — fixture unavailable**.

## E. Regression results

| Check | Result | Evidence |
| --- | --- | --- |
| `python -m compileall -q workflow` | PASS | Exit code 0 |
| New heme semantic, GUI, route, and component tests | PASS | 35 passed |
| Expanded P450/heme phase suite | PASS | 116 passed in 13.07s |
| Full `pytest -q` | PASS with one transient unrelated failure | 3177 passed, 23 skipped, 53 warnings, 12 subtests passed; one VMD/Tcl test failed in the long run and passed when rerun alone (`1 passed in 0.74s`) |
| Static search for duplicate Fe–Cys→heme-c rule | PASS | No matching production rule remains; only shared predicates are used |
| Real MCPB.py/Gaussian/CP2K/GROMACS execution | NOT RUN | External chemistry executables were not available/executed |

The isolated full-suite failure was
`tests/test_vmd_residue_focus_v0599.py::test_tcl_simulator_retries_corrupt_state_and_retires_on_wrong_token`; it is outside the changed files and did not reproduce alone.

## F. Compatibility

- **Checkpoint/resume/task-chain:** unaffected. No checkpoint/output deletion or marker migration occurred; route workspace IDs and state-machine nodes are unchanged.
- **Scientific identity:** unchanged. `coordination_links` and `covalent_crosslink_records` are heme/structure report fields and are not added to the P450 identity projection. A regression verifies the persisted `p450_identity_digest` remains equal to the materialized projection digest.
- **Old project YAML:** compatible; existing center configuration fields and defaults remain accepted.
- **Heme JSON:** `schema_version` remains `1`; existing `covalent_crosslinks` is preserved, with additive coordination and rich-record fields.
- **GUI:** compatible; the existing center form/configuration is unchanged and the detected-center label now distinguishes coordination from covalent links.
- **MCPB/QM/MM routes:** unchanged and still selected through the heme-specific route; HEM/HEME/HEC are not promoted to ordinary ACPYPE/GAFF/GAFF2 ligands.

`AUTOGMX_V0617_P450_HEME_COORDINATION_CLASSIFICATION_FIX`
