"""Download, monitoring and navigation regressions for the desktop workflow."""

import hashlib
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from installer.common import InstallerError
from installer.downloader import Downloader
from workflow.progress import collect_simulation_progress, read_log_tail, read_mdrun_progress
from workflow.workflow_templates import load_workflow_template


class Response(BytesIO):
    def __init__(self, payload, length, content_range=None):
        super().__init__(payload)
        self.status = 206 if content_range else 200
        self.headers = {"Content-Length": str(length)}
        if content_range:
            self.headers["Content-Range"] = content_range


URL = "https://example.test/tool"
DIGEST = hashlib.sha256(b"payload").hexdigest()


def test_interrupted_download_continues_from_verified_range(tmp_path, monkeypatch):
    downloader = Downloader(tmp_path, retries=2)
    monkeypatch.setattr("installer.downloader.time.sleep", lambda _: None)
    downloader.opener.open = Mock(side_effect=[Response(b"pay", 7), Response(b"load", 4, "bytes 3-6/7")])
    result = downloader.download(URL, "tool", DIGEST)
    assert result.read_bytes() == b"payload"
    assert downloader.opener.open.call_args.args[0].get_header("Range") == "bytes=3-"


def test_stale_range_restarts_and_complete_partial_needs_no_network(tmp_path, monkeypatch):
    downloader = Downloader(tmp_path, retries=2)
    monkeypatch.setattr("installer.downloader.time.sleep", lambda _: None)
    part = tmp_path / "tool.part"
    part.write_bytes(b"pay")
    downloader.opener.open = Mock(side_effect=[Response(b"load", 4, "bytes 2-5/7"), Response(b"payload", 7)])
    result = downloader.download(URL, "tool", DIGEST)
    assert downloader.opener.open.call_args.args[0].get_header("Range") is None
    assert downloader.opener.open.call_count == 2
    result.rename(part)
    assert downloader.download(URL, "tool", DIGEST).read_bytes() == b"payload"
    assert downloader.opener.open.call_count == 2


@pytest.mark.parametrize("resume", [True, False])
def test_full_disk_reports_cache_and_keeps_partial(tmp_path, monkeypatch, resume):
    downloader = Downloader(tmp_path)
    part = tmp_path / "tool.part"
    part.write_bytes(b"pay")
    response = Response(b"load", 4, "bytes 3-6/7") if resume else Response(b"payload", 7)
    downloader.opener.open = Mock(return_value=response)
    monkeypatch.setattr("installer.downloader.shutil.disk_usage", lambda _: SimpleNamespace(free=3))
    with pytest.raises(InstallerError, match="磁盘空间不足") as error:
        downloader.download(URL, "tool", DIGEST)
    assert str(tmp_path.resolve()) in str(error.value)
    assert part.read_bytes() == b"pay"
    assert downloader.opener.open.call_count == 1


def test_recent_step_uses_small_tail_and_ignores_split_prefix(tmp_path):
    log = tmp_path / "md.log"
    log.write_bytes(b"x" * 200000 + b"\nStep Time\n123 2.0\n")
    result = read_mdrun_progress(log)
    assert result.point.step == 123 and result.bytes_examined <= 65536
    suffix = b"Step Time\n999 2.0\n"
    log.write_bytes(b"Step Time\n321 1.0\nFake " + suffix)
    assert read_mdrun_progress(log, tail_bytes=len(suffix)).point.step == 321


def test_failure_tail_preserves_unicode_and_newlines(tmp_path, monkeypatch):
    path = tmp_path / "error.log"
    path.write_bytes(("x" * 1000000 + "最后一行\r\n轨迹🔎").encode())
    monkeypatch.setattr(Path, "read_text", lambda *_a, **_k: pytest.fail("full read"))
    assert read_log_tail(path, 8) == "最后一行\n轨迹🔎"


@pytest.mark.parametrize(("log", "confirmed"), [
    ("Using 8 CPU threads", None), ("0 GPUs selected for this run", False),
    ("1 GPU selected for this run", True),
])
def test_finished_gpu_status_uses_production_log(tmp_path, log, confirmed):
    for directory, name in (("06_em", "em"), ("07_nvt", "nvt"), ("08_npt", "npt"), ("09_md", "md")):
        stage = tmp_path / directory
        stage.mkdir()
        for suffix in ("gro", "edr"):
            (stage / f"{name}.{suffix}").write_bytes(b"output")
        (stage / f"{name}.log").write_text(log if name == "md" else "1 GPU selected for this run")
    snapshot = collect_simulation_progress(tmp_path, {"hardware": {"use_gpu": True}})
    assert snapshot.simulation_complete and snapshot.gpu_confirmed is confirmed


def test_template_returns_independent_nested_settings():
    first = load_workflow_template("standard_md")
    first["defaults"]["simulation"]["replicas"] = -1
    assert load_workflow_template("standard_md")["defaults"]["simulation"]["replicas"] != -1


def test_research_probe_preserves_backend_failure():
    from workflow.research_tasks import _probe_command
    from workflow.state_machine.engine import WorkflowBlocked

    result = SimpleNamespace(returncode=1, stdout="", stderr="OpenBLAS error: Memory allocation failed")
    command = Mock(return_value=result)
    with pytest.raises(WorkflowBlocked, match="OpenBLAS error"):
        _probe_command(command, "gmx", "grompp")
    assert command.call_args.kwargs["env"] == {"OPENBLAS_NUM_THREADS": "1"}
    result.returncode = 0
    result.stderr = "gmx_mpi mdrun -h"
    with pytest.raises(WorkflowBlocked, match="未确认 grompp"):
        _probe_command(command, "gmx", "grompp")
    result.stdout = "gmx_mpi grompp [-f [<.mdp>]]"
    _probe_command(command, "gmx", "grompp")


def test_installer_smoke_example_keeps_pca_dependencies_disabled():
    from workflow.config import load_config

    config = load_config(Path(__file__).resolve().parents[1] / "examples" / "minimal.yaml")
    for name in ("pca", "free_energy_landscape", "free_energy_basins"):
        assert config["analysis"][name] is False


@pytest.mark.parametrize("tool, code, partial, attempts, expected", [
    ("mdmat", 0xC0000005, False, 2, True),
    ("mdmat", -1073741819, False, 2, True),
    ("mdmat", 0xC0000005, True, 1, False),
    ("mdmat", 1, False, 1, False),
    ("rms", 0xC0000005, False, 1, False),
])
def test_mdmat_retries_only_before_output(tmp_path, tool, code, partial, attempts, expected):
    from analysis.commands import resolve_analysis_command
    from analysis.standard import _run_optional

    output = tmp_path / "matrix.xpm"
    runner = Mock()

    def run(*args, **kwargs):
        first = runner.run.call_count == 1
        if partial or not first:
            output.write_bytes(b"partial" if first else b"matrix")
        return SimpleNamespace(returncode=code if first else 0, stdout="", stderr="Select a group:")

    runner.run.side_effect = run
    ok, error = _run_optional(
        runner, resolve_analysis_command(["gmx", tool]), cwd=tmp_path,
        inputs=[], outputs=[output], stdin="4\n",
    )
    assert ok is expected
    assert runner.run.call_count == attempts
    if attempts == 2:
        runner.raise_if_cancelled.assert_called_once_with()
        assert runner.run.call_args_list[0] == runner.run.call_args_list[1]
    if partial:
        assert output.read_bytes() == b"partial"
        assert "0xC0000005" in error
