"""Private environment fingerprint reuse and native GROMACS route tests."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from installer.environment_manager import EnvironmentManager
from installer.models import CommandResult, SystemProfile
from installer.planner import plan_install


class AutoEnvironmentReuseTests(unittest.TestCase):
    def test_second_create_reuses_unchanged_environment_fingerprint(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("environment.yml", "environment-python.yml", "environment-python-win.yml"):
                (root / name).write_text("dependencies:\n  - python=3.12\n", encoding="utf-8")
            (root / "pyproject.toml").write_text('[project]\nname="fixture"\nversion="1"\n', encoding="utf-8")
            package_cache = root / "runtime" / "pkgs"
            with mock.patch.object(EnvironmentManager, "_short_windows_cache", return_value=package_cache):
                manager = EnvironmentManager(root / "runtime", root)
            micromamba = root / "micromamba.exe"
            micromamba.write_bytes(b"fixture")
            creates = 0

            def fake_run(command, **_kwargs):
                nonlocal creates
                text = [str(item) for item in command]
                if "create" in text:
                    creates += 1
                    (manager.env_prefix / "conda-meta").mkdir(parents=True, exist_ok=True)
                    (manager.env_prefix / "python.exe").write_bytes(b"fixture")
                    (manager.env_prefix / "conda-meta" / "history").write_text("created", encoding="utf-8")
                return CommandResult(text, 0, "", "")

            with mock.patch.object(manager, "bootstrap_micromamba", return_value=micromamba), mock.patch(
                "installer.environment_manager.run_command", side_effect=fake_run,
            ), mock.patch.object(manager, "export_lock", return_value=root / "lock.txt"), mock.patch(
                "installer.environment_manager.windows_path_budget", return_value=(True, 0, None),
            ):
                self.assertEqual(manager.create_environment(include_gromacs=False), manager.env_prefix)
                first_record = manager.environment_record_path.read_text(encoding="utf-8")
                self.assertEqual(manager.create_environment(include_gromacs=False), manager.env_prefix)

            self.assertEqual(creates, 1)
            self.assertEqual(manager.environment_record_path.read_text(encoding="utf-8"), first_record)

    def test_windows_auto_reuses_supported_native_gromacs(self) -> None:
        profile = SystemProfile(
            os_name="Windows", os_version="11", architecture="amd64", distribution=None,
            is_wsl=False, cpu_model="test", cpu_cores=8, memory_gib=16,
            disk_free_gib=100, is_admin=False,
            tools={"wsl": "wsl.exe", "wsl_distribution": "Ubuntu-24.04"},
            gromacs_version="2025.1", gromacs_command=r"F:\gromacs\bin\gmx.exe",
        )
        plan = plan_install(profile, Path(r"C:\AutoGMX\runtime"), "auto")
        self.assertEqual(plan.mode, "existing")
        self.assertEqual(plan.gromacs_command, profile.gromacs_command)
        self.assertIn("WSL2", " ".join(plan.warnings))


if __name__ == "__main__":
    unittest.main()
