"""Explicit gmx_MMPBSA tool selection regressions."""

from pathlib import Path

import pytest

from analysis.free_energy import mmpbsa_process_environment, read_endpoint_summary, resolve_mmpbsa_binary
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


def test_endpoint_summary_reads_unicode_and_legacy_delta_total(tmp_path: Path) -> None:
    report = tmp_path / "FINAL_RESULTS_MMPBSA.dat"
    report.write_text(
        "|Calculations performed using 11 complex frames\n"
        "GENERALIZED BORN:\nTOTAL 123.4\nΔTOTAL -14.45 1.29\n"
        "POISSON BOLTZMANN:\nDELTA TOTAL -1.583e1 1.29\n",
        encoding="utf-8",
    )
    assert read_endpoint_summary(report, "mmgbsa") == {"delta_total_kcal_mol": -14.45, "frames": 11}
    assert read_endpoint_summary(report, "mmpbsa") == {"delta_total_kcal_mol": -15.83, "frames": 11}
    report.write_text("GENERALIZED BORN:\nΔTOTAL NaN 4.5\nΔTOTAL 1e999 0.2\n", encoding="utf-8")
    assert not read_endpoint_summary(report, "mmgbsa")
    report.write_text("GENERALIZED BORN:\nΔTOTAL 4.5 1.2\n", encoding="utf-8")
    assert not read_endpoint_summary(report, "mmpbsa")
