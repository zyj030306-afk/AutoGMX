from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "packaging" / "versioning.py"


def load_versioning():
    spec = importlib.util.spec_from_file_location("release_versioning_under_test", MODULE_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def versioning():
    return load_versioning()


@pytest.fixture
def release_root(tmp_path: Path) -> Path:
    (tmp_path / "packaging").mkdir()
    (tmp_path / "workflow").mkdir()
    (tmp_path / "docs" / "updates").mkdir(parents=True)
    (tmp_path / "version.py").write_text(
        '__version__ = "0.6.17"\nVERSION = __version__\n', encoding="utf-8"
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "example"\nversion = "0.6.17"\n', encoding="utf-8"
    )
    (tmp_path / "packaging" / "installer.iss").write_text(
        '#define AppVersion "0.6.17"\n', encoding="utf-8"
    )
    (tmp_path / "packaging" / "installer.nsi").write_text(
        '!define APP_VERSION "0.6.17"\n', encoding="utf-8"
    )
    (tmp_path / "workflow" / "runtime_capabilities.py").write_text(
        'compatibility_generation: str = "v0.6.17"\n', encoding="utf-8"
    )
    (tmp_path / "docs" / "updates" / "v0.6.17.md").write_text("notes\n", encoding="utf-8")
    return tmp_path


def managed_bytes(root: Path) -> dict[str, bytes]:
    paths = (
        "version.py",
        "pyproject.toml",
        "packaging/installer.iss",
        "packaging/installer.nsi",
        "workflow/runtime_capabilities.py",
    )
    return {path: (root / path).read_bytes() for path in paths}


@pytest.mark.parametrize("value", ["0.0.0", "0.6.18", "10.20.30"])
def test_validate_release_version_accepts_only_complete_numeric_triplets(versioning, value: str):
    assert versioning.validate_release_version(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "v0.6.18",
        "release-0.6.18",
        "0.6.18rc1",
        "0.6",
        "0",
        "-1.2.3",
        "0.-1.3",
        "0.1.-3",
        "00.6.18",
        "0.06.18",
        "0.6.018",
        " 0.6.18",
        "0.6.18 ",
        "0. 6.18",
    ],
)
def test_validate_release_version_rejects_prefixes_suffixes_partial_negative_and_whitespace(versioning, value: str):
    with pytest.raises(versioning.VersionSyncError):
        versioning.validate_release_version(value)


def test_check_reports_field_specific_drift(versioning, release_root: Path):
    (release_root / "pyproject.toml").write_text(
        '[project]\nname = "example"\nversion = "0.6.16"\n', encoding="utf-8"
    )

    check = versioning.check_version_consistency(release_root)

    assert check.version == "0.6.17"
    assert not check.ok
    assert check.issues == (
        versioning.VersionIssue("pyproject.toml", "project.version", "0.6.17", "0.6.16"),
    )
    assert "pyproject.toml [project.version]" in versioning.format_issues(check)


def test_check_reports_missing_current_release_notes(versioning, release_root: Path):
    (release_root / "docs" / "updates" / "v0.6.17.md").unlink()

    check = versioning.check_version_consistency(release_root)

    assert check.issues == (
        versioning.VersionIssue("docs/updates/v0.6.17.md", "release_notes", "present", "missing"),
    )
    assert versioning.check_version_consistency(release_root, require_release_notes=False).ok


