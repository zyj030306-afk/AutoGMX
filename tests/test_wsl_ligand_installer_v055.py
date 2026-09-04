"""Resumable WSL ligand-environment installer regression tests."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from installer.common import InstallerError
from installer.models import CommandResult
from installer.wsl_ligand_installer import (
    REQUIRED_TOOLS,
    ensure_wsl_ligand_environment,
    recent_wsl_ligand_environment,
)
from installer.wsl_support import WslSelection


def _result(command, code=0, stdout="", stderr="") -> CommandResult:
    return CommandResult([str(item) for item in command], code, stdout, stderr)


def _ready_output() -> str:
    rows = [f"AUTOGMX_TOOL:{name}=/opt/autogmx/bin/{name}" for name in REQUIRED_TOOLS]
    return "\n".join([*rows, "AUTOGMX_LIGAND_READY", ""])


def _home_output(root_state: str = "complete") -> str:
    return "\n".join([
        "AUTOGMX_UID=1000",
        "AUTOGMX_USER=tester",
        "AUTOGMX_PASSWD_HOME=/home/tester",
        "AUTOGMX_ENV_HOME=/home/tester",
        "AUTOGMX_HOME_SOURCE=passwd",
        "AUTOGMX_RESOLVED_HOME=/home/tester",
        "AUTOGMX_HOME_WRITABLE=1",
        "AUTOGMX_FREE_KIB=8388608",
        f"AUTOGMX_ROOT_STATE={root_state}",
        "",
    ])


class _Downloader:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.calls: list[tuple[str, str, str]] = []

    def download(self, url: str, filename: str, expected: str) -> Path:
        self.calls.append((url, filename, expected))
        path = self.root / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("verified fixture", encoding="ascii")
        return path


class WslLigandInstallerTests(unittest.TestCase):
    def test_public_recent_record_returns_only_unexpired_pass(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            prefix = Path(folder) / "runtime"
            record = prefix / "install" / "wsl-ligand-environment.json"
            record.parent.mkdir(parents=True)

            def write(status: str, checked: datetime) -> None:
                record.write_text(json.dumps({
                    "status": status,
                    "detail": status,
                    "checked_utc": checked.isoformat(),
                    "distribution": "Ubuntu",
                    "tools": {name: f"/bin/{name}" for name in REQUIRED_TOOLS},
                }), encoding="utf-8")

            write("PASS", datetime.now(timezone.utc))
            current = recent_wsl_ligand_environment(prefix)
            self.assertIsNotNone(current)
            self.assertTrue(current.reused)

            incomplete = json.loads(record.read_text(encoding="utf-8"))
            incomplete["tools"] = {}
            record.write_text(json.dumps(incomplete), encoding="utf-8")
            self.assertIsNone(recent_wsl_ligand_environment(prefix))

            write("PASS", datetime.now(timezone.utc) - timedelta(hours=25))
            self.assertIsNone(recent_wsl_ligand_environment(prefix))

            write("FAIL", datetime.now(timezone.utc))
            self.assertIsNone(recent_wsl_ligand_environment(prefix))

    def test_recent_pass_cache_calls_no_external_probe(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            record = root / "runtime" / "install" / "wsl-ligand-environment.json"
            record.parent.mkdir(parents=True)
            record.write_text(json.dumps({
                "status": "PASS",
                "detail": "ready",
                "checked_utc": datetime.now(timezone.utc).isoformat(),
                "distribution": "Ubuntu-24.04",
                "tools": {name: f"/bin/{name}" for name in REQUIRED_TOOLS},
            }), encoding="utf-8")

            def forbidden(*_args, **_kwargs):
                raise AssertionError("cached PASS must not call selectors, probes, or installers")

            result = ensure_wsl_ligand_environment(
                root / "runtime", root, windows=True, selector=forbidden,
                runner=forbidden, wsl_executable="wsl.exe",
            )
            self.assertTrue(result.ok and result.reused)
            self.assertIn("24", result.detail)

    def test_existing_complete_environment_is_reused_without_install(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            selection = WslSelection("Ubuntu-24.04", "/mnt/c/project", 2)
            commands: list[list[str]] = []

            def runner(command, **_kwargs):
                commands.append([str(item) for item in command])
                if "AUTOGMX_ROOT_STATE" in str(command[-1]):
                    return _result(command, stdout=_home_output())
                return _result(command, stdout=_ready_output())

            result = ensure_wsl_ligand_environment(
                root / "runtime", root, windows=True, wsl_executable="wsl.exe",
                selector=lambda *_a, **_k: (selection, [], []), runner=runner,
            )
            self.assertTrue(result.ok and result.reused)
            self.assertEqual(len(commands), 2)
            self.assertEqual(commands[1][3:6], ["--exec", "bash", "-lc"])
            self.assertIn("AUTOGMX_LIGAND_READY", commands[1][-1])

    def test_missing_tools_select_fixed_arch_asset_install_and_reprobe(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            selection = WslSelection("Ubuntu-24.04", "/mnt/c/project", 2)
            downloader = _Downloader(root / "downloads")
            probes = 0
            commands: list[list[str]] = []

            def runner(command, **_kwargs):
                nonlocal probes
                command = [str(item) for item in command]
                commands.append(command)
                payload = command[-1]
                if "AUTOGMX_ROOT_STATE" in payload:
                    return _result(command, stdout=_home_output("missing"))
                if "AUTOGMX_LIGAND_READY" in payload:
                    probes += 1
                    return _result(command, code=1, stderr="missing") if probes == 1 else _result(
                        command, stdout=_ready_output()
                    )
                if command[-2:] == ["uname", "-m"]:
                    return _result(command, stdout="x86_64\n")
                if "wslpath" in command:
                    return _result(command, stdout="/mnt/c/cache/Miniforge.sh\n")
                if "AUTOGMX_INSTALLER_PATH_OK" in payload:
                    return _result(
                        command,
                        stdout="AUTOGMX_INSTALLER_PATH_OK=/mnt/c/cache/Miniforge.sh\n",
                    )
                return _result(command)

            result = ensure_wsl_ligand_environment(
                root / "runtime", root, windows=True, wsl_executable="wsl.exe",
                selector=lambda *_a, **_k: (selection, [], []), runner=runner,
                downloader=downloader,
            )
            self.assertTrue(result.ok and not result.reused)
            self.assertEqual(probes, 2)
            self.assertEqual(len(downloader.calls), 1)
            _url, filename, digest = downloader.calls[0]
            self.assertEqual(filename, "Miniforge3-26.3.2-3-Linux-x86_64.sh")
            self.assertEqual(
                digest,
                "848194851a98903134187fbb4ab50efe87b003e0c0f808f97644b7524a62bf2c",
            )
            self.assertTrue(any("conda create -n autogmx-ligand" in item[-1] for item in commands))
            selected = [
                item for item in commands
                if item[:3] == ["wsl.exe", "-d", "Ubuntu-24.04"]
            ]
            self.assertTrue(selected)
            self.assertTrue(all(item[3] == "--exec" for item in selected))

    def test_no_distribution_records_pending_reboot(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            commands: list[list[str]] = []

            def runner(command, **_kwargs):
                commands.append([str(item) for item in command])
                return _result(command)

            result = ensure_wsl_ligand_environment(
                root / "runtime", root, windows=True, wsl_executable="wsl.exe",
                selector=lambda *_a, **_k: (None, [], []), runner=runner,
                allow_wsl_install=True,
            )
            self.assertEqual(result.status, "PENDING_REBOOT")
            self.assertEqual(commands[0][1:4], ["--install", "-d", "Ubuntu"])
            payload = json.loads(Path(result.record_path).read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "PENDING_REBOOT")

    def test_failure_writes_latest_and_jsonl_history(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            selection = WslSelection("Ubuntu-24.04", "/mnt/c/project", 2)

            def runner(command, **_kwargs):
                if "AUTOGMX_ROOT_STATE" in str(command[-1]):
                    return _result(command, stdout=_home_output())
                if "AUTOGMX_LIGAND_READY" in str(command[-1]):
                    return _result(command, code=1, stderr="missing")
                if list(map(str, command))[-2:] == ["uname", "-m"]:
                    raise InstallerError("uname failed")
                return _result(command)

            with self.assertRaisesRegex(InstallerError, "uname failed"):
                ensure_wsl_ligand_environment(
                    root / "runtime", root, windows=True, wsl_executable="wsl.exe",
                    selector=lambda *_a, **_k: (selection, [], []), runner=runner,
                )
            latest = root / "runtime" / "install" / "wsl-ligand-environment.json"
            history = root / "runtime" / "install" / "wsl-ligand-environment-history.jsonl"
            self.assertEqual(json.loads(latest.read_text(encoding="utf-8"))["status"], "FAIL")
            rows = [json.loads(line) for line in history.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(rows[-1]["status"], "FAIL")
            self.assertIn("uname failed", rows[-1]["detail"])


if __name__ == "__main__":
    unittest.main()
