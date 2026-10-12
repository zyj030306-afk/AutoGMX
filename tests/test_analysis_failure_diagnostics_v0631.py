"""Persist causal tracebacks without changing GUI terminal outcomes."""

from types import SimpleNamespace

import pytest


def _failure():
    secret_local = "local-value-must-not-be-captured"
    try:
        raise TypeError("Unsupported JSON value: WindowsPath")
    except TypeError as cause:
        try:
            raise RuntimeError("publication failed") from cause
        except RuntimeError as error:
            return error


def test_diagnostic_preserves_traceback_and_cause_without_locals(tmp_path):
    from analysis.failure_diagnostics import write_analysis_traceback

    path = write_analysis_traceback(tmp_path, _failure())
    assert path == tmp_path / "logs" / "analysis_traceback.log"
    text = path.read_text(encoding="utf-8")
    assert "_failure" in text and "TypeError: Unsupported JSON value: WindowsPath" in text
    assert "RuntimeError: publication failed" in text and "direct cause" in text
    assert "local-value-must-not-be-captured" not in text


@pytest.mark.parametrize("failure", [PermissionError, ValueError])
def test_diagnostic_io_failure_does_not_replace_original_error(tmp_path, monkeypatch, failure):
    from analysis import failure_diagnostics as diagnostic

    def denied(*_a, **_k):
        raise failure("diagnostic unwritable or unsafe")

    monkeypatch.setattr(diagnostic, "atomic_write_bytes", denied)
    assert diagnostic.write_analysis_traceback(tmp_path, _failure()) is None


@pytest.mark.parametrize("unwritable", [False, True])
def test_worker_emits_original_failure_and_never_success(tmp_path, monkeypatch, unwritable):
    pytest.importorskip("PySide6")
    from app.gui.main_window import StandaloneAnalysisWorker
    from analysis import standalone as sa

    monkeypatch.setattr(sa, "estimate_analysis_command_count", lambda *_a, **_k: 1)
    monkeypatch.setattr(sa, "estimate_analysis_operation_plan", lambda *_a, **_k: [])

    def backend_failure(*_a, **_k):
        raise _failure()

    monkeypatch.setattr(sa, "run_standalone_analysis", backend_failure)
    if unwritable:
        from analysis import failure_diagnostics as diagnostic

        def denied(*_a, **_k):
            raise PermissionError("diagnostic unwritable")

        monkeypatch.setattr(diagnostic, "atomic_write_bytes", denied)
    worker = StandaloneAnalysisWorker(SimpleNamespace(), tmp_path, ["rmsd"], 0.0, None,
                                      "gmx", "zh", 180, 20, 0, 1, False)
    failures, successes, cancelled = [], [], []
    worker.failed.connect(failures.append)
    worker.finished.connect(successes.append)
    worker.cancelled.connect(cancelled.append)
    worker.run()
    assert failures == ["publication failed"]
    assert not successes and not cancelled
    path = tmp_path / "logs" / "analysis_traceback.log"
    assert path.exists() is not unwritable
