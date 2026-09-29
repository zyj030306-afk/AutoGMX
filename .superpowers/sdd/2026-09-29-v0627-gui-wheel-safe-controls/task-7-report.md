# Task 7 report: AST constructor guard

## Status

Implemented the wheel-sensitive GUI constructor policy test in
`tests/test_gui_wheel_safe_constructor_policy_v0627.py`. Production modules
were not modified.

## Implementation

- Parses every direct `app/gui/*.py` module with `ast.parse`.
- Visits `ast.Call` nodes whose function is an `ast.Name` named `QComboBox`,
  `QSpinBox`, or `QDoubleSpinBox`.
- Exempts only `app/gui/safe_inputs.py` from the production scan.
- Reports violations as `relative_path:lineno: constructor_name`.
- Exercises the visitor against the in-memory source `self.control =
  QSpinBox()` and verifies the expected line and constructor name.

## Validation

Command:

```text
git diff --check
```

Result: pass (no output).

Command:

```text
python -m pytest tests/test_gui_wheel_safe_inputs_v0627.py tests/test_gui_wheel_safe_constructor_policy_v0627.py -q --basetemp .pytest-task7-ast-guard-run
```

Result:

```text
..........xx.....                                                        [100%]
15 passed, 2 xfailed, 1 warning in 3.76s
```

The two expected xfails are the existing Qt 6.11.2 offscreen wheel-propagation
cases. Pytest also emitted an existing cache write permission warning for
`.pytest_cache`; it did not affect test execution.

## Commit

Commit message: `test: forbid raw wheel-sensitive GUI controls`

