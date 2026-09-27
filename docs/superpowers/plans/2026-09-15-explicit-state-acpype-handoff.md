# Explicit State ACPYPE Handoff Implementation Plan

> **For agentic workers:** Execute this bounded repair inline with checkpoints. The executing-plans skill is unavailable in this session. No Git repository exists; record verification instead of commits.

**Goal:** Make the existing explicit-state SMILES executor use its validated command on both native and WSL backends.

**Architecture:** Extend SelectedMolecularState with multiplicity. Keep legacy callers operational and clearly outside the completed canonical-state chain. Use the existing command builder and route policy, without inferring protonation in the executor.

**Tech Stack:** Python, pytest, existing Open Babel/ACPYPE runners.

## Global Constraints

- Ordinary ligand V3 remains incomplete; this is not AUTO resolution or full-chain acceptance.
- Do not control user MD processes or change P450 state ownership.
- No inference of formal charge from MOL2 partial charges.

### Task 1: Explicit multiplicity and route guard

Files: workflow/chemical_state.py, workflow/acpype_command.py, tests/test_acpype_state_binding.py.

Interface: SelectedMolecularState.multiplicity defaults to 1; build_acpype_command(..., multiplicity=None) reads the state. A conflicting override raises ConfigurationError.

- [x] Add a test constructing an odd-electron state with multiplicity=2 and assert OPEN_SHELL_REQUIRES_EXPERT_REVIEW.
- [x] Run `python -m pytest tests/test_acpype_state_binding.py -q` and confirm the new test fails.
- [x] Add the field to fingerprint; validate integer multiplicity before parity; invoke classify_route(open_shell=multiplicity != 1).
- [x] Run the test again; parity compatibility must never approve an open-shell route.

### Task 2: Actual native/WSL handoff

Files: workflow/ligand.py, tests/test_acpype_state_binding.py.

Interface: _run_acpype_via_wsl(..., selected_state=None) receives the same object from generate_gaff2_topology_from_smiles.

- [x] Add parameterized native/WSL tests with a capture runner; assert sent command contains `-n 1 -m 1` for explicit NH4+ despite legacy net_charge=0.
- [x] Run tests and confirm the WSL/native handoff failures.
- [x] Replace the unused command_prefix with the command actually passed to the retry runner, including the input MOL2. Forward selected_state into WSL and use its q/M at the normalized MOL2 parity gate.
- [x] Run state, parity, solvent and molecular-ion regressions and compileall for touched modules.

## Completed beyond the original plan

- Cache integrity: schema-2 manifest binding cache key and artifact hashes (docs/updates/2026-09-15-ligand-cache-integrity.md).
- State validation: representation-level checks in validate_selected_state (docs/updates/2026-09-15-selected-state-validation.md).
- Post-normalization composition gate for native and WSL routes.
- selected_state handoff for generate_gaff2_topology_from_structure and prepare_ligand (docs/updates/2026-09-15-structure-prepare-ligand-state.md).
- ACPYPE ITP charge vs resolved-state continuity check on all three GAFF2 routes (docs/updates/2026-09-15-itp-state-continuity.md).
- Resolved-state fingerprint in the ligand parameter cache key and audit record, with a verified reuse/regeneration test (docs/updates/2026-09-15-ligand-state-cache-binding.md).

## Remaining V3 work (not covered by this bounded repair)

AUTO/manual resolver convergence; complete graph/H/protomer identity; post-normalization graph comparison; production prepare_ligand/structure migration; state-bound provenance and cache lookup; topology/system/ion continuity; checkpoint invalidation; GUI and report propagation; real chemistry integration.
