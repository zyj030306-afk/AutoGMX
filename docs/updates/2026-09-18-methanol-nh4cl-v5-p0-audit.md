# Methanol + NH4Cl coexistence (V5) — P0 source audit

Baseline: `AutoGMX-Source-v0.6.15.zip` (this working tree). Read-only audit
performed before any modification, as required by §100.

Status: **audit complete; implementation in progress.**
No claim of supported Methanol + NH4Cl coexistence yet.

## Answers to the 22 required audit questions (§100)

**1. Methanol's current build route.** `workflow/cosolvent.py`
`prepare_organic_solvent()`. Method `acpype` → `generate_gaff2_topology_from_smiles`
(Open Babel `--gen3d` → ACPYPE `-c bcc -a gaff2`); method `import` → copies a
reviewed ITP/GRO. It then estimates a molecule count, `gmx insert-molecules`,
validates the inserted count, fills the rest with `gmx solvate`, and recomputes
the achieved composition.

**2. NH4Cl's current build route.** `workflow/molecular_ions.py`
`prepare_molecular_ion()`. NH4+ becomes a polyatomic molecule inserted with
`gmx insert-molecules`; Cl- is a monatomic ion added later by `gmx genion`.

**3. Canonical representation of NH4Cl.** It already exists and is correct:
`workflow/solution_catalog.py:148`
`"NH4Cl": SaltRecord(..., (("NH4+", 1), ("Cl-", 1)), ...)`. It is **not**
modelled as a neutral molecule and **not** as a special molecular-ion type.

**4. NH4+ role.** `solution_catalog.py:104` → `role="polyatomic-ion"`.

**5. Cl- role.** `solution_catalog.py:101` → `role="bulk-ion"`.

**6. Does SolutionPlanner expand NH4Cl stoichiometry?** Yes —
`solution_planner.py:562-566` and `597-611` read `salt_record(request.salt)`
and iterate `record.stoichiometry`, so NH4Cl × N expands to NH4+ × N and
Cl- × N.

**7. Which planning volume do planner counts use?** `PlanningContext` carries
`box_volume_nm3` and optional `effective_solvent_volume_nm3`;
`solution_planner.py:162-172` selects `effective_solvent_volume_nm3` when
present, otherwise `box_volume_nm3`, and records the source. The salt path uses
that single `planning_volume_nm3` (`:746`).

**8. Methanol legacy count basis.** Accessible-solvent capacity:
`cosolvent.py:estimate_cosolvent_count()` derives molecules from the pure-water
reference count and the molar-volume ratio, i.e. it is **not** the cell volume.

**9. NH4Cl legacy count basis.** Cell volume:
`molecular_ions.py:estimate_molecular_ion_count(volume_nm3, amount_mM)` →
`(mM/1000) × V_nm3 × 0.602214076`.

**10. Are there two rounding implementations?** **Yes — a real defect.**
`_round_half_up()` exists in `solution_planner.py:177` and is used there
(`:186`, `:461`, `:593`, `:627`), while the legacy routes use Python's banker's
rounding: `cosolvent.py:75` `count = int(round(raw))` and
`molecular_ions.py:47` `count = int(round(raw))`. `round(0.5) == 0` and
`round(2.5) == 2` in Python, so legacy and planner disagree on exact .5
boundaries. §22–§26 require one authority.

**11. How is system net charge obtained?** `_configured_coordinate_charge()`
(`system_builder.py:420-448`) sums: audited per-component `net_charge_e` from
`02_topology/topology_components.json`, explicit coordinate ions via
`ION_FORMAL_CHARGES`, the **single** `solution_topology` net charge × residue
count, and each `additional_topologies` entry. It already aggregates multiple
sources (good), but the solution term is single-object.

**12. Default neutralization species.** Not derived from the solution
component: the ion stage plans monatomic cation/anion defaults
(`NA`/`CL`-style) via the bulk-ion planner and `_run_planned_bulk_genion`.
There is no "solution-native" policy yet (§29–§30).

**13. Legacy NH4Cl + negative solute neutralizer.** Whichever monatomic ion the
bulk planner selects — **not** NH4+. Because NH4+ can only be added by
`insert-molecules` before solvation, a legacy NH4Cl project with a charged
solute cannot currently neutralize with NH4+ without replanning. This is the
gap §29–§36 describe.

