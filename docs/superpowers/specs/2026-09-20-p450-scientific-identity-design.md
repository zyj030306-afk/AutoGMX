# P450 scientific identity and checkpoint invalidation — phase 1 design

## Status

Approved direction from the user: implement P450 improvements in order. This
document defines phase 1 only; phases 2 and 3 remain gated follow-up work.

## Goal

Make every P450 chemical-state and parameter-source change scientifically
visible to AutoGMX checkpointing. A checkpoint may be reused only when the
current canonical P450 identity is exactly compatible with the recorded
identity. Unknown, malformed, or unresolved P450 identity is fail-closed and
must not be adopted as a completed topology, system, or MD stage.

## Existing boundaries to preserve

- `workflow.scientific_identity` owns stage-specific identity projections and
  stable digests.
- `CheckpointStore` owns marker creation, comparison, downstream invalidation,
  and auditable marker archival; it must not delete old markers.
- `workflow.heme` remains the chemistry/route gate and continues to use the
  existing P450 redox/state validators.
- P450 core logic remains family-agnostic. Family-specific presets are data or
  adapters, never branches in the canonical identity path.
- Existing non-P450 and legacy heme configurations remain compatible at the
  normalization boundary.

## Canonical P450 identity projection

Add one deterministic helper in `workflow.scientific_identity` that accepts the
raw `config["p450"]` mapping and returns a JSON-safe projection. The projection
must include, with explicit `None`/unresolved values rather than silent
defaults:

- mechanistic class and catalytic mode;
- electron donor: kind, name, confirmed flag, provenance;
- oxidant source: kind, name, confirmed flag, provenance;
- peroxide-shunt flag and redox provenance;
- catalytic state: state, oxidation state, spin state, multiplicity,
  coordination number, proximal ligand, distal ligand, reactive oxygen species,
  oxygen protonation state, parameter source, validated flag, and electronic
  state;
- route/template identifiers and parameter provenance when present;
- P450-specific parameter/template/QM/MM paths, represented by the existing
  file fingerprint format (resolved path, size, SHA-256, or `missing: true`).

Mappings are key-sorted through the existing JSON normalization helper. Lists
retain semantic order where order is meaningful; unordered evidence collections
are normalized deterministically before hashing. No P450 family name is used as
an identity shortcut.

## Stage composition

- Topology identity contains the canonical P450 projection and all P450 input
  file fingerprints needed to construct the topology.
- System identity inherits topology identity and adds any P450 route evidence
  or prepared-coordinate references required for system assembly.
- MD identity inherits topology and system identity and adds P450 QM/MM or
  production-control inputs that change the MD Hamiltonian or run semantics.

If P450 normalization or identity reconstruction raises an exception, the
identity payload records a stable `normalization_error` value. It must compare
as `UNRESOLVED_DIFFERENCE`, never as a match. The ordinary validation path
continues to report the actionable P450 issue.

## Checkpoint behavior

No new completion shortcut is introduced. Existing `CheckpointStore.is_complete`
logic compares the projected identity before adopting outputs. Any
`SCIENTIFIC_DIFFERENCE`, `UNKNOWN`, or `UNRESOLVED_DIFFERENCE` causes:

1. the current P450-sensitive marker and all downstream markers to be moved to
   `.checkpoints/invalidated/<timestamp>-<id>/`;
2. an audit record to include the comparison, expected identity, recorded
   identity, and trigger stage;
3. the caller to receive `False`, requiring the stage to be rebuilt or safely
   revalidated.

The invalidation reason should identify P450 changes where the comparison is
known, for example `P450_SCIENTIFIC_DIFFERENCE`, without changing the generic
comparison contract consumed by existing callers.

## Evidence and reporting

The P450 projection and its digest remain embedded in checkpoint JSON and in
the existing heme workflow evidence. A report may summarize the projection,
but must not replace it with a human label. Parameter paths and provenance are
included as hashes/metadata only; no secret credentials or opaque local
process state is serialized.

## Error handling and compatibility

- Missing P450 mappings mean “P450 not configured” and preserve current
  non-P450 behavior.
- A partially present `p450` mapping is represented explicitly and remains
  unresolved until the existing heme/P450 validators confirm it.
- Legacy `electron_source_model` migration continues to happen in
  `P450RedoxInputModel`; the identity projection records the canonical migrated
  redox model, not two competing schemas.
- Existing marker schema is upgraded only through the current safe marker-write
  path. Old markers without a scientific identity cannot be adopted as valid
  P450-sensitive checkpoints.

## Test contract

Add focused regressions covering:

1. identical validated P450 configuration produces matching topology/system/MD
   identities;
2. changes to each redox field, catalytic-state field, provenance, template,
   and parameter/QM input file produce a scientific difference;
3. malformed/unresolved P450 data is not treated as a match;
4. changing topology-relevant P450 identity invalidates topology and every
   downstream marker while preserving an auditable archive;
5. system/MD identities inherit P450 topology identity without accidental
   fallback to legacy config hashes;
6. legacy non-P450 and existing heme routes retain their current behavior.

The phase is complete only when the focused P450 suite, existing heme/checkpoint
regressions, and `compileall` pass. Real MCPB, CP2K, GROMACS, and QM execution
remain explicitly outside phase 1 and are reported `NOT RUN` when unavailable.

## Non-goals for phase 1

- selecting or generating P450 parameters;
- running MCPB.py, Gaussian, CP2K, or GROMACS;
- substrate/product chemistry or membrane setup;
- family-specific CYP presets;
- changing GUI controls beyond serialization compatibility required by the
  identity projection.

## Ordered roadmap after phase 1

- **Phase 2:** MCPB/QM/MM parameterization, route evidence, and resumable
  execution gates.
- **Phase 3:** substrate/product validation, membrane/solvent context, and
  reaction-condition provenance.
