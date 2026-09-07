# AutoGMX v0.6.09 Transactional Production-MD Restart Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a safe GUI workflow that ends or abandons the current production-MD attempt, lets the user revise simulation parameters, previews exactly which stages can be reused, and transactionally starts a clean attempt.

**Architecture:** Put canonical configuration comparison, validated stage reuse, restart manifests, journaling, commit, rollback, and crash recovery in a focused `workflow/md_restart.py` domain module. Extend the existing state stores with narrow invalidation methods, then keep Qt responsible only for stop/force-stop choices, parameter-page state, plan presentation, and launching the existing `resume --from <stage>` path. Preserve old results by project-confined rename to an archive or temporary trash before committing the new configuration.

**Tech Stack:** Python 3.14, `dataclasses`, `enum`, `pathlib`, `json`, `PyYAML`, existing `CheckpointStore`/`WorkflowStore`/`QProcess`, PySide6, pytest, Pyflakes, Git, GROMACS 2025.1 remote validation.

## Global Constraints

- Release identity is exactly `0.6.09` in every version and installer location.
- The new action is labeled exactly `结束本次 MD／重新设置参数`.
- Running projects offer both `安全停止` and `立即强制结束`; paused, failed, and interrupted projects remain restartable.
- Old results are handled per operation by either timestamped project-local archival or confirmed permanent deletion.
- No file is moved or deleted while the user is only editing or previewing a plan.
- Configuration values are compared after unit/type normalization; `100 ns` and `100000 ps` compare equal.
- A stage is reusable only when its existing checkpoint marker, exact stage inputs, and output fingerprints validate.
- Partial production output without a non-empty matching `md.cpt` is never appended or adopted.
- Input structure, topology, force-field, ligand, protonation, box, solvent, and ion changes must begin at preparation and never masquerade as an MD-only restart.
- Permanent deletion first moves files to `.autogmx-trash/<restart_id>` and occurs only after configuration and state commit.
- All source, archive, trash, and rollback paths resolve inside the selected project root; symlink/reparse-point traversal is rejected.
- Forced stopping targets only the tracked `QProcess` for the current project and never scans or kills unrelated processes.
- Superseded trajectory-derived analysis, VMD material, big-thesis plots, and final report outputs cannot remain current.
- A restart journal is atomically updated through `planned -> stopping -> stopped -> staged -> committed -> cleaned`, with rollback or idempotent startup recovery for incomplete work.
- Normal safe pause/resume and the v0.6.08 cuFFT recovery protections remain unchanged.

## File Structure

- Create `workflow/md_restart.py`: pure restart policy, artifact validation, confined manifests, transaction journal, commit/rollback/recovery.
- Modify `workflow/stage_status.py`: mark selected legacy stage records stale without rewriting unrelated stages.
- Modify `workflow/state_machine/store.py`: mark a node set stale under the existing process-safe lock.
- Modify `workflow/pipeline.py`: block workflow execution on an unresolved restart transaction.
- Modify `app/gui/main_window.py`: add the independent button, stop choices, restart edit state, plan dialog, background commit, and relaunch.
- Create `tests/test_md_restart_planning_v0609.py`: normalization, policy, reuse, and replica planning.
- Create `tests/test_md_restart_transaction_v0609.py`: confinement, archive/delete, rollback, recovery, state invalidation, and no-CPT fixture.
- Create `tests/test_md_restart_gui_v0609.py`: Qt button states, choices, parameter hydration, plan display, and command routing.
- Create `tests/test_release_v0609.py`, `MODIFIED_FILES_V0609.md`, and `PYTHON_TEST_REPORT_V0609.md`: release contract and evidence.
- Modify release identity files and `packaging/build_release_archives.py`: publish v0.6.09 source archive and checksum.

---

### Task 1: Canonical change classification and earliest-stage policy

**Files:**
- Create: `workflow/md_restart.py`
- Create: `tests/test_md_restart_planning_v0609.py`

**Interfaces:**
- Consumes: loaded old/new configuration mappings.
- Produces: `RestartChange(path: str, before: object, after: object, earliest_stage: str | None, reason: str)`.
- Produces: `canonical_restart_config(config: Mapping[str, Any]) -> dict[str, Any]`.
- Produces: `classify_restart_changes(old_config: Mapping[str, Any], new_config: Mapping[str, Any]) -> tuple[RestartChange, ...]`.
- Produces: `earliest_restart_stage(changes: Sequence[RestartChange], *, heating_enabled: bool) -> str` returning one of `prepare`, `em`, `heating`, `nvt`, `npt`, or `md`.

- [ ] **Step 1: Write failing canonicalization tests**

```python
def test_duration_units_and_numeric_types_compare_equal() -> None:
    old = _config(production_time_ns="100 ns", temperature_K=300)
    new = _config(production_time_ns="100000 ps", temperature_K=300.0)
    assert classify_restart_changes(old, new) == ()

def test_runtime_only_changes_do_not_move_restart_before_md() -> None:
    old = _config()
    new = copy.deepcopy(old)
    new["hardware"].update({"openmp_threads": 4, "cuda_graphs": False})
    changes = classify_restart_changes(old, new)
    assert {item.path for item in changes} == {
        "hardware.openmp_threads", "hardware.cuda_graphs",
    }
    assert earliest_restart_stage(changes, heating_enabled=False) == "md"
```

- [ ] **Step 2: Run the focused tests and verify collection fails**

Run: `python -m pytest tests/test_md_restart_planning_v0609.py -q`

Expected: FAIL because `workflow.md_restart` does not exist.

- [ ] **Step 3: Implement immutable policy records and normalization**

```python
@dataclass(frozen=True)
class RestartChange:
    path: str
    before: object
    after: object
    earliest_stage: str | None
    reason: str

_DURATION_FIELDS = {
    "simulation.nvt_time_ps": "ps",
    "simulation.npt_time_ps": "ps",
    "simulation.production_time_ns": "ns",
    "simulation.trajectory_interval_ps": "ps",
    "simulation.energy_interval_ps": "ps",
}

def _canonical_scalar(path: str, value: object) -> object:
    if path in _DURATION_FIELDS:
        return time_to_ps(value, default_unit=_DURATION_FIELDS[path])
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value
```

Walk mappings in sorted dotted-path order, remove runtime-only internal keys such as `_config_path` and `runtime`, and canonicalize durations to picoseconds without mutating the caller.

- [ ] **Step 4: Add the complete policy-table tests**

Use `pytest.mark.parametrize` to assert these exact mappings:

