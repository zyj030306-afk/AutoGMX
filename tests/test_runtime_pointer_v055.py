"""Reuse an installed runtime across launches / re-extractions (0.5.5)."""

from __future__ import annotations

import json

from installer import runtime_pointer as rp


def _mark_installed(prefix, *, success=True):
    (prefix / "install").mkdir(parents=True, exist_ok=True)
    (prefix / "install" / "installation.json").write_text("{}", encoding="utf-8")
    (prefix / "install" / "installation-report.json").write_text(
        json.dumps({"success": success}), encoding="utf-8",
    )
    return prefix


def test_pointer_path_override(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOGMX_RUNTIME_POINTER", str(tmp_path / "p.json"))
    assert rp.pointer_path() == tmp_path / "p.json"


def test_is_runtime_installed(tmp_path):
    assert rp.is_runtime_installed(tmp_path) is False
    _mark_installed(tmp_path)
    assert rp.is_runtime_installed(tmp_path) is True


def test_failed_or_missing_report_is_not_complete(tmp_path):
    install = tmp_path / "install"
    install.mkdir()
    (install / "installation.json").write_text("{}", encoding="utf-8")
    assert rp.is_runtime_installed(tmp_path) is False
    (install / "installation-report.json").write_text('{"success": false}', encoding="utf-8")
    assert rp.is_runtime_installed(tmp_path) is False


def test_save_and_load_pointer(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOGMX_RUNTIME_POINTER", str(tmp_path / "p.json"))
    runtime = _mark_installed(tmp_path / "runtime")
    rp.save_pointer(runtime, tmp_path / "src", "0.5.5")
    data = rp.load_pointer()
    assert data["runtime_prefix"] == str(runtime.resolve())
    assert data["version"] == "0.5.5"


def test_resolve_prefers_co_located(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOGMX_RUNTIME_POINTER", str(tmp_path / "p.json"))
    co = _mark_installed(tmp_path / "src" / "runtime")
    other = _mark_installed(tmp_path / "old" / "runtime")
    rp.save_pointer(other, tmp_path / "old", "0.5.5")
    assert rp.resolve_runtime(co) == co.resolve()


def test_resolve_reuses_pointer_when_co_located_absent(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOGMX_RUNTIME_POINTER", str(tmp_path / "p.json"))
    installed = _mark_installed(tmp_path / "old" / "runtime")
    rp.save_pointer(installed, tmp_path / "old", "0.5.5")
    fresh_extract = tmp_path / "new" / "runtime"    # not installed here
    assert rp.resolve_runtime(fresh_extract) == installed.resolve()


def test_resolve_returns_none_when_nothing_installed(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOGMX_RUNTIME_POINTER", str(tmp_path / "p.json"))
    assert rp.resolve_runtime(tmp_path / "runtime") is None
