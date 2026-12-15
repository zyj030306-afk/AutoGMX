"""Focused Portable HPC v3 Task 7 integrity and profile regressions."""

from __future__ import annotations

import json
import tarfile
from pathlib import Path

import pytest
import yaml

from server.portable_bundle import (
    BundleError,
    build_bundle_scientific_projection,
    build_execution_plan,
    build_job_spec,
    canonical_server_profile,
    default_server_profile,
    export_execution_bundle,
    prepare_execution_override,
    verify_bundle_directory,
)


def _base_config(root: Path) -> tuple[Path, dict]:
    structure = root / "protein.pdb"
    structure.write_text(
        "ATOM      1  N   ALA A   1       0.000   0.000   0.000  1.00  0.00           N  \n",
        encoding="utf-8",
    )
    config = {
        "project": {"name": "task7", "input_structure": str(structure)},
        "components": {
            "selected": ["A"], "proteins": ["A"], "ligands": [],
            "primary_ligand": None, "mode": "protein",
        },
        "forcefield": {"protein": "amber14sb", "water": "tip3p", "ligand": "gaff2"},
        "environment": {
            "system_type": "protein", "ph": 7.0,
            "salt": {"enabled": False, "component": "NaCl", "amount_mM": 0, "neutralize": True},
            "solution": {
                "category": "ion", "component": "NaCl", "amount": 0,
                "unit": "mM", "incorporation": "automatic", "parameterization": "import",
            },
        },
        "simulation": {"replicas": 1, "production_time_ns": 1},
    }
    path = root / "project.yaml"
    path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    return path, config


def _extract(archive: Path, destination: Path) -> Path:
    with tarfile.open(archive, "r:gz") as handle:
        handle.extractall(destination)
    return next(item for item in destination.iterdir() if item.is_dir())


def test_scientific_and_deployment_integrity_domains_are_independent(tmp_path: Path) -> None:
    config_path, _ = _base_config(tmp_path)
    first_profile = default_server_profile()
    second_profile = default_server_profile()
    second_profile["resources"].update({"account": "science", "qos": "normal", "walltime": "02:00:00"})
    first = export_execution_bundle(config_path, tmp_path / "first.tar.gz", first_profile)
    second = export_execution_bundle(config_path, tmp_path / "second.tar.gz", second_profile)

    assert first.manifest["scientific_projection_digest"] == second.manifest["scientific_projection_digest"]
    assert first.manifest["deployment_profile_digest"] != second.manifest["deployment_profile_digest"]
    assert first.manifest["integrity_domains"] == {
        "scientific_payload": "immutable",
        "launcher": "immutable",
        "deployment_profile": "immutable_reexport_required",
        "execution_override": "recorded_in_reports",
    }
    root = _extract(first.archive_path, tmp_path / "first-extracted")
    (root / "run.sh").write_text("tampered\n", encoding="utf-8")
    with pytest.raises(BundleError, match="SHA256"):
        verify_bundle_directory(root)


def test_deployment_override_is_provenance_only_and_rejects_science() -> None:
    event = prepare_execution_override(
        execution_instance_id="run-7", previous_profile_digest="a" * 64,
        current_profile_digest="b" * 64, changed_fields=["resources.account"],
        previous_values={"resources.account": "old"},
        current_values={"resources.account": "new"},
        recorded_at="2026-09-22T00:00:00+00:00",
    )
    assert event["changed_fields"] == ["resources.account"]
    with pytest.raises(BundleError, match="cannot change scientific field"):
        prepare_execution_override(
            execution_instance_id="run-7", previous_profile_digest="a" * 64,
            current_profile_digest="b" * 64, changed_fields=["forcefield.protein"],
        )
    runner = (Path(__file__).parents[1] / "server/bundle_templates/bundle_runner.py").read_text(encoding="utf-8")
    start = runner.index('if override_inputs is not None:', runner.index('state="SUBMITTING"'))
    assert start < runner.index("result = backend.submit(spec)", start)


def test_list_nested_directory_digests_are_path_free_and_deterministic(tmp_path: Path) -> None:
    results = []
    for name in ("host-a", "host-b"):
        root = tmp_path / name
        root.mkdir()
        config_path, config = _base_config(root)
        first = root / "one" / "shared.itp"
        second = root / "two" / "shared.itp"
        first.parent.mkdir(); second.parent.mkdir()
        first.write_text("first\n", encoding="utf-8")
        second.write_text("second\n", encoding="utf-8")
        directory = root / "parameter-tree"
        (directory / "nested").mkdir(parents=True)
        (directory / "root.dat").write_text("root\n", encoding="utf-8")
        (directory / "nested" / "child.dat").write_text("child\n", encoding="utf-8")
        config["qm"] = {
            "nested": {"parameter_files": [str(first), str(second)]},
            "template_directory": str(directory),
        }
        config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        result = export_execution_bundle(config_path, tmp_path / f"{name}.tar.gz")
        projection_text = json.dumps(result.manifest["scientific_projection"], sort_keys=True)
        assert str(root) not in projection_text
        assert "inputs/" not in projection_text
        assert all("sha256" in item for item in result.manifest["scientific_projection"]["qm"]["nested"]["parameter_files"])
        targets = [row["bundle_path"] for row in result.files_collected]
        assert len(targets) == len(set(targets))
        assert len([target for target in targets if "shared" in target]) == 2
        results.append(result.manifest["scientific_projection_digest"])
    assert results[0] == results[1]


