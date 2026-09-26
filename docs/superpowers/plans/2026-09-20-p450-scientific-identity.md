# P450 scientific identity and checkpoint invalidation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make P450 chemical state, redox inputs, provenance, and parameter files part of AutoGMX topology/system/MD scientific identities so incompatible checkpoints are never reused.

**Architecture:** Add one canonical, family-agnostic P450 projection in `workflow.scientific_identity`; reuse the existing file-fingerprint and JSON-normalization helpers. Include that projection in topology identity, inherit its digest through system and MD identities, and add a P450-specific invalidation reason in the existing `CheckpointStore` archival path. Extend heme evidence with the same projection without introducing a second source of truth.

**Tech Stack:** Python dataclasses/mappings, `pathlib`, JSON/SHA-256 identity helpers, existing `CheckpointStore`, pytest, and `compileall`; no new dependencies and no external chemistry executables in this phase.

## Global Constraints

- Unknown chemical identity must remain fail-closed and compare as `UNRESOLVED_DIFFERENCE`, never as a match.
- Electron donor and oxidant source remain separate canonical fields; legacy `electron_source_model` is migrated only by the existing P450 model adapter.
- Core identity logic must not branch on CYP family names.
- Checkpoint invalidation archives markers and never deletes valid outputs or prior markers.
- Existing non-P450 and legacy heme configurations must preserve current behavior.
- Real MCPB.py, Gaussian, CP2K, GROMACS, and QM execution is outside this phase and is reported `NOT RUN` when unavailable.

---

## File map

- Modify `workflow/scientific_identity.py`: canonical P450 projection, parameter/template/QM input fingerprints, and stage payload inclusion.
- Modify `workflow/checkpoint.py`: derive an auditable `P450_SCIENTIFIC_DIFFERENCE` reason while preserving generic comparison values and archive behavior.
- Modify `workflow/heme.py`: serialize the canonical P450 projection and digest into `heme_workflow.json` evidence.
- Create `tests/test_p450_scientific_identity_v0617.py`: focused identity, file-fingerprint, unresolved-state, and stage-inheritance tests.
- Create `tests/test_p450_checkpoint_invalidation_v0617.py`: downstream marker invalidation and audit tests.
- Modify `tests/test_p450_v51_heme_integration.py`: assert the heme evidence carries the same canonical P450 projection.
- Modify `docs/reports/p450-v51-redox-consistency-verification.md` or create it if absent: record phase-1 PASS/NOT RUN boundaries.

## Interfaces

The implementation introduces these internal interfaces:

```python
def p450_identity_projection(config: Mapping[str, Any]) -> dict[str, Any]: ...

def p450_identity_digest(config: Mapping[str, Any]) -> str: ...
```

`p450_identity_projection` returns JSON-safe data and never raises for malformed
user input; malformed data is represented under `normalization_error` so the
stage identity becomes unresolved. `p450_identity_digest` is a SHA-256 digest
of the canonical projection and is used only as evidence; stage identities keep
the full projection so audits remain explainable.

### Task 1: Write the canonical P450 identity projection tests

**Files:**
- Create: `tests/test_p450_scientific_identity_v0617.py`
- Read/verify: `workflow/p450/models.py`, `workflow/scientific_identity.py`

**Interfaces:**
- Consumes existing `P450RedoxInputModel`, `P450CatalyticState`, and the raw `config["p450"]` mapping.
- Produces test fixtures for the projection and expected field coverage used by later tasks.

- [ ] **Step 1: Add a complete validated P450 fixture.**

```python
def _p450_config(tmp_path: Path) -> dict[str, object]:
    template = tmp_path / "heme-template.ff"
    template.write_text("validated-template-v1\n", encoding="utf-8")
    return {
        "p450": {
            "mechanistic_class": "CONVENTIONAL_MONOOXYGENASE",
            "catalytic_mode": "FIXED_STATE",
            "redox": {
                "electron_donor": {
                    "kind": "CPR", "name": "CPR", "confirmed": True,
                    "provenance": "reviewed donor assignment",
                },
                "oxidant_source": {
                    "kind": "MOLECULAR_OXYGEN", "name": "O2", "confirmed": True,
                    "provenance": "reviewed oxidant assignment",
                },
                "peroxide_shunt": False,
                "provenance": "review-001",
            },
            "catalytic_state": {
                "state": "FERRIC_RESTING", "oxidation_state": "Fe3+",
                "spin_state": "high", "multiplicity": 6,
                "coordination_number": 5, "proximal_ligand": "cysteinate",
                "distal_ligand": "water", "reactive_oxygen_species": None,
                "oxygen_protonation_state": None,
                "parameter_source": "validated-template", "validated": True,
                "electronic_state": "S=5/2",
            },
            "parameter_source": "reviewed-template",
            "template_directory": str(template),
            "qm": {"input": str(template)},
        },
    }


def test_projection_contains_canonical_redox_state_and_file_fingerprint(tmp_path):
    projection = p450_identity_projection(_p450_config(tmp_path))
    assert projection["mechanistic_class"] == "CONVENTIONAL_MONOOXYGENASE"
    assert projection["redox"]["electron_donor"]["kind"] == "CPR"
    assert projection["catalytic_state"]["state"] == "FERRIC_RESTING"
    assert projection["parameter_sources"][0]["sha256"]


def test_projection_is_deterministic_and_digest_changes_when_file_changes(tmp_path):
    config = _p450_config(tmp_path)
    first = p450_identity_digest(config)
    Path(config["p450"]["template_directory"]).write_text("template-v2\n", encoding="utf-8")
    assert p450_identity_digest(config) != first
```