def test_set_synchronizes_every_destination_transactionally(versioning, release_root: Path):
    (release_root / "docs" / "updates" / "v0.6.18.md").write_text("notes\n", encoding="utf-8")

    check = versioning.set_release_version(release_root, "0.6.18")

    assert check.ok
    assert check.version == "0.6.18"
    assert '__version__ = "0.6.18"' in (release_root / "version.py").read_text(encoding="utf-8")
    assert 'version = "0.6.18"' in (release_root / "pyproject.toml").read_text(encoding="utf-8")
    assert '#define AppVersion "0.6.18"' in (release_root / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert '!define APP_VERSION "0.6.18"' in (release_root / "packaging" / "installer.nsi").read_text(encoding="utf-8")
    assert 'compatibility_generation: str = "v0.6.18"' in (release_root / "workflow" / "runtime_capabilities.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("value", ["0.6", "v0.6.18", "00.6.18", "0.06.18", "0.6.018"])
def test_set_has_no_changes_for_invalid_requested_version(versioning, release_root: Path, value: str):
    before = managed_bytes(release_root)

    with pytest.raises(versioning.VersionSyncError):
        versioning.set_release_version(release_root, value)

    assert managed_bytes(release_root) == before


def test_set_validates_target_release_notes_before_any_write(versioning, release_root: Path):
    before = managed_bytes(release_root)

    with pytest.raises(versioning.VersionSyncError, match="v0.6.18.md"):
        versioning.set_release_version(release_root, "0.6.18")

    assert managed_bytes(release_root) == before


def test_set_rolls_back_already_replaced_files_when_replace_fails(versioning, release_root: Path, monkeypatch):
    (release_root / "docs" / "updates" / "v0.6.18.md").write_text("notes\n", encoding="utf-8")
    before = managed_bytes(release_root)
    original_replace = os.replace
    calls = 0

    def fail_once(source, destination):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("simulated replace failure")
        return original_replace(source, destination)

    monkeypatch.setattr(versioning.os, "replace", fail_once)

    with pytest.raises(versioning.VersionSyncError, match="simulated replace failure"):
        versioning.set_release_version(release_root, "0.6.18")

    assert managed_bytes(release_root) == before
    assert not list(release_root.rglob("*.versioning-*"))


def test_set_restores_files_and_propagates_keyboard_interrupt_after_replacement(
    versioning, release_root: Path, monkeypatch
):
    (release_root / "docs" / "updates" / "v0.6.18.md").write_text("notes\n", encoding="utf-8")
    before = managed_bytes(release_root)
    original_replace = os.replace
    calls = 0

    def interrupt_after_first_replacement_and_lock_once(source, destination):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise PermissionError(5, "simulated transient replace lock")
        result = original_replace(source, destination)
        if calls == 1:
            raise KeyboardInterrupt("simulated interruption")
        return result

    monkeypatch.setattr(
        versioning.os, "replace", interrupt_after_first_replacement_and_lock_once,
    )

    with pytest.raises(KeyboardInterrupt, match="simulated interruption"):
        versioning.set_release_version(release_root, "0.6.18")

    assert managed_bytes(release_root) == before
    assert not list(release_root.rglob("*.versioning-*"))


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission-bit preservation is not applicable on Windows")
def test_set_preserves_each_managed_file_mode_on_posix(versioning, release_root: Path):
    (release_root / "docs" / "updates" / "v0.6.18.md").write_text("notes\n", encoding="utf-8")
    expected_modes = {
        "version.py": 0o640,
        "pyproject.toml": 0o600,
        "packaging/installer.iss": 0o644,
        "packaging/installer.nsi": 0o664,
        "workflow/runtime_capabilities.py": 0o755,
    }
    for path, mode in expected_modes.items():
        os.chmod(release_root / path, mode)

    versioning.set_release_version(release_root, "0.6.18")

    assert {
        path: (release_root / path).stat().st_mode & 0o777 for path in expected_modes
    } == expected_modes


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission-bit preservation is not applicable on Windows")
def test_set_rollback_preserves_each_managed_file_mode_on_posix(versioning, release_root: Path, monkeypatch):
    (release_root / "docs" / "updates" / "v0.6.18.md").write_text("notes\n", encoding="utf-8")
    expected_modes = {
        "version.py": 0o640,
        "pyproject.toml": 0o600,
        "packaging/installer.iss": 0o644,
        "packaging/installer.nsi": 0o664,
        "workflow/runtime_capabilities.py": 0o755,
    }
    for path, mode in expected_modes.items():
        os.chmod(release_root / path, mode)
    original_replace = os.replace
    calls = 0

    def interrupt_after_first_replacement(source, destination):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise KeyboardInterrupt("simulated interruption")
        return original_replace(source, destination)

    monkeypatch.setattr(versioning.os, "replace", interrupt_after_first_replacement)

    with pytest.raises(KeyboardInterrupt, match="simulated interruption"):
        versioning.set_release_version(release_root, "0.6.18")

    assert {
        path: (release_root / path).stat().st_mode & 0o777 for path in expected_modes
    } == expected_modes
    assert not list(release_root.rglob("*.versioning-*"))


def test_set_rolls_back_when_final_consistency_reports_issues(versioning, release_root: Path, monkeypatch):
    (release_root / "docs" / "updates" / "v0.6.18.md").write_text("notes\n", encoding="utf-8")
    before = managed_bytes(release_root)

    def inconsistent(_root, *, require_release_notes=True):
        assert require_release_notes
        return versioning.VersionCheck(
            "0.6.18",
            (versioning.VersionIssue("pyproject.toml", "project.version", "0.6.18", "0.6.17"),),
        )

    monkeypatch.setattr(versioning, "check_version_consistency", inconsistent)

    with pytest.raises(versioning.VersionSyncError, match="project.version"):
        versioning.set_release_version(release_root, "0.6.18")

    assert managed_bytes(release_root) == before
    assert not list(release_root.rglob("*.versioning-*"))


def test_set_rolls_back_when_final_consistency_raises(versioning, release_root: Path, monkeypatch):
    (release_root / "docs" / "updates" / "v0.6.18.md").write_text("notes\n", encoding="utf-8")
    before = managed_bytes(release_root)

    def verification_error(_root, *, require_release_notes=True):
        assert require_release_notes
        raise RuntimeError("simulated verification failure")

    monkeypatch.setattr(versioning, "check_version_consistency", verification_error)

    with pytest.raises(versioning.VersionSyncError, match="simulated verification failure"):
        versioning.set_release_version(release_root, "0.6.18")

    assert managed_bytes(release_root) == before
    assert not list(release_root.rglob("*.versioning-*"))


def test_set_reports_rollback_failure_and_retains_recovery_backup(versioning, release_root: Path, monkeypatch):
    (release_root / "docs" / "updates" / "v0.6.18.md").write_text("notes\n", encoding="utf-8")
    before = managed_bytes(release_root)
    original_replace = os.replace
    calls = 0

    def fail_replacement_and_rollback(source, destination):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("simulated replacement failure")
        if calls == 3:
            raise OSError("simulated rollback failure")
        return original_replace(source, destination)

    monkeypatch.setattr(versioning.os, "replace", fail_replacement_and_rollback)

    with pytest.raises(versioning.VersionSyncError, match="rollback failed: simulated rollback failure"):
        versioning.set_release_version(release_root, "0.6.18")

    retained = list(release_root.rglob("*.versioning-*"))
    assert retained
    assert any(path.read_bytes() in before.values() for path in retained)


def test_set_is_byte_for_byte_idempotent(versioning, release_root: Path):
    before = managed_bytes(release_root)

    check = versioning.set_release_version(release_root, "0.6.17")

    assert check.ok
    assert managed_bytes(release_root) == before


def test_prepare_sets_when_explicit_and_requires_clean_release_aware_check(versioning, release_root: Path):
    (release_root / "docs" / "updates" / "v0.6.18.md").write_text("notes\n", encoding="utf-8")

    assert versioning.prepare_release_version(release_root, "0.6.18") == "0.6.18"
    (release_root / "docs" / "updates" / "v0.6.18.md").unlink()
    with pytest.raises(versioning.VersionSyncError, match="release_notes"):
        versioning.prepare_release_version(release_root)


def test_set_rejects_duplicate_contract_before_writing(versioning, release_root: Path):
    (release_root / "docs" / "updates" / "v0.6.18.md").write_text("notes\n", encoding="utf-8")
    version_path = release_root / "version.py"
    version_path.write_text(version_path.read_text(encoding="utf-8") + '__version__ = "0.6.17"\n', encoding="utf-8")
    before = managed_bytes(release_root)

    with pytest.raises(versioning.VersionSyncError, match="exactly one"):
        versioning.set_release_version(release_root, "0.6.18")

    assert managed_bytes(release_root) == before


def test_cli_check_and_set_emit_bounded_json(versioning, release_root: Path):
    check = subprocess.run(
        [sys.executable, str(MODULE_PATH), "check", "--root", str(release_root)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert check.returncode == 0
    assert '"status": "PASS"' in check.stdout

    (release_root / "docs" / "updates" / "v0.6.18.md").write_text("notes\n", encoding="utf-8")
    set_result = subprocess.run(
        [sys.executable, str(MODULE_PATH), "set", "0.6.18", "--root", str(release_root)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert set_result.returncode == 0
    assert '"version": "0.6.18"' in set_result.stdout


@pytest.mark.parametrize(
    "arguments",
    [
        ["check", "--root"],
        ["set", "0.6.18", "--root"],
    ],
)
def test_cli_parser_errors_emit_exactly_one_bounded_json_object_without_argparse_leakage(arguments):
    result = subprocess.run(
        [sys.executable, str(MODULE_PATH), *arguments],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 2
    assert result.stderr == ""
    lines = result.stdout.splitlines()
    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert payload["status"] == "FAIL"
    assert len(payload["issues"]) == 1
    assert payload["issues"][0]["field"] == "error"
    assert len(payload["issues"][0]["actual"]) <= versioning_limit()
    assert "usage:" not in result.stdout.lower()


def test_source_and_windows_archive_preflight_rejects_drift_before_output_mutation(
    release_root: Path, tmp_path: Path, monkeypatch
):
    import sys

    sys.path.insert(0, str(ROOT / "packaging"))
    import build_release_archives as archives

    current = versioning_authority = load_versioning().authoritative_version(release_root)
    output = tmp_path / "missing-source-parent" / "source-output"
    monkeypatch.setattr(archives, "ROOT", release_root)
    monkeypatch.setattr(archives, "DIST", output)
    monkeypatch.setattr(archives, "source_paths", lambda: [release_root / "version.py"])
    sentinel = tmp_path / "sentinel.txt"
    sentinel.write_text("keep", encoding="utf-8")
    (release_root / "pyproject.toml").write_text(
        '[project]\nname = "example"\nversion = "0.6.16"\n', encoding="utf-8"
    )

    with pytest.raises(archives.VersionSyncError):
        archives.build_source_archive(current)
    assert not output.exists()
    assert sentinel.read_text(encoding="utf-8") == "keep"
    assert not output.parent.exists()

    # Restore the contract, then exercise the requested-version mismatch path
    # for the Windows ZIP before its output directory is created.
    (release_root / "pyproject.toml").write_text(
        '[project]\nname = "example"\nversion = "0.6.17"\n', encoding="utf-8"
    )
    artifact_dir = tmp_path / "windows-inputs"
    artifact_dir.mkdir()
    executable = artifact_dir / f"AutoGMX-Setup-v{current}.exe"
    executable.write_bytes(b"MZ-test")
    digest = archives.sha256(executable)
    executable.with_suffix(".exe.sha256").write_text(
        f"{digest}  {executable.name}\n", encoding="ascii"
    )
    (artifact_dir / "windows-build-report.json").write_text(
        '{"version": "0.6.17"}', encoding="utf-8"
    )
    for name in archives.WINDOWS_FILES:
        (release_root / name).write_text(name, encoding="utf-8")
    windows_output = tmp_path / "missing-windows-parent" / "windows-output"
    with pytest.raises(archives.VersionSyncError):
        archives.build_windows_archive("0.6.18", windows_output, artifact_dir, source_root=release_root)
    assert not windows_output.exists()
    assert not windows_output.parent.exists()


def test_source_archive_cli_explicit_release_version_synchronizes_isolated_root(
    release_root: Path, tmp_path: Path, monkeypatch
):
    import sys

    sys.path.insert(0, str(ROOT / "packaging"))
    import build_release_archives as archives

    target = "0.6.18"
    (release_root / "docs" / "updates" / f"v{target}.md").write_text("notes\n", encoding="utf-8")
    monkeypatch.setattr(archives, "ROOT", release_root)
    monkeypatch.setattr(archives, "DIST", tmp_path / "dist")
    monkeypatch.setattr(archives, "source_paths", lambda: [release_root / "version.py"])

    assert archives.main(["--source-only", "--release-version", target]) == 0
    assert load_versioning().authoritative_version(release_root) == target
    output = tmp_path / "dist" / f"AutoGMX-Source-v{target}.zip"
    assert output.is_file()
    assert archives.verify_source_archive(output, target)["version"] == target


def versioning_limit() -> int:
    return 160


def test_docs_release_workflow_contract_is_explicit() -> None:
    from version import __version__
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    release_notes = (ROOT / "docs" / "updates" / "v0.6.17.md").read_text(encoding="utf-8")
    current_commands = (
        f"python packaging/versioning.py set {__version__}",
        "python packaging/versioning.py check",
        "python packaging/build_release_archives.py --source-only",
        f"python packaging/build_server_release.py --linux-only --output-dir dist/v{__version__} --release-version {__version__}",
    )
    historical_commands = (
        "python packaging/versioning.py set 0.6.18",
        "python packaging/versioning.py check",
        "python packaging/build_release_archives.py --source-only",
        "python packaging/build_server_release.py --output-dir dist/v0.6.18 --release-version 0.6.18",
    )
    for command in current_commands:
        assert command in readme
    for command in historical_commands:
        assert command in release_notes
    contract = readme + release_notes
    for statement in (
        "无参数/普通构建只读",
        "`versioning.py set X.Y.Z` 与正式构建入口的显式发行标志",
        "同一事务",
        "下游构建和工具链检查之前",
        "不会回滚已经成功的元数据同步",
        "正式打包前必须存在匹配版本的发布记录",
        "没有命令会推断或自动递增版本",
        "fail closed",
        "历史发布记录保持不可变",
    ):
        assert statement in contract


def test_wrapper_release_version_contract_forwards_without_rewriting() -> None:
    powershell = (ROOT / "build-windows-exe.ps1").read_text(encoding="utf-8")
    batch = (ROOT / "Build-AutoGMX-Releases.bat").read_text(encoding="utf-8")
    assert "[string]$ReleaseVersion" in powershell
    assert '"--release-version", $ReleaseVersion' in powershell
    assert "@BuildArgs" in powershell
    assert "%*" in batch
    assert "SkipArchives" in powershell
