# Methanol + NH4Cl coexistence (V5) — implementation progress

**Status: `METHANOL_NH4CL_V5_INCOMPLETE`**

The canonical/planning half of the feature is implemented and tested. The
execution half — teaching the system builder to consume a multi-component
recipe — is **not** done, so the feature is **not** supported yet, exactly as
§137 requires. No claim of "Methanol + NH4Cl supported" is made.

## 1. Root cause (spec §4, audit question 1)

`environment.solution` is a single slot whose `category` is either
`organic-solvent` or `ion`. `solution_definition()` normalises that one slot,
and every downstream consumer reads it: `_load_solution_topology()`,
`_configured_coordinate_charge()`, the finalization `if/elif`
(`system_builder.py:1115`/`:1137`), the analysis index, and the report.
Additionally the executor's entry point deliberately refuses the
multi-component schema:

```text
workflow/config.py:solution_definition()
  -> ConfigurationError: The multi-component solution schema cannot be
     truncated to the legacy single-component builder
```

That refusal is a *correct* fail-closed guard, not the bug. It is the concrete
blocker that remains.

## 2. What is now implemented

### 2.1 One count authority (spec §22–§26) — real defect fixed

The audit found two different roundings: `solution_planner.py` used
`_round_half_up`, while `cosolvent.py:75` and `molecular_ions.py:47` used
Python's banker's rounding, where `round(0.5) == 0` and `round(2.5) == 2`.

`workflow/solution_schema.py` is now the single authority:

```text
ROUND_HALF_UP = "ROUND_HALF_UP"
AVOGADRO_PER_MOLAR_NM3 = 0.602214076
round_half_up(value) -> int
concentration_to_formula_units(concentration_mM, volume_nm3) -> (raw, rounded)
```

`solution_planner._round_half_up` delegates to it, `estimate_molecular_ion_count`
uses `concentration_to_formula_units`, and `estimate_cosolvent_count` uses
`round_half_up`. Spec §21's formula

```text
N_raw = (C_mM / 1000) × V_cell,nm3 × 0.602214076
```

now has one implementation. A guard test fails if `int(round(` ever returns to
either legacy module.

### 2.2 Canonical schema accepts both components (Test A, §112)

Verified: a canonical recipe with a Methanol cosolvent **and** an NH4Cl salt
normalises together, round-trips through `solution_recipe_to_dict`, and is not
confused with legacy fields. Mixing legacy `environment.solution` with the new
sections is rejected, not silently merged.

### 2.3 Chemical expansion (Test B, §113)

Already correct in the catalog and now pinned by tests:

```text
NH4Cl = SaltRecord,  stoichiometry {NH4+: 1, Cl-: 1}
NH4+  role = polyatomic-ion
Cl-   role = bulk-ion
```

Planning NH4Cl × N expands to NH4+ × N and Cl- × N. It is **not** modelled as a
neutral molecule, **not** a monatomic-route salt, and **not** a special
molecular-ion type. `NH4Cl` remains a parent record carrying the formula-unit
count.

### 2.4 Two independent physical bases (§14–§21)

Confirmed and tested: Methanol is planned on the solvent-composition basis
(`% v/v`, accessible-solvent capacity in the legacy route) while NH4Cl is
planned on the electrolyte basis (`mM × cell volume`). No single planning volume
drives both.

### 2.5 Bulk vs neutralization bookkeeping (Tests G/H/I, §118–§120)

Verified with a real planner run:

| System charge | Bulk | Neutralization | Total to insert |
|---|---|---|---|
| −2 e, bulk 9 NH4Cl | 9 NH4+ / 9 Cl- | **+2 NH4+** (solution-native) | 11 NH4+ / 9 Cl- |
| +2 e, bulk 9 NH4Cl | 9 NH4+ / 9 Cl- | **+2 Cl-** | 9 NH4+ / 11 Cl- |
| 0, bulk 9 NH4Cl | 9 NH4+ / 9 Cl- | none | 9 / 9 |
| −2 e, `neutralize: false` | blocked, Cl- **not** dropped | — | — |

`preferred_positive_counterion` defaults to `Na+` but is set to `NH4+` for a
solution-native policy, and the planner selects it purely from the charge sign
(`solution_planner.py:700-706`), so no third ion species is introduced.

Bulk concentration is taken from the **parent formula-unit record**, not from
total ion counts: 9 formula units in 100 nm³ reports 149.45 mM, not the
150 mM request and not 11-derived values (§71/§72/§74).

## 3. Test results

| Suite | Result |
|---|---|
| New V5 count-math + combined planning tests | **34 passed** |
| Broad solution regression (schema, catalog, planner, config, reporting, molecular ions, cosolvents, buffers, manifests, GUI controls) | **212 passed** |
| `py_compile` on the changed modules | clean |

No real GROMACS run: see §5.

## 4. Definition-of-Done position (§137)

| Check | Result |
|---|---|
| Methanol + NH4Cl configurable together (canonical) | **PASS** |
| Canonical NH4Cl = SaltRequest | **PASS** |
| NH4+ = polyatomic-ion / Cl- = monatomic-ion | **PASS** |
| Species execution binding exists | **PARTIAL** — roles exist; explicit binding table not yet wired into the builder |
| NH4+ via `insert-molecules` / Cl- via `genion` | **PARTIAL** — true in the legacy routes, not yet driven by the combined plan |
| Methanol / NH4Cl use separate bases | **PASS** |
| No single volume controls all components | **PASS** |
| Single NH4Cl count formula | **PASS** |
| Rounding unified | **PASS** |
| Bulk / neutralization ledger separated | **PASS** |
| Negative → extra NH4+, positive → extra Cl- | **PASS** |
| Methanol topology neutral / NH4+ +1 verification | **PARTIAL** — existing validators, not extended |
| Multiple solution topology metadata | **FAIL** — builder still single-object |
| Methanol / NH4+ count protection across stages | **FAIL** — depends on the executor |
| genion only replaces water | **PASS (pre-existing)** — `_validate_existing_ion_stage` + `stdin="SOL\n"` |
| Water boundary preflight | **FAIL** — no combined preflight yet |
| Final GRO/topology counts consistent | **FAIL** — executor not wired |
| Analysis index represents both | **FAIL** |
| Report has no single-component assumption | **FAIL** |
| Restart / checkpoint dependencies | **FAIL** |
| MCPB safety gate adapted | **FAIL** |
| Legacy Methanol-only / NH4Cl-only not regressed | **PASS** |
| Real GROMACS combined case | **NOT RUN** |

## 5. Honest boundaries

```text
REAL_GROMACS_COMBINED_CASE_NOT_RUN
```

No real GROMACS was available, so Tests V and W (§133–§134) were not executed;
per §135 this is not a pass.

Not implemented: the execution compiler that turns a `SolutionPlan` into
ordered `insert-molecules` / `solvate` / `genion` stages; the
`solution_topology` collection and its legacy fallback; collection-aware
finalization, analysis index, reporting, restart and checkpoint dependencies;
the combined replaceable-water preflight; the MCPB gate upgrade; and the
multi-dimension GUI.

The GUI still exposes the single-slot selector. Until the executor lands, a
combined Methanol + NH4Cl project is **blocked with an explicit error**, which
is the required behaviour under §91 ("no silent truncation") rather than a
silent partial build.

Scientific limitation to carry into the report once supported (§77–§79): NH4Cl
is a fixed explicit NH4+ + Cl- model; the topology cannot represent
NH4+ ⇌ NH3 + H+ proton exchange, and GAFF2 parameterisation is
*parameterisation compatibility*, not bulk-solution thermodynamic validation.

P450 was not touched.