- [ ] **Step 2: Run the new tests to confirm the projection is not implemented yet.**

Run: `python -m pytest -q -p no:cacheprovider --basetemp .pytest-p450-identity-red tests/test_p450_scientific_identity_v0617.py`

Expected: FAIL with an import or missing-function error for `p450_identity_projection`.

### Task 2: Implement canonical projection and stage identity composition

**Files:**
- Modify: `workflow/scientific_identity.py` near `_solution_parameter_projection` and the stage payload builders.

**Interfaces:**
- Produces `p450_identity_projection(config) -> dict[str, Any]` and `p450_identity_digest(config) -> str`.
- `topology_identity_payload` includes `"p450": <projection>` and `"p450_identity_digest": <digest>`.
- `system_identity_payload` inherits the topology digest and includes the same P450 projection when no topology override is supplied.
- `md_input_identity_payload` inherits system/topology identity, with P450 changes therefore changing the MD digest.

- [ ] **Step 1: Add explicit P450 field normalization helpers.**

Implement a private helper that:

1. Reads `config.get("p450")` only when it is a mapping; a missing mapping returns `{"configured": False, "fields": {}}`.
2. Copies the canonical fields listed in the approved spec, preserving `None` and unresolved values.
3. Normalizes nested redox/state models through their `to_dict()` output when possible, without silently filling missing confirmation fields.
4. Collects paths from `parameter_sources`, `template_directory`, `parameter_file`, `topology_reference`, `qm.input`, `qm.output`, `qmmm`, and `route_evidence` mappings; resolves them and calls existing `_file_identity`.
5. On malformed mappings or model conversion errors, returns `{"configured": True, "normalization_error": "<exception type>: <message>"}` with no partial claim of validity.

Use the existing `_jsonable` and `_digest` helpers; do not add a second JSON canonicalizer.

- [ ] **Step 2: Add the public digest wrapper and export both helpers.**

```python
def p450_identity_digest(config: Mapping[str, Any]) -> str:
    return _digest(p450_identity_projection(config))
```

Add both names to `__all__` and keep the existing aliases intact.

- [ ] **Step 3: Add P450 projection/digest fields to topology identity.**

Inside `topology_identity_payload`, compute the projection once and add:

```python
p450 = p450_identity_projection(config)
...
"p450": p450,
"p450_identity_digest": _digest(p450),
```

The digest must be calculated from the exact projection inserted in the payload.

- [ ] **Step 4: Propagate P450 identity through system and MD payloads.**

When a topology identity mapping is passed, inherit its digest and projection;
when it is absent, compute them from the current config. Add the projection to
system and MD payloads only once at their own stage boundary, preserving the
existing topology/system digest relationships.

- [ ] **Step 5: Run identity tests and existing scientific identity regressions.**

Run: `python -m pytest -q -p no:cacheprovider --basetemp .pytest-p450-identity-green tests/test_p450_scientific_identity_v0617.py tests/test_scientific_identity_v0617.py`

Expected: PASS; changing any canonical redox/state/provenance field or a referenced file changes the appropriate digest.

### Task 3: Add checkpoint invalidation and audit coverage

**Files:**
- Modify: `workflow/checkpoint.py` in `CheckpointStore.is_complete` and the invalidation call site.
- Create: `tests/test_p450_checkpoint_invalidation_v0617.py`.

**Interfaces:**
- Consumes the existing `compare_scientific_identities` result and identity payloads.
- Produces the same `False`/archive behavior with `comparison` unchanged and a P450-specific audit `reason` when both identities carry P450 projection data.

- [ ] **Step 1: Write a failing downstream invalidation test.**

```python
def test_p450_change_archives_topology_and_downstream_markers(tmp_path):
    config = _config_with_validated_p450(tmp_path)
    output = tmp_path / "topol.top"
    output.write_text("topology\n", encoding="utf-8")
    store = CheckpointStore(tmp_path, config)
    topology = topology_scientific_identity(config)
    store.complete("topology", [output], scientific_identity=topology)
    for step in ("system", "md_production"):
        marker_output = tmp_path / f"{step}.out"
        marker_output.write_text(step, encoding="utf-8")
        store.complete(step, [marker_output], scientific_identity=scientific_identity_for_stage(config, step))

    changed = copy.deepcopy(config)
    changed["p450"]["redox"]["oxidant_source"]["name"] = "O2-review-2"
    changed_store = CheckpointStore(tmp_path, changed)
    assert not changed_store.is_complete("topology", [output])
    assert not list((tmp_path / ".checkpoints").glob("topology.json"))
    audit = next((tmp_path / ".checkpoints" / "invalidated").rglob("invalidation.json"))
    assert json.loads(audit.read_text(encoding="utf-8"))["reason"] == "P450_SCIENTIFIC_DIFFERENCE"
```

