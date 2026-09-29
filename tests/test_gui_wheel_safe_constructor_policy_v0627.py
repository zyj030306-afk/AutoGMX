"""AST policy tests forbidding raw wheel-sensitive GUI constructors."""

from __future__ import annotations

import ast
from pathlib import Path


WHEEL_SENSITIVE_CONSTRUCTORS = {"QComboBox", "QSpinBox", "QDoubleSpinBox"}
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
GUI_ROOT = REPOSITORY_ROOT / "app" / "gui"


class _WheelSensitiveConstructorVisitor(ast.NodeVisitor):
    def __init__(self, relative_path: str):
        self.relative_path = relative_path
        self.violations: list[tuple[str, int, str]] = []

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in WHEEL_SENSITIVE_CONSTRUCTORS:
                self.violations.append((self.relative_path, node.lineno, node.func.id))
        self.generic_visit(node)


def _find_raw_wheel_sensitive_constructors(
    source: str, relative_path: str,
) -> list[tuple[str, int, str]]:
    tree = ast.parse(source, filename=relative_path)
    visitor = _WheelSensitiveConstructorVisitor(relative_path)
    visitor.visit(tree)
    return visitor.violations


def test_gui_production_modules_forbid_raw_wheel_sensitive_constructors():
    violations: list[tuple[str, int, str]] = []
    for path in sorted(GUI_ROOT.glob("*.py")):
        relative_path = path.relative_to(REPOSITORY_ROOT).as_posix()
        if relative_path == "app/gui/safe_inputs.py":
            continue
        violations.extend(
            _find_raw_wheel_sensitive_constructors(
                path.read_text(encoding="utf-8"), relative_path,
            )
        )

    diagnostics = "\n".join(
        f"{relative_path}:{lineno}: {constructor_name}"
        for relative_path, lineno, constructor_name in violations
    )
    assert violations == [], diagnostics


def test_visitor_detects_raw_constructor_in_memory():
    violations = _find_raw_wheel_sensitive_constructors(
        "self.control = QSpinBox()", "<memory>",
    )

    assert violations == [("<memory>", 1, "QSpinBox")]
