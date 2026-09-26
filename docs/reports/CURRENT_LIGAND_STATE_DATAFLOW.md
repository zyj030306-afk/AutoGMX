# CURRENT_LIGAND_STATE_DATAFLOW

P0 audit required by §4, §5 and §100 of the ligand chemical-state spec V3.
Baseline: AutoGMX v0.6.15 working tree. Read-only; no implementation changed
before this report.

## Status

```text
LIGAND_CHEMICAL_STATE_CHAIN_BROKEN
```

Every one of the three DoD groups fails, for a single structural reason: there
is **no automatic chemical-state resolver in the production chain at all**, and
the three state-aware modules that do exist are **unwired dead plumbing**. This
is not a partially-wired chain — the chain never acquires a resolved state.

## 1. The actual chain, step by step (§4)

```text
ligand source (PDB/SDF/MOL2/SMILES)
  ↓  GUI: ligand_charge_override checkbox + integer, per ligand
     config: ligands.<id>.net_charge_override   (legacy: ligand.net_charge)
  ↓  prepare_project()          -> no charge logic
  ↓  build_topology()           -> prepare_ligand(..., ligand_cfg, ...)
  ↓  prepare_ligand()           expected_charge = ligand_cfg.get("net_charge")
  ↓  Open Babel                 -p <pH> (protonation CANDIDATE only, never read back)
  ↓  MOL2                       _validate_mol2_electronic_parity(mol2, expected_charge, multiplicity=1)
  ↓  ACPYPE                     inline command: -n str(int(net_charge))  [hard-coded 1 multiplicity]
  ↓  ligand ITP/GRO             validate_ligand_files(..., expected_charge)
  ↓  resolve_component_topology_charges() -> topology_components.json  net_charge_e
  ↓  _configured_coordinate_charge() -> system charge -> ion planner
  ↓  MD / checkpoint / resume / report
```

| Step | charge from? | multiplicity from? | protonation state from? | next source of truth |
|---|---|---|---|---|
| GUI | user tick + integer | **absent** | Open Babel `-p` result, never inspected | `net_charge_override` |
| config | `net_charge_override` | **absent** | **absent** | same |
| `prepare_ligand` | `ligand_cfg["net_charge"]` | **absent** | **absent** | `expected_charge` int |
| Open Babel | — | — | generated, **discarded** | MOL2 geometry |
| MOL2 gate | `expected_charge` | hard-coded `1` | inferred from atom types only | MOL2 |
| ACPYPE | `-n expected_charge` | **not passed** | — | ACPYPE ITP |
| ITP check | `validate_ligand_files` vs `expected_charge` | — | — | ITP charge |
| topology JSON | ITP-derived | — | — | `net_charge_e` |
| system charge | sum of components + ions + solution + additional | — | — | pre-ion charge |

## 2. CHEMICAL_STATE_DATAFLOW (§5)

### Fields

| Field | Written by | Read by |
|---|---|---|
| `ligands.<id>.net_charge_override` | GUI `main_window.py:3209`, `:4270` | GUI `:3233`, `:4249`, `:4346-4347`; `ligand.py` via `ligand_cfg["net_charge"]` |
| legacy `ligand.net_charge` | legacy configs | `ligand.py:1171` |
| GUI `ligand_charge_override` checkbox | `main_window.py:968` | gate for the override field |
| `_validate_mol2_electronic_parity(mol2, charge, multiplicity)` | `ligand.py:34` | called at `:874`, `:984`, `:1051`, `:1294` |
| `net_charge_e` in `topology_components.json` | `topology.py:748/863/884` (`resolve_component_topology_charges`) | `system_builder.py:433` (`_configured_coordinate_charge`) |
| `preion_net_charge_e`, `final_net_charge_e` | `system_builder.py:415`, `:909`, `:911` | summary/report `:1110`, `:1222` |

### Multiplicity

**There is no multiplicity field anywhere in the ligand config, GUI, cache key,
checkpoint, or report.** The only multiplicity in the ligand path is the
default argument `multiplicity: int = 1` of
`_validate_mol2_electronic_parity`. The spec's `M` never enters the chain.

### Protonation

Open Babel is invoked with `-p <ph>` to build a MOL2 at the target pH, but the
resulting protonation state is **never identified, compared, or recorded**. If
the conversion silently changes the H count, nothing detects it (§25/§26
require exactly that check; it does not exist).

### Dead plumbing — the central finding (§29, §30, §31)