```python
POLICY_CASES = [
    ("simulation.production_time_ns", 200, "md"),
    ("simulation.trajectory_interval_ps", 20, "md"),
    ("simulation.production_position_restraints", True, "md"),
    ("simulation.pressure_bar", 2.0, "npt"),
    ("simulation.npt_time_ps", 4000, "npt"),
    ("equilibration.require_stable_before_production", False, "npt"),
    ("simulation.temperature_K", 310, "nvt"),
    ("simulation.nvt_time_ps", 2000, "nvt"),
    ("simulation.random_seed", 1234, "nvt"),
    ("simulation.position_restraints", False, "nvt"),
    ("simulation.timestep_fs", 4, "nvt"),
    ("simulation.constraints", "all-bonds", "nvt"),
    ("simulation.mass_repartition_factor", 3.0, "nvt"),
    ("simulation.minimization_steps", 75000, "em"),
    ("simulation.em_force_tolerance_kj_mol_nm", 500, "em"),
    ("forcefield.protein", "amber14sb", "prepare"),
    ("environment.ph", 6.5, "prepare"),
    ("box.distance_nm", 1.5, "prepare"),
]
```

Add a heating-enabled assertion that temperature, seed, time-step, constraints, and HMR resolve to `heating`, plus a test that an unknown simulation field conservatively maps to `prepare` with an explicit reason.

- [ ] **Step 5: Implement field rules and earliest-stage ordering**

Use one ordered rank map and exact/prefix rules:

```python
_STAGE_RANK = {"prepare": 0, "em": 1, "heating": 2, "nvt": 3, "npt": 4, "md": 5}
_MD_FIELDS = {
    "simulation.production_time_ns", "simulation.trajectory_interval_ps",
    "simulation.energy_interval_ps", "simulation.production_position_restraints",
    "simulation.allow_production_restraints", "simulation.production_restraint_reason",
}
_NPT_FIELDS = {
    "simulation.pressure_bar", "simulation.npt_time_ps",
    "simulation.equilibration_pressure_coupling",
    "equilibration.require_stable_before_production",
    "workflow.protocol.npt_auto_extend_ps", "workflow.protocol.npt_max_total_ps",
}
_NVT_FIELDS = {
    "simulation.temperature_K", "simulation.nvt_time_ps", "simulation.random_seed",
    "simulation.position_restraints", "simulation.timestep_fs",
    "simulation.constraints", "simulation.mass_repartition_factor",
    "workflow.protocol.heating.enabled", "workflow.protocol.heating.start_K",
    "workflow.protocol.heating.duration_ps",
}
_EM_FIELDS = {
    "simulation.minimization_steps", "simulation.em_force_tolerance_kj_mol_nm",
}
_RUNTIME_PREFIXES = ("hardware.", "analysis.", "free_energy.")
_PREPARE_PREFIXES = (
    "project.input_structure", "components.", "environment.", "forcefield.",
    "ligand.", "ligands.", "heme.", "qm.", "box.",
)
```

Runtime-only changes record `earliest_stage=None`; `earliest_restart_stage()` still returns `md` because every invocation supersedes the old production attempt.

- [ ] **Step 6: Run the policy tests**

Run: `python -m pytest tests/test_md_restart_planning_v0609.py -q`

Expected: all normalization and policy tests PASS.

- [ ] **Step 7: Commit the pure policy layer**

```bash
git add workflow/md_restart.py tests/test_md_restart_planning_v0609.py
git commit -m "feat: classify production restart changes"
```

---

### Task 2: Validate reusable endpoints and build per-replica restart plans

**Files:**
- Modify: `workflow/md_restart.py`
- Modify: `tests/test_md_restart_planning_v0609.py`

**Interfaces:**
- Consumes: Task 1 policy and existing `CheckpointStore` marker contracts.
- Produces: `ReplicaRestartDecision(replica: int, restart_from: str, reuse_through: str | None, reasons: tuple[str, ...])`.
- Produces: `RestartPlan(restart_id: str, project_root: Path, config_path: Path, retention: str, old_config: Mapping[str, Any], new_config: Mapping[str, Any], changes: tuple[RestartChange, ...], replicas: tuple[ReplicaRestartDecision, ...], artifacts: tuple[RestartArtifact, ...], invalidated_markers: tuple[Path, ...], created_at_utc: str)`.
- Produces: `build_restart_plan(project_root: Path, config_path: Path, old_config: Mapping[str, Any], new_config: Mapping[str, Any], retention: str, *, restart_id: str | None = None) -> RestartPlan`.

- [ ] **Step 1: Add failing stage-integrity and no-CPT tests**

```python
def test_identical_parameters_reuse_valid_npt_and_restart_md(tmp_path: Path) -> None:
    config = _config(replicas=1)
    _complete_stage(tmp_path, config, "npt", 1)
    plan = build_restart_plan(
        tmp_path, tmp_path / "config/project.yaml", config, copy.deepcopy(config),
        "archive", restart_id="restart-001",
    )
    assert plan.replicas[0].reuse_through == "npt"
    assert plan.replicas[0].restart_from == "md"

def test_damaged_npt_endpoint_moves_plan_back_to_npt(tmp_path: Path) -> None:
    config = _config(replicas=1)
    outputs = _complete_stage(tmp_path, config, "npt", 1)
    outputs[0].write_bytes(b"changed")
    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")
    assert plan.replicas[0].restart_from == "npt"

def test_zero_ps_partial_md_without_cpt_is_restartable_not_reusable(tmp_path: Path) -> None:
    config = _config(replicas=1)
    _complete_stage(tmp_path, config, "npt", 1)
    md = tmp_path / "09_md"
    md.mkdir()
    for name in ("md.xtc", "md.edr", "md.log", "md.tpr"):
        (md / name).write_bytes(b"partial")
    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")
    assert plan.replicas[0].restart_from == "md"
    assert "09_md" in {item.relative_path.parts[0] for item in plan.artifacts}
```

- [ ] **Step 2: Run the three new tests and verify they fail**

Run: `python -m pytest tests/test_md_restart_planning_v0609.py -k "valid_npt or damaged_npt or zero_ps" -q`

Expected: FAIL because `build_restart_plan` is not implemented.

- [ ] **Step 3: Implement exact stage contracts and immutable plan serialization**

```python
@dataclass(frozen=True)
class ReplicaRestartDecision:
    replica: int
    restart_from: str
    reuse_through: str | None
    reasons: tuple[str, ...]

@dataclass(frozen=True)
class RestartArtifact:
    relative_path: Path
    size_bytes: int
    category: str

@dataclass(frozen=True)
class RestartPlan:
    restart_id: str
    project_root: Path
    config_path: Path
    retention: str
    old_config: Mapping[str, Any]
    new_config: Mapping[str, Any]
    changes: tuple[RestartChange, ...]
    replicas: tuple[ReplicaRestartDecision, ...]
    artifacts: tuple[RestartArtifact, ...]
    invalidated_markers: tuple[Path, ...]
    created_at_utc: str

    @property
    def earliest_stage(self) -> str:
        return min((row.restart_from for row in self.replicas), key=_STAGE_RANK.__getitem__)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "restart_id": self.restart_id,
            "project_root": str(self.project_root),
            "config_path": str(self.config_path),
            "retention": self.retention,
            "old_config": dict(self.old_config),
            "new_config": dict(self.new_config),
            "changes": [asdict(item) for item in self.changes],
            "replicas": [asdict(item) for item in self.replicas],
            "artifacts": [
                {**asdict(item), "relative_path": item.relative_path.as_posix()}
                for item in self.artifacts
            ],
            "invalidated_markers": [
                path.relative_to(self.project_root).as_posix()
                for path in self.invalidated_markers
            ],
            "created_at_utc": self.created_at_utc,
            "earliest_stage": self.earliest_stage,
        }
```

