"""One persisted GROMACS checkpoint interval across every mdrun path."""

from __future__ import annotations

import logging

import pytest

from workflow.config import checkpoint_interval_minutes
from workflow.errors import ConfigurationError
from workflow.simulation import _mdrun_command


def _config(value=None) -> dict:
    hardware = {
        "use_gpu": False,
        "mpi_ranks": 1,
        "openmp_threads": 2,
        "gpu_target_percent": 0,
    }
    if value is not None:
        hardware["checkpoint_interval_minutes"] = value
    return {"hardware": hardware, "runtime": {"gromacs_capabilities": {}}}


def test_default_checkpoint_interval_is_five_minutes() -> None:
    assert checkpoint_interval_minutes(_config()) == 5
    command = _mdrun_command("gmx", "md", _config(), None)
    assert command[command.index("-cpt") + 1] == "5"


def test_one_explicit_interval_drives_every_ordinary_stage(caplog) -> None:
    caplog.set_level(logging.INFO, logger="autogmx.simulation")
    for stage in ("em", "heating", "nvt", "npt", "md"):
        command = _mdrun_command("gmx", stage, _config(7), None)
        assert command[command.index("-cpt") + 1] == "7"
    assert "每 7 分钟" in caplog.text


@pytest.mark.parametrize("value", [0, 61, 5.5, float("inf"), True, "abc"])
def test_invalid_checkpoint_intervals_are_rejected(value) -> None:
    with pytest.raises(ConfigurationError, match="checkpoint_interval_minutes"):
        checkpoint_interval_minutes(_config(value))
