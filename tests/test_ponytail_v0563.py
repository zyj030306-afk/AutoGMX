"""Lean-runtime and ordered compatibility-probe regressions for 0.5.63."""

from __future__ import annotations

from pathlib import Path

from installer.compatibility import GROMACS_COMMANDS, probe_gromacs_capabilities
from installer.models import CommandResult


ROOT = Path(__file__).resolve().parents[1]


def test_test_only_and_unused_packages_are_not_runtime_dependencies() -> None:
    runtime_files = (
        "requirements.txt",
        "environment.yml",
        "environment-python.yml",
        "environment-python-win.yml",
    )
    for name in runtime_files:
        text = (ROOT / name).read_text(encoding="utf-8").casefold()
        for package in ("pydantic", "typer", "rich", "pytest"):
            assert package not in text, f"{package} leaked into {name}"
    assert "pytest>=7.0" in (ROOT / "requirements-build.txt").read_text(encoding="utf-8")


def test_parallel_gromacs_probe_keeps_public_command_order(tmp_path: Path) -> None:
    executable = tmp_path / "gmx.exe"
    executable.write_bytes(b"fixture")

    def runner(argv, **_kwargs):
        command = [str(item) for item in argv]
        if command[-1] == "--version":
            return CommandResult(command, 0, "GROMACS version: 2025.1\n", "")
        return CommandResult(command, 0, "help ok", "")

    report = probe_gromacs_capabilities(executable, runner=runner)
    assert list(report["commands"]) == list(GROMACS_COMMANDS)
    assert report["supported"] is True