Implement `_stage_contract(root, config, stage, replica)` with the same directory/stem/marker names and expected output order used by `workflow.simulation`: shared `06_em`, optional `07_heating`, and replica subdirectories only when `replicas > 1`. Validate through `CheckpointStore(root, old_config).is_complete(marker, outputs, inputs=[tpr])`.

- [ ] **Step 4: Add multiple-replica planning tests**

```python
def test_replica_increase_preserves_old_endpoints_and_builds_new_replica(tmp_path: Path) -> None:
    old = _config(replicas=2)
    new = _config(replicas=3)
    for replica in (1, 2):
        _complete_stage(tmp_path, old, "npt", replica)
    plan = build_restart_plan(tmp_path, _config_path(tmp_path), old, new, "archive")
    assert [(row.replica, row.restart_from) for row in plan.replicas] == [
        (1, "md"), (2, "md"), (3, "nvt"),
    ]

def test_replica_decrease_collects_removed_replica_outputs(tmp_path: Path) -> None:
    old = _config(replicas=3)
    new = _config(replicas=2)
    removed = tmp_path / "09_md/replica_003/md.xtc"
    removed.parent.mkdir(parents=True)
    removed.write_bytes(b"old")
    plan = build_restart_plan(tmp_path, _config_path(tmp_path), old, new, "archive")
    assert any(item.relative_path == Path("09_md/replica_003") for item in plan.artifacts)

@pytest.mark.parametrize(("old_count", "new_count"), [(1, 2), (2, 1)])
def test_single_multi_layout_change_rebuilds_replica_equilibration(
    tmp_path: Path, old_count: int, new_count: int,
) -> None:
    old = _config(replicas=old_count)
    new = _config(replicas=new_count)
    for replica in range(1, old_count + 1):
        _complete_stage(tmp_path, old, "npt", replica)
    plan = build_restart_plan(tmp_path, _config_path(tmp_path), old, new, "archive")
    assert all(row.restart_from == "nvt" for row in plan.replicas)
    assert all(any("目录布局" in reason for reason in row.reasons) for row in plan.replicas)
```

- [ ] **Step 5: Implement backward integrity search and replica-count rules**

For each retained replica, start with the policy result and verify every claimed reusable predecessor. Move the decision backward to the first invalid stage. For new replicas, reuse shared EM only when valid, then begin at heating or NVT so independent velocities/equilibration are generated. Collect removed replica production and analysis directories. Crossing between one replica (flat stage directories) and multiple replicas (`replica_NNN` directories) is treated as a layout incompatibility: rebuild all replica-specific equilibration from heating/NVT while preserving shared EM, rather than copying outputs and fabricating new checkpoint identities.

```python
def _decision_for_replica(
    root: Path, old: Mapping[str, Any], new: Mapping[str, Any],
    replica: int, policy_stage: str, old_replicas: int,
) -> ReplicaRestartDecision:
    if replica > old_replicas:
        start = "heating" if _heating_enabled(new) else "nvt"
        return ReplicaRestartDecision(replica, start, "em", ("新增独立重复",))
    start = policy_stage
    for stage in _required_predecessors(policy_stage, new):
        if not _stage_is_reusable(root, old, stage, replica):
            start = stage
            break
    previous = _previous_enabled_stage(start, new)
    return ReplicaRestartDecision(
        replica, start, previous,
        (f"{start} 或其输入未通过内容指纹验证",) if start != policy_stage
        else ("参数变化决定重跑阶段",),
    )
```

- [ ] **Step 6: Run the complete planner test file**

Run: `python -m pytest tests/test_md_restart_planning_v0609.py -q`

Expected: all planner tests PASS.

- [ ] **Step 7: Commit validated planning**

```bash
git add workflow/md_restart.py tests/test_md_restart_planning_v0609.py
git commit -m "feat: plan validated stage reuse for MD restarts"
```

---

### Task 3: Confined artifact manifests and transactional archive/delete

**Files:**
- Modify: `workflow/md_restart.py`
- Create: `tests/test_md_restart_transaction_v0609.py`

**Interfaces:**
- Consumes: Task 2 `RestartPlan`.
- Produces: `RestartCommitResult(restart_id: str, status: str, archive_path: Path | None, earliest_stage: str, attempt: int, pending_cleanup: bool)`.
- Produces: `begin_restart_record(project_root: Path, config_path: Path, requested_stop_mode: str) -> str`.
- Produces: `record_restart_stopped(project_root: Path, restart_id: str, *, actual_stop_mode: str, checkpoint_written: bool) -> None`.
- Produces: `cancel_restart_record(project_root: Path, restart_id: str, *, reason: str) -> None`.
- Produces: `commit_restart(plan: RestartPlan) -> RestartCommitResult`.
- Produces: `recover_restart_transaction(project_root: Path) -> RestartCommitResult | None`.
- Produces: `assert_restart_ready(project_root: Path) -> None`.

- [ ] **Step 1: Write failing confinement and manifest tests**

```python
def test_manifest_contains_only_project_confined_production_derivatives(tmp_path: Path) -> None:
    plan = _restart_plan_with_outputs(tmp_path, retention="archive")
    paths = {item.relative_path.as_posix() for item in plan.artifacts}
    assert "09_md" in paths
    assert "analysis" in paths
    assert "reports/final_report.html" in paths
    assert "08_npt" not in paths

def test_symlink_or_reparse_escape_is_rejected(tmp_path: Path) -> None:
    outside = tmp_path.parent / "outside-analysis"
    outside.mkdir(exist_ok=True)
    link = tmp_path / "analysis"
    _make_directory_link_or_skip(link, outside)
    with pytest.raises(RestartTransactionError, match="project root"):
        build_restart_plan(tmp_path, _config_path(tmp_path), _config(), _config(), "archive")
```

- [ ] **Step 2: Run confinement tests and verify failure**

Run: `python -m pytest tests/test_md_restart_transaction_v0609.py -k "manifest or escape" -q`

Expected: FAIL because manifest confinement is not implemented.

- [ ] **Step 3: Implement minimal, non-overlapping artifact collection**

Resolve candidates with `strict=False`, require `candidate.is_relative_to(root)`, reject symlinks/reparse points in every parent below root, sort parents before children, and omit a child when its parent directory is already present. Candidate families are:

