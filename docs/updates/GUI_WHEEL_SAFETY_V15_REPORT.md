# GUI Wheel Safety V15 — Source and Automated-Evidence Report

Date: 2026-09-29

## Scope and status

This report records the GUI wheel-safety migration and its available automated
evidence. It does not certify a real Windows desktop run. In particular,
parent-page scrolling when a wheel event is ignored by a child control is
**USER_VALIDATION_REQUIRED** on actual Windows hardware.

The active version metadata remains `0.6.26`. This documentation does not
claim a completed `0.6.27` release.
`ANALYSIS_IMPLEMENTATION_GENERATION` is unchanged:
`v0.6.26-analysis-closure-v15`.

## Pre-repair source inventory

The pre-repair audit measured 112 direct Qt constructors under `app/gui`:

| Constructor | Count |
| --- | ---: |
| `QComboBox(` | 62 |
| `QSpinBox(` | 27 |
| `QDoubleSpinBox(` | 23 |
| Total | 112 |

The complete pre-repair call-site inventory and its source-only limitations are
in [GUI_WHEEL_SAFETY_V15_PRE_REPAIR_AUDIT.md](GUI_WHEEL_SAFETY_V15_PRE_REPAIR_AUDIT.md).

## Migration evidence

The three `WheelSafe*` controls are native Qt subclasses that ignore wheel
events while preserving normal keyboard, text-entry, native-button, and
combo-popup selection interactions. The eight focused modules received 41
constructor migrations:

| Module | Replacements |
| --- | ---: |
| `app/gui/heme_panel.py` | 17 |
| `app/gui/explicit_buffer_panel.py` | 7 |
| `app/gui/phosphate_buffer_panel.py` | 3 |
| `app/gui/residue_focus.py` | 3 |
| `app/gui/linux_export_dialog.py` | 6 |
| `app/gui/install_wizard.py` | 3 |
| `app/gui/analysis_comparison_panel.py` | 1 |
| `app/gui/workflow_graph.py` | 1 |
| Focused-module total | 41 |

`app/gui/main_window.py` received 71 further migrations: 35 combo boxes, 18
integer spin boxes, and 18 double spin boxes. The total migration is therefore
112 constructor call sites. The AST policy scans every direct `app/gui/*.py`
module and permits raw `QComboBox`, `QSpinBox`, and `QDoubleSpinBox`
constructors only in `app/gui/safe_inputs.py`.

Restart hydration remains compatible with the subclasses: automated coverage
round-trips combo user data and integer/double values, including the `timestep`,
`em_steps`, and `temperature` controls.

## Automated validation

Task 7 AST focused run:

```powershell
python -m pytest tests/test_gui_wheel_safe_inputs_v0627.py tests/test_gui_wheel_safe_constructor_policy_v0627.py -q --basetemp .pytest-task7-ast-guard-run
```

Result: `15 passed, 2 xfailed, 1 warning in 3.76s`. The warning is an existing
`.pytest_cache` write-permission condition and did not affect execution.

Task 4 final offscreen run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'; python -m pytest tests/test_gui_wheel_safe_inputs_v0627.py tests/test_portable_task7_integrity_v0617.py tests/test_resume_dashboard_v0575.py -q --basetemp .pytest-task4-r1-full-$PID
```

Result: `31 passed, 2 xfailed, 1 warning in 9.90s`. The two xfails are
platform-gated only when the Qt backend is `offscreen` and Qt is `6.11.2`; the
warning is the existing shared `.pytest_cache` `WinError 183` condition.

Final-tree wheel/startup/restart/RMSD compatibility run (executed for this
documentation evidence correction; not the historical Task 6 run):

```powershell
$env:QT_QPA_PLATFORM='offscreen'; python -m pytest tests/test_gui_wheel_safe_inputs_v0627.py tests/test_main_window_startup_v0514.py tests/test_md_restart_gui_v0609.py tests/test_rmsd_reference_mode_gui.py -q --basetemp .pytest-task8-restart-verify
```

Result: `41 passed, 2 xfailed, 1 warning in 19.29s`. The two xfails are the
same Qt `6.11.2` `offscreen` parent-propagation limitation described below.
The workspace-local `--basetemp` avoids the shared Windows Temp permission
issue; the remaining warning is the existing `.pytest_cache` permission error
for `nodeids`.

## Parent-scroll limitation and release boundary

The two parent-propagation cases are expected failures only on the installed
Qt `6.11.2` `offscreen` backend. That backend leaves an ignored child wheel
event unpropagated in the test reproduction, so those runs do **not** prove
that a parent page scrolls. On other backend/version combinations, the tests
assert parent scrollbar movement.

No production event forwarding, synthetic event, or direct scrollbar mutation
was added to compensate for the offscreen limitation. Real Windows validation,
including parent scrolling over ignored controls, remains
**USER_VALIDATION_REQUIRED**. Use
[WINDOWS_WHEEL_SAFETY_VALIDATION_CHECKLIST.md](WINDOWS_WHEEL_SAFETY_VALIDATION_CHECKLIST.md)
to record actual-device results.
