from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server"


def test_required_server_files_exist() -> None:
    required = (
        "install_server.sh",
        "autogmx-server",
        "doctor.sh",
        "run_autogmx.sh",
        "slurm/autogmx.slurm",
        "examples/server_config.yaml",
        "README.md",
        "requirements-server.txt",
    )
    assert all((SERVER / name).is_file() for name in required)


def test_server_scripts_have_safe_shell_headers_and_no_windows_paths() -> None:
    scripts = (
        SERVER / "install_server.sh",
        SERVER / "autogmx-server",
        SERVER / "doctor.sh",
        SERVER / "run_autogmx.sh",
        SERVER / "slurm" / "autogmx.slurm",
    )
    for path in scripts:
        text = path.read_text(encoding="utf-8")
        assert text.startswith("#!/usr/bin/env bash")
        assert "set -Eeuo pipefail" in text
        assert "F:\\" not in text
        assert "C:\\Users\\" not in text


def test_server_wrapper_exposes_md_workflow() -> None:
    text = (SERVER / "autogmx-server").read_text(encoding="utf-8")
    assert "md_workflow.py" in text
    assert 'exec "$PYTHON"' in text


def test_doctor_reads_installed_environment_and_runner_accepts_project() -> None:
    doctor = (SERVER / "doctor.sh").read_text(encoding="utf-8")
    runner = (SERVER / "run_autogmx.sh").read_text(encoding="utf-8")
    assert "../etc/autogmx-server.env" in doctor
    assert 'source "$SCRIPT_DIR/../etc/autogmx-server.env"' in doctor
    assert "--project)" in runner
    assert 'ARGS+=("--config" "$PROJECT_PATH")' in runner


def test_server_example_has_no_bulk_salt_and_keeps_neutralization() -> None:
    text = (SERVER / "examples" / "server_config.yaml").read_text(encoding="utf-8")
    assert "enabled: false" in text
    assert "amount_mM: 0" in text
    assert "neutralize: true" in text
