# P450 v5.1 phase-1 scientific-identity verification

Date: 2026-09-20  
Source tree: `C:\Users\name is zyj\Desktop\school\postgraduate\Royal Jelly acid\codex\.autogmx-v0611-source-133104`

## Verification results

| Verification item | Status | Evidence |
| --- | --- | --- |
| Canonical P450 projection and digest | PASS | The phase-1 suite exercised canonical donor/oxidant separation, catalytic state, provenance and file fingerprints, deterministic digesting, legacy migration, and fail-closed malformed/unknown configuration behavior in `tests/test_p450_scientific_identity_v0617.py`. |
| Topology to system to MD inheritance | PASS | The same focused tests verified that topology evidence is inherited by system identity and then MD identity, including supplied-stage inheritance without fallback to a conflicting current configuration. |
| P450 checkpoint audit reason | PASS | `tests/test_p450_checkpoint_invalidation_v0617.py` verified that configured P450 mismatches and unresolved P450 identities use `P450_SCIENTIFIC_DIFFERENCE`, while generic non-P450 mismatches retain the generic reason. |
| Downstream archival and scientific output preservation | PASS | Checkpoint tests verified movement of topology, system, and MD completion markers into the invalidation archive and preservation of topology/downstream output files. |
| Heme evidence serialization | PASS | `tests/test_p450_v51_heme_integration.py` verified that canonical `p450_identity` and `p450_identity_digest` are present in memory and persisted unchanged to `heme_workflow.json`, including malformed/partial configuration evidence. |
| Existing redox/state blocking behavior | PASS | Heme integration tests verified unresolved P450 redox/state evidence remains blocking and sets `classical_md_allowed` false, while validated P450 evidence leaves the reviewed template route unblocked. |
| Focused P450 tests | PASS | The complete command included the five P450 v5.1 test modules plus the new identity and checkpoint modules; all were part of the 92 passing tests. |
| Existing heme, checkpoint, scientific-identity, and crash regressions | PASS | The complete command included the heme route plan/runner/QM-MM, existing scientific-identity, and crash-recovery modules; all were part of the 92 passing tests. |
| Python byte-compilation | PASS | `python -m compileall -q .` exited 0. It emitted only two directory-list warnings for pre-existing pytest cache/temp directories; no source compilation error was reported. |
| Real MCPB.py, Gaussian, CP2K, GROMACS, or QM execution | NOT RUN | External chemistry binaries and real chemistry execution are outside phase-1 scope. Fixture-based or synthetic tests are not claimed as real chemistry validation. |
| Git commit-level verification | NOT RUN | The source tree contains no `.git` metadata, so no commit was created and no commit-level evidence is claimed. |

## Final focused open-finding regression

Exact command run from the source tree:

```powershell
python -m pytest -q -p no:cacheprovider --basetemp .pytest-p450-final-open-fixes tests/test_p450_scientific_identity_v0617.py tests/test_p450_checkpoint_invalidation_v0617.py tests/test_p450_v51_heme_integration.py tests/test_scientific_identity_v0617.py
```

Output and exit code:

```text
53 passed in 2.68s
```

Exit code: `0`.

The final probes cover re-signed semantic contradictions, sibling-identity masking, and nested `parameter_provenance.source_file` role fingerprinting.

## Complete phase-1 regression

Exact command run from the source tree:

```powershell
python -m pytest -q -p no:cacheprovider --basetemp .pytest-p450-phase1-final tests/test_p450_v51_models.py tests/test_p450_v51_redox_validator.py tests/test_p450_v51_heme_integration.py tests/test_p450_v51_gui.py tests/test_p450_v51_architecture.py tests/test_p450_scientific_identity_v0617.py tests/test_p450_checkpoint_invalidation_v0617.py tests/test_scientific_identity_v0617.py tests/test_heme_route_plan_v0591.py tests/test_heme_route_runner_v0591.py tests/test_heme_qmmm_v0591.py tests/test_crash_recovery_v0617.py
```

Output and exit code:

```text
........................................................................ [ 78%]
....................                                                     [100%]
92 passed in 11.35s
```

Exit code: `0`.

## Compile verification

Exact command run from the source tree:

```powershell
python -m compileall -q .
```

Output and exit code:

```text
Can't list '.\\.pytest-full-v0611-20260908-r2'
Can't list '.\\.pytest_cache'
```

Exit code: `0`. The two paths are pre-existing pytest cache/temp directories; this is retained as a verification caveat, not presented as chemistry or source-code validation.

## Scope and concerns

- Phase-1 Python regression result: **92 passed**.
- Production changes were made in the canonical P450 scientific-identity and heme/checkpoint integration paths; the focused regressions cover those changes.
- Real chemistry execution was not performed and is not implied by the passing fixture-based tests.
- No Git metadata is available, so the commit is **none**.

## Structural coordination follow-up

The P450/heme Fe–ligand versus heme-c classification repair is documented in
[`p450-heme-coordination-classification-v0617.md`](p450-heme-coordination-classification-v0617.md).
It adds shared atom-pair semantics, separates `coordination_links` from
`covalent_crosslinks`, and preserves the P450 scientific-identity/checkpoint
contract.
