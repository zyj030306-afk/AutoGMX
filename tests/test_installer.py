from __future__ import annotations

import io
import json
import os
import shutil
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from installer.common import InstallerError
from installer.downloader import Downloader, sha256_file, verify_sha256
from installer.environment_manager import EnvironmentManager, bundled_micromamba_asset
from installer.models import CheckResult, CommandResult, InstallPlan, SystemProfile
from installer.manifest import default_manifest_path, load_manifest
from installer.installation_scanner import InstallationCandidate, best_gromacs, scan_installations
from installer.planner import plan_install
from installer.source_builder import safe_extract_tar
from installer.verification import write_install_record
from install import _gui_check, apply_existing_gromacs


def profile(**overrides):
    values = dict(
        os_name="Linux", os_version="test", architecture="x86_64", distribution="Test Linux",
        is_wsl=False, cpu_model="CPU", cpu_cores=8, memory_gib=16.0, disk_free_gib=100.0,
        is_admin=False, tools={"wsl": None, "docker": None},
    )
    values.update(overrides)
    return SystemProfile(**values)


class _Response(io.BytesIO):
    status = 200
    headers = {"Content-Length": "7"}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class _Opener:
    def open(self, _request, timeout=0):
        return _Response(b"payload")


def _remove_report_test_directory(
    path: Path,
    *,
    is_windows: bool | None = None,
    attempts: int = 20,
    delay_seconds: float = 0.1,
) -> None:
    """Remove a report fixture after transient Windows scanner locks clear."""
    windows = os.name == "nt" if is_windows is None else is_windows
    for attempt in range(attempts):
        try:
            shutil.rmtree(path)
            return
        except PermissionError as exc:
            sharing_violation = windows and getattr(exc, "winerror", None) in {32, 33}
            if not sharing_violation or attempt == attempts - 1:
                raise
            time.sleep(delay_seconds)


