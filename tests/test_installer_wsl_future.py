from __future__ import annotations

from pathlib import Path
from unittest import mock

from installer.models import CommandResult
from installer.wsl_support import (
    WslDistribution,
    decode_wsl_output,
    ordered_wsl_candidates,
    parse_wsl_list_verbose,
    select_usable_wsl_distribution,
)


def test_verbose_parser_accepts_ubuntu_24_and_future_versions():
    text = """  NAME              STATE           VERSION\n* Ubuntu-24.04      Running         2\n  Ubuntu-26.04      Stopped         2\n  Ubuntu-22.04      Stopped         2\n  docker-desktop    Running         2\n"""
    rows = parse_wsl_list_verbose(text)
    assert [item.name for item in rows] == ["Ubuntu-24.04", "Ubuntu-26.04", "Ubuntu-22.04"]
    assert rows[0].default is True


def test_utf16_wsl_output_is_decoded():
    raw = "* Ubuntu-24.04    Running    2\r\n".encode("utf-16-le")
    assert "Ubuntu-24.04" in decode_wsl_output(raw)


def test_future_ubuntu_is_ranked_without_release_ceiling():
    rows = [
        WslDistribution("Debian", 2),
        WslDistribution("Ubuntu-22.04", 2),
        WslDistribution("Ubuntu-26.04", 2),
    ]
    ordered = ordered_wsl_candidates(rows)
    assert ordered[0].name == "Ubuntu-26.04"
    assert ordered[1].name == "Ubuntu-22.04"


def test_broken_2204_falls_back_to_2404():
    rows = [
        WslDistribution("Ubuntu-22.04", 2, default=True),
        WslDistribution("Ubuntu-24.04", 2),
    ]

    def fake_run(command, **_kwargs):
        distro = command[command.index("-d") + 1]
        if distro == "Ubuntu-22.04":
            return CommandResult(list(command), 1, "", "distribution failed to start")
        if "wslpath" in command:
            return CommandResult(list(command), 0, "/mnt/c/AutoGMX\n", "")
        if "AUTOGMX_ROOT_OK" in command[-1]:
            return CommandResult(list(command), 0, "AUTOGMX_ROOT_OK", "")
        return CommandResult(list(command), 0, "AUTOGMX_WSL_READY", "")

    with mock.patch("installer.wsl_support.discover_wsl_distributions", return_value=rows), mock.patch(
        "installer.wsl_support.run_command", side_effect=fake_run
    ):
        selected, diagnostics, installed = select_usable_wsl_distribution(
            "wsl.exe", Path(r"C:\\AutoGMX"), preferred="Ubuntu-22.04",
        )

    assert selected is not None
    assert selected.distribution == "Ubuntu-24.04"
    assert diagnostics and "Ubuntu-22.04" in diagnostics[0]
    assert installed == rows


def test_wsl1_is_skipped_when_wsl2_exists():
    rows = [
        WslDistribution("Ubuntu-24.04", 1, default=True),
        WslDistribution("Debian", 2),
    ]

    def fake_run(command, **_kwargs):
        if "wslpath" in command:
            return CommandResult(list(command), 0, "/mnt/c/AutoGMX\n", "")
        if "AUTOGMX_ROOT_OK" in command[-1]:
            return CommandResult(list(command), 0, "AUTOGMX_ROOT_OK", "")
        return CommandResult(list(command), 0, "AUTOGMX_WSL_READY", "")

    with mock.patch("installer.wsl_support.discover_wsl_distributions", return_value=rows), mock.patch(
        "installer.wsl_support.run_command", side_effect=fake_run
    ):
        selected, diagnostics, _installed = select_usable_wsl_distribution(
            "wsl.exe", Path(r"C:\\AutoGMX"),
        )

    assert selected is not None and selected.distribution == "Debian"
