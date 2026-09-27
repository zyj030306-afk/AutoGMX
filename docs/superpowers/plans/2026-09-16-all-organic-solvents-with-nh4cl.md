# All Catalog Organic Solvents with NH4Cl Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development or inline execution to implement this plan task-by-task.

**Goal:** Make every catalog organic solvent composable with NH4Cl in the multi-component solution execution path.

**Architecture:** Keep `SolutionRecipe.solvents.cosolvents` and `salts` as the single source of truth. Complete the solvent metadata registry, then validate compilation and topology collection without changing legacy single-component behavior.

**Tech Stack:** Python, pytest, existing AutoGMX solution schema/planner/compiler/topology builder.

## Global Constraints

- Preserve fail-closed behavior for unknown or unparameterized solvents.
- Do not alter production scientific outputs during comparison or testing.
- Real GROMACS/ACPYPE availability must be reported separately from unit tests.

### Task 1: Complete solvent preset registry

**Files:**
- Modify: `workflow/config.py` (`ORGANIC_SOLVENT_PRESETS`)
- Test: `tests/test_solution_execution_compile_v5.py`

- [ ] Add canonical presets for THF and DMF and use `ethylene-glycol` as the catalog identifier.
- [ ] Add a parameterized test that compiles every catalog organic solvent with NH4Cl and asserts one molecular binding per solvent plus NH4+ and Cl− bindings.
- [ ] Run the focused test and confirm it fails before implementation and passes after.

### Task 2: Multiple-solvent topology/builder regression

**Files:**
- Test: `tests/test_solution_multi_component_builder_v5.py`

- [ ] Add a fixture with at least methanol, ethanol, and DMSO plus NH4Cl.
- [ ] Assert all molecular components are inserted before solvation, Cl− is assigned to genion, and no component is dropped.
- [ ] Assert water-boundary and scientific-mismatch gates remain fail-closed.

### Task 3: Documentation and verification

**Files:**
- Modify: `AUTOGMX_V0616_WORKING_STATUS.md`
- Modify: `docs/updates/CURRENT_METHANOL_NH4CL_EXECUTION_AUDIT.md`

- [ ] Record focused test counts and the complete solvent identifiers.
- [ ] Run `py_compile` on changed modules and the focused regression set.
- [ ] Record unavailable real executables as NOT RUN; do not claim a real-GROMACS pass.
