"""MAX_PATH-safe install: short package cache, robust cleanup, budget preflight (0.5.5)."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from installer.environment_manager import robust_rmtree, windows_path_budget


def test_robust_rmtree_removes_tree_with_readonly_file(tmp_path):
    nested = tmp_path / "pkgs" / "deep" / "nested"
    nested.mkdir(parents=True)
    ro = nested / "record.cpython-312.pyc"
    ro.write_text("x", encoding="ascii")
    os.chmod(ro, stat.S_IRUSR)  # conda leaves read-only files
    robust_rmtree(tmp_path / "pkgs")
    assert not (tmp_path / "pkgs").exists()


def test_robust_rmtree_noop_on_missing(tmp_path):
    robust_rmtree(tmp_path / "does-not-exist")  # must not raise


def test_budget_ok_for_short_paths():
    ok, projected, message = windows_path_budget(
        Path(r"F:\AutoGMX\runtime"), Path(r"F:\.autogmx-pkgs"), windows=True)
    assert ok and message is None and projected <= 260


def test_budget_rejects_deep_cache_like_the_reported_bug():
    # The exact failing shape: project-root cache under a deep, parenthesised path.
    prefix = Path(r"F:\gromacsWin\autogmx\77\AutoGMX-Source-v0.5.5 (4)\AutoGMX-Source-v0.5.5\runtime")
    deep_cache = Path(r"F:\gromacsWin\autogmx\77\AutoGMX-Source-v0.5.5 (4)\AutoGMX-Source-v0.5.5\pkgs")
    ok, projected, message = windows_path_budget(prefix, deep_cache, windows=True)
    assert not ok and projected > 260
    assert "260" in message and "AUTOGMX_RUNTIME_PREFIX" in message


def test_short_drive_root_cache_rescues_a_deep_prefix():
    # Same deep prefix, but the relocated F:\.autogmx-pkgs cache keeps it legal.
    prefix = Path(r"F:\gromacsWin\autogmx\77\AutoGMX-Source-v0.5.5 (4)\AutoGMX-Source-v0.5.5\runtime")
    ok, _projected, message = windows_path_budget(prefix, Path(r"F:\.autogmx-pkgs"), windows=True)
    assert ok and message is None


def test_non_windows_budget_is_always_ok():
    ok, projected, message = windows_path_budget(Path("/a/" * 90), Path("/x"), windows=False)
    assert ok and projected == 0
