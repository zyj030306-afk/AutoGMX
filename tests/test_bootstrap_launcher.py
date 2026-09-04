from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import exe_bootstrap
import launcher


class BootstrapLocationTests(unittest.TestCase):
    def test_selected_application_root_is_persisted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            preference = root / "settings" / "location.json"
            selected = root / "chosen" / "AutoGMX"
            with mock.patch.dict(
                "os.environ",
                {"AUTOGMX_LOCATION_FILE": str(preference)},
                clear=False,
            ):
                exe_bootstrap._save_application_root(selected)
                self.assertEqual(exe_bootstrap._load_saved_application_root(), selected.resolve())
            payload = json.loads(preference.read_text(encoding="utf-8"))
            self.assertEqual(payload["application_root"], str(selected.resolve()))

    def test_explicit_application_root_has_priority(self):
        with tempfile.TemporaryDirectory() as folder:
            selected = Path(folder) / "explicit"
            with mock.patch.dict("os.environ", {"AUTOGMX_APP_ROOT": str(selected)}, clear=False):
                self.assertEqual(exe_bootstrap._application_root(), selected.resolve())


class LauncherTests(unittest.TestCase):
    def test_private_environment_removes_conflicting_python_and_qt_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            environment = Path(folder) / "env"
            platforms = environment / "Lib" / "site-packages" / "PySide6" / "plugins" / "platforms"
            (environment / "Library" / "bin").mkdir(parents=True)
            platforms.mkdir(parents=True)
            result = launcher._private_environment({
                "PATH": "system-path",
                "PYTHONHOME": "C:/wrong-python",
                "PYTHONPATH": "C:/wrong-modules",
                "QT_PLUGIN_PATH": "C:/wrong-qt/plugins",
                "QT_QPA_PLATFORM_PLUGIN_PATH": "C:/wrong-qt/platforms",
            }, environment, None)
        self.assertNotIn("PYTHONHOME", result)
        self.assertNotIn("PYTHONPATH", result)
        self.assertEqual(result["QT_QPA_PLATFORM_PLUGIN_PATH"], str(platforms))
        self.assertIn(str(environment / "Library" / "bin"), result["PATH"])
        self.assertEqual(result["PYTHONNOUSERSITE"], "1")

    def test_wslg_prefers_xcb_when_wayland_plugin_is_unavailable(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch(
            "launcher.platform.system", return_value="Linux",
        ), mock.patch(
            "launcher.platform.release", return_value="5.15.153.1-microsoft-standard-WSL2",
        ):
            result = launcher._private_environment({
                "PATH": "/usr/bin",
                "DISPLAY": ":0",
                "WAYLAND_DISPLAY": "wayland-0",
                "QT_QPA_PLATFORM": "wayland",
            }, Path(folder) / "env", None)
        self.assertEqual(result["QT_QPA_PLATFORM"], "xcb")
        self.assertEqual(result["QT_X11_NO_MITSHM"], "1")

    def test_windows_launch_uses_micromamba_run(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = root / "runtime"
            environment = runtime / "envs" / "autogmx"
            micromamba = runtime / "bin" / "micromamba.exe"
            gmx = root / "gromacs" / "bin" / "gmx.exe"
            for path in (environment / "Library" / "bin", micromamba.parent, gmx.parent):
                path.mkdir(parents=True, exist_ok=True)
            micromamba.write_bytes(b"executable")
            gmx.write_bytes(b"executable")
            install_dir = runtime / "install"
            install_dir.mkdir(parents=True)
            (install_dir / "installation.json").write_text(json.dumps({
                "mode": "existing",
                "installed_system": "Windows",
                "environment_prefix": str(environment),
                "micromamba": str(micromamba),
                "gromacs_command": str(gmx),
            }), encoding="utf-8")
            completed = mock.Mock(returncode=0)
            with mock.patch.object(launcher, "ROOT", root), mock.patch.object(
                launcher, "RUNTIME_PREFIX", runtime
            ), mock.patch("launcher.platform.system", return_value="Windows"), mock.patch(
                "launcher.subprocess.run", return_value=completed
            ) as run:
                self.assertEqual(launcher.main(["gui", "--new-project"]), 0)
            command = run.call_args.args[0]
            self.assertEqual(command[:5], [str(micromamba), "run", "-p", str(environment), "python"])
            self.assertEqual(command[-2:], ["gui", "--new-project"])
            child_path = run.call_args.kwargs["env"]["PATH"]
            self.assertIn(str(environment / "Library" / "bin"), child_path)
            self.assertIn(str(gmx.parent), child_path)


if __name__ == "__main__":
    unittest.main()