```python
_PRODUCTION_DERIVED = (
    Path("09_md"), Path("analysis"), Path("reports/final_report.md"),
    Path("reports/final_report.html"), Path("reports/quality_control.md"),
    Path("reports/error_report.md"), Path("reports/resume_recovery.json"),
    Path("reports/gromacs_benchmark.md"), Path("reports/gromacs_benchmark.json"),
    Path("reports/gromacs_benchmark_progress.json"), Path("file_manifest.csv"),
)
```

Add stage directories earlier than MD only when the plan requires rebuilding them. Archive/delete checkpoint marker files selected from the earliest affected stage onward by exact marker prefixes.

- [ ] **Step 4: Add archive and delete commit tests**

```python
def test_archive_commit_preserves_old_bytes_and_saves_new_config(tmp_path: Path) -> None:
    plan = _restart_plan_with_outputs(tmp_path, retention="archive")
    result = commit_restart(plan)
    assert result.status == "cleaned"
    assert (result.archive_path / "09_md/md.xtc").read_bytes() == b"old-xtc"
    assert load_yaml(plan.config_path)["simulation"]["production_time_ns"] == 200
    assert not (tmp_path / "09_md").exists()

def test_delete_commit_uses_trash_then_removes_only_that_restart(tmp_path: Path) -> None:
    unrelated = tmp_path / ".autogmx-trash/another/keep.txt"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text("keep", encoding="utf-8")
    result = commit_restart(_restart_plan_with_outputs(tmp_path, retention="delete"))
    assert result.status == "cleaned"
    assert unrelated.read_text(encoding="utf-8") == "keep"
    assert not (tmp_path / ".autogmx-trash" / result.restart_id).exists()

def test_stop_audit_records_requested_actual_mode_and_checkpoint(tmp_path: Path) -> None:
    restart_id = begin_restart_record(tmp_path, _config_path(tmp_path), "safe")
    record_restart_stopped(
        tmp_path, restart_id, actual_stop_mode="force-after-timeout",
        checkpoint_written=False,
    )
    payload = json.loads(
        (tmp_path / ".autogmx-control/restarts" / f"{restart_id}.json").read_text(encoding="utf-8")
    )
    assert payload["status"] == "stopped"
    assert payload["requested_stop_mode"] == "safe"
    assert payload["actual_stop_mode"] == "force-after-timeout"
    assert payload["checkpoint_written"] is False
```

- [ ] **Step 5: Implement the journaled commit order and project lock**

Use `workflow.state_machine.store._file_lock(root / ".autogmx-control/restart.lock")`; write `.autogmx-control/restarts/<restart_id>.json` atomically at every state. Copy `project.before.yaml`, write `project.after.yaml`, `restart-plan.json`, and `file-manifest.json` beside the staged artifacts. Rename each source to its mirrored archive/trash path, save YAML atomically, invalidate planned state, record attempt metadata at `.autogmx-control/md_attempt.json`, mark committed, then delete only the restart-specific trash directory and mark cleaned.

The first button click calls `begin_restart_record()`, which writes `planned` and then `stopping` before signaling a live process. `record_restart_stopped()` writes the actual stop method and whether any production checkpoint exists. Cancelling during retention selection, parameter editing, or plan review calls `cancel_restart_record()` and records `status="cleaned"`, `outcome="cancelled"` without touching result files.

```python
def commit_restart(plan: RestartPlan) -> RestartCommitResult:
    root = _confined_root(plan.project_root)
    journal = _journal_path(root, plan.restart_id)
    with _file_lock(root / ".autogmx-control" / "restart.lock"):
        _require_journal_state(journal, plan.restart_id, {"stopped"})
        _merge_plan_into_journal(journal, plan)
        destination = _transaction_destination(plan)
        try:
            _stage_artifacts(plan, destination)
            _write_journal(journal, plan, "staged", destination=destination)
            save_yaml(plan.new_config, plan.config_path)
            _invalidate_restart_state(plan)
            attempt = _record_attempt(root, plan)
            _write_journal(journal, plan, "committed", destination=destination)
        except Exception as exc:
            _rollback_before_commit(plan, destination, journal, exc)
            raise
        pending = plan.retention == "delete" and not _remove_restart_trash(destination)
        _write_journal(journal, plan, "committed" if pending else "cleaned")
        return RestartCommitResult(
            plan.restart_id, "committed" if pending else "cleaned",
            destination if plan.retention == "archive" else None,
            plan.earliest_stage, attempt, pending,
        )
```

- [ ] **Step 6: Add injected-failure rollback and recovery tests**

Parametrize fault injection after `staged`, config save, marker invalidation, and commit. Before commit, assert old files/config/markers return byte-for-byte. After commit, assert recovery completes pending trash cleanup without restoring superseded results. Add:

```python
def test_unresolved_journal_blocks_workflow_start(tmp_path: Path) -> None:
    _write_restart_journal(tmp_path, status="failed", rollback_status="failed")
    with pytest.raises(RestartTransactionError, match="恢复"):
        assert_restart_ready(tmp_path)

def test_recovery_is_idempotent(tmp_path: Path) -> None:
    _stage_interrupted_archive_transaction(tmp_path)
    first = recover_restart_transaction(tmp_path)
    second = recover_restart_transaction(tmp_path)
    assert first is not None
    assert second is None
```

- [ ] **Step 7: Implement rollback and idempotent recovery**

For `planned/stopping/stopped`, recovery has no file work. For `staged`, restore each manifest entry in reverse order plus the original config/markers. For `committed`, finish only recorded trash cleanup and mark `cleaned`. A journal whose manifest or confined paths are inconsistent raises `RestartTransactionError` and blocks execution.

```python
def recover_restart_transaction(project_root: Path) -> RestartCommitResult | None:
    journal = _latest_unfinished_journal(_confined_root(project_root))
    if journal is None:
        return None
    payload = _read_and_validate_journal(journal)
    status = str(payload["status"])
    if status in {"planned", "stopping", "stopped"}:
        _write_journal_payload(journal, {**payload, "status": "cleaned"})
        return _result_from_journal(payload, status="cleaned")
    if status == "staged":
        _restore_manifest_in_reverse(payload)
        _restore_transaction_snapshots(payload)
        _write_journal_payload(journal, {**payload, "status": "cleaned", "recovered": "rolled_back"})
        return _result_from_journal(payload, status="cleaned")
    if status == "committed":
        pending = not _remove_recorded_trash(payload)
        if not pending:
            _write_journal_payload(journal, {**payload, "status": "cleaned"})
        return _result_from_journal(payload, status="committed" if pending else "cleaned")
    raise RestartTransactionError("重启事务状态无法自动恢复，请检查重启日志")
```

- [ ] **Step 8: Run transaction tests**

Run: `python -m pytest tests/test_md_restart_transaction_v0609.py -q`

Expected: archive, delete, rollback, recovery, confinement, and no-CPT tests PASS.

- [ ] **Step 9: Commit the transaction engine**