def test_directory_member_tampering_is_detected(tmp_path: Path) -> None:
    config_path, config = _base_config(tmp_path)
    directory = tmp_path / "parameters"
    directory.mkdir()
    (directory / "heme.dat").write_text("heme\n", encoding="utf-8")
    config["qm"] = {"template_directory": str(directory)}
    config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    result = export_execution_bundle(config_path, tmp_path / "directory.tar.gz")
    root = _extract(result.archive_path, tmp_path / "directory-extracted")
    (root / "inputs" / "parameters" / "heme.dat").write_text("tampered\n", encoding="utf-8")
    with pytest.raises(BundleError, match="SHA256"):
        verify_bundle_directory(root)


def test_gui_profile_roundtrip_and_canonical_legacy_migration(
    tmp_path: Path, keep_qapplication_alive,
) -> None:
    pytest.importorskip("PySide6")
    from app.gui.linux_export_dialog import LinuxExportDialog
    from app.gui.safe_inputs import WheelSafeComboBox, WheelSafeSpinBox

    config_path, config = _base_config(tmp_path)
    dialog = LinuxExportDialog(config_path)
    assert isinstance(dialog.scheduler, WheelSafeComboBox)
    assert isinstance(dialog.gpu_style, WheelSafeComboBox)
    for name in ("nodes", "mpi_ranks", "openmp_threads", "gpu_count"):
        assert isinstance(getattr(dialog, name), WheelSafeSpinBox)
    profile = default_server_profile()
    profile["scheduler"] = "slurm"
    profile["resources"].update({
        "account": "acct", "qos": "priority", "constraint": "a100",
        "memory": "48G", "walltime": "1-02:03:04", "gpu_count": 2,
        "gpu_resource_style": "custom",
    })
    dialog._load_profile_values(profile)
    rebuilt = dialog._build_profile()
    for key in ("account", "qos", "constraint", "memory", "walltime", "gpu_count", "gpu_resource_style"):
        assert rebuilt["resources"][key] == profile["resources"][key]

    legacy = {
        "schema_version": 1,
        "environment_scripts": ["/site/amber.sh"],
        "modules": ["gcc/13", "gromacs/2025"],
        "bootstrap_commands": ["export PATH=/site/bin:$PATH"],
    }
    expected = canonical_server_profile(legacy)["bootstrap"]["steps"]
    dialog._load_profile_values(legacy)
    assert dialog._build_profile()["bootstrap"]["steps"] == expected
    projection = build_bundle_scientific_projection(config, {"project.input_structure": "a" * 64})
    assert not any(value in json.dumps(projection) for value in ("acct", "priority", "a100", "48G"))
    dialog.close()


def test_p450_heme_mcpb_identity_survives_export_and_worker_link(tmp_path: Path) -> None:
    config_path, config = _base_config(tmp_path)
    config["p450"] = {
        "mechanistic_class": "MONOOXYGENASE",
        "catalytic_state": "RESTING_FERRIC",
        "redox": {"electron_donor": {"kind": "FERREDOXIN", "confirmed": True}},
    }
    config["heme"] = {"enabled": True, "centers": {"HEM1": {
        "component_id": "HEM1", "route": "mcpb", "heme_type": "b",
        "oxidation_state": "+3", "spin_state": "high", "multiplicity": 6,
        "coordination_number": 5, "axial_ligands": ["A:CYS418:SG"],
        "coordination_links": [{
            "metal": "B:HEM1:FE", "ligand": "A:CYS418:SG",
            "is_metal_coordination": True, "is_covalent_crosslink": False,
        }],
        "state_confirmed": True, "axial_ligands_confirmed": True,
        "mcpb": {"force_field": "ff14SB", "method": "B3LYP", "basis": "6-31G*"},
    }}}
    config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    result = export_execution_bundle(config_path, tmp_path / "p450.tar.gz")
    projection = result.manifest["scientific_projection"]
    assert projection["p450"] == config["p450"]
    assert projection["heme"]["centers"]["HEM1"]["mcpb"]["force_field"] == "ff14SB"
    assert projection["heme"]["centers"]["HEM1"]["mcpb"]["basis"] == "6-31G*"
    root = _extract(result.archive_path, tmp_path / "p450-extracted")
    loaded = yaml.safe_load((root / "config/project.yaml").read_text(encoding="utf-8"))
    assert loaded["p450"] == config["p450"]
    assert loaded["heme"]["centers"]["HEM1"]["coordination_links"][0]["is_covalent_crosslink"] is False
    profile = canonical_server_profile(result.manifest["deployment_profile"])
    plan = build_execution_plan(loaded, profile, execution_instance_id="p450-run")
    spec = build_job_spec(loaded, profile, plan, bundle_root=root)
    assert {"mcpb_route", "ambertools", "heme_coordination_v0617"} <= set(plan.required_capabilities)
    assert spec.project_config == str(root / "config" / "project.yaml")
    assert spec.command[spec.command.index("--config") + 1] == spec.project_config
