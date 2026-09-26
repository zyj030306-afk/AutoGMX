"""PowerShell 5.1 must receive plan JSON whose syntax survives OEM decoding."""

from __future__ import annotations

import json
from pathlib import Path

import install


ROOT = Path(__file__).resolve().parents[1]


def test_machine_plan_json_is_ascii_only_and_round_trips(monkeypatch, capsys):
    payload = {
        "mode": "wsl",
        "commands": [["wsl", "--status"]],
        "warnings": ["Windows 原生不是 GROMACS 生产运行目标；将在 WSL2 中安装。"],
    }
    monkeypatch.setenv("AUTOGMX_ASCII_JSON", "1")
    install._print_json(payload)
    rendered = capsys.readouterr().out
    assert rendered.isascii()
    assert "\\u" in rendered
    assert json.loads(rendered) == payload


def test_one_step_launcher_requests_ascii_json_only_for_plan_parser():
    script = (ROOT / "Start-AutoGMX.ps1").read_text(encoding="ascii")
    installer = (ROOT / "install.py").read_text(encoding="utf-8")
    assert '$env:AUTOGMX_ASCII_JSON = "1"' in script
    assert "Remove-Item Env:\\AUTOGMX_ASCII_JSON" in script
    assert "[Console]::OutputEncoding = $utf8" in script
    assert "_print_json(install_plan.to_dict(), ascii_only=True)" in installer


def test_normal_first_run_keeps_reference_visual_installer_flow():
    script = (ROOT / "Start-AutoGMX.ps1").read_text(encoding="ascii")
    visual = (ROOT / "visual_installer.py").read_text(encoding="utf-8")
    assert "function Start-AutoGMXVisualInstaller" in script
    assert "if (-not $installed -and -not $InstallOnly)" in script
    assert "Start-AutoGMXVisualInstaller $Python $RuntimePrefix" in script
    assert "-Wait" in script
    assert 'os.environ.get("AUTOGMX_RUNTIME_PREFIX"' in visual