```bash
git add workflow/md_restart.py tests/test_md_restart_transaction_v0609.py
git commit -m "feat: commit production restarts transactionally"
```

---

### Task 4: Selective legacy and workflow-state invalidation

**Files:**
- Modify: `workflow/stage_status.py`
- Modify: `workflow/state_machine/store.py`
- Modify: `workflow/md_restart.py`
- Modify: `workflow/pipeline.py`
- Modify: `tests/test_md_restart_transaction_v0609.py`
- Modify: `tests/test_md_state_machine_v0541.py`

**Interfaces:**
- Produces: `mark_stages_stale(project_root: Path, stages: Collection[str], replicas: Collection[int], *, detail: str) -> Path | None`.
- Produces: `WorkflowStore.mark_stale(node_ids: Collection[str], *, detail: str) -> list[str]`.
- Consumes: `assert_restart_ready(project_root)` at workflow runtime creation.

- [ ] **Step 1: Add failing selective invalidation tests**

```python
def test_md_restart_marks_only_md_and_downstream_state_stale(tmp_path: Path) -> None:
    _write_passed_state(tmp_path, nodes=("npt:r001", "md:r001", "analysis", "report"))
    result = commit_restart(_restart_plan_with_outputs(tmp_path, retention="archive"))
    state = json.loads((tmp_path / "workflow_state.json").read_text(encoding="utf-8"))
    assert state["nodes"]["npt:r001"]["status"] == "passed"
    assert state["nodes"]["md:r001"]["status"] == "stale"
    assert state["nodes"]["analysis"]["status"] == "stale"
    assert state["nodes"]["report"]["status"] == "stale"
    assert result.earliest_stage == "md"

def test_npt_restart_marks_npt_descendants_but_keeps_nvt_passed(tmp_path: Path) -> None:
    plan = _restart_plan_with_outputs(
        tmp_path, retention="archive", changed_path="simulation.pressure_bar",
    )
    commit_restart(plan)
    state = json.loads((tmp_path / "workflow_state.json").read_text(encoding="utf-8"))
    assert state["nodes"]["nvt:r001"]["status"] == "passed"
    assert state["nodes"]["npt:r001"]["status"] == "stale"
    assert state["nodes"]["equilibration_gate:r001"]["status"] == "stale"
    assert state["nodes"]["md:r001"]["status"] == "stale"
```

- [ ] **Step 2: Run invalidation tests and verify they fail**

Run: `python -m pytest tests/test_md_restart_transaction_v0609.py -k "state_stale or npt_descendants" -q`

Expected: FAIL because state invalidation helpers do not exist.

- [ ] **Step 3: Implement locked state invalidation**

`mark_stages_stale()` atomically updates only matching legacy records and clears stale `files` fields. `WorkflowStore.mark_stale()` uses `_file_lock`, sets status/detail/update time for the exact supplied node IDs, preserves attempts/history, and appends one event per transition. The restart engine derives descendants from the stored `WorkflowDefinition` and includes `equilibration_gate`, `analysis`, and `report` after an affected simulation node.

```python
def mark_stages_stale(
    project_root: Path, stages: Collection[str], replicas: Collection[int], *, detail: str,
) -> Path | None:
    path = Path(project_root) / "stage_status.json"
    if not path.is_file():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    selected = {(str(stage), int(replica)) for stage in stages for replica in replicas}
    now = datetime.now(timezone.utc).isoformat()
    for record in payload.get("stages", {}).values():
        if (str(record.get("stage")), int(record.get("replica", 0))) in selected:
            record.update(status="stale", detail=detail, updated_at_utc=now)
            record.pop("files", None)
    _write_stage_status_atomic(path, payload)
    return path

def mark_stale(self, node_ids: Collection[str], *, detail: str) -> list[str]:
    with _file_lock(self.lock_path):
        state = self._read_state_unlocked(required=True)
        changed = _mark_exact_nodes_stale(state, set(node_ids), detail, utc_now())
        self._write_state_unlocked(state)
        for node_id in changed:
            self._event_unlocked({"time_utc": utc_now(), "node": node_id, "to": "stale", "detail": detail})
        return changed
```

- [ ] **Step 4: Guard every workflow runtime against unresolved transactions**

At the beginning of `create_runtime()` after resolving the project root:

```python
from .md_restart import assert_restart_ready

root = project_root(config)
assert_restart_ready(root)
```

This applies to validate, prepare, run, analyze, report-resume callers through their shared runtime path. Completed/cleaned journals are allowed.

- [ ] **Step 5: Run state-machine and restart tests**

Run: `python -m pytest tests/test_md_restart_transaction_v0609.py tests/test_md_state_machine_v0541.py tests/test_resume_recovery_v0571.py -q`

Expected: all selected tests PASS, including normal checkpoint resume.

- [ ] **Step 6: Commit state integration**

```bash
git add workflow/stage_status.py workflow/state_machine/store.py workflow/md_restart.py workflow/pipeline.py tests/test_md_restart_transaction_v0609.py tests/test_md_state_machine_v0541.py
git commit -m "feat: invalidate only superseded workflow stages"
```

---

### Task 5: Restart parameter-page state and plan presentation

**Files:**
- Modify: `app/gui/main_window.py`
- Create: `tests/test_md_restart_gui_v0609.py`

**Interfaces:**
- Consumes: `build_restart_plan()` and existing loaded project config.
- Produces: `ProjectPage._enter_restart_parameter_mode(retention: str) -> None`.
- Produces: `ProjectPage._restart_proposed_config() -> dict`.
- Produces: `ProjectPage._preview_and_commit_restart() -> None`.
- Produces: `format_restart_plan(plan: RestartPlan) -> str` in `workflow/md_restart.py` for GUI and logs.

- [ ] **Step 1: Add failing independent-button and availability tests**

```python
def test_project_page_has_independent_restart_action() -> None:
    page = gui.ProjectPage()
    assert page.restart_md_button.text() == "结束本次 MD／重新设置参数"
    assert not page.restart_md_button.isEnabled()

def test_failed_or_paused_project_enables_restart(tmp_path: Path) -> None:
    page = _loaded_project_page(tmp_path)
    page._set_restart_available(True)
    assert page.restart_md_button.isEnabled()
    assert page.resume_current_button.isEnabled()
```

- [ ] **Step 2: Run GUI tests and verify failure**

Run: `python -m pytest tests/test_md_restart_gui_v0609.py -q`

Expected: FAIL because the button and restart UI state do not exist.

- [ ] **Step 3: Add the independent button and explicit restart state**

Initialize:

```python
self._restart_baseline_config: dict | None = None
self._restart_retention: str | None = None
self._restart_id: str | None = None
self._restart_pending_after_stop = False
self._restart_commit_thread: QThread | None = None
self._restart_commit_worker: RestartCommitWorker | None = None
```

Create `restart_md_button` beside stop/resume, keep it disabled until a valid existing project reaches running/paused/failed/interrupted state, and disable it during preflight, parameterization, transaction commit, or a second restart.

