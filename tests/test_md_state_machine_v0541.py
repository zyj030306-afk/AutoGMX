"""State-machine migration and blocking-regression tests for v0.5.41."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from pathlib import Path

import md_workflow
import pytest
import workflow.state_machine.store as state_store_module
from analysis import pipeline as analysis_pipeline
from workflow import pipeline, simulation
from workflow.checkpoint import CheckpointStore
from workflow.config import default_config_path, load_yaml
from workflow.errors import ValidationError
from workflow.mdp import render_mdp, write_mdp_set
from workflow.runner import CommandRunner
from workflow.stage_status import settle_active_stages, update_stage_status
from workflow.state_machine import (
    ExecutionResult, NodeDefinition, NodeStatus, WorkflowDefinition,
    WorkflowEngine, WorkflowStore,
)
from workflow.state_machine.artifacts import ArtifactManifest
from workflow.state_machine.fingerprint import desired_node_fingerprints
from workflow.state_machine.schema import WorkflowSchemaError
from workflow.state_machine.store import WorkflowStateError
from workflow.state_machine.capabilities import GromacsCapabilities
from workflow.state_machine.compiler import (
    compile_workflow_definition, materialize_workflow,
)
from workflow.workflow_templates import (
    apply_workflow_template, available_workflow_templates,
)
from workflow.system_builder import planned_bulk_ion_counts
from workflow.topology import enable_variable_position_restraints


def _protein_pdb(path: Path) -> None:
    path.write_text(
        "ATOM      1  N   ALA A   1       0.000   0.000   0.000  1.00  0.00           N  \n"
        "ATOM      2  CA  ALA A   1       1.450   0.000   0.000  1.00  0.00           C  \n"
        "ATOM      3  C   ALA A   1       2.100   1.300   0.000  1.00  0.00           C  \n"
        "ATOM      4  O   ALA A   1       1.600   2.400   0.000  1.00  0.00           O  \n"
        "END\n",
        encoding="utf-8",
    )


def test_real_uncached_validation_uses_environment_config_for_system_type(
    tmp_path: Path, monkeypatch,
) -> None:
    source = tmp_path / "protein.pdb"
    _protein_pdb(source)
    root = tmp_path / "project"
    config = load_yaml(default_config_path())
    config["project"]["input_structure"] = str(source)
    config["project"]["output_directory"] = str(root)
    config["components"].update({
        "selected": ["component_1"],
        "proteins": ["component_1"],
        "ligands": [],
        "primary_ligand": None,
    })
    config["environment"]["system_type"] = "protein-only"
    pipeline.initialize_directories(root)
    runner = CommandRunner(root / "logs", dry_run=True)
    checkpoints = CheckpointStore(root, config)
    environment = {"gromacs_executable": None, "optional_tools": {}}
    monkeypatch.setattr(
        pipeline, "create_runtime",
        lambda _config, require_gmx=True: (root, runner, checkpoints, environment),
    )

    result = pipeline._validate_project_uncached(config, require_gmx=False)

    assert result["root"] == str(root)
    assert result["box_comparison"]["system_type"] == "protein-only"
    assert result["md_execution_plan"]["replicas"] == 3


def test_generated_mdp_has_no_duplicate_assignment_keys() -> None:
    config = load_yaml(default_config_path())
    for stage in ("ions", "em", "nvt", "npt", "md"):
        keys = []
        for line in render_mdp(stage, config).splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith(";") or "=" not in stripped:
                continue
            keys.append(stripped.split("=", 1)[0].strip().replace("_", "-").lower())
        duplicates = {key: count for key, count in Counter(keys).items() if count > 1}
        assert duplicates == {}, f"{stage} contains duplicate MDP keys: {duplicates}"


def test_unexpected_cli_exception_writes_traceback_and_returns_two(
    tmp_path: Path, monkeypatch,
) -> None:
    root = tmp_path / "project"
    config_path = root / "config" / "project.yaml"
    config_path.parent.mkdir(parents=True)
    config_path.write_text("project: {}\n", encoding="utf-8")
    config = {
        "project": {
            "input_structure": str(tmp_path / "input.pdb"),
            "output_directory": str(root),
        },
    }
    monkeypatch.setattr(md_workflow, "load_config", lambda *_args, **_kwargs: config)
    monkeypatch.setattr(
        md_workflow, "validate_project",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("programming defect")),
    )

    code = md_workflow.main(["validate", "--config", str(config_path)])

    assert code == 2
    report = (root / "reports" / "error_report.md").read_text(encoding="utf-8")
    assert "Python Traceback" in report
    assert "RuntimeError: programming defect" in report


def test_resume_to_npt_does_not_trigger_analysis_or_report(
    tmp_path: Path, monkeypatch,
) -> None:
    root = tmp_path / "project"
    config_path = root / "config" / "project.yaml"
    config_path.parent.mkdir(parents=True)
    config_path.write_text("project: {}\n", encoding="utf-8")
    config = {
        "project": {
            "input_structure": str(tmp_path / "input.pdb"),
            "output_directory": str(root),
        },
    }
    calls: list[str] = []
    monkeypatch.setattr(md_workflow, "load_config", lambda *_args, **_kwargs: config)
    from workflow import control
    monkeypatch.setattr(control, "clear_stop_request", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(md_workflow, "prepare_project", lambda *_args, **_kwargs: calls.append("prepare"))
    monkeypatch.setattr(md_workflow, "run_project", lambda *_args, **_kwargs: calls.append("run"))
    monkeypatch.setattr(md_workflow, "analyze", lambda *_args, **_kwargs: calls.append("analyze"))
    monkeypatch.setattr(md_workflow, "report", lambda *_args, **_kwargs: calls.append("report") or [])
    monkeypatch.setattr(md_workflow, "status", lambda *_args, **_kwargs: {"state": "npt"})

    code = md_workflow.main([
        "resume", "--config", str(config_path), "--from", "npt", "--to", "npt",
    ])

    assert code == 0
    assert calls == ["prepare", "run"]


def test_process_boundary_settles_legacy_running_stages(tmp_path: Path) -> None:
    update_stage_status(tmp_path, "npt", 1, "running", detail="active")
    settle_active_stages(tmp_path, "failed", detail="unexpected exception")

    payload = json.loads((tmp_path / "stage_status.json").read_text(encoding="utf-8"))
    record = payload["stages"]["npt:replica_001"]
    assert record["status"] == "failed"
    assert record["detail"] == "unexpected exception"


def _definition(*, prepare_value: int = 1) -> WorkflowDefinition:
    return WorkflowDefinition(
        id="test_workflow",
        template_id="standard_md",
        template_version=1,
        nodes=(
            NodeDefinition("prepare", "write", "Prepare", params={"value": prepare_value}),
            NodeDefinition("nvt:r001", "write", "NVT replica 1", depends_on=("prepare",)),
            NodeDefinition("md:r001", "write", "MD replica 1", depends_on=("nvt:r001",)),
            NodeDefinition("analysis", "write", "Analysis", depends_on=("md:r001",)),
        ),
    )


def test_workflow_schema_rejects_unknown_dependency_and_cycle() -> None:
    with pytest.raises(WorkflowSchemaError, match="unknown"):
        WorkflowDefinition(
            id="bad", template_id="custom", template_version=1,
            nodes=(NodeDefinition("a", "write", "A", depends_on=("missing",)),),
        )
    with pytest.raises(WorkflowSchemaError, match="cycle"):
        WorkflowDefinition(
            id="cyclic", template_id="custom", template_version=1,
            nodes=(
                NodeDefinition("a", "write", "A", depends_on=("b",)),
                NodeDefinition("b", "write", "B", depends_on=("a",)),
            ),
        )


def test_store_enforces_transitions_and_persists_utf8(tmp_path: Path) -> None:
    definition = _definition()
    store = WorkflowStore(tmp_path)
    store.initialize(definition)
    with pytest.raises(WorkflowStateError, match="Illegal"):
        store.transition("prepare", NodeStatus.PASSED)
    store.transition("prepare", NodeStatus.READY, detail="可以运行")
    store.transition("prepare", NodeStatus.RUNNING, detail="正在准备")
    store.transition("prepare", NodeStatus.PASSED, detail="准备完成")
    record = store.read_state()["nodes"]["prepare"]
    assert record["status"] == "passed"
    assert record["detail"] == "准备完成"
    assert "准备完成" in (tmp_path / "workflow_state.json").read_text(encoding="utf-8")


def test_atomic_state_write_retries_a_transient_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "workflow_state.json"
    real_replace = state_store_module.os.replace
    attempts = 0
    delays: list[float] = []

    def transient_replace(source, destination):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise PermissionError(
                13, "simulated transient Windows lock", str(destination),
            )
        return real_replace(source, destination)

    monkeypatch.setattr(state_store_module.os, "replace", transient_replace)
    monkeypatch.setattr(state_store_module.time, "sleep", delays.append)

    state_store_module._write_text_atomic(path, '{"status": "new"}')

    assert attempts == 3
    assert delays == list(state_store_module._ATOMIC_REPLACE_RETRY_DELAYS[:2])
    assert path.read_text(encoding="utf-8") == '{"status": "new"}'
    assert not path.with_suffix(".json.tmp").exists()


def test_atomic_state_write_exhaustion_preserves_previous_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "workflow_state.json"
    path.write_text('{"status": "old"}', encoding="utf-8")
    attempts = 0
    delays: list[float] = []

    def locked_replace(_source, destination):
        nonlocal attempts
        attempts += 1
        raise PermissionError(
            13, "simulated persistent Windows lock", str(destination),
        )

    monkeypatch.setattr(state_store_module.os, "replace", locked_replace)
    monkeypatch.setattr(state_store_module.time, "sleep", delays.append)

    with pytest.raises(PermissionError, match="persistent Windows lock"):
        state_store_module._write_text_atomic(path, '{"status": "new"}')

    assert attempts == len(state_store_module._ATOMIC_REPLACE_RETRY_DELAYS) + 1
    assert delays == list(state_store_module._ATOMIC_REPLACE_RETRY_DELAYS)
    assert path.read_text(encoding="utf-8") == '{"status": "old"}'
    assert path.with_suffix(".json.tmp").read_text(encoding="utf-8") == (
        '{"status": "new"}'
    )


def test_atomic_state_write_does_not_retry_other_os_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "workflow_state.json"
    path.write_text('{"status": "old"}', encoding="utf-8")
    attempts = 0
    delays: list[float] = []

    def failed_replace(_source, _destination):
        nonlocal attempts
        attempts += 1
        raise OSError("simulated non-permission filesystem failure")

    monkeypatch.setattr(state_store_module.os, "replace", failed_replace)
    monkeypatch.setattr(state_store_module.time, "sleep", delays.append)

    with pytest.raises(OSError, match="non-permission filesystem failure"):
        state_store_module._write_text_atomic(path, '{"status": "new"}')

    assert attempts == 1
    assert delays == []
    assert path.read_text(encoding="utf-8") == '{"status": "old"}'


def test_append_only_log_retries_windows_sharing_without_duplicate_records(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from workflow import file_access

    log = tmp_path / "workflow_events.jsonl"
    original = Path.open
    attempts = []
    delays = []

    def transient_open(path, mode, **kwargs):
        attempts.append((path, mode))
        if len(attempts) <= 2:
            raise PermissionError("transient sharing violation")
        return original(path, mode, **kwargs)

    monkeypatch.setattr(file_access, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(file_access, "time", SimpleNamespace(sleep=delays.append))
    with monkeypatch.context() as reader:
        reader.setattr(Path, "open", transient_open)
        with file_access.open_text_log(log) as handle:
            handle.write('{"event":"passed"}\n')
    assert attempts == [(log, "a")] * 3
    assert delays == [0.025, 0.05]
    assert log.read_text(encoding="utf-8").splitlines() == ['{"event":"passed"}']


def test_engine_failure_never_leaves_running_state(tmp_path: Path) -> None:
    definition = WorkflowDefinition(
        id="failure_test", template_id="custom", template_version=1,
        nodes=(NodeDefinition("explode", "explode", "Explode"),),
    )

    def explode(_context):
        raise RuntimeError("boom")

    engine = WorkflowEngine(tmp_path, definition, {"explode": explode})
    engine.initialize()
    engine.reconcile({"gromacs": "2025.1"})
    with pytest.raises(RuntimeError, match="boom"):
        engine.run()
    record = engine.store.read_state()["nodes"]["explode"]
    assert record["status"] == "failed"
    assert "RuntimeError: boom" in record["error"]["traceback"]


def test_engine_registers_and_reuses_verified_artifacts(tmp_path: Path) -> None:
    definition = WorkflowDefinition(
        id="artifact_test", template_id="custom", template_version=1,
        nodes=(NodeDefinition("write", "write", "Write"),),
    )
    calls = {"count": 0}

    def write(context):
        calls["count"] += 1
        output = context.project_root / "result.txt"
        output.write_text("结果\n", encoding="utf-8")
        return ExecutionResult((output,), "written", {"kind": "test"})

    engine = WorkflowEngine(tmp_path, definition, {"write": write})
    engine.initialize()
    engine.reconcile()
    engine.run()
    assert calls["count"] == 1
    assert ArtifactManifest(tmp_path).verify("write") is True
    reused = engine.run_node("write")
    assert reused.detail == "Reused verified artifacts"
    assert calls["count"] == 1


def test_parameter_change_marks_node_and_descendants_stale(tmp_path: Path) -> None:
    definition = _definition(prepare_value=1)

    def write(context):
        output = context.project_root / f"{context.node.id.replace(':', '_')}.txt"
        output.write_text(context.node.id, encoding="utf-8")
        return [output]

    engine = WorkflowEngine(tmp_path, definition, {"write": write})
    engine.initialize()
    engine.reconcile({"gromacs": "2025.1"})
    engine.run()
    assert all(
        row["status"] == "passed" for row in engine.store.read_state()["nodes"].values()
    )

    changed = _definition(prepare_value=2)
    changed_engine = WorkflowEngine(tmp_path, changed, {"write": write})
    changed_engine.store.initialize(changed)
    stale = changed_engine.reconcile({"gromacs": "2025.1"})

    assert stale == {"prepare", "nvt:r001", "md:r001", "analysis"}
    assert {
        node_id for node_id, row in changed_engine.store.read_state()["nodes"].items()
        if row["status"] == "stale"
    } == stale


def test_desired_fingerprint_is_stable_and_dependency_aware() -> None:
    first = desired_node_fingerprints(_definition(prepare_value=1), capabilities={"gmx": "2025"})
    same = desired_node_fingerprints(_definition(prepare_value=1), capabilities={"gmx": "2025"})
    changed = desired_node_fingerprints(_definition(prepare_value=2), capabilities={"gmx": "2025"})
    assert first == same
    assert first["prepare"] != changed["prepare"]
    assert first["analysis"] != changed["analysis"]


def test_standard_template_materializes_three_independent_100ns_branches(tmp_path: Path) -> None:
    config = apply_workflow_template(load_yaml(default_config_path()), "standard_md")
    config["project"]["name"] = "standard_project"
    config["project"]["output_directory"] = str(tmp_path)
    definition = compile_workflow_definition(config)

    assert config["simulation"]["replicas"] == 3
    assert config["simulation"]["production_time_ns"] == 100
    assert config["simulation"]["nvt_time_ps"] == 1000
    assert config["simulation"]["npt_time_ps"] == 2000
    assert config["box"]["distance_nm"] == 1.2
    assert definition.metadata["replicas"] == 3
    assert len(set(definition.metadata["replica_seeds"])) == 3
    for replica in range(1, 4):
        suffix = f"r{replica:03d}"
        assert definition.node(f"heating:{suffix}").depends_on == ("em",)
        assert definition.node(f"nvt:{suffix}").depends_on == (f"heating:{suffix}",)
        assert definition.node(f"md:{suffix}").params["duration_ns"] == 100
    assert set(definition.node("replica_convergence").depends_on) == {
        "md:r001", "md:r002", "md:r003",
    }

    _definition_written, store, preview = materialize_workflow(tmp_path, config)
    assert store.definition_path.is_file() and store.state_path.is_file()
    assert preview.is_file()
    assert "每重复 100 ns" in preview.read_text(encoding="utf-8")


def test_publication_templates_keep_paper_specific_box_and_replica_values() -> None:
    base = load_yaml(default_config_path())
    plas = apply_workflow_template(base, "plas5k")
    plas_definition = compile_workflow_definition(plas)
    assert plas["box"]["semantic_type"] == "orthorhombic"
    assert plas["box"]["distance_nm"] == 1.0
    assert plas["simulation"]["replicas"] == 5
    assert plas["simulation"]["production_time_ns"] == 4
    assert plas["simulation"]["trajectory_interval_ps"] == 100
    assert plas["environment"]["protonation"]["method"] == "hpp-import"
    assert plas_definition.template_id == "plas5k"

    esmacs = apply_workflow_template(base, "esmacs_style")
    esmacs_definition = compile_workflow_definition(esmacs)
    assert esmacs["box"]["semantic_type"] == "orthorhombic"
    assert esmacs["box"]["distance_nm"] == 1.4
    assert esmacs["simulation"]["replicas"] == 25
    assert esmacs["simulation"]["production_time_ns"] == 4
    assert esmacs["free_energy"]["enabled"] is True
    assert len(esmacs_definition.metadata["replica_seeds"]) == 25


def test_template_catalog_has_one_unique_entry_per_reviewed_profile() -> None:
    catalog = available_workflow_templates()
    assert {row["id"] for row in catalog} == {
        "quick_check", "standard_md", "plas5k", "esmacs_style",
    }
    assert all(row["version"] >= 1 and row["title"] for row in catalog)


def test_gromacs_2020_capability_uses_berendsen_only_for_equilibration() -> None:
    capabilities = GromacsCapabilities.parse(
        "GROMACS version: 2020.7\nPrecision: mixed\nGPU support: disabled\n"
    )
    assert capabilities.mdp["c_rescale"] is False
    assert capabilities.gpu_backend is None
    config = load_yaml(default_config_path())
    npt = render_mdp("npt", config, capabilities.to_dict())
    production = render_mdp("md", config, capabilities.to_dict())
    assert "pcoupl                    = Berendsen" in npt
    assert "pcoupl                    = Parrinello-Rahman" in production


def test_gromacs_2021_plus_capability_uses_c_rescale_and_parses_gpu_flags() -> None:
    capabilities = GromacsCapabilities.parse(
        "GROMACS version: 2025.1\nPrecision: mixed\nMPI library: thread_mpi\nGPU support: CUDA\n",
        commands_help="dssp hbond hbond-legacy convert-trj trjconv convert-tpr check genion insert-molecules",
        mdrun_help=(
            "gmx mdrun [-cpi [<.cpt>]] [-cpt <real>] [-[no]append] "
            "[-nb <enum>] [-pme <enum>] [-bonded <enum>] [-update <enum>] "
            "[-gpu_id <string>]\n"
            "-[no]append (yes)  Append to previous output files\n"
        ),
    )
    assert capabilities.mdp["c_rescale"] is True
    assert capabilities.gpu_backend == "CUDA"
    assert capabilities.commands["dssp"] is True
    assert all(capabilities.mdrun_flags[name] for name in ("nb", "pme", "bonded", "update"))
    assert all(capabilities.mdrun_flags[name] for name in ("cpi", "append", "cpt"))
    config = load_yaml(default_config_path())
    assert "pcoupl                    = C-rescale" in render_mdp(
        "npt", config, capabilities.to_dict(),
    )


def test_standard_template_writes_staged_em_and_heating_mdps(tmp_path: Path) -> None:
    config = apply_workflow_template(
        load_yaml(default_config_path()), "standard_md",
    )
    paths = write_mdp_set(config, tmp_path)
    assert {
        "em_restrained_01", "em_restrained_02", "em_restrained_03",
        "heating", "nvt", "npt", "md",
    } <= set(paths)
    assert "AUTOGMX_POSRES_FC=1000" in paths["em_restrained_01"].read_text(encoding="utf-8")
    heating = paths["heating"].read_text(encoding="utf-8")
    assert "annealing-npoints         = 2 2" in heating
    assert "annealing-temp            = 50 300 50 300" in heating
    nvt = paths["nvt"].read_text(encoding="utf-8")
    assert "continuation              = yes" in nvt
    assert "gen-vel                   = no" in nvt


def test_pdb2gmx_position_restraints_are_macro_parameterized(tmp_path: Path) -> None:
    topology = tmp_path / "topol.top"
    position_restraints = tmp_path / "posre_Protein_chain_A.itp"
    topology.write_text(
        '#include "posre_Protein_chain_A.itp"\n[ system ]\nX\n[ molecules ]\nProtein 1\n',
        encoding="utf-8",
    )
    position_restraints.write_text(
        "[ position_restraints ]\n; i funct fcx fcy fcz\n1 1 1000 1000 1000\n",
        encoding="utf-8",
    )
    assert enable_variable_position_restraints(topology) == [
        "posre_Protein_chain_A.itp",
    ]
    rendered = position_restraints.read_text(encoding="utf-8")
    assert "#define AUTOGMX_POSRES_FC 1000" in rendered
    assert "1 1 AUTOGMX_POSRES_FC AUTOGMX_POSRES_FC AUTOGMX_POSRES_FC" in rendered


def test_bulk_salt_planner_subtracts_existing_ions_and_neutralizes(tmp_path: Path) -> None:
    coordinates = tmp_path / "box.gro"
    atoms = [(1, "NA", "NA", 1), (2, "NA", "NA", 2), (3, "CL", "CL", 3)]
    rows = [
        f"{resid:5d}{resname:<5}{name:>5}{index:5d}{0.1 * index:8.3f}{0.0:8.3f}{0.0:8.3f}"
        for resid, resname, name, index in atoms
    ]
    coordinates.write_text(
        "ion box\n3\n" + "\n".join(rows) + "\n4.641589 4.641589 4.641589\n",
        encoding="utf-8",
    )
    plan = planned_bulk_ion_counts(
        coordinates, cation="NA", anion="CL", target_mM=100,
        neutralize=True, current_net_charge_e=0,
    )
    assert plan["target_pairs"] == 6
    assert plan["existing_cations"] == 2
    assert plan["existing_anions"] == 1
    assert plan["add_cations"] == 5
    assert plan["add_anions"] == 5
    assert plan["final_cations"] - plan["final_anions"] == 1


def test_multi_replica_analysis_runs_each_branch_and_aggregates(
    tmp_path: Path, monkeypatch,
) -> None:
    config = load_yaml(default_config_path())
    config["simulation"]["replicas"] = 3
    # This regression isolates the legacy per-replica scalar aggregation; the
    # v0.5.93 joint conformational stage has dedicated tests.
    config["analysis"]["combine_replicates"] = False

    class Runner:
        @staticmethod
        def raise_if_cancelled() -> None:
            return None

    def fake_replica(
        project_root, _config, _runner, _gmx, _checkpoints, *,
        replica, analysis_root, plots_root, skip_free_energy=False,
    ):
        rmsd = analysis_root / "rmsd" / "receptor_backbone.xvg"
        rmsd.parent.mkdir(parents=True, exist_ok=True)
        rmsd.write_text(
            f"0 {0.1 * replica}\n1000 {0.2 * replica}\n",
            encoding="utf-8",
        )
        summary = {
            "replica_analyzed": replica,
            "standard": {"produced": [str(rmsd)], "warnings": []},
            "plot_warnings": [],
        }
        output = analysis_root / "analysis_summary.json"
        output.write_text(json.dumps(summary), encoding="utf-8")
        return summary

    monkeypatch.setattr(analysis_pipeline, "_analyze_replica", fake_replica)
    result = analysis_pipeline.analyze_project(
        tmp_path, config, Runner(), "gmx", CheckpointStore(tmp_path, config),
    )
    metric = result["aggregate_scalar_metrics"]["rmsd/receptor_backbone"]
    assert result["replicas_analyzed"] == 3
    assert metric["mean"] == pytest.approx(0.3)
    assert metric["sample_standard_deviation"] == pytest.approx(0.15)
    assert (tmp_path / "analysis" / "ensemble_summary.md").is_file()
    progress = json.loads(
        (tmp_path / "analysis" / "ensemble_progress.json").read_text(encoding="utf-8")
    )
    assert progress["status"] == "complete"
    assert progress["replicas_completed"] == 3


def test_expert_replica_parameters_materialize_into_runtime_mdp() -> None:
    config = apply_workflow_template(load_yaml(default_config_path()), "standard_md")
    definition = compile_workflow_definition(config)
    changed_nodes = tuple(
        replace(node, params={**node.params, "duration_ps": 1500})
        if node.id == "nvt:r002" else node
        for node in definition.nodes
    )
    expert = replace(definition, nodes=changed_nodes)
    config["workflow"].update({
        "mode": "expert",
        "expert_definition": expert.to_dict(),
    })
    compiled = compile_workflow_definition(config)
    runtime = simulation._stage_runtime_config(config, compiled, "nvt", 2)
    assert runtime["simulation"]["nvt_time_ps"] == 1500
    assert "nsteps                    = 750000" in render_mdp("nvt", runtime)


def test_unsupported_expert_nodes_are_blocked_instead_of_ignored() -> None:
    config = apply_workflow_template(load_yaml(default_config_path()), "standard_md")
    definition = compile_workflow_definition(config)
    custom = NodeDefinition(
        "external_command_01", "external_command", "Custom command",
        ("report",), optional=True,
    )
    expert = replace(definition, nodes=(*definition.nodes, custom))
    with pytest.raises(ValidationError, match="without a registered executor"):
        simulation._validate_runtime_graph(expert, config, 3)