class InstallerTests(unittest.TestCase):
    def test_gui_check_requires_real_main_window_probe(self):
        manager = mock.Mock()
        manager.run_in_environment.return_value = CommandResult(
            ["python", "-m", "installer.gui_probe"], 0,
            json.dumps({
                "ok": True,
                "qt_version": "6.9.1",
                "platform": "windows",
                "plugin_path": "F:/AutoGMX/runtime/envs/autogmx/Library/plugins",
                "window_title": "AutoGMX GROMACS MD Studio",
                "cjk_font_ok": True,
                "cjk_font_family": "Microsoft YaHei UI",
            }, ensure_ascii=False),
            "",
        )
        check = _gui_check(manager)
        self.assertTrue(check.ok)
        self.assertTrue(check.required)
        self.assertIn("Qt 6.9.1", check.detail)
        self.assertIn("中文字体：通过", check.detail)
        manager.run_in_environment.assert_called_once_with(
            ["python", "-m", "installer.gui_probe"], timeout=120,
            bootstrap=True, micromamba=None,
        )

    def test_gui_check_preserves_qt_loader_error(self):
        manager = mock.Mock()
        manager.run_in_environment.return_value = CommandResult(
            ["python", "-m", "installer.gui_probe"], 2, "", "Qt platform plugin windows could not be initialized",
        )
        check = _gui_check(manager)
        self.assertFalse(check.ok)
        self.assertIn("platform plugin", check.detail)

    def test_existing_environment_check_never_bootstraps_micromamba(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            manager = EnvironmentManager(root / "runtime", root)
            missing = root / "previous" / "micromamba.exe"
            with mock.patch.object(manager, "bootstrap_micromamba") as bootstrap:
                result = manager.run_in_environment(
                    ["python", "-V"], bootstrap=False, micromamba=missing,
                )
        self.assertEqual(result.returncode, 127)
        self.assertIn("找不到 Micromamba", result.stderr)
        bootstrap.assert_not_called()

    def test_bootstrap_manifest_pins_all_micromamba_hashes(self):
        spec = load_manifest()["artifacts"]["micromamba"]
        for asset in spec["assets"].values():
            self.assertEqual(len(spec["sha256"][asset]), 64)

    def test_bundled_micromamba_is_verified_before_use(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            asset = root / "vendor" / "micromamba" / "micromamba-win-64"
            asset.parent.mkdir(parents=True)
            asset.write_bytes(b"verified payload")
            expected = sha256_file(asset)
            self.assertEqual(bundled_micromamba_asset(root, asset.name, expected), asset.resolve())
            asset.write_bytes(b"modified payload")
            with self.assertRaises(InstallerError):
                bundled_micromamba_asset(root, asset.name, expected)

    def test_bootstrap_prefers_bundled_micromamba_without_network(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            asset = root / "vendor" / "micromamba" / "micromamba-win-64"
            asset.parent.mkdir(parents=True)
            asset.write_bytes(b"bundled executable")
            expected = sha256_file(asset)
            manifest = {"artifacts": {"micromamba": {
                "version": "2.8.1-0",
                "assets": {"win-64": asset.name},
                "sha256": {asset.name: expected},
            }}}
            with mock.patch.dict("os.environ", {"LOCALAPPDATA": str(root / "local")}, clear=False), mock.patch.object(
                EnvironmentManager, "_short_windows_cache", lambda self: self.prefix / "pkgs"
            ):
                manager = EnvironmentManager(root / "runtime", root)
                completed = mock.Mock(stdout="2.8.1\n", stderr="")
                with mock.patch("installer.environment_manager.shutil.which", return_value=None), mock.patch(
                    "installer.environment_manager.micromamba_platform_tag", return_value="win-64"
                ), mock.patch("installer.environment_manager.load_manifest", return_value=manifest), mock.patch(
                    "installer.environment_manager.run_command", return_value=completed
                ), mock.patch.object(manager.downloader, "download") as download:
                    target = manager.bootstrap_micromamba()
            self.assertEqual(target.read_bytes(), b"bundled executable")
            download.assert_not_called()

    @unittest.skipUnless(__import__("os").name == "nt", "Windows cache path regression")
    def test_windows_uses_selected_application_root_package_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            foreign_drive = "X:" if root.drive.upper() != "X:" else "Y:"
            legacy_cache = Path(foreign_drive + "/Users/profile/.agx/p/1234567890")
            with mock.patch("installer.environment_manager.windows_package_cache_path", return_value=legacy_cache):
                manager = EnvironmentManager(root / "runtime", root)
                self.assertEqual(manager.package_cache, (root / "runtime" / "p").resolve())
                self.assertEqual(manager._command_env()["CONDA_PKGS_DIRS"], str(manager.package_cache))
                self.assertEqual(manager._command_env()["TMP"], str((root / "runtime" / "tmp").resolve()))
                command = manager._create_environment_command(Path("micromamba.exe"), Path("runtime.yml"))
                self.assertIn("--no-rc", command)
                self.assertIn("--retry-clean-cache", command)
                self.assertIn("https://conda.anaconda.org/conda-forge", command)

    def test_solver_reports_disk_and_index_failures_independently(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            manager = EnvironmentManager(root / "runtime", root)
            for native_error, description in (
                ("Could not write rdkit.conda: No space left on device", "安装卷空间不足"),
                ("Failed to fetch shard index for conda-forge/noarch", "无法取得完整的 conda-forge"),
            ):
                with self.subTest(error=native_error), mock.patch(
                    "installer.environment_manager.run_command", side_effect=InstallerError(native_error)
                ), self.assertRaisesRegex(InstallerError, description):
                    manager._run_environment_solver(["micromamba", "create"])

    def test_corrupt_package_cache_is_cleaned_and_retried_once(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "environment-python.yml").write_text("dependencies:\n  - python\n", encoding="utf-8")
            (root / "environment-python-win.yml").write_text("dependencies:\n  - python\n", encoding="utf-8")
            with mock.patch.dict("os.environ", {"LOCALAPPDATA": str(root / "local")}, clear=False), mock.patch.object(
                EnvironmentManager, "_short_windows_cache", lambda self: self.prefix / "pkgs"
            ):
                manager = EnvironmentManager(root / "runtime", root)
            corrupt = manager.package_cache / "broken-package" / "missing.pyc"
            corrupt.parent.mkdir(parents=True)
            corrupt.write_bytes(b"partial")
            (manager.env_prefix / "partial.txt").parent.mkdir(parents=True)
            (manager.env_prefix / "partial.txt").write_text("partial", encoding="utf-8")
            failure = InstallerError("Invalid package cache; critical libmamba Package cache error.")
            completed = mock.Mock(stdout="", stderr="")
            with mock.patch.object(manager, "bootstrap_micromamba", return_value=Path("micromamba.exe")), mock.patch(
                "installer.environment_manager.run_command", side_effect=[failure, completed, completed]
            ) as run, mock.patch.object(manager, "export_lock"), mock.patch(
                "installer.environment_manager.windows_path_budget", return_value=(True, 0, None),
            ):
                manager.create_environment(include_gromacs=False)
            self.assertEqual(run.call_count, 3)
            self.assertFalse(corrupt.exists())
            self.assertFalse(manager.env_prefix.exists())
            create_command = run.call_args_list[0].args[0]
            self.assertIn("--override-channels", create_command)
            self.assertEqual(run.call_args_list[0].kwargs["env"]["CONDA_PKGS_DIRS"], str(manager.package_cache))
            pip_command = run.call_args_list[2].args[0]
            self.assertIn("--no-build-isolation", pip_command)

    def test_manifest_uses_staged_app_root_in_frozen_layout(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            manifest = root / "config" / "download_manifest.yaml"
            manifest.parent.mkdir(parents=True)
            manifest.write_text('{"schema_version": 1, "artifacts": {}}', encoding="utf-8")
            with mock.patch.dict("os.environ", {"AUTOGMX_APP_ROOT": str(root)}):
                self.assertEqual(default_manifest_path(), manifest.resolve())
                self.assertEqual(load_manifest()["schema_version"], 1)

    def test_checksum_and_verified_download(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            expected_file = root / "expected"
            expected_file.write_bytes(b"payload")
            expected = sha256_file(expected_file)
            downloader = Downloader(root / "cache")
            downloader.opener = _Opener()
            path = downloader.download("https://example.test/tool", "tool.bin", expected)
            self.assertEqual(path.read_bytes(), b"payload")
            self.assertEqual(verify_sha256(path, expected), expected)

    def test_non_https_and_missing_digest_are_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            downloader = Downloader(Path(folder))
            with self.assertRaises(InstallerError):
                downloader.download("http://example.test/tool", "tool", "0" * 64)
            downloader.fetch_json = lambda _url: {"assets": [{"name": "tool", "browser_download_url": "https://example.test/tool", "digest": None}]}
            with self.assertRaises(InstallerError):
                downloader.download_github_asset("https://api.example.test/release", "tool")

    def test_existing_gromacs_has_priority(self):
        plan = plan_install(profile(gromacs_version="2026.3", gromacs_command="/usr/bin/gmx"), Path("/tmp/runtime"))
        self.assertEqual(plan.mode, "existing")
        self.assertEqual(plan.gromacs_command, "/usr/bin/gmx")

    def test_explicit_existing_gromacs_is_reused(self):
        selected = InstallationCandidate(
            "gromacs", "D:/tools/gromacs/bin/gmx.exe", "user-selected",
            True, "2026.3", True, "gmx --version verified",
        )
        detected = profile()
        with mock.patch("install.verify_gromacs", return_value=selected):
            result = apply_existing_gromacs(detected, selected.path)
        self.assertEqual(result.gromacs_command, selected.path)
        self.assertEqual(result.gromacs_version, "2026.3")
        self.assertEqual(plan_install(result, Path("runtime")).mode, "existing")

    def test_invalid_explicit_gromacs_is_refused(self):
        selected = InstallationCandidate(
            "gromacs", "D:/broken/gmx.exe", "user-selected",
            False, None, False, "cannot execute",
        )
        with mock.patch("install.verify_gromacs", return_value=selected):
            with self.assertRaises(InstallerError):
                apply_existing_gromacs(profile(), selected.path)

    def test_windows_auto_uses_host_native_source(self):
        plan = plan_install(profile(os_name="Windows", distribution=None, tools={"wsl": "wsl.exe", "wsl_distribution": "Ubuntu", "docker": "docker.exe"}), Path("runtime"))
        self.assertEqual(plan.mode, "source")
        self.assertFalse(plan.requires_admin)
        self.assertFalse(plan.requires_reboot)
        self.assertTrue(str(plan.gromacs_prefix).endswith("gromacs-windows"))

    def test_windows_auto_does_not_fall_back_to_virtualization(self):
        plan = plan_install(profile(os_name="Windows", distribution=None, tools={"wsl": "wsl.exe", "wsl_distribution": None, "docker": "docker.exe"}), Path("runtime"))
        self.assertEqual(plan.mode, "source")
        self.assertFalse(plan.requires_admin)
        self.assertFalse(plan.requires_reboot)

    def test_linux_recommends_private_micromamba(self):
        plan = plan_install(profile(), Path("runtime"))
        self.assertEqual(plan.mode, "micromamba")
        self.assertFalse(plan.requires_admin)

    def test_safe_tar_and_traversal_rejection(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            good = root / "good.tar.gz"
            data = b"hello"
            with tarfile.open(good, "w:gz") as archive:
                info = tarfile.TarInfo("source/file.txt"); info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
            extracted = safe_extract_tar(good, root / "out")
            self.assertEqual((extracted / "file.txt").read_bytes(), data)
            bad = root / "bad.tar.gz"
            with tarfile.open(bad, "w:gz") as archive:
                info = tarfile.TarInfo("../escape.txt"); info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
            with self.assertRaises(InstallerError):
                safe_extract_tar(bad, root / "bad-out")

    def test_safe_tar_materializes_verified_internal_gromacs_links(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive_path = root / "gromacs-links.tar.gz"
            clang_tidy = b"Checks: '-*'\n"
            boost_header = b"// vendored boost\n"
            with tarfile.open(archive_path, "w:gz") as archive:
                info = tarfile.TarInfo("gromacs-2026.3/src/.clang-tidy.new.code")
                info.size = len(clang_tidy)
                archive.addfile(info, io.BytesIO(clang_tidy))
                info = tarfile.TarInfo("gromacs-2026.3/src/external/boost/version.hpp")
                info.size = len(boost_header)
                archive.addfile(info, io.BytesIO(boost_header))
                link = tarfile.TarInfo("gromacs-2026.3/src/gromacs/options/.clang-tidy")
                link.type = tarfile.SYMTYPE
                link.linkname = "../../.clang-tidy.new.code"
                archive.addfile(link)
                directory_link = tarfile.TarInfo(
                    "gromacs-2026.3/api/legacy/include/external/boost"
                )
                directory_link.type = tarfile.SYMTYPE
                directory_link.linkname = "../../../../src/external/boost"
                archive.addfile(directory_link)

            extracted = safe_extract_tar(archive_path, root / "out")
            copied_tidy = extracted / "src" / "gromacs" / "options" / ".clang-tidy"
            copied_boost = extracted / "api" / "legacy" / "include" / "external" / "boost"
            self.assertEqual(copied_tidy.read_bytes(), clang_tidy)
            self.assertEqual((copied_boost / "version.hpp").read_bytes(), boost_header)
            self.assertFalse(copied_tidy.is_symlink())
            self.assertFalse(copied_boost.is_symlink())

    def test_safe_tar_rejects_escaping_and_chained_links(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            escaping = root / "escaping.tar.gz"
            with tarfile.open(escaping, "w:gz") as archive:
                link = tarfile.TarInfo("source/nested/escape")
                link.type = tarfile.SYMTYPE
                link.linkname = "../../../outside"
                archive.addfile(link)
            with self.assertRaisesRegex(InstallerError, "越过解压目录"):
                safe_extract_tar(escaping, root / "escaping-out")

            chained = root / "chained.tar.gz"
            with tarfile.open(chained, "w:gz") as archive:
                first = tarfile.TarInfo("source/first")
                first.type = tarfile.SYMTYPE
                first.linkname = "target"
                archive.addfile(first)
                second = tarfile.TarInfo("source/second")
                second.type = tarfile.SYMTYPE
                second.linkname = "first"
                archive.addfile(second)
                data = b"target"
                target = tarfile.TarInfo("source/target")
                target.size = len(data)
                archive.addfile(target, io.BytesIO(data))
            with self.assertRaisesRegex(InstallerError, "链接链"):
                safe_extract_tar(chained, root / "chained-out")

            overlapping = root / "overlapping.tar.gz"
            with tarfile.open(overlapping, "w:gz") as archive:
                data = b"nested"
                nested = tarfile.TarInfo("source/output/nested/file.txt")
                nested.size = len(data)
                archive.addfile(nested, io.BytesIO(data))
                link = tarfile.TarInfo("source/output")
                link.type = tarfile.SYMTYPE
                link.linkname = "output/nested"
                archive.addfile(link)
            with self.assertRaisesRegex(InstallerError, "目标与输出目录重叠"):
                safe_extract_tar(overlapping, root / "overlapping-out")

    def test_report_contains_machine_readable_result(self):
        folder = Path(tempfile.mkdtemp(prefix="autogmx-install-report-test-"))
        try:
            paths = write_install_record(
                folder, profile(), InstallPlan("micromamba", "test", str(folder)),
                [CheckResult("gmx", True, "2026.3")],
            )
            self.assertTrue(all(path.is_file() for path in paths))
            payload = json.loads(paths[0].read_text(encoding="utf-8"))
            self.assertTrue(payload["success"])
        finally:
            _remove_report_test_directory(folder)

    def test_report_cleanup_retries_transient_windows_sharing_violation(self):
        locked = PermissionError("report is temporarily locked")
        locked.winerror = 32
        remove = mock.Mock(side_effect=[locked, None])
        with mock.patch.object(shutil, "rmtree", remove), mock.patch.object(time, "sleep") as pause:
            _remove_report_test_directory(Path("unused"), is_windows=True)
        self.assertEqual(remove.call_count, 2)
        pause.assert_called_once_with(0.1)

    def test_report_cleanup_does_not_hide_other_permission_errors(self):
        denied = PermissionError("access denied")
        denied.winerror = 5
        remove = mock.Mock(side_effect=denied)
        with mock.patch.object(shutil, "rmtree", remove), mock.patch.object(time, "sleep") as pause:
            with self.assertRaises(PermissionError) as raised:
                _remove_report_test_directory(Path("unused"), is_windows=True)
        self.assertIs(raised.exception, denied)
        remove.assert_called_once_with(Path("unused"))
        pause.assert_not_called()

    def test_report_cleanup_raises_persistent_windows_sharing_violation(self):
        locked = PermissionError("report stayed locked")
        locked.winerror = 32
        remove = mock.Mock(side_effect=locked)
        with mock.patch.object(shutil, "rmtree", remove), mock.patch.object(time, "sleep") as pause:
            with self.assertRaises(PermissionError) as raised:
                _remove_report_test_directory(
                    Path("unused"), is_windows=True, attempts=3, delay_seconds=0.01,
                )
        self.assertIs(raised.exception, locked)
        self.assertEqual(remove.call_count, 3)
        self.assertEqual(pause.call_count, 2)

    def test_disk_scanner_finds_and_verifies_nested_gromacs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            executable = root / "software" / "gromacs" / "bin" / ("gmx.exe" if __import__("os").name == "nt" else "gmx")
            executable.parent.mkdir(parents=True); executable.write_bytes(b"placeholder")
            verified = InstallationCandidate("gromacs", str(executable), "custom", True, "2026.3", True, "verified")
            with mock.patch("installer.installation_scanner.shutil.which", return_value=None), mock.patch(
                "installer.installation_scanner._verify", return_value=verified
            ):
                report = scan_installations(root / "runtime", roots=[root], max_depth=6, max_directories=100, timeout_seconds=5)
            self.assertEqual(best_gromacs(report).version, "2026.3")
            self.assertFalse(report.truncated)

    def test_disk_scanner_honors_directory_budget(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for index in range(10):
                (root / f"dir-{index}").mkdir()
            with mock.patch("installer.installation_scanner.shutil.which", return_value=None):
                report = scan_installations(root / "runtime", roots=[root], max_depth=2, max_directories=2, timeout_seconds=5)
            self.assertTrue(report.truncated)
            self.assertIn("directory limit", report.stop_reason)


if __name__ == "__main__":
    unittest.main()