- [ ] **Step 4: Add failing parameter hydration and proposal tests**

```python
def test_restart_mode_hydrates_existing_simulation_and_hardware(tmp_path: Path) -> None:
    config = _config(tmp_path, temperature_K=303, pressure_bar=1.0, production_time_ns=100)
    page = _loaded_project_page(tmp_path, config)
    page._enter_restart_parameter_mode("archive")
    assert page.temperature.value() == 303
    assert page.pressure.value() == 1.0
    assert page.duration_value.value() == 100
    assert page.workflow_tabs.currentIndex() == 0

def test_restart_proposal_patches_only_restart_editable_fields(tmp_path: Path) -> None:
    config = _config(tmp_path)
    page = _loaded_project_page(tmp_path, config)
    page._enter_restart_parameter_mode("archive")
    page.temperature.setValue(310)
    page.production_cuda_graphs.setChecked(False)
    proposed = page._restart_proposed_config()
    assert proposed["simulation"]["temperature_K"] == 310
    assert proposed["hardware"]["cuda_graphs"] is False
    assert proposed["components"] == config["components"]
    assert proposed["forcefield"] == config["forcefield"]
```

- [ ] **Step 5: Implement scoped parameter hydration/proposal**

Hydrate and patch these existing controls: temperature, pressure, timestep, HMR, EM steps/tolerance, NVT/NPT/production durations, trajectory/energy intervals, equilibration/production restraints and reason, stability gate, replicas, random seed, CPU/memory mode and value, GPU/device/target, benchmark options, parallel replicas, and both CUDA Graphs options. Keep structure, components, force field, box, solvent, ion, ligand, heme, and QM controls disabled during the production-restart edit mode; their baseline mapping is copied unchanged.

```python
def _restart_proposed_config(self) -> dict:
    if self._restart_baseline_config is None:
        raise ValueError("当前没有待重新设置的 MD")
    proposed = copy.deepcopy(self._restart_baseline_config)
    simulation = proposed.setdefault("simulation", {})
    simulation.update({
        "temperature_K": self.temperature.value(),
        "pressure_bar": self.pressure.value(),
        "timestep_fs": float(self.timestep.currentData() or 2.0),
        "mass_repartition_factor": 3.0 if self.hmr.isChecked() else 1.0,
        "minimization_steps": self.em_steps.value(),
        "em_force_tolerance_kj_mol_nm": self.em_force_tolerance.value(),
        "nvt_time_ps": self.nvt_time.value(),
        "npt_time_ps": self.npt_time.value(),
        "production_time_ns": self._duration_text(),
        "trajectory_interval_ps": self.trajectory_interval.value(),
        "energy_interval_ps": self.energy_interval.value(),
        "position_restraints": self.equilibration_restraints.isChecked(),
        "production_position_restraints": self.production_restraints.isChecked(),
        "production_restraint_reason": self.production_restraint_reason.text().strip(),
        "replicas": self.replicas.value(),
        "random_seed": self.random_seed.value(),
    })
    proposed["equilibration"] = {
        "require_stable_before_production": self.require_stable_npt.isChecked(),
    }
    proposed["hardware"].update(self._hardware_controls_config())
    return proposed
```

- [ ] **Step 6: Implement plan formatting and confirmation dialog**

`format_restart_plan()` returns Chinese plain text with sections `参数变化`, `每个重复的复用/重建`, `旧结果处理`, `文件数与大小`, and `最早执行阶段`. The dialog has only `确认重启` and `返回修改`; viewing it makes no filesystem change. On confirmation, move `commit_restart(plan)` to `RestartCommitWorker` on a `QThread`, disable all run actions, and route success/failure back to GUI-thread slots.

Construct the plan with the operation ID created before stopping:

```python
plan = build_restart_plan(
    self.project_root, self.config_path,
    self._restart_baseline_config, self._restart_proposed_config(),
    self._restart_retention, restart_id=self._restart_id,
)
```

```python
class RestartCommitWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, plan: RestartPlan) -> None:
        super().__init__()
        self.plan = plan

    @Slot()
    def run(self) -> None:
        try:
            result = commit_restart(self.plan)
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")
            return
        self.finished.emit(result)
```

- [ ] **Step 7: Add cancellation and plan-display assertions**

Monkeypatch the confirmation result to `返回修改`, snapshot all test-project files before/after, and assert no bytes or mtimes changed. Assert the displayed text includes a changed `303 K -> 310 K`, `NVT → NPT → MD`, archive/delete choice, and total byte count.

- [ ] **Step 8: Run GUI and transaction tests**

Run: `python -m pytest tests/test_md_restart_gui_v0609.py tests/test_md_restart_transaction_v0609.py -q`

Expected: all selected tests PASS.

- [ ] **Step 9: Commit the parameter and preview UI**

```bash
git add app/gui/main_window.py workflow/md_restart.py tests/test_md_restart_gui_v0609.py
git commit -m "feat: preview MD restart plans in the GUI"
```

---

### Task 6: Safe/forced stop choices and restart relaunch

**Files:**
- Modify: `app/gui/main_window.py`
- Modify: `tests/test_md_restart_gui_v0609.py`
- Modify: `tests/test_resume_dashboard_v0575.py`
- Modify: `tests/test_stop_resume_animation_v0530.py`

**Interfaces:**
- Produces: `ProjectPage._begin_md_restart() -> None`.
- Produces: `ProjectPage._force_stop_for_restart() -> None`.
- Extends: `ProjectPage.monitor_external_resume(project_root: Path, config_path: Path, config: dict, *, started_at: float, stop_callback: Callable[[], None], force_stop_callback: Callable[[], None]) -> None`.
- Consumes: `RestartCommitResult.earliest_stage` to launch `md_workflow.py resume --from <stage>`; omit `--from` for `prepare`.

- [ ] **Step 1: Add failing stop-choice tests**

```python
def test_running_restart_can_choose_safe_stop(tmp_path: Path, monkeypatch) -> None:
    page, process = _running_project_page(tmp_path)
    monkeypatch.setattr(page, "_choose_restart_stop_mode", lambda: "safe")
    page._begin_md_restart()
    assert stop_requested(stop_request_path(tmp_path, "workflow"))
    assert page._restart_pending_after_stop is True
    assert page._restart_retention is None
    assert process.terminate_calls == 0

def test_running_restart_can_choose_immediate_forced_stop(tmp_path: Path, monkeypatch) -> None:
    page, process = _running_project_page(tmp_path)
    monkeypatch.setattr(page, "_choose_restart_stop_mode", lambda: "force")
    page._begin_md_restart()
    assert process.terminate_calls == 1
    assert not stop_requested(stop_request_path(tmp_path, "workflow"))
    assert page._restart_retention is None
```

- [ ] **Step 2: Run stop-choice tests and verify failure**

