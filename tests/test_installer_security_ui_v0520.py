"""Security boundaries and installer UX regressions added in 0.5.20."""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest import mock

import pytest

from installer.common import InstallerError, validate_private_directory
from installer.downloader import Downloader, sha256_file
from installer.environment_manager import EnvironmentManager
from installer.offline import verify_offline_bundle
from installer.path_configurator import posix_activation_script, powershell_activation_script
from installer.shortcuts import windows_launch_cmd_content, windows_uninstall_cmd_content


ROOT = Path(__file__).resolve().parents[1]


def test_disposable_runtime_guard_and_generated_uninstaller_are_fail_closed() -> None:
    with pytest.raises(InstallerError):
        validate_private_directory(Path.home(), "runtime")
    with pytest.raises(InstallerError):
        windows_uninstall_cmd_content("python.exe", r"C:\AutoGMX", str(Path.home()))
    text = windows_uninstall_cmd_content("python.exe", r"C:\AutoGMX", r"C:\AutoGMX\runtime")
    assert "if errorlevel 1 exit /b %errorlevel%" in text
    assert "installation.json" in text and "Refusing to delete" in text


def test_offline_micromamba_uses_project_pinned_digest(tmp_path: Path) -> None:
    offline = tmp_path / "offline"
    asset = offline / "cache" / "micromamba-test"
    asset.parent.mkdir(parents=True)
    asset.write_bytes(b"trusted")
    with mock.patch.object(
        EnvironmentManager,
        "_short_windows_cache",
        return_value=tmp_path / "runtime" / "pkgs",
    ):
        manager = EnvironmentManager(tmp_path / "runtime", ROOT, offline=offline)
    assert manager._offline_asset(asset.name, sha256_file(asset)) == asset
    with pytest.raises(InstallerError):
        manager._offline_asset(asset.name, "0" * 64)


def test_offline_manifest_rejects_escape_paths(tmp_path: Path) -> None:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "offline-manifest.json").write_text(
        json.dumps({"schema_version": 1, "files": [{"path": "../outside", "sha256": "0" * 64}]}),
        encoding="utf-8",
    )
    assert verify_offline_bundle(bundle) == ["越界路径：../outside"]


def test_https_download_rejects_downgrade_redirect(tmp_path: Path) -> None:
    class Response(io.BytesIO):
        status = 200
        headers = {"Content-Length": "7"}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.close()

        @staticmethod
        def geturl() -> str:
            return "http://example.test/tool"

    class Opener:
        @staticmethod
        def open(_request, timeout=0):
            return Response(b"payload")

    source = tmp_path / "source"
    source.write_bytes(b"payload")
    downloader = Downloader(tmp_path / "cache", retries=1)
    downloader.opener = Opener()
    with pytest.raises(InstallerError, match="下载失败"):
        downloader.download("https://example.test/tool", "tool", sha256_file(source))


def test_generated_shell_scripts_quote_user_controlled_paths() -> None:
    posix = posix_activation_script(["/tmp/AutoGMX $(touch injected)"])
    powershell = powershell_activation_script([r"C:\AutoGMX$(Get-Process)"])
    batch = windows_launch_cmd_content([r"C:\%TEMP%\python.exe"], r"C:\app", r"C:\runtime\log.txt")
    assert "'/tmp/AutoGMX $(touch injected)'" in posix
    assert "'C:\\AutoGMX$(Get-Process);'" in powershell
    assert r"C:\%%TEMP%%\python.exe" in batch


def test_installers_use_calibration_flow_and_keep_errors_recoverable() -> None:
    tkinter_ui = (ROOT / "visual_installer.py").read_text(encoding="utf-8")
    qt_ui = (ROOT / "app" / "gui" / "install_wizard.py").read_text(encoding="utf-8")
    assert "ENVIRONMENT CALIBRATION" in tkinter_ui and "_validate_options" in tkinter_ui
    assert "路径、网络与验证" in tkinter_ui and "AutoGMX 位置" in tkinter_ui
    assert "StageRail" in qt_ui and "可选组件与系统权限" in qt_ui
    assert "重试当前步骤" in qt_ui and "QProgressBar" in qt_ui
    assert "errorOccurred" in qt_ui and "setAccessibleName" in qt_ui
