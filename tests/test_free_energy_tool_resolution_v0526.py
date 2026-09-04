"""Explicit gmx_MMPBSA tool selection regressions."""

from pathlib import Path

import pytest

from analysis.free_energy import mmpbsa_process_environment, resolve_mmpbsa_binary
from workflow.errors import DependencyError


def test_explicit_mmpbsa_executable_is_used(tmp_path: Path) -> None:
    executable = tmp_path / "gmx_MMPBSA.exe"
    executable.write_bytes(b"tool")
    resolved = resolve_mmpbsa_binary({
        "free_energy": {"executable": str(executable)},
    })
    assert resolved == str(executable.resolve())


def test_invalid_explicit_mmpbsa_executable_is_not_silently_ignored(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "missing-gmx_MMPBSA.exe"
    with pytest.raises(DependencyError, match="not runnable"):
        resolve_mmpbsa_binary({
            "free_energy": {"executable": str(missing)},
        })


def test_selected_mmpbsa_directory_is_prepended_to_path(
    tmp_path: Path,
) -> None:
    executable = tmp_path / "independent environment" / "gmx_MMPBSA.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"tool")
    environment = mmpbsa_process_environment(str(executable))
    assert environment["PATH"].split(__import__("os").pathsep)[0] == str(
        executable.parent.resolve()
    )