Run: `python -m pytest tests/test_md_restart_gui_v0609.py -k "safe_stop or forced_stop" -q`

Expected: FAIL because restart-specific stop routing does not exist.

- [ ] **Step 3: Implement explicit stop and retention dialogs**

Use custom `QMessageBox` buttons so `安全停止`, `立即强制结束`, and `取消` are unambiguous. After stop choice, ask `归档旧结果`, `永久删除`, or `取消`; for delete, calculate/show confined file count and bytes and require a second confirmation. A cancellation clears pending restart state but does not resume or modify files.

```python
def _begin_md_restart(self) -> None:
    if not self.config_path or not self.active_config or not self.project_root:
        return
    if self.has_active_workflow():
        mode = self._choose_restart_stop_mode()
        if mode is None:
            self._clear_pending_restart()
            return
        self._restart_id = begin_restart_record(
            self.project_root, self.config_path, mode,
        )
        if mode == "safe":
            self._request_safe_stop_for_restart()
        else:
            self._force_stop_for_restart()
        return
    self._restart_id = begin_restart_record(
        self.project_root, self.config_path, "already-stopped",
    )
    record_restart_stopped(
        self.project_root, self._restart_id,
        actual_stop_mode="already-stopped", checkpoint_written=self._production_cpt_exists(),
    )
    retention = self._choose_restart_retention()
    if retention is None:
        return
    self._restart_retention = retention
    self._enter_restart_parameter_mode(retention)
```

When a safe or forced stop finishes, call `_choose_restart_retention()` and only then enter parameter mode. This preserves the approved ordering: stop choice first, old-result policy second, edit/preview third.

- [ ] **Step 4: Route safe-stop timeout without silently forcing**

When `_restart_pending_after_stop` is true, replace the old automatic 45-second terminate action with a dialog offering `继续等待`, `强制结束`, or `取消重新设置`. Ordinary safe pause keeps its current fallback behavior. The forced path calls `terminate()` on only the tracked `QProcess`, then `kill()` after five seconds only if the same process object remains running.

```python
def _restart_stop_timeout(self) -> None:
    if not self._restart_pending_after_stop:
        self._force_stop_workflow_parent()
        return
    choice = self._choose_restart_timeout_action()
    if choice == "wait":
        self._workflow_stop_fallback.start(45_000)
    elif choice == "force":
        self._force_stop_for_restart()
    else:
        self._restart_pending_after_stop = False
```

- [ ] **Step 5: Extend external-resume ownership callbacks**

Store both callbacks in `ProjectPage`. `MainWindow` supplies `_stop_resumed_project_for_restart` without a duplicate confirmation and `_force_stop_resumed_project_for_restart`, each acting only on `self.resume_process` and current `resume_project_root`. When the external process finishes, `finish_external_resume()` enters restart parameter mode instead of showing ordinary resume guidance when a restart is pending.

```python
def monitor_external_resume(
    self, project_root: Path, config_path: Path, config: dict, *,
    started_at: float, stop_callback, force_stop_callback,
) -> None:
    self._external_resume_stop_callback = stop_callback
    self._external_resume_force_stop_callback = force_stop_callback

def _force_stop_resumed_project_for_restart(self) -> None:
    process = self.resume_process
    if process is None or process.state() == QProcess.NotRunning:
        return
    process.terminate()
    QTimer.singleShot(5_000, lambda: process.kill() if process.state() != QProcess.NotRunning else None)
```

- [ ] **Step 6: Add failing post-commit launch tests**

```python
@pytest.mark.parametrize("stage,expected", [
    ("md", ["resume", "--from", "md"]),
    ("npt", ["resume", "--from", "npt"]),
    ("prepare", ["resume"]),
])
def test_commit_success_launches_existing_resume_path(stage, expected, tmp_path, monkeypatch) -> None:
    page = _loaded_project_page(tmp_path)
    calls = []
    monkeypatch.setattr(page, "_start_workflow_process", lambda args, *rest, **kw: calls.append(args))
    page._restart_committed(RestartCommitResult("id", "cleaned", None, stage, 2, False))
    assert _ordered_subsequence(calls[0], expected)
```

- [ ] **Step 7: Implement attempt display and resume command routing**

Reload `active_config` from the committed YAML, clear the workflow stop request, restore ordinary controls, display `第 2 次 MD 尝试`, and invoke the existing full telemetry path. Add `--from <earliest_stage>` for simulation stages; for `prepare`, use plain `resume` so `prepare_project()` rebuilds invalid upstream material before running.

```python
def _restart_committed(self, result: RestartCommitResult) -> None:
    self.active_config = load_config(self.config_path)
    clear_stop_request(self.project_root, "workflow")
    args = [str(ROOT / "md_workflow.py"), "resume", "--config", str(self.config_path)]
    if result.earliest_stage != "prepare":
        args.extend(["--from", result.earliest_stage])
    if not bool(self.active_config.get("free_energy", {}).get("enabled", False)):
        args.append("--skip-free-energy")
    self._start_workflow_process(
        args, "full",
        f"第 {result.attempt} 次 MD 尝试：从 {result.earliest_stage} 开始",
        "\n重启事务已提交；正在按已确认计划执行…",
    )
```

- [ ] **Step 8: Test ordinary pause/resume remains unchanged**

Run: `python -m pytest tests/test_md_restart_gui_v0609.py tests/test_resume_dashboard_v0575.py tests/test_stop_resume_animation_v0530.py -q`

Expected: restart tests and all existing safe-stop/resume tests PASS.

- [ ] **Step 9: Commit stop and relaunch integration**

```bash
git add app/gui/main_window.py tests/test_md_restart_gui_v0609.py tests/test_resume_dashboard_v0575.py tests/test_stop_resume_animation_v0530.py
git commit -m "feat: stop and relaunch production MD attempts"
```

---

### Task 7: End-to-end regressions, static checks, and v0.6.09 release

**Files:**
- Create: `tests/test_release_v0609.py`
- Create: `MODIFIED_FILES_V0609.md`
- Create: `PYTHON_TEST_REPORT_V0609.md`
- Modify: `version.py`
- Modify: `pyproject.toml`
- Modify: `app/__init__.py`
- Modify: `workflow/__init__.py`
- Modify: `packaging/installer.iss`
- Modify: `packaging/installer.nsi`
- Modify: `packaging/build_release_archives.py`
- Modify: `MODIFICATION_NOTES.md`

**Interfaces:**
- Consumes: completed Tasks 1–6.
- Produces: synchronized AutoGMX v0.6.09 identity, source archive, SHA-256 file, and verification evidence.

- [ ] **Step 1: Write the failing release contract**

