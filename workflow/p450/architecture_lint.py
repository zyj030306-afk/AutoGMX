"""Static guard against family-specific branches in P450 core modules."""
from __future__ import annotations
import ast
from pathlib import Path

class CoreArchitectureLint:
    FAMILY_LITERALS = {"CYP153", "CYP152", "CYP74", "CYP3A4", "CYP3A"}

    @classmethod
    def scan_text(cls, text: str, *, source: str = "") -> list[dict[str, str]]:
        tree = ast.parse(text, filename=source or "<p450-core>")
        issues = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.upper() in cls.FAMILY_LITERALS:
                issues.append({"code": "CORE_FAMILY_LEAKAGE", "source": source, "family": node.value})
        return issues

    @classmethod
    def scan_file(cls, path: Path) -> list[dict[str, str]]:
        return cls.scan_text(Path(path).read_text(encoding="utf-8"), source=str(path))
