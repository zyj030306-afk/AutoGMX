# Stop / preflight state repair implementation plan

**Goal:** Prevent parent-only termination from falsely enabling configuration edits while owned children remain active.

**Architecture:** Reuse OwnedWorkflowProcess and its existing Qt observation timer. Defer completion UI updates until children exit; centralize the blocked-action state and explicitly confirm force requests.

**Tech Stack:** Python, PySide6 QProcess/QTimer, psutil, pytest.

## Constraints

User approved the data-preserving design on 2026-09-08. Do not terminate remote tasks, change existing checkpoints or overwrite running configurations. No unattended force after timeout. Unknown process ownership must fail closed. Shared workspace changes are preserved; no git reset or automatic commit of unrelated work.

## Steps

- [ ] Add `tests/test_stop_preflight_state_v0610.py` using real ProjectPage controls and fake owned child liveness. Assert no “stopped” UI or enabled preflight until liveness clears; guard `_write_project` before writes.
- [ ] Run the tests with unique project-local `--basetemp`; confirm failure before the fix.
- [ ] Add `_pending_workflow_finish` and use existing `_owned_process_timer` to finish the original callback only after child exit. Apply to normal and home-page resume completion.
- [ ] Replace both parent-only timeout kills with a wait/explicit-force confirmation. The force branch must use the identity-checked owner; WSL remains protected.
- [ ] Restore usable buttons and an explanatory status when launch is blocked; keep save/start/back disabled with active children and keep stop available.
- [ ] Test stop, restart, preflight and resume regressions; compile/diff-check; package into a fresh timestamped directory without replacing older packages. Verify archive hashes and extracted focused tests.

## Verification examples

```python
page._owned_workflow = owner  # owner.alive() returns a child while alive
page._workflow_stop_requested = True
page._process_finished(130)
assert not page.preflight_button.isEnabled()
assert page.stop_button.isEnabled()
owner.running = False
page._observe_owned_workflow()
assert page.preflight_button.isEnabled()
```

Inline execution: executing-plans is unavailable in the installed skill set. Reuse the approved specification and this checkpointed plan instead of introducing delegation.
