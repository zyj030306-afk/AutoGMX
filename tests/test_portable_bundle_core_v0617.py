"""Focused tests for the v0.6.17 thin Linux/HPC bundle exporter."""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import yaml

from server.portable_bundle import (
    BundleBlocked,
    _validate_scientific_export,
    build_bundle_scientific_projection,
    default_server_profile,
    export_execution_bundle,
    validate_server_profile,
    verify_bundle_directory,
)


def _project(tmp_path: Path) -> tuple[Path, dict]:
    structure = tmp_path / "蛋白质 (最终).pdb"
    structure.write_text("ATOM      1  N   ALA A   1       0.000   0.000   0.000  1.00  0.00           N  \n", encoding="utf-8")
    config = {
        "project": {
            "name": "portable smoke",
            "input_structure": structure.name,
            "output_directory": "out",
        },
        "components": {
            "selected": ["A"], "proteins": ["A"], "ligands": [],
            "primary_ligand": None, "mode": "protein",
        },
        "forcefield": {"protein": "amber99sb-ildn", "water": "tip3p", "ligand": "gaff2"},
        "environment": {
            "system_type": "protein", "ph": 7.4,
            "salt": {"enabled": True, "component": "NaCl", "amount_mM": 150, "neutralize": True},
            "solution": {"category": "ion", "component": "NaCl", "amount": 0, "unit": "mM", "incorporation": "automatic", "parameterization": "import"},
        },
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(config, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return path, config


def _extract(archive: Path, destination: Path) -> Path:
    with tarfile.open(archive, "r:gz") as handle:
        names = handle.getnames()
        assert names and all(name and not name.startswith("/") and ".." not in Path(name).parts for name in names)
        handle.extractall(destination)
    roots = [item for item in destination.iterdir() if item.is_dir()]
    assert len(roots) == 1
    return roots[0]


def test_export_layout_hashes_lf_modes_and_roundtrip(tmp_path: Path) -> None:
    config_path, _ = _project(tmp_path)
    archive = tmp_path / "portable.tar.gz"
    result = export_execution_bundle(config_path, archive)
    assert result.portability_status == "PASS"
    root = _extract(archive, tmp_path / "extracted")
    assert verify_bundle_directory(root)["status"] == "PASS"
    assert (root / "config/project.yaml").is_file()
    assert (root / "config/server_profile.yaml").is_file()
    assert (root / "inputs/蛋白质_(最终).pdb").is_file()
    for name in ("run.sh", "status.sh", "resume.sh", "server_bootstrap.sh"):
        payload = (root / name).read_bytes()
        assert b"\r" not in payload
        with tarfile.open(archive, "r:gz") as handle:
            info = handle.getmember(f"{root.name}/{name}")
            assert info.mode & stat.S_IXUSR
    project_text = (root / "config/project.yaml").read_text(encoding="utf-8")
    assert "C:\\" not in project_text
    assert "\\\\" not in project_text


def test_export_binds_profile_bootstrap_and_rejects_profile_tamper(tmp_path: Path) -> None:
    config_path, _ = _project(tmp_path)
    profile = default_server_profile()
    profile["bootstrap"]["steps"] = [
        {"type": "command", "value": "export PATH=/site/bin:$PATH"},
    ]
    archive = tmp_path / "bound.tar.gz"
    result = export_execution_bundle(config_path, archive, profile)
    root = _extract(archive, tmp_path / "bound-extract")
    manifest = result.manifest
    profile_path = root / "config/server_profile.yaml"
    bootstrap_path = root / "server_bootstrap.sh"
    assert hashlib.sha256(profile_path.read_bytes()).hexdigest() == manifest["deployment_profile_file_sha256"]
    assert hashlib.sha256(bootstrap_path.read_bytes()).hexdigest() == manifest["bootstrap_script_sha256"]
    verifier_path = root / "launcher/bundle_verify.py"
    assert hashlib.sha256(verifier_path.read_bytes()).hexdigest() == manifest["bundle_verifier_sha256"]
    assert manifest["bootstrap_digest"] in bootstrap_path.read_text(encoding="utf-8")
    runner_text = (root / "launcher/bundle_runner.py").read_text(encoding="utf-8")
    assert "__AUTOGMX_PROFILE_SHA256__" not in runner_text
    assert manifest["deployment_profile_file_sha256"] in runner_text
    assert manifest["bootstrap_script_sha256"] in runner_text
    assert manifest["bootstrap_digest"] in runner_text
    assert manifest["bundle_verifier_sha256"] in runner_text
    assert "__AUTOGMX_MANIFEST_SHA256__" not in runner_text
    for name in ("run.sh", "status.sh", "resume.sh", "cancel.sh"):
        launcher = (root / name).read_text(encoding="utf-8")
        assert "__AUTOGMX_PROFILE_SHA256__" not in launcher
        assert "__AUTOGMX_BOOTSTRAP_SHA256__" not in launcher
        assert manifest["deployment_profile_file_sha256"] in launcher
        assert manifest["bootstrap_script_sha256"] in launcher
        assert manifest["bundle_verifier_sha256"] in launcher
        assert "__AUTOGMX_MANIFEST_SHA256__" not in launcher
        assert launcher.index('autogmx_confined_file "launcher/bundle_verify.py"') < launcher.index(
            'source "$AUTOGMX_BOOTSTRAP_PATH"'
        )
    text = profile_path.read_text(encoding="utf-8")
    profile_path.write_text(text.replace("/site/bin", "/tampered/bin"), encoding="utf-8", newline="\n")
    with pytest.raises(Exception, match="SHA256"):
        verify_bundle_directory(root)


def test_direct_runner_requires_completed_bootstrap_handoff_only_when_needed(tmp_path: Path) -> None:
    config_path, _ = _project(tmp_path)
    profile = default_server_profile()
    profile["bootstrap"]["steps"] = [
        {"type": "command", "value": "export PATH=/site/bin:$PATH"},
    ]
    result = export_execution_bundle(config_path, tmp_path / "handoff.tar.gz", profile)
    root = _extract(result.archive_path, tmp_path / "handoff-extract")
    runner_path = root / "launcher/bundle_runner.py"
    clean_env = dict(os.environ)
    clean_env.pop("AUTOGMX_BOOTSTRAP_HANDOFF", None)
    blocked = subprocess.run(
        [sys.executable, str(runner_path), "run"], cwd=root, env=clean_env,
        text=True, capture_output=True, timeout=30, check=False,
    )
    assert blocked.returncode == 2
    assert "completed trusted launcher bootstrap handoff" in blocked.stderr
    for operation in ("check", "dry-run"):
        read_only = subprocess.run(
            [sys.executable, str(runner_path), operation], cwd=root, env=clean_env,
            text=True, capture_output=True, timeout=30, check=False,
        )
        assert "bootstrap handoff" not in read_only.stderr

    empty_result = export_execution_bundle(config_path, tmp_path / "no-bootstrap.tar.gz")
    empty_root = _extract(empty_result.archive_path, tmp_path / "no-bootstrap-extract")
    compatible = subprocess.run(
        [sys.executable, str(empty_root / "launcher/bundle_runner.py"), "run"],
        cwd=empty_root, env=clean_env, text=True, capture_output=True,
        timeout=30, check=False,
    )
    assert "bootstrap handoff" not in compatible.stderr


def test_duplicate_basenames_are_collision_safe(tmp_path: Path) -> None:
    config_path, config = _project(tmp_path)
    first = tmp_path / "a" / "system.pdb"
    second = tmp_path / "b" / "system.pdb"
    first.parent.mkdir(); second.parent.mkdir()
    first.write_text("first\n", encoding="utf-8")
    second.write_text("second\n", encoding="utf-8")
    config["project"]["index_file"] = str(first)
    config["project"]["topology_file"] = str(second)
    config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    result = export_execution_bundle(config_path, tmp_path / "duplicates.tar.gz")
    targets = [item["bundle_path"] for item in result.files_collected]
    assert len(targets) == len(set(targets))
    assert sum("system" in item for item in targets) >= 2


def test_missing_input_and_existing_archive_fail_closed(tmp_path: Path) -> None:
    config_path, config = _project(tmp_path)
    config["project"]["input_structure"] = "missing.pdb"
    config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    with pytest.raises(BundleBlocked):
        export_execution_bundle(config_path, tmp_path / "missing.tar.gz")
    good_root = tmp_path / "good"
    good_root.mkdir()
    good_path, _ = _project(good_root)
    archive = tmp_path / "existing.tar.gz"
    archive.write_bytes(b"already there")
    with pytest.raises(BundleBlocked):
        export_execution_bundle(good_path, archive)


def test_profile_rejects_secrets_scientific_overrides_and_windows_paths() -> None:
    profile = default_server_profile()
    profile["password"] = "not allowed"
    profile["forcefield"] = "amber14sb"
    profile["python"]["executable"] = r"C:\Python\python.exe"
    diagnostics = validate_server_profile(profile)
    codes = {item.code for item in diagnostics}
    assert {"SERVER_PROFILE_SECRET", "SERVER_PROFILE_SCIENCE_OVERRIDE", "SERVER_PROFILE_WINDOWS_PATH"} <= codes


def test_tamper_and_root_prefix_bypass_are_rejected(tmp_path: Path) -> None:
    config_path, _ = _project(tmp_path)
    archive = tmp_path / "tamper.tar.gz"
    export_execution_bundle(config_path, archive)
    root = _extract(archive, tmp_path / "extract")
    input_path = next((root / "inputs").iterdir())
    input_path.write_text(input_path.read_text(encoding="utf-8") + "tampered\n", encoding="utf-8")
    with pytest.raises(Exception, match="SHA256"):
        verify_bundle_directory(root)
    outside = root.parent / (root.name + "2")
    outside.mkdir()
    target = outside / "escape"
    target.write_text("escape", encoding="utf-8")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    (root / "SHA256SUMS").write_text(f"{digest}  ../{outside.name}/escape\n", encoding="utf-8")
    with pytest.raises(Exception, match="SHA256"):
        verify_bundle_directory(root)


def test_p450_projection_keeps_coordination_not_covalent() -> None:
    config = {
        "project": {"name": "cyp153a33", "input_structure": "ignored.pdb"},
        "heme": {
            "enabled": True,
            "centers": {
                "HEM1": {
                    "heme_type": "b", "oxidation_state": "+3", "spin_state": "high",
                    "multiplicity": 6, "coordination_number": 5,
                    "axial_ligands": ["A:CYS418:SG"], "route": "mcpb",
                    "coordination_links": [{"metal": "B:HEM1:FE", "ligand": "A:CYS418:SG", "is_metal_coordination": True, "is_covalent_crosslink": False}],
                    "covalent_crosslinks": [],
                },
            },
        },
    }
    projection = build_bundle_scientific_projection(config, {})
    center = projection["heme"]["centers"]["HEM1"]
    assert center["heme_type"] == "b"
    assert center["coordination_links"][0]["is_metal_coordination"] is True
    assert center["coordination_links"][0]["is_covalent_crosslink"] is False
    assert center["covalent_crosslinks"] == []


def test_mcpb_forcefield_identity_uses_existing_route_and_blocks_mismatch() -> None:
    base = {
        "project": {"name": "heme"},
        "forcefield": {"protein": "amber14sb"},
        "heme": {"enabled": True, "centers": {
            "h1": {
                "component_id": "h1", "route": "mcpb", "heme_type": "b",
                "oxidation_state": "+3", "spin_state": "high", "coordination_number": 5,
                "state_confirmed": True, "axial_ligands_confirmed": True,
            },
        }},
    }
    assert not any(item.code == "FORCE_FIELD_IDENTITY_MISMATCH" for item in _validate_scientific_export(base))
    base["forcefield"]["protein"] = "amber99sb-ildn"
    assert any(item.code == "FORCE_FIELD_IDENTITY_MISMATCH" for item in _validate_scientific_export(base))
