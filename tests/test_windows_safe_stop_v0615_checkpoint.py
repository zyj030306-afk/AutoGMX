from __future__ import annotations

from types import SimpleNamespace

import workflow.checkpoint_verifier as checkpoint_verifier
from workflow.checkpoint_verifier import snapshot, verify


def test_nonempty_readable_checkpoint_is_valid_when_mtime_is_unchanged(tmp_path):
    checkpoint = tmp_path / "md.cpt"
    checkpoint.write_bytes(b"checkpoint data")
    before = snapshot([checkpoint])

    result = verify([checkpoint], process_exited=True, before=before)

    assert result.valid is True
    assert result.status == "CHECKPOINT_VALID"
    assert result.snapshots[0].mtime_ns == before[0].mtime_ns


def test_checkpoint_is_pending_until_the_process_has_exited(tmp_path):
    checkpoint = tmp_path / "md.cpt"
    checkpoint.write_bytes(b"checkpoint data")

    result = verify([checkpoint], process_exited=False, before=snapshot([checkpoint]))

    assert result.valid is False
    assert result.status == "CHECKPOINT_PENDING"


def test_resolved_gmx_dump_is_bounded_and_retained(tmp_path, monkeypatch):
    checkpoint = tmp_path / "md.cpt"
    checkpoint.write_bytes(b"checkpoint data")
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout=b"dump output", stderr=b"")

    monkeypatch.setattr(checkpoint_verifier, "_resolved_executable", lambda _value: "gmx")
    monkeypatch.setattr(checkpoint_verifier.subprocess, "run", fake_run)

    result = verify([checkpoint], process_exited=True, gmx_executable="gmx", timeout=2.5)

    assert result.status == "CHECKPOINT_VALID"
    assert result.dumps[0].returncode == 0 and result.dumps[0].output_tail == "dump output"
    assert calls[0][0] == ["gmx", "dump", "-cp", str(checkpoint)]
    assert calls[0][1]["timeout"] == 2.5


def test_nonzero_gmx_dump_is_retained_without_invalidating_readable_checkpoint(tmp_path, monkeypatch):
    checkpoint = tmp_path / "md.cpt"
    checkpoint.write_bytes(b"checkpoint data")
    monkeypatch.setattr(checkpoint_verifier, "_resolved_executable", lambda _value: "gmx")
    monkeypatch.setattr(
        checkpoint_verifier.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=3, stdout=b"", stderr=b"incompatible dump"),
    )

    result = verify([checkpoint], process_exited=True, gmx_executable="gmx")

    assert result.valid is True
    assert result.status == "CHECKPOINT_VALID"
    assert result.dumps[0].returncode == 3
    assert result.dumps[0].output_tail == "incompatible dump"
