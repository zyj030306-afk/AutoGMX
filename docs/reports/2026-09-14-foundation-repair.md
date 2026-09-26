# Foundation path and admission defects repaired

## Changes

- Added chemical_source.py and route_decision.py to the actual workflow package,
  using the previously misplaced implementations. Outside-workspace originals
  were preserved; they are not imported by the project.
- Added topology_compatibility.py in the actual package with corrected semantics:
  fully preprocessed topology needs one defaults section, not a forcefield
  include. Unresolved preprocessor directives require preprocessing.
- Unknown task types and malformed dependency declarations now deny admission.
  Explicitly declared dependency-free tasks remain permitted.
- Fixed undefined expected_charge in generate_gaff2_topology_from_structure;
  it now passes its net_charge argument to the electronic parity guard.

## Evidence

11 direct regression cases in tests/test_runtime_foundation_repair.py.
Combined foundation/parity/solution generation/package regression: 51 passed.
All five modified/new production modules passed py_compile.
Tests use simulated chemistry output; no MD or real ACPYPE/WSL job was run.

## Boundaries

These changes address the four reported direct-probe failures plus the undefined
variable. They do not integrate capability gating into every GUI/task entry,
provide full molecular graph identity, or implement full nonbonded/1-4 topology
compatibility. classify_route still relies on caller-supplied flags, and source
records still describe provenance rather than selected-state confirmation.
Previous snapshot archives predate these fixes and were not rebuilt.