| Module | Defined | Production callers |
|---|---|---|
| `workflow/chemical_state.py` `SelectedMolecularState` | yes | **none** — referenced only by `acpype_command.py` |
| `workflow/route_decision.py` `classify_route` | yes | **none** |
| `workflow/acpype_command.py` `build_acpype_command` | yes | `ligand.py:944-945` computes `command_prefix = build_acpype_command(...)` and **never uses it** |

`ligand.py:944-949`:

```python
if selected_state is not None:
    from .acpype_command import build_acpype_command
    command_prefix = build_acpype_command("acpype", molecule_basename, selected_state)
    net_charge = selected_state.net_formal_charge
else:
    command_prefix = None
```

`command_prefix` is dead. The real command is still assembled inline
~40 lines later as
`[acpype, "-i", mol2, "-b", basename, "-c", "bcc", "-a", "gaff2", "-n", str(int(net_charge))]`.
No production caller anywhere passes `selected_state`, so even the
`net_charge` assignment is unreachable.

So the spec's warning is confirmed verbatim: a state-aware command builder
exists but is not used, and a second old charge path is live.

## 3. The blocking behaviour today

`prepare_ligand()` with `method == "acpype"` and `expected_charge is None`:

```text
ConfigurationError: ACPYPE/Antechamber 需要已确认的配体形式净电荷。
Open Babel 的部分电荷求和只能作为提示，不能自动代替形式净电荷；
请在界面勾选"手动指定该配体净电荷"并逐配体确认。
```

This is **fail-closed and correct** — it refuses to guess — but it also means
the 127-electron L01 case can only be handled by a human typing an integer. There
is no `AUTO` mode to select, so the spec's central feature does not exist yet.

## 4. What the DoD tables currently say (§111–§113)

| DoD item | Status |
|---|---|
| AUTO ordinary ligand works | **FAIL** — no resolver |
| Manual works | PASS (pre-existing) |
| Candidate state structurally identified | **FAIL** — MOL2 protonation not identified |
| Formal charge resolved | manual only |
| Electron count valid | partial — `_validate_mol2_electronic_parity` counts explicit atoms |
| Odd-electron route blocked/reviewed | partial — parity gate exists; no `OPEN_SHELL_CANDIDATE` route policy is reachable since `classify_route` is unwired |
| Metal route separated | **FAIL** — `classify_route` unwired |
| Post-normalization validation works | **FAIL** — no state to compare against |
| Resolver → ACPYPE same state | **FAIL** — no resolver |
| ACPYPE → ITP same charge | PASS (manual path) |
| ITP → topology metadata same charge | PASS |
| topology → system charge same state | PASS for charge, but no state fingerprint |
| system charge → ion planner updated | PASS (charge only, flows through `_configured_coordinate_charge`) |
| state → cache key bound | **FAIL** — cache key has no chemical-state identity |
| state → checkpoint bound | **FAIL** |
| checkpoint → resume validated | **FAIL** |
| runtime → GUI/report same state | **FAIL** — GUI shows only the manual request |

## 5. Requirements for the fix (not implemented here)

1. A resolver that turns a ligand source + target pH into candidate state(s)
   with formal charge, H pattern, radical electrons and a state fingerprint.
2. Reuse/extend `SelectedMolecularState` rather than creating a parallel class.
3. Wire `classify_route` into the real route decision.
4. Make `prepare_ligand` / `_run_acpype_via_wsl` consume the canonical state,
   and delete the dead `command_prefix` or make it authoritative.
5. Two-stage validation (§25) around MOL2 generation.
6. Chemical-state fingerprint into the cache key, checkpoint and provenance.
7. GUI `AUTO`/manual mode selector plus resolved-state display.
8. RDKit as an explicit dependency decision (§89–§92): supported, or an
   explicit `AUTO_BACKEND_UNAVAILABLE` block. Never a silent Gasteiger fallback.

## 6. Honest boundaries

- This audit is source-based; no ligand was resolved and no ACPYPE run was made.
- `REAL_GROMACS`/ACPYPE end-to-end cases (§117–§119) were not run — ACPYPE and
  GROMACS are unavailable on this host.
- No RDKit dependency decision has been taken; the installer therefore does not
  yet ship it.
- The v0.6.15 chemical-state modules added earlier in this session
  (`chemical_state.py`, `acpype_command.py`, `route_decision.py`) are the dead
  plumbing identified above. They were created without production wiring, which
  this audit now records as a defect rather than progress.
