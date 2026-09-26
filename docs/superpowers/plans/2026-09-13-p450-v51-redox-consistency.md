# AutoGMX P450 v5.1 Redox-Consistency Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** Add a family-agnostic P450 P0 chemistry core that separates electron donors from oxidant sources, validates redox/mechanism consistency, and blocks unsafe production runs when chemical identity is unresolved.

**Architecture:** Reuse the existing heme route registry and validation helpers. Add focused P450 chemistry models/registries and validators under `workflow/p450/`, then adapt `workflow/heme.py` and GUI serialization to consume them without family-specific branches in the core path. P1–P3 parameterization, adapters, membrane context, and reporting remain separate follow-up tasks gated by P0 tests.

**Tech Stack:** Python dataclasses/enums, JSON provenance, pytest, existing AutoGMX heme route/state-machine APIs.

## Global Constraints

- Unknown chemical identity must produce `NEEDS_USER_CONFIRMATION` and block production topology.
- Electron donor and oxidant source are separate models; legacy `electron_source_model` is read-only compatibility input.
- `MechanismRedoxConsistencyValidator` owns I28; preset merge, parameter routing, and core architecture checks remain separate I23/I26/I27 responsibilities.
- Core logic must not branch on CYP family names.
- `STOPPED_SAFE`/safe-stop changes are out of scope for this plan; preserve v0.6.15 behavior.
- No new dependency; no user MD process may be inspected or controlled during tests.

---

### Task 1: Add P450 chemistry models and catalytic-state registry

**Files:**
- Create: `workflow/p450/__init__.py`
- Create: `workflow/p450/models.py`
- Create: `workflow/p450/state_registry.py`
- Test: `tests/test_p450_v51_models.py`

**Interfaces:**
- `P450ElectronDonorModel(kind, name, provenance=None, confirmed=False)`
- `P450OxidantSourceModel(kind, name, provenance=None, confirmed=False)`
- `P450RedoxInputModel(electron_donor, oxidant_source, peroxide_shunt=False, provenance=None)`
- `P450CatalyticState(state, oxidation_state, spin_state, multiplicity, coordination_number, proximal_ligand, distal_ligand, reactive_oxygen_species, oxygen_protonation_state, parameter_source, validated=False)`
- `P450StateRegistry.get(name)` and `.validate(state)`

- [ ] Write failing tests for model serialization, legacy donor migration, required unresolved fields, and Compound I oxygen/electronic-state requirements.
- [ ] Implement dataclasses with JSON-safe `to_dict/from_dict`; migrate legacy `H2O2_PTYPE_PEROXYGENASE` to donor `NONE` + oxidant `HYDROGEN_PEROXIDE`.
- [ ] Register the required catalytic-state names without inventing a single spin/multiplicity for ambiguous states.
- [ ] Run `python -m pytest -p no:cacheprovider --basetemp .pytest-sdd-p450-1 tests/test_p450_v51_models.py -q`.

### Task 2: Implement mechanism/redox consistency validator

**Files:**
- Create: `workflow/p450/validators.py`
- Test: `tests/test_p450_v51_redox_validator.py`

**Interfaces:**
- `ValidationIssue(code, severity, message, evidence)`
- `MechanismRedoxConsistencyValidator.validate(mechanistic_class, redox_input, catalytic_mode, provenance=None) -> list[ValidationIssue]`

- [ ] Add failing tests for conventional+O2/CPR, peroxygenase+H2O2/no donor, explicit peroxide-shunt override, atypical unproven combinations, and incompatible peroxide-metabolizing combinations.
- [ ] Implement canonical codes `REDOX_INPUT_UNRESOLVED`, `ATYPICAL_REQUIRES_CONFIRMATION`, and `MECHANISM_REDOX_INCONSISTENT`.
- [ ] Ensure validator never selects heme parameters and never branches on family name.
- [ ] Run the focused validator suite.

### Task 3: Integrate P0 validation into existing heme workflow

**Files:**
- Modify: `workflow/heme.py`
- Modify: `workflow/heme_validation.py`
- Modify: `workflow/heme_runner.py`
- Test: `tests/test_p450_v51_heme_integration.py`

- [ ] Add failing tests proving unresolved catalytic/redox state blocks production, while validated template route remains allowed without MCPB/QM.
- [ ] Load P450 chemistry from `config["p450"]` with backward-compatible defaults; preserve existing `config["heme"]` behavior.
- [ ] Run `MechanismRedoxConsistencyValidator` and state validation before route execution; serialize evidence into `heme_workflow.json` and the route workspace.
- [ ] Use `NEEDS_USER_CONFIRMATION`/canonical issue codes, never silently infer donor, oxidant, state, or protonation.
- [ ] Run heme, MCPB, QMMM, and P0 regression tests.

### Task 4: Add GUI fields and provenance-safe persistence

**Files:**
- Modify: `app/gui/heme_panel.py`
- Test: `tests/test_p450_v51_gui.py`

- [ ] Add separate electron-donor and oxidant-source controls plus mechanistic-class and catalytic-state controls.
- [ ] Persist confirmed values under `p450.redox`, `p450.mechanistic_class`, and `p450.catalytic_state`; keep legacy fields read-only on load.
- [ ] Render unresolved/atypical/inconsistent validation states as blocking warnings.
- [ ] Run focused GUI tests with `QT_QPA_PLATFORM=offscreen`.

### Task 5: Add static architecture and preset/parameter routing guards

**Files:**
- Create: `workflow/p450/architecture_lint.py`
- Create: `workflow/p450/routing.py`
- Test: `tests/test_p450_v51_architecture.py`

- [ ] Implement `CoreArchitectureLint` to reject family literals in core modules while allowing preset/adapter modules.
- [ ] Implement `ParameterRoutingValidator` keyed by chemical state/coordination/proximal/distal chemistry/provenance, not family name.
- [ ] Implement `PresetMergeValidator` that reports `PRESET_OVERRIDE_CONFLICT` without overwriting confirmed chemistry.
- [ ] Run static and routing tests before any family preset work.

### Task 6: Verification and documentation

**Files:**
- Create: `docs/reports/p450-v51-redox-consistency-verification.md`
- Modify: `docs/releases/v0.6.15.md`

- [ ] Run P0 focused tests plus existing heme/MCPB/QMMM regressions.
- [ ] Audit I1–I28 and §4.8/§4.10/§4.12A/§20 coverage with explicit pass/blocked entries.
- [ ] Document that P1–P3 capabilities are not claimed until their gates and real chemistry fixtures pass.
