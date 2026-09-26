import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from installer import wsl_ligand_installer as module


def test_two_overlapping_requests_share_success(tmp_path, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    calls = []
    def installer(*args, **kwargs):
        calls.append(kwargs)
        entered.set()
        assert release.wait(5)
        return module.WslLigandEnvironmentResult("PASS", "fixture", datetime.now(timezone.utc).isoformat())
    monkeypatch.setattr(module, "_ensure_wsl_ligand_environment", installer)
    # Record the second request before it waits on the actual file lock.
    from workflow.state_machine import store
    original = store._file_lock
    from contextlib import contextmanager
    second_waiting = threading.Event()
    lock_calls = []
    @contextmanager
    def observed_lock(*args, **kwargs):
        lock_calls.append(1)
        if len(lock_calls) == 2:
            second_waiting.set()
        with original(*args, **kwargs):
            yield
    monkeypatch.setattr(store, "_file_lock", observed_lock)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(module.ensure_wsl_ligand_environment, tmp_path, tmp_path, force=True)
        assert entered.wait(5)
        b = pool.submit(module.ensure_wsl_ligand_environment, tmp_path, tmp_path, force=True)
        try:
            assert second_waiting.wait(5)
        finally:
            release.set()
        assert a.result().ok and b.result().reused
    assert len(calls) == 1