```python
REQUIRED_V0609_PATHS = {
    "workflow/md_restart.py",
    "tests/test_md_restart_planning_v0609.py",
    "tests/test_md_restart_transaction_v0609.py",
    "tests/test_md_restart_gui_v0609.py",
    "docs/superpowers/specs/2026-09-04-transactional-md-restart-design.md",
    "docs/superpowers/plans/2026-09-04-transactional-md-restart.md",
    "MODIFIED_FILES_V0609.md",
    "PYTHON_TEST_REPORT_V0609.md",
}

def test_v0609_identity_is_exact_and_synchronized() -> None:
    assert version.__version__ == "0.6.09"
    assert app.__version__ == workflow.__version__ == version.__version__
    assert tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"] == "0.6.09"
```

Also assert both installer definitions and build-command examples use exactly `0.6.09`, and all required files appear in `build_release_archives.source_paths()`.

- [ ] **Step 2: Run release test and verify it fails on v0.6.08**

Run: `python -m pytest tests/test_release_v0609.py -q`

Expected: FAIL because release identity is still `0.6.08`.

- [ ] **Step 3: Synchronize release identity and packaging inputs**

Change all authoritative/fallback/installer identities to `0.6.09`. Add `MODIFIED_FILES_V0609.md` and `PYTHON_TEST_REPORT_V0609.md` to `SOURCE_FILES`; do not weaken existing v0.6.08 historical contracts. Record the new feature and safety behavior in `MODIFICATION_NOTES.md`.

```python
# version.py, app/__init__.py fallback, workflow/__init__.py fallback
__version__ = "0.6.09"

# pyproject.toml
version = "0.6.09"

# packaging/installer.iss and packaging/installer.nsi
#define AppVersion "0.6.09"
!define APP_VERSION "0.6.09"
```

- [ ] **Step 4: Run focused functional and compatibility suites**

Run:

```bash
python -m pytest tests/test_md_restart_planning_v0609.py tests/test_md_restart_transaction_v0609.py tests/test_md_restart_gui_v0609.py tests/test_md_state_machine_v0541.py tests/test_resume_recovery_v0571.py tests/test_stop_resume_animation_v0530.py tests/test_resume_dashboard_v0575.py tests/test_mdrun_cufft_recovery_v0608.py tests/test_release_v0609.py -q
```

Expected: all selected tests PASS.

- [ ] **Step 5: Run undefined-name and static checks**

Run:

```bash
python -m pyflakes workflow/md_restart.py workflow/stage_status.py workflow/state_machine/store.py workflow/pipeline.py app/gui/main_window.py
python -m compileall -q workflow app md_workflow.py
git diff --check
```

Expected: no undefined names, syntax errors, or whitespace errors.

- [ ] **Step 6: Run the full automated suite**

Run: `python -m pytest -q`

Expected: all tests PASS; only the repository's documented optional skips/warnings remain.

- [ ] **Step 7: Generate and verify the source archive**

Run:

```bash
python packaging/build_release_archives.py source --output-dir D:\gromacs
```

Verify `D:\gromacs\AutoGMX-Source-v0.6.09.zip` and `.sha256`, extract to a fresh temporary directory, assert the sole top-level directory is `AutoGMX-Source-v0.6.09`, import `version`, and rerun the three v0.6.09 focused restart test files from the extraction.

- [ ] **Step 8: Fill release evidence with exact observed results**

Record the focused/full pass counts, skips, warnings, elapsed times, archive size, SHA-256, extraction result, and remote-validation status in `PYTHON_TEST_REPORT_V0609.md`. List every changed file and responsibility in `MODIFIED_FILES_V0609.md`; do not claim remote success before it occurs.

- [ ] **Step 9: Commit the release**

```bash
git add version.py pyproject.toml app/__init__.py workflow/__init__.py packaging/installer.iss packaging/installer.nsi packaging/build_release_archives.py MODIFICATION_NOTES.md MODIFIED_FILES_V0609.md PYTHON_TEST_REPORT_V0609.md tests/test_release_v0609.py
git commit -m "release: publish AutoGMX 0.6.09"
```

---

### Task 8: Real M5 validation through UU

**Files:**
- Modify after observation only: `PYTHON_TEST_REPORT_V0609.md`

**Interfaces:**
- Consumes: the verified v0.6.09 archive and the user's M5 project on the UU remote computer.
- Produces: evidence for the actual `0 ps`, no-`md.cpt`, partial-production-output workflow without silently deleting remote files.

- [ ] **Step 1: Transfer and start the verified v0.6.09 release**

Use the authorized UU session and visible AutoGMX UI. Confirm the title shows `v0.6.09`, select M5's existing `config/project.yaml`, and verify the new restart action becomes enabled after the prior failed state is loaded.

- [ ] **Step 2: Preview the M5 archive plan without mutation**

Choose `归档旧结果`, keep the existing parameters, and open the preview. Verify it reports valid NPT reuse, MD restart, and the partial `09_md` files. Cancel once and confirm the old files remain at their original paths with unchanged sizes.

- [ ] **Step 3: Obtain fresh operation-specific confirmation**

Before committing any archive or deletion on the remote project, show the exact M5 project path, retention choice, file count, and total bytes to the user. Proceed only after a new explicit confirmation for this real operation.

- [ ] **Step 4: Commit archive and begin the new attempt**

After confirmation, commit archival, verify the timestamped `restart_archive` contains the old partial `md.xtc`, `md.edr`, `md.log`, and `md.tpr`, verify the live `09_md` is clean, and verify AutoGMX regenerates `md_runtime.mdp`/`md.tpr` from the valid NPT endpoint before starting a new production process.

- [ ] **Step 5: Validate progress and ordinary controls**

Verify physical MD time becomes greater than `0 ps`, a new `md.cpt` is eventually written, the GUI displays the new attempt number, and ordinary `安全停止并保留断点` followed by `从断点继续` still resumes the same new attempt.

- [ ] **Step 6: Record remote evidence and commit**

Add the exact observed paths, stop/restart choices, regenerated files, first positive physical time, checkpoint result, and any limitations to `PYTHON_TEST_REPORT_V0609.md`, then run `git diff --check` and commit:

```bash
git add PYTHON_TEST_REPORT_V0609.md
git commit -m "docs: record v0.6.09 M5 restart validation"
```

## Self-Review

- Spec coverage: Tasks 1–2 cover normalized parameter policy and validated per-replica reuse; Tasks 3–4 cover archive/delete transactions, confinement, journal recovery, and state invalidation; Tasks 5–6 cover all GUI states, stop choices, editing, plan confirmation, and relaunch; Tasks 7–8 cover regression, release, and real M5 validation.
- Safety coverage: no preview mutation, no global process kill, no direct destructive delete before commit, exact project confinement, rollback before commit, idempotent cleanup after commit, and no-CPT partial outputs are explicitly tested.
- Type consistency: `RestartPlan`, `RestartArtifact`, `RestartCommitResult`, `build_restart_plan`, `commit_restart`, `recover_restart_transaction`, and `assert_restart_ready` use the same signatures in all consuming tasks.
- Placeholder scan: no `TBD`, `TODO`, `implement later`, omitted function body, or unspecified generic test step remains.
