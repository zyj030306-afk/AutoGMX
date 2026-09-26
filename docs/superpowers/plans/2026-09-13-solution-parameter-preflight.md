# Solution parameter preflight repair

**Goal:** Repair the reviewed-import-only GUI error without bypassing force-field or topology checks.

**Architecture:** Reuse config.ORGANIC_SOLVENT_PRESETS, ligand GAFF2 generation, existing native/WSL discovery, and final-coordinate composition reporting. Add a pure shared route preflight consumed by the GUI. Generation remains explicit and existing backend validation stays mandatory.

**Tech Stack:** Python, PySide6, pytest; no additional dependencies.

## Global constraints

- Zero amount needs no parameters.
- Explicit import/acpype choices are preserved.
- GAFF2 only runs with a supported AMBER protein force field.
- Tool availability is not parameter validation or successful generation.
- Do not touch user MD processes. No Git repository or commits.

## Tasks

- [ ] Add tests in tests/test_solution_parameter_preflight.py for route recommendations, missing tool lists, incompatibility, zero amount, and reviewed-file validation.
- [ ] Add workflow/solution_preflight.py: SolutionComponentParameterStatus and SolutionComponentPreflight.evaluate(solution, protein_forcefield, available_tools=None). Tool capabilities are passed from the selected execution environment, never inferred from another backend.
- [ ] Add GUI regression in tests/test_md_solution_controls_v0558.py: selecting organic solvent in AMBER recommends acpype, fills preset SMILES, and preserves explicit import on component edits.
- [ ] Connect shared route assessment to GUI saving; missing import parameters offer an AMBER automatic route rather than an unconditional ITP error. Non-AMBER reports compatibility restrictions.
- [ ] Keep existing topology validation and common generator; improve selected-backend missing-tool diagnostics without changing WSL selection.
- [ ] Run solution controls, solution config, cosolvent and molecular-ion regressions. Record what is verified and what still needs actual GROMACS/ACPYPE execution.

## Acceptance examples

```python
assert evaluate(amount=0).status == "NOT_REQUIRED"
assert evaluate(mode="acpype", family="amber", tools=all_tools).status == "NEEDS_PARAMETERIZATION"
assert evaluate(mode="acpype", family="charmm").status == "INCOMPATIBLE_FORCEFIELD"
assert evaluate(mode="import", family="amber", itp=None).recommended_mode == "acpype"
```

## Scope boundary

This repair targets the reported P0 entry/preflight blocker. Existing composition calculation is retained. A new composition dashboard, external chemical-identity proof, full provenance version capture, and all T1–T15 end-to-end acceptance are not claimed by this patch.