- [ ] **Step 2: Run the test to confirm the audit reason is absent.**

Run: `python -m pytest -q -p no:cacheprovider --basetemp .pytest-p450-checkpoint-red tests/test_p450_checkpoint_invalidation_v0617.py`

Expected: FAIL because the generic checkpoint reason does not yet identify P450 differences.

- [ ] **Step 3: Implement narrow reason classification.**

Add a private helper in `checkpoint.py` that checks both expected and recorded
identity mappings for a `payload` containing `p450` or a `p450_identity_digest`.
Return `P450_SCIENTIFIC_DIFFERENCE` only when the generic comparison is not
`MATCH` and both sides are P450-aware; otherwise retain the existing generic
reason string. Pass that reason to `invalidate_downstream` without changing the
`comparison` value or marker movement logic.

- [ ] **Step 4: Add unresolved/legacy fail-closed tests.**

Cover a malformed P450 mapping, a marker without scientific identity, and a
legacy non-P450 config. Assert malformed/unknown P450 data never returns
`True`, while a missing P450 mapping preserves the existing non-P450 behavior.

- [ ] **Step 5: Run checkpoint and recovery regressions.**

Run: `python -m pytest -q -p no:cacheprovider --basetemp .pytest-p450-checkpoint-green tests/test_p450_checkpoint_invalidation_v0617.py tests/test_scientific_identity_v0617.py tests/test_crash_recovery_v0617.py`

Expected: PASS with archived marker evidence and no deleted outputs.

### Task 4: Serialize the same identity in heme evidence

**Files:**
- Modify: `workflow/heme.py` in `evaluate_heme_workflow` report construction.
- Modify: `tests/test_p450_v51_heme_integration.py`.

**Interfaces:**
- Heme report gains `p450_identity` and `p450_identity_digest` fields sourced from `workflow.scientific_identity`; no independent field projection is introduced.

- [ ] **Step 1: Add an evidence assertion to the validated P450 heme test.**

```python
assert report["p450_identity"]["redox"]["electron_donor"]["kind"] == "CPR"
assert report["p450_identity_digest"]
```

- [ ] **Step 2: Implement report serialization.**

Compute the projection/digest before writing `heme_workflow.json`. For missing
P450 config, serialize the explicit unconfigured projection; for malformed data,
serialize the normalization error and retain the existing blocking issue list.

- [ ] **Step 3: Run heme/P450 regressions.**

Run: `python -m pytest -q -p no:cacheprovider --basetemp .pytest-p450-heme-green tests/test_p450_v51_models.py tests/test_p450_v51_redox_validator.py tests/test_p450_v51_heme_integration.py tests/test_p450_v51_gui.py tests/test_heme_route_plan_v0591.py tests/test_heme_route_runner_v0591.py tests/test_heme_qmmm_v0591.py`

Expected: PASS; unresolved chemistry still blocks classical MD and validated template routes remain allowed.

### Task 5: Documentation, complete verification, and handoff

**Files:**
- Create or modify: `docs/reports/p450-v51-redox-consistency-verification.md`.
- No production code changes beyond Tasks 1–4.

- [ ] **Step 1: Write the phase-1 verification report.**

Record each status as `PASS`, `FAIL`, or `NOT RUN`, including focused P450
tests, checkpoint/heme regressions, compileall, and the explicit absence of real
MCPB/CP2K/GROMACS/QM execution. List the new identity fields and invalidation
reason.

- [ ] **Step 2: Run the complete phase-1 test set.**

Run:

```powershell
python -m pytest -q -p no:cacheprovider --basetemp .pytest-p450-phase1 \
  tests/test_p450_v51_models.py tests/test_p450_v51_redox_validator.py \
  tests/test_p450_v51_heme_integration.py tests/test_p450_v51_gui.py \
  tests/test_p450_v51_architecture.py tests/test_p450_scientific_identity_v0617.py \
  tests/test_p450_checkpoint_invalidation_v0617.py tests/test_scientific_identity_v0617.py \
  tests/test_heme_route_plan_v0591.py tests/test_heme_route_runner_v0591.py \
  tests/test_heme_qmmm_v0591.py tests/test_crash_recovery_v0617.py
python -m compileall -q .
```

Expected: all selected tests pass; any external-tool-gated tests are reported
as skipped/`NOT RUN`, not as successful real-chemistry validation.

- [ ] **Step 3: Review the diff and hand off phase 2.**

Run `git diff --check` when repository metadata is available; this source tree
has historically been delivered without `.git`, so record the command result
without fabricating a commit. Stop after phase 1 and present the verification
report before beginning MCPB/QM/MM phase 2.