**14. All consumers of `solution_topology`.** `workflow/pipeline.py:365`,
`911`; `workflow/topology.py:758,760,771,851,852,866,887`;
`workflow/system_builder.py:91,111,159,234,423,442-444,458,473,915,928,1020,
1039,1045,1049-1050,1089-1091,1115,1118,1126,1137,1139,1147,1237-1238,1284,
1290,1296,1308`. All treat it as one optional mapping.

**15. Does topology publication support more than one solution component?**
**No.** `system_builder.py:915` `_load_solution_topology()` returns one object
and validates `expected_kind` from the single `solution["category"]`
(`:920`, `:931`).

**16. if/elif in finalization?** **Yes.**
`system_builder.py:1115` `if ... kind == "organic-solvent"` /
`:1137` `elif ... kind == "molecular-ion"`. The two are mutually exclusive.

**17. Same mutual exclusion in the analysis index?** Yes, by consequence:
`system_builder.py:1045-1050` derives one `solution_group_name` from the single
solution topology.

**18. Reporting mutual exclusion?** Yes — the single-object chain feeds the
report; `pipeline.py:865`, `:1062`, `:1690` branch on
`solution["category"] == "organic-solvent"`.

**19. Restart mutual exclusion?** Same single-object assumption; restart reads
the stored config, whose `environment.solution` has one `category`.

**20. Checkpoint mutual exclusion?** Yes — the checkpoint chain is keyed by the
single-solution stages, so "re-run Methanol but not Cl-" cannot be expressed.

**21. Does the MCPB safety gate read only legacy `environment.solution`?**
There is no function literally named `_mcpb_unmerged_additions` in the current
source. The equivalent protection is the combination of the MCPB
complete-system bundle adoption path and `_load_solution_topology()`'s
`expected_kind`/`additional_topologies` handling. Because the gate consumes the
same single `solution_topology`, a new multi-component schema could bypass it
unless the gate is upgraded — this is the real risk §81–§83 warn about.

**22. Does the genion stage already protect non-water components?** **Yes, and
this is reusable.** `_validate_existing_ion_stage()`
(`system_builder.py:154-172+`) checks that the box is unchanged, that residue
counts outside the replaceable set are unchanged, and that atom/residue
identity and coordinates are preserved. `replaceable` is
`WATERS ∪ ION_FORMAL_CHARGES`, so Methanol and NH4+ are *already* outside the
replaceable set once they are ordinary residues. `_run_planned_bulk_genion`
(`:495-510`) passes `stdin="SOL\n"`.

## Why the current source cannot express Methanol + NH4Cl (§4)

`environment.solution` is one slot with `category` ∈ {`organic-solvent`,
`ion`}. `solution_definition()` (`workflow/config.py`) normalises that single
slot, and every downstream consumer — `_load_solution_topology`,
`_configured_coordinate_charge`, the finalization if/elif, the analysis index
and the report — reads that one entry. Two components therefore cannot coexist,
independently of whether the executor could handle them (it largely could:
`insert-molecules` is already used for both Methanol and NH4+, and
`genion` already refuses to touch non-water residues).

## What this means for the work plan

| Layer | State | Needed |
|---|---|---|
| Catalog roles and NH4Cl stoichiometry | already correct | nothing |
| Planner stoich expansion + ROUND_HALF_UP | already correct | nothing |
| Multi-component schema | absent | new |
| Legacy rounding (`int(round())`) | inconsistent with planner | unify |
| Species execution binding | implicit | make explicit |
| `solution_topology` single object | single | collection + legacy fallback |
| Finalization / index / report if-elif | mutually exclusive | collection-aware |
| Solution-native neutralization policy | absent | new |
| genion water protection | already correct and reusable | extend tests |
| GUI multi-dimension | absent | new |

## Honest boundary

This audit is evidence-based and complete for the 22 questions. It does **not**
claim the feature works. No real GROMACS run was performed for a combined
Methanol + NH4Cl system, and `REAL_GROMACS_COMBINED_CASE_NOT_RUN` still applies
(§135). P450 was not touched.
