# Runtime and chemistry foundation

Implemented in this turn without running tests, as requested:

- `workflow/runtime_capabilities.py`: scope/capability models and separate edit/start gates.
- `workflow/chemical_source.py`: immutable hashed source provenance record.
- `workflow/route_decision.py`: fail-closed metal/covalent/modified/open-shell route decisions.
- `workflow/topology_compatibility.py`: pre-grompp duplicate/missing defaults guard.

These are foundational APIs. Existing GUI/WSL installer and production
consumers still require follow-up integration and real verification. No test
result is claimed for this turn.
