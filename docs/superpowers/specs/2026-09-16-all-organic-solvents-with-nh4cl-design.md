# All catalog organic solvents with NH4Cl

## Scope

Allow one multi-component `SolutionRecipe` to contain any number of catalog
organic solvents together with an NH4Cl salt request.  Existing single-solvent
and legacy configurations remain compatible.

## Design

`workflow/config.py` will expose complete count/parameter metadata for every
organic solvent in `workflow/solution_catalog.py`, using canonical catalog
identifiers.  The solution compiler will continue to emit one molecular binding
per cosolvent and one NH4+ molecular binding plus Cl- monatomic binding.  The
topology collection and builder remain the source of truth for per-component
ITP/GRO files and insertion order; no production output is overwritten merely
because a component is dynamically counted.

Missing or unreviewed parameterization remains a hard validation error.  Tests
will cover all catalog solvents, multiple solvents plus NH4Cl, and the existing
water-boundary and scientific-mismatch gates.

## Acceptance

Focused schema/compiler/topology/builder tests pass; unknown or unparameterized
components remain blocked; no claim of real GROMACS/ACPYPE execution is made
when those executables are unavailable.
