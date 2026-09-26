# AutoGMX v0.6.14 P0 Analysis Trust Layer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (- [ ]) syntax for tracking.

**Goal:** Add a provenance-bound, stale-safe AnalysisResult layer shared by both reports and the existing comparison feature, plus user-colored pairwise overlay plots.

**Architecture:** Existing GROMACS analysis producers remain numerically unchanged and are adapted into a frozen, versioned result registry. Artifacts are published through revisioned manifests, both report renderers consume the same snapshot and are checked through structured render traces, and the v0.6.13 comparison engine reads trusted series through a compatibility adapter. Qt remains confined to the GUI layer.

**Tech Stack:** Python 3.10+, dataclasses, pathlib, hashlib, JSON, pytest, NumPy, Matplotlib, PySide6, existing AutoGMX packaging scripts.

## Global Constraints

- The approved design is docs/superpowers/specs/2026-09-10-analysis-trust-layer-v0614-p0-design.md.
- Do not alter TPR, XTC, TRR, TNG, EDR, GRO, PDB, CPT, or currently running MD data.
- Keep the v0.6.13 numerical comparison and MD-analysis algorithms unchanged during P0.
- New provenance, manifest, result, registry, consistency, and legacy-adapter modules must import without Qt.
- A file existing on disk is never sufficient evidence of current SUCCESS.
- Unknown or unverifiable provenance is LEGACY_UNVERIFIED, never SUCCESS.
- Only SUCCESS and WARNING permit ordinary numeric scientific interpretation.
- SUSPECT ligand RMSD is diagnostic only and must not be described as dissociation.
- Store manifest paths as UTF-8 root-relative POSIX paths; drive letters and timestamps do not enter run_id.
- Overlay figures use native coordinates in the common valid range, one shared y-axis, no extrapolation, and no dual y-axis.
- Preserve Reference-vs-N behavior; each overlay artifact remains pairwise Reference-vs-one-Comparator.
- The user may specify every selected system color as #RRGGBB.
- Formal release requires both AutoGMX-Windows-v0.6.14.zip and AutoGMX-Linux-v0.6.14.tar.gz with SHA-256 files. Either platform failing fails the release.
- Do not use GUI automation. Validate GUI behavior through Qt tests; the user performs interactive verification.
- This source directory has no .git directory. Do not claim commits. End each task with the stated focused test checkpoint and record changed files in the final modification report.

---

## File Structure

### New production modules

- analysis/result_model.py: immutable statuses, warnings, failures, sampling metadata, and AnalysisResult.
- analysis/provenance.py: canonical JSON, full SHA-256 file identity, deterministic run_id, and RunProvenance.
- analysis/artifact_manifest.py: safe artifact registration, manifest revisions, atomic JSON publication, and snapshot paths.
- analysis/result_registry.py: expected-result tracking, dependency resolution, freeze/digest, and snapshot loading.
- analysis/report_consistency.py: structured render traces, strict overlap validation, and consistency report writing.
- analysis/legacy_result_adapter.py: mapping current unstructured producer outputs and old projects into explicit structured status.

### New schema documents

- docs/schemas/run-provenance-v1.schema.json
- docs/schemas/artifact-manifest-v1.schema.json
- docs/schemas/analysis-results-v1.schema.json
- docs/schemas/report-consistency-v1.schema.json

### Modified production files

- analysis/standalone.py: create and publish trusted standalone snapshots; remove stale PCA/FEL file gates.
- analysis/pipeline.py: create and publish per-project/per-replica snapshots; remove stale PCA/FEL file gates.
- analysis/scientific_report.py: render from frozen AnalysisResult data and emit a RenderTrace.
- workflow/reporting.py: remove direct XVG statistics and render final_report from the frozen snapshot.
- workflow/pipeline.py: validate trusted report reuse and publish the final consistency outcome.
- analysis/comparison.py: add color configuration and trusted snapshot source discovery without changing comparison math.
- analysis/comparison_plotting.py: apply user colors, crop overlay curves to the common range, and expose color-only rerendering.
- analysis/comparison_reporting.py: surface source run IDs, warnings, and plot colors.
- app/gui/analysis_comparison_panel.py: provide per-system color selection.
- app/gui/main_window.py: persist colors by dataset ID, freeze them into ComparisonRequest, and support color-only rerender.
- app/gui/comparison_worker.py: return the unchanged computed ComparisonResult tuple for safe rerendering.
- version.py, pyproject.toml, packaging/installer.nsi, packaging/installer.iss: v0.6.14 identity.

### New focused tests

- tests/test_analysis_result_model_v0614.py
- tests/test_analysis_provenance_v0614.py
- tests/test_analysis_artifact_manifest_v0614.py
- tests/test_analysis_result_registry_v0614.py
- tests/test_analysis_legacy_adapter_v0614.py
- tests/test_analysis_trust_standalone_v0614.py
- tests/test_analysis_trust_pipeline_v0614.py
- tests/test_report_consistency_v0614.py
- tests/test_analysis_comparison_trust_v0614.py
- tests/test_analysis_comparison_colors_v0614.py
- tests/test_analysis_comparison_color_gui_v0614.py
- tests/test_release_v0614.py

Existing related test files remain regression inputs and are modified only where the old tests intentionally construct unverified data:

- tests/test_scientific_report_v0524.py
- tests/test_real_report_regressions_v0533.py
- tests/test_analysis_comparison_v0613.py
- tests/test_analysis_comparison_plotting_v0613.py
- tests/test_analysis_comparison_gui_v0613.py
- tests/test_release_v0612.py
- tests/test_server_release_v0612.py
- tests/test_dual_platform_release_v0612.py

---

### Task 1: Define the immutable AnalysisResult contract

**Files:**
- Create: analysis/result_model.py
- Create: tests/test_analysis_result_model_v0614.py
- Create: docs/schemas/analysis-results-v1.schema.json

**Interfaces:**
- Consumes: Python standard library only.
- Produces: AnalysisStatus, AnalysisWarning, AnalysisFailure, FrameSamplingMetadata, AnalysisResult, freeze_json, thaw_json.

- [ ] **Step 1: Write failing model tests**

Add tests with these exact expectations:

    from analysis.result_model import (
        AnalysisFailure, AnalysisResult, AnalysisStatus, AnalysisWarning,
        FrameSamplingMetadata,
    )

    def valid_result(**changes):
        values = {
            "analysis_id": "rmsd",
            "object_id": "receptor_backbone",
            "run_id": "a" * 64,
            "execution_id": "11111111-1111-4111-8111-111111111111",
            "status": AnalysisStatus.SUCCESS,
            "statistics": {"mean": 0.21, "max": 0.44},
            "sampling": FrameSamplingMetadata(1001, 1001, 1001, 1, 0.0, 100000.0),
            "method": "gmx rms",
            "method_version": "2026.3",
            "analysis_definition_digest": "b" * 64,
        }
        values.update(changes)
        return AnalysisResult(**values)

    def test_only_success_and_warning_allow_interpretation():
        assert valid_result().allows_scientific_interpretation
        warning = valid_result(
            status=AnalysisStatus.WARNING,
            warnings=(AnalysisWarning("LIMITED", "limited sampling"),),
        )
        assert warning.allows_scientific_interpretation
        for status in (
            AnalysisStatus.SUSPECT, AnalysisStatus.INVALID,
            AnalysisStatus.FAILED, AnalysisStatus.BLOCKED,
            AnalysisStatus.SKIPPED, AnalysisStatus.NOT_APPLICABLE,
            AnalysisStatus.LEGACY_UNVERIFIED,
        ):
            failure = None
            if status in {AnalysisStatus.INVALID, AnalysisStatus.FAILED, AnalysisStatus.BLOCKED}:
                failure = AnalysisFailure("BROKEN", "not usable")
            item = valid_result(
                status=status,
                run_id=None if status is AnalysisStatus.LEGACY_UNVERIFIED else "a" * 64,
                execution_id=None if status is AnalysisStatus.LEGACY_UNVERIFIED else valid_result().execution_id,
                failure=failure,
                warnings=(AnalysisWarning("CHECK", "not interpretable"),),
            )
            assert not item.allows_scientific_interpretation

    def test_result_payload_is_deeply_immutable_and_round_trips():
        source = {"mean": 0.21, "nested": {"n": 4}}
        result = valid_result(statistics=source)
        source["nested"]["n"] = 99
        assert result.to_dict()["statistics"]["nested"]["n"] == 4
        assert AnalysisResult.from_dict(result.to_dict()).to_dict() == result.to_dict()

Also test blank IDs, WARNING without a warning, verified SUCCESS without run_id or execution_id, invalid sampling counts, and FAILED without AnalysisFailure.

- [ ] **Step 2: Run the focused test and verify RED**

Run:

    python -m pytest tests/test_analysis_result_model_v0614.py -q

Expected: collection fails because analysis.result_model does not exist.

- [ ] **Step 3: Implement the model**

Use this status and field contract:

    class AnalysisStatus(str, Enum):
        SUCCESS = "SUCCESS"
        WARNING = "WARNING"
        FAILED = "FAILED"
        SKIPPED = "SKIPPED"
        NOT_APPLICABLE = "NOT_APPLICABLE"
        BLOCKED = "BLOCKED"
        SUSPECT = "SUSPECT"
        INVALID = "INVALID"
        LEGACY_UNVERIFIED = "LEGACY_UNVERIFIED"

    @dataclass(frozen=True)
    class AnalysisWarning:
        code: str
        message: str

    @dataclass(frozen=True)
    class AnalysisFailure:
        reason_code: str
        message: str
        dependency_id: str | None = None
        downstream_effect: tuple[str, ...] = ()
        log_path: str | None = None

    @dataclass(frozen=True)
    class FrameSamplingMetadata:
        total_frames: int | None
        selected_frames: int | None
        analyzed_frames: int | None
        stride: int | None
        start_ps: float | None
        end_ps: float | None

    @dataclass(frozen=True)
    class AnalysisResult:
        analysis_id: str
        object_id: str
        run_id: str | None
        execution_id: str | None
        status: AnalysisStatus
        statistics: Mapping[str, object] = field(default_factory=dict)
        sampling: FrameSamplingMetadata | None = None
        warnings: tuple[AnalysisWarning, ...] = ()
        failure: AnalysisFailure | None = None
        method: str = ""
        method_version: str = ""
        analysis_definition_digest: str = ""
        dependencies: tuple[str, ...] = ()
        artifacts: tuple[str, ...] = ()
        details: Mapping[str, object] = field(default_factory=dict)

        @property
        def key(self) -> str:
            return f"{self.analysis_id}::{self.object_id}"

        @property
        def allows_scientific_interpretation(self) -> bool:
            return self.status in {AnalysisStatus.SUCCESS, AnalysisStatus.WARNING}

In __post_init__, deep-freeze statistics and details, normalize tuple fields, enforce lineage for all non-legacy results, require at least one warning for WARNING and SUSPECT, and require AnalysisFailure for FAILED, BLOCKED, and INVALID. Implement explicit to_dict and from_dict methods; do not serialize Enum repr strings.

Write the JSON schema with additionalProperties false for top-level result fields, the nine-value status enum, nullable lineage only for LEGACY_UNVERIFIED, and required analysis_id/object_id/status/statistics.

- [ ] **Step 4: Run model tests and schema syntax check**

Run:

    python -m pytest tests/test_analysis_result_model_v0614.py -q
    python -c "import json, pathlib; json.load(open(pathlib.Path('docs/schemas/analysis-results-v1.schema.json'), encoding='utf-8')); print('schema ok')"

Expected: all model tests pass and the schema prints schema ok.

- [ ] **Step 5: Record Task 1 checkpoint**

Record analysis/result_model.py, its schema, the test count, and the passing command in MODIFIED_FILES_V0614.md when that file is created in Task 14. Do not claim a Git commit.

---

### Task 2: Build deterministic RunProvenance

**Files:**
- Create: analysis/provenance.py
- Create: tests/test_analysis_provenance_v0614.py
- Create: docs/schemas/run-provenance-v1.schema.json

**Interfaces:**
- Consumes: mappings that identify input files, time range, atom count, and analysis objects.
- Produces:
  - canonical_json(value: object) -> str
  - digest_json(value: object) -> str
  - hash_file_sha256(path: Path) -> str
  - normalize_relative_path(root: Path, path: Path) -> str
  - build_run_id(...) -> str
  - build_run_provenance(...) -> RunProvenance

- [ ] **Step 1: Write failing provenance tests**

Cover full-file hashing, root containment, cross-platform path independence, and identity changes:

    def test_run_id_excludes_paths_timestamps_and_execution_id():
        common = {
            "identity_schema_version": 1,
            "tpr_sha256": "1" * 64,
            "source_trajectory_sha256": "2" * 64,
            "analysis_trajectory_sha256": "3" * 64,
            "start_ps": 0.0,
            "end_ps": 100000.0,
            "system_atom_count": 12034,
            "object_registry_digest": "4" * 64,
        }
        assert build_run_id(**common) == build_run_id(**dict(common))
        changed = dict(common, end_ps=90000.0)
        assert build_run_id(**common) != build_run_id(**changed)

    def test_normalized_paths_are_relative_and_posix(tmp_path):
        source = tmp_path / "data" / "md.xtc"
        source.parent.mkdir()
        source.write_bytes(b"trajectory")
        assert normalize_relative_path(tmp_path, source) == "data/md.xtc"
        with pytest.raises(ValueError, match="outside"):
            normalize_relative_path(tmp_path, tmp_path.parent / "other.xtc")

Construct two RunProvenance objects with identical hashes but different relative path strings, execution IDs, and timestamps; assert equal run_id and unequal execution_id. Test that every identity input mutation changes run_id.

- [ ] **Step 2: Run provenance tests and verify RED**

Run:

    python -m pytest tests/test_analysis_provenance_v0614.py -q

Expected: collection fails because analysis.provenance does not exist.

- [ ] **Step 3: Implement canonical identity**

Define:

    @dataclass(frozen=True)
    class FileProvenance:
        relative_path: str
        sha256: str
        size: int

    @dataclass(frozen=True)
    class RunProvenance:
        schema_version: int
        run_id: str
        project_id: str
        workflow_version: str
        analysis_version: str
        input_structure: FileProvenance | None
        tpr: FileProvenance
        source_trajectory: FileProvenance
        analysis_trajectory: FileProvenance
        system_atom_count: int
        trajectory_frames: int | None
        start_ps: float | None
        end_ps: float | None
        object_registry_digest: str
        execution_id: str
        generation_timestamp: str

build_run_id must hash sorted canonical JSON containing exactly:

    {
        "identity_schema_version": identity_schema_version,
        "tpr_sha256": tpr_sha256,
        "source_trajectory_sha256": source_trajectory_sha256,
        "analysis_trajectory_sha256": analysis_trajectory_sha256,
        "start_ps": start_ps,
        "end_ps": end_ps,
        "system_atom_count": system_atom_count,
        "object_registry_digest": object_registry_digest,
    }

hash_file_sha256 must stream the complete file in 1 MiB chunks. Do not use workflow.checkpoint.output_fingerprints because that function deliberately samples large outputs and includes modification time.

build_run_provenance accepts execution_id and generated_at overrides for tests; production defaults are UUID4 and timezone-aware UTC ISO-8601.

- [ ] **Step 4: Run provenance tests and schema check**

Run:

    python -m pytest tests/test_analysis_provenance_v0614.py -q
    python -c "import json; json.load(open('docs/schemas/run-provenance-v1.schema.json', encoding='utf-8')); print('schema ok')"

Expected: all tests pass.

- [ ] **Step 5: Record Task 2 checkpoint**

Record the full-hash behavior and cross-platform run_id test in the final modification report. Do not claim a commit.

---

### Task 3: Add safe, revisioned ArtifactManifest publication

**Files:**
- Create: analysis/artifact_manifest.py
- Create: tests/test_analysis_artifact_manifest_v0614.py
- Create: docs/schemas/artifact-manifest-v1.schema.json

**Interfaces:**
- Consumes: RunProvenance, AnalysisStatus, files inside one analysis root.
- Produces:
  - ArtifactRecord
  - ArtifactManifest
  - ArtifactManifestWriter.register_file(...)
  - ArtifactManifestWriter.finalize(...)
  - publish_manifest_revision(...)
  - atomic_write_json(...)

- [ ] **Step 1: Write failing artifact tests**

Use a real temporary tree and assert:

    writer = ArtifactManifestWriter(tmp_path, provenance)
    output = tmp_path / "rmsd" / "receptor_backbone.xvg"
    output.parent.mkdir()
    output.write_text("0 0.1\n1 0.2\n", encoding="utf-8")
    record = writer.register_file(
        output,
        analysis_id="rmsd",
        object_id="receptor_backbone",
        status=AnalysisStatus.SUCCESS,
        method="gmx rms",
        method_version="2026.3",
        analysis_definition_digest="b" * 64,
        dependencies=(),
        source_hashes={"tpr": provenance.tpr.sha256},
    )
    assert record.relative_path == "rmsd/receptor_backbone.xvg"
    assert record.execution_id == provenance.execution_id
    assert record.sha256 == hashlib.sha256(output.read_bytes()).hexdigest()

Also test missing files, empty files, traversal outside the root, symlinks or junctions where supported, duplicate relative paths, mismatched run/execution lineage, atomic replacement failure preserving the prior current manifest, and revision 2 referencing revision 1 by SHA-256.

- [ ] **Step 2: Run artifact tests and verify RED**

Run:

    python -m pytest tests/test_analysis_artifact_manifest_v0614.py -q

Expected: collection fails because analysis.artifact_manifest does not exist.

- [ ] **Step 3: Implement artifact records and manifest revisions**

Use these core fields:

    @dataclass(frozen=True)
    class ArtifactRecord:
        artifact_id: str
        run_id: str
        execution_id: str
        analysis_id: str
        object_id: str
        relative_path: str
        sha256: str
        size: int
        status: AnalysisStatus
        method: str
        method_version: str
        analysis_definition_digest: str
        dependencies: tuple[str, ...]
        source_hashes: Mapping[str, str]
        created_at: str

    @dataclass(frozen=True)
    class ArtifactManifest:
        schema_version: int
        run_id: str
        execution_id: str
        revision: int
        previous_manifest_sha256: str | None
        publication_state: str
        run_manifest_relative_path: str
        run_manifest_sha256: str
        results_relative_path: str
        results_sha256: str
        artifacts: tuple[ArtifactRecord, ...]

Store immutable revisions at:

    manifest/history/<execution_id>/revision-0001.json
    manifest/history/<execution_id>/revision-0002.json

Write the run manifest and result snapshot as immutable, revision-addressed files first. ArtifactManifest is the commit record: it names and hashes those immutable inputs. Consumers begin with artifact_manifest.json and accept the snapshot only after validating every referenced hash. Atomically replace only the current commit record and convenience run-manifest mirror:

    manifest/artifact_manifest.json
    manifest/run_manifest.json

Publish artifact_manifest.json last, so an interruption before that replace cannot expose a new committed snapshot. manifest/run_manifest.json is a convenience mirror and is not authoritative; consumers use the immutable run manifest referenced by artifact_manifest.json. Valid publication_state values are analysis_complete, reports_complete, and invalid. A later report revision keeps the same run_id/execution_id, includes the previous revision digest, and never edits an earlier revision.

artifact_id is the SHA-256 of canonical JSON containing run_id, execution_id, analysis_id, object_id, relative_path, and file sha256.

- [ ] **Step 4: Run artifact tests and schema check**

Run:

    python -m pytest tests/test_analysis_artifact_manifest_v0614.py -q
    python -c "import json; json.load(open('docs/schemas/artifact-manifest-v1.schema.json', encoding='utf-8')); print('schema ok')"

Expected: all tests pass.

- [ ] **Step 5: Record Task 3 checkpoint**

Record manifest revision paths, atomic rollback coverage, and safe-path tests. Do not claim a commit.

---

### Task 4: Implement the result registry and dependency rules

**Files:**
- Create: analysis/result_registry.py
- Create: tests/test_analysis_result_registry_v0614.py

**Interfaces:**
- Consumes: AnalysisResult instances with one run_id/execution_id.
- Produces:
  - AnalysisResultRegistry.expect(analysis_id, object_id)
  - AnalysisResultRegistry.register(result)
  - AnalysisResultRegistry.dependency(result_key, required=True)
  - AnalysisResultRegistry.freeze()
  - FrozenAnalysisResultRegistry.get(result_key)
  - FrozenAnalysisResultRegistry.to_dict()
  - write_frozen_registry(path, snapshot)
  - load_frozen_registry(path, expected_run_id=None, expected_execution_id=None)

- [ ] **Step 1: Write failing registry tests**

Add tests for uniqueness, synthesized failure, dependency propagation, and deterministic digest:

    registry = AnalysisResultRegistry("a" * 64, EXECUTION_ID)
    registry.expect("pca_projection", "receptor_backbone")
    snapshot = registry.freeze()
    missing = snapshot.get("pca_projection::receptor_backbone")
    assert missing.status is AnalysisStatus.FAILED
    assert missing.failure.reason_code == "RESULT_NOT_RECORDED"

    registry = AnalysisResultRegistry("a" * 64, EXECUTION_ID)
    registry.register(success_result("pca_projection", "receptor_backbone"))
    with pytest.raises(ValueError, match="duplicate"):
        registry.register(success_result("pca_projection", "receptor_backbone"))

    blocked = registry.blocked_from_dependency(
        analysis_id="free_energy_landscape",
        object_id="pc1_pc2",
        dependency=failed_result("pca_projection", "receptor_backbone"),
    )
    assert blocked.status is AnalysisStatus.BLOCKED
    assert blocked.failure.dependency_id == "pca_projection::receptor_backbone"

Also test that WARNING satisfies a required dependency and propagates DEPENDENCY_WARNING, optional missing dependencies produce WARNING/DEPENDENCY_OMITTED, and FAILED/INVALID/SUSPECT/LEGACY_UNVERIFIED block required dependencies.

- [ ] **Step 2: Run registry tests and verify RED**

Run:

    python -m pytest tests/test_analysis_result_registry_v0614.py -q

Expected: collection fails because analysis.result_registry does not exist.

- [ ] **Step 3: Implement mutable-to-frozen registry flow**

Implement a mutable registry with an expected-key set. freeze must:

1. Synthesize FAILED/RESULT_NOT_RECORDED for every absent expected key.
2. Sort results by key.
3. Deep-freeze every result.
4. Compute result_set_digest from canonical JSON of schema_version, run_id, execution_id, and ordered result payloads.

Define:

    @dataclass(frozen=True)
    class FrozenAnalysisResultRegistry:
        schema_version: int
        run_id: str | None
        execution_id: str | None
        result_set_digest: str
        results: tuple[AnalysisResult, ...]

load_frozen_registry must reject malformed JSON, duplicate keys, a stored digest mismatch, a result lineage mismatch, and an unexpected run/execution ID. It must never scan sibling files as a fallback.

- [ ] **Step 4: Run registry and model tests**

Run:

    python -m pytest tests/test_analysis_result_model_v0614.py tests/test_analysis_result_registry_v0614.py -q

Expected: all tests pass.

- [ ] **Step 5: Record Task 4 checkpoint**

Record registry digest and dependency-propagation coverage. Do not claim a commit.

---

### Task 5: Adapt current outputs and legacy projects explicitly

**Files:**
- Create: analysis/legacy_result_adapter.py
- Create: tests/test_analysis_legacy_adapter_v0614.py
- Modify: analysis/scientific_report.py only to expose existing analyze_figure for adapter use without executing it from a renderer in later tasks.

**Interfaces:**
- Consumes: existing selected analyses, standard analysis_outcomes, per-output provenance, figure_records, basin data, RunProvenance, and an ArtifactManifestWriter.
- Produces:
  - canonical_analysis_id(analysis, target, path, provenance) -> str
  - adapt_current_analysis(...) -> AnalysisSnapshotDraft
  - resolve_com_source(output_root, manifest) -> ResolvedSource
  - load_snapshot_or_legacy(output_root) -> SnapshotLoadResult
  - outcome_was_produced(outcomes, analysis, target) -> bool

- [ ] **Step 1: Write failing adapter tests**

Test the exact status mapping:

    produced          -> SUCCESS
    not-applicable    -> NOT_APPLICABLE
    failed            -> FAILED
    upstream-missing  -> BLOCKED
    unknown text      -> INVALID

Test filename-derived IDs:

    hbond receptor_ligand_count.xvg                 -> hbond_count
    hbond receptor_ligand_distance_distribution.xvg -> hbond_distance
    contacts receptor_ligand_minimum_distance.xvg   -> contacts_minimum_distance
    contacts receptor_ligand_contact_count.xvg      -> contacts_contact_count
    distance receptor_ligand_com.xvg                -> distance_com
    pca target pc1-pc2-projection                   -> pca_projection

Add COM precedence tests:

    manifest entry
      beats distance/receptor_ligand_com.xvg
      beats legacy distance/protein_ligand_com.xvg

With no manifest and both COM names present, assert LEGACY_UNVERIFIED, reason AMBIGUOUS_LEGACY_COM_SOURCE, and no imported statistics. With an invalid new manifest, assert INVALID and no legacy fallback.

Add a ligand RMSD fixture with max 47.0 nm and minimum box dimension 8.0 nm; assert SUSPECT, warning code POSSIBLE_PBC_FIT_INDEX_ARTIFACT, and allows_scientific_interpretation is false.

- [ ] **Step 2: Run adapter tests and verify RED**

Run:

    python -m pytest tests/test_analysis_legacy_adapter_v0614.py -q

Expected: collection fails because analysis.legacy_result_adapter does not exist.

- [ ] **Step 3: Implement the boundary adapter**

Define:

    @dataclass
    class AnalysisSnapshotDraft:
        provenance: RunProvenance
        registry: AnalysisResultRegistry
        artifacts: ArtifactManifestWriter
        result_keys_by_source: dict[str, str]

        def freeze(self) -> FrozenAnalysisResultRegistry:
            return self.registry.freeze()

    @dataclass(frozen=True)
    class SnapshotLoadResult:
        status: AnalysisStatus
        snapshot: FrozenAnalysisResultRegistry | None
        failure: AnalysisFailure | None

adapt_current_analysis must parse every numerical file at most once. It may call the existing scientific_report.analyze_figure before report rendering and store its returned statistics and narrative fields in AnalysisResult.details. The later report renderer retrieves these fields and must not call analyze_figure.

For every produced path, require matching per-output provenance, register the file, and attach its artifact_id to the result. Missing output for a produced outcome becomes INVALID/DECLARED_ARTIFACT_MISSING.

For selected PCA/FEL analyses, register these required dependencies:

    pca_projection
      -> free_energy_landscape
      -> free_energy_basins

If an upstream current outcome is not SUCCESS/WARNING, construct BLOCKED downstream results even if old output files exist.

load_snapshot_or_legacy follows fail-closed order:

1. Valid run manifest plus artifact manifest plus analysis_results.json: return SnapshotLoadResult(SUCCESS, snapshot, None).
2. Any new trust file exists but the set is invalid or incomplete: return SnapshotLoadResult(INVALID, None, failure); do not synthesize a run_id and do not scan legacy files.
3. No trust files: adapt visible old records only as a frozen LEGACY_UNVERIFIED snapshot and return SnapshotLoadResult(LEGACY_UNVERIFIED, snapshot, None).

- [ ] **Step 4: Run adapter, model, manifest, and registry tests**

Run:

    python -m pytest tests/test_analysis_result_model_v0614.py tests/test_analysis_provenance_v0614.py tests/test_analysis_artifact_manifest_v0614.py tests/test_analysis_result_registry_v0614.py tests/test_analysis_legacy_adapter_v0614.py -q

Expected: all tests pass.

- [ ] **Step 5: Record Task 5 checkpoint**

Record status mapping, COM resolution, legacy fail-closed behavior, and ligand-RMSD suppression evidence. Do not claim a commit.

---

### Task 6: Add structured report consistency primitives

**Files:**
- Create: analysis/report_consistency.py
- Create: tests/test_report_consistency_v0614.py
- Create: docs/schemas/report-consistency-v1.schema.json

**Interfaces:**
- Consumes: two structured ReportRenderTrace objects.
- Produces:
  - RenderedResult
  - ReportRenderTrace
  - ConsistencyIssue
  - ReportConsistencyReport
  - validate_report_consistency(...)
  - write_report_consistency(...)

- [ ] **Step 1: Write failing consistency tests**

Create traces from one frozen snapshot and test:

    result = validate_report_consistency(final_trace, detailed_trace, current_execution=True)
    assert result.status == "PASS"
    assert result.issues == ()

Then test:

- different run_id returns REPORT_SOURCE_MISMATCH and numeric_comparison_performed false;
- same current execution with different execution_id is a hard failure;
- SUCCESS versus FAILED is a hard failure;
- mean values differing beyond rel_tol 1e-5 and abs_tol 1e-8 are a hard failure;
- values differing only inside that serialization tolerance pass;
- object_id, frame count, time range, and warnings must match;
- scientific_interpretation true for SUSPECT/FAILED/BLOCKED/INVALID/LEGACY_UNVERIFIED is a hard failure;
- non-overlapping detailed-only results are permitted when both traces carry the same complete result_set_digest.

- [ ] **Step 2: Run consistency tests and verify RED**

Run:

    python -m pytest tests/test_report_consistency_v0614.py -q

Expected: collection fails because analysis.report_consistency does not exist.

- [ ] **Step 3: Implement trace and validator types**

Define:

    @dataclass(frozen=True)
    class RenderedResult:
        result_key: str
        status: AnalysisStatus
        statistics: Mapping[str, object]
        sampling: FrameSamplingMetadata | None
        warnings: tuple[AnalysisWarning, ...]
        artifact_ids: tuple[str, ...]
        scientific_interpretation: bool

    @dataclass(frozen=True)
    class ReportRenderTrace:
        schema_version: int
        renderer_id: str
        run_id: str | None
        execution_id: str | None
        result_set_digest: str
        rendered_results: tuple[RenderedResult, ...]

    @dataclass(frozen=True)
    class ReportConsistencyReport:
        status: str
        numeric_comparison_performed: bool
        issues: tuple[ConsistencyIssue, ...]

The validator compares structured values only. It must never read Markdown or infer values from prose. write_report_consistency writes canonical UTF-8 JSON atomically.

- [ ] **Step 4: Run consistency tests and schema check**

Run:

    python -m pytest tests/test_report_consistency_v0614.py -q
    python -c "import json; json.load(open('docs/schemas/report-consistency-v1.schema.json', encoding='utf-8')); print('schema ok')"

Expected: all tests pass.

- [ ] **Step 5: Record Task 6 checkpoint**

Record the exact numeric tolerance and all hard-failure categories. Do not claim a commit.

---

### Task 7: Make MD_analysis_report a pure renderer

**Files:**
- Modify: analysis/scientific_report.py:1880-end
- Modify: tests/test_scientific_report_v0524.py
- Modify: tests/test_real_report_regressions_v0533.py
- Create: tests/test_analysis_scientific_report_trust_v0614.py

**Interfaces:**
- Consumes: FrozenAnalysisResultRegistry and existing non-numeric simulation metadata.
- Produces: MD_analysis_report.md/html/pdf, report_manifest.json, MD_analysis_report_trace.json.

- [ ] **Step 1: Write failing renderer tests**

Construct a frozen registry with SUCCESS, WARNING, SUSPECT, FAILED, and NOT_APPLICABLE results. Call:

    report = generate_scientific_report(
        tmp_path,
        inputs,
        selected,
        standard,
        figure_records,
        basins=basins,
        result_snapshot=snapshot,
    )

Assert:

- report contains run_id, execution_id, and result_set_digest;
- SUCCESS numbers are shown;
- WARNING numbers and warning text are shown together;
- SUSPECT diagnostics are labelled and do not appear in the scientific conclusion;
- FAILED/NOT_APPLICABLE show reasons without a normal mean;
- MD_analysis_report_trace.json exactly reflects rendered values.

Monkeypatch analysis.scientific_report.analyze_figure to raise AssertionError and verify generation still succeeds when result_snapshot is supplied. This proves the renderer no longer recalculates.

- [ ] **Step 2: Run focused report tests and verify RED**

Run:

    python -m pytest tests/test_analysis_scientific_report_trust_v0614.py -q

Expected: generate_scientific_report rejects result_snapshot or calls analyze_figure.

- [ ] **Step 3: Refactor the renderer**

Extend the signature with a keyword-only argument:

    result_snapshot: FrozenAnalysisResultRegistry | None = None

When supplied, build tables, captions, statistics, warnings, and narrative solely from AnalysisResult fields. For figure ordering, use the adapter-provided result_keys_by_source stored in result details; do not recalculate.

When result_snapshot is None, call the legacy adapter and place this warning before all results:

    Legacy project: result provenance is unverified. Numeric scientific interpretation is suppressed until the analysis is rerun.

Write MD_analysis_report_trace.json beside the report and include its path plus run_id, execution_id, and result_set_digest in report_manifest.json.

Keep the old function return mapping keys so callers and packaging remain compatible.

- [ ] **Step 4: Run scientific-report regressions**

Run:

    python -m pytest tests/test_analysis_scientific_report_trust_v0614.py tests/test_scientific_report_v0524.py tests/test_real_report_regressions_v0533.py tests/test_big_thesis_reporting_v0605.py -q

Expected: all tests pass; old fixtures either provide a trusted snapshot or assert the explicit legacy warning.

- [ ] **Step 5: Record Task 7 checkpoint**

Record proof that analyze_figure is not invoked by the trusted renderer. Do not claim a commit.

---

### Task 8: Publish trusted standalone-analysis snapshots

**Files:**
- Modify: analysis/standalone.py:915-1070, 1371-1938
- Create: tests/test_analysis_trust_standalone_v0614.py
- Modify: tests/test_standalone_analysis_v055.py

**Interfaces:**
- Consumes: Task 1-7 trust APIs and existing standalone producer outputs.
- Produces: manifest/run_manifest.json, manifest/artifact_manifest.json, results/analysis_results.json, history revisions, and a trusted MD report.

- [ ] **Step 1: Write failing standalone transaction tests**

Use the existing fake runner pattern and verify:

- a successful run publishes all three current trust JSON files;
- run_id includes input and processed-trajectory content but excludes absolute paths;
- analysis_summary.json records trust_snapshot and result_set_digest;
- a forced second execution in the same output directory fails PCA while old pc1_pc2/FEL/basin files remain;
- the second snapshot marks pca_projection FAILED and FEL/basins BLOCKED;
- neither report trace nor artifact manifest references the old FEL/basin files;
- a crash before publish leaves the prior current manifest/result snapshot byte-identical.

- [ ] **Step 2: Run standalone trust tests and verify RED**

Run:

    python -m pytest tests/test_analysis_trust_standalone_v0614.py -q

Expected: trust files are absent and stale FEL behavior fails.

- [ ] **Step 3: Integrate provenance before reporting**

After preprocess_trajectory returns processed["fitted"], calculate:

    object_registry = {
        "receptor_group": receptor_group,
        "ligand_resnames": list(inputs.ligand_resnames),
        "primary_ligand_resname": inputs.primary_ligand_resname,
        "multimer_mode": multimer_mode,
        "aggregate_group": aggregate_group,
    }

Use the resolved frame-zero GRO for system_atom_count, inputs.topology for TPR, inputs.trajectory for source trajectory, and processed["fitted"] for analysis trajectory.

Replace both standalone FEL gates:

    if selected and pc12.is_file()

with:

    if outcome_was_produced(
        standard.get("analysis_outcomes", ()),
        "pca",
        "pc1-pc2-projection",
    )

If false, do not invoke free_energy_landscape or analyze_energy_landscape. Register BLOCKED results with dependency pca_projection.

Build the draft, freeze it, generate the scientific report from the frozen snapshot, register the report and summary artifacts, then atomically publish revision 1 with publication_state analysis_complete.

- [ ] **Step 4: Make cache reuse trust-aware**

For a v0.6.14 cache hit, require valid run, artifact, and result manifests and unchanged hashes; reuse the prior frozen snapshot and its execution_id instead of inventing a new analysis execution.

For an old cache with no trust files, preserve the files but return an explicit legacy-unverified summary. Do not create a trusted current manifest without actual reanalysis.

Add the trust JSON paths to _summary_output_paths so a trusted cache detects their removal or modification.

- [ ] **Step 5: Run standalone and cache regressions**

Run:

    python -m pytest tests/test_analysis_trust_standalone_v0614.py tests/test_standalone_analysis_v055.py tests/test_log_issue_completion_v0610.py -q

Expected: all tests pass.

- [ ] **Step 6: Record Task 8 checkpoint**

Record the two-execution stale fixture and the unchanged prior-manifest crash test. Do not claim a commit.

---

### Task 9: Publish trusted full-pipeline and replica snapshots

**Files:**
- Modify: analysis/pipeline.py:319-840, 965-1140
- Create: tests/test_analysis_trust_pipeline_v0614.py
- Modify: tests/test_ensemble_analysis_v0593.py
- Modify: tests/test_resume_recovery_v0571.py

**Interfaces:**
- Consumes: the same Task 1-8 trust APIs.
- Produces: one trusted snapshot per analysis root and explicit snapshot references in top-level ensemble summaries.

- [ ] **Step 1: Write failing pipeline tests**

Test:

- one-replica project output contains a trusted snapshot and trusted scientific report;
- every replica_NNN directory in a multi-replica run has its own run_id/execution_id/result digest;
- top-level analysis_summary.json contains an ordered analysis_result_snapshots list;
- an adopted pre-v0.6.14 checkpoint remains readable but is LEGACY_UNVERIFIED;
- failed current PCA cannot trigger FEL or basins through an old pc1_pc2.xvg;
- clustering and other existing numerical results remain unchanged.

- [ ] **Step 2: Run pipeline trust tests and verify RED**

Run:

    python -m pytest tests/test_analysis_trust_pipeline_v0614.py -q

Expected: trust references are absent and stale PCA gates still use file existence.

- [ ] **Step 3: Integrate per-replica trust publication**

In _analyze_replica, build RunProvenance from tpr, xtc, processed["fitted"], selected time range, parsed coordinate atom count, and the existing figure/report object context.

Use outcome_was_produced for both FEL and basin eligibility. The current pca_projection result is the only accepted dependency.

Freeze results before generate_scientific_report, pass result_snapshot, then register summary and report artifacts and publish the analysis_complete revision.

For replicas, keep each replica snapshot independent. In the top-level summary record:

    "analysis_result_snapshots": [
        {
            "replica": 1,
            "path": "replica_001/results/analysis_results.json",
            "run_id": "...",
            "execution_id": "...",
            "result_set_digest": "..."
        }
    ]

Do not combine frames from different replicas into one run_id.

Existing aggregate replica statistics are outside the P0 single-run trust contract. Preserve them as explicitly LEGACY_UNVERIFIED compatibility content and suppress automatic scientific interpretation in both reports; do not assign them a synthetic current run_id. A later replica-statistics phase may introduce a separately reviewed multi-run provenance model.

- [ ] **Step 4: Make checkpoint adoption explicit**

When _load_resumable_replica_summary returns a summary:

- load and verify its trusted snapshot when present;
- if trust files are absent, add trust_status LEGACY_UNVERIFIED;
- never infer current SUCCESS from the checkpoint marker alone;
- preserve the existing project and require reanalysis before strict comparison.

- [ ] **Step 5: Run pipeline, ensemble, and recovery tests**

Run:

    python -m pytest tests/test_analysis_trust_pipeline_v0614.py tests/test_ensemble_analysis_v0593.py tests/test_resume_recovery_v0571.py tests/test_analysis_upgrade_v0532.py -q

Expected: all tests pass.

- [ ] **Step 6: Record Task 9 checkpoint**

Record single- and multi-replica snapshot evidence and stale PCA/FEL suppression. Do not claim a commit.

---

### Task 10: Migrate final_report and enforce dual-report validation

**Files:**
- Modify: workflow/reporting.py:21-300
- Modify: workflow/pipeline.py:1940-2020
- Create: tests/test_final_report_trust_v0614.py
- Extend: tests/test_report_consistency_v0614.py
- Modify: tests/test_figure_reporting_v0533.py

**Interfaces:**
- Consumes: FrozenAnalysisResultRegistry and MD_analysis_report_trace.json.
- Produces: final_report.md/html, final_report_trace.json, analysis/evidence/report_consistency.json, reports_complete manifest revision.

- [ ] **Step 1: Write failing final-report tests**

Build one snapshot containing:

- rmsd::receptor_backbone SUCCESS;
- rmsd::ligand_after_protein_fit SUSPECT;
- gyration::receptor WARNING;
- hbond_count::receptor-ligand NOT_APPLICABLE;
- distance_com::receptor-ligand SUCCESS using receptor_ligand_com.xvg.

Assert:

- final_report shows the same RMSD/Rg/COM fields as the detailed trace;
- ligand RMSD is labelled suspect and cannot say escaped or dissociated;
- H-bond has no numeric mean;
- workflow.reporting._xvg_stats is absent;
- final_report_trace.json carries the same result_set_digest;
- ReportConsistencyValidator publishes PASS;
- a deliberate status or number mismatch prevents the reports_complete revision.

- [ ] **Step 2: Run final-report tests and verify RED**

Run:

    python -m pytest tests/test_final_report_trust_v0614.py tests/test_report_consistency_v0614.py -q

Expected: final_report still parses XVG and emits no trace.

- [ ] **Step 3: Replace file maps with registry queries**

Delete _xvg_stats and the stats_files path map. Add:

    def generate_report(
        project_root: Path,
        config: Mapping[str, Any],
        *,
        result_snapshot: FrozenAnalysisResultRegistry | None = None,
    ) -> tuple[Path, Path]:

When result_snapshot is None, call load_snapshot_or_legacy on the representative analysis root. Query canonical analysis_id and object_id keys produced by Task 5. Render numbers only when result.allows_scientific_interpretation.

For projects with multiple replicas, use replica_001 only for the two reports' overlapping single-run fields and identify it explicitly as the representative run. Existing across-replica aggregates remain visible only in a LEGACY_UNVERIFIED compatibility section without normal interpretation, matching the Task 9 P0 boundary.

Use the current manifest COM record. Do not probe protein_ligand_com.xvg from this renderer.

Write final_report_trace.json atomically in reports/.

- [ ] **Step 4: Replace mtime report adoption with trust validation**

In workflow.pipeline.report:

- include run_manifest.json, artifact_manifest.json, analysis_results.json, and MD_analysis_report_trace.json in report inputs;
- reuse final reports only when their trace digest matches the current frozen snapshot and the report checkpoint output hashes remain valid;
- remove the mtime-only adopt_existing branch for trusted projects;
- preserve legacy reports without promoting them to current trusted success.

After both reports exist, call validate_report_consistency. On PASS, write analysis/evidence/report_consistency.json, register final report/trace/consistency artifacts in a new immutable manifest revision, and atomically publish reports_complete.

On a current-execution hard failure, preserve diagnostics, mark the revision invalid, and raise ValidationError.

- [ ] **Step 5: Run report and workflow regressions**

Run:

    python -m pytest tests/test_final_report_trust_v0614.py tests/test_report_consistency_v0614.py tests/test_figure_reporting_v0533.py tests/test_real_report_regressions_v0533.py tests/test_md_state_machine_v0541.py -q

Expected: all tests pass.

- [ ] **Step 6: Record Task 10 checkpoint**

Record before/after overlapping report values and consistency JSON. Do not claim a commit.

---

### Task 11: Point v0.6.13 comparison discovery at trusted snapshots

**Files:**
- Modify: analysis/comparison.py:24-170, 230-430, 1366-1506
- Modify: analysis/comparison_reporting.py
- Create: tests/test_analysis_comparison_trust_v0614.py
- Modify: tests/test_analysis_comparison_v0613.py
- Modify: tests/test_analysis_comparison_reporting_v0613.py

**Interfaces:**
- Consumes: per-dataset FrozenAnalysisResultRegistry plus registered numeric-series artifacts.
- Produces: existing SeriesSource and ComparisonResult objects with source run/execution/result IDs in provenance.

- [ ] **Step 1: Write failing trusted-comparison tests**

Test:

- trusted SUCCESS and WARNING series are discoverable;
- every SeriesSource provenance includes run_id, execution_id, result_key, artifact_id, artifact_sha256, metric definition, unit, and warnings;
- FAILED/BLOCKED/SUSPECT/INVALID produce diagnostic sources and no comparison number;
- LEGACY_UNVERIFIED cannot enter strict quantitative comparison;
- an invalid new manifest does not fall back to analysis_summary.json;
- existing comparison means, SDs, medians, alignment, bootstrap CI, CSV columns, and status math remain byte-for-byte equivalent for trusted fixtures.

- [ ] **Step 2: Run comparison trust tests and verify RED**

Run:

    python -m pytest tests/test_analysis_comparison_trust_v0614.py -q

Expected: discovery still reads analysis_summary.json and raw path provenance.

- [ ] **Step 3: Add the trusted-source adapter**

Extend ComparisonDatasetResult with:

    result_snapshot_path: Path | None = None

discover_metric_sources first calls load_snapshot_or_legacy. INVALID with no snapshot becomes diagnostic sources and never falls back. Map canonical result IDs to the existing MetricSeriesKey values and load series only from artifact IDs registered by the result.

Keep compare_series, compare_rmsf, bootstrap functions, percentage changes, and direction language unchanged.

When a dataset is legacy-unverified, emit status legacy_unverified with the message:

    Re-run this dataset with AutoGMX v0.6.14 or later before trusted comparison.

Include source run IDs and warnings in comparison_summary.json, CSV warning fields, and the comparison report.

- [ ] **Step 4: Run comparison regression suites**

Run:

    python -m pytest tests/test_analysis_comparison_trust_v0614.py tests/test_analysis_comparison_v0613.py tests/test_analysis_comparison_reporting_v0613.py tests/test_analysis_comparison_acceptance_v0613.py -q

Expected: all tests pass and v0.6.13 numerical fixtures are unchanged.

- [ ] **Step 5: Record Task 11 checkpoint**

Record the numerical equivalence fixture and legacy comparison suppression. Do not claim a commit.

---

### Task 12: Add user-colored, common-range pairwise overlays

**Files:**
- Modify: analysis/comparison.py:24-74, ComparisonResult metadata, ComparisonRunResult
- Modify: analysis/comparison_plotting.py:22-225, 325-397
- Create: tests/test_analysis_comparison_colors_v0614.py
- Modify: tests/test_analysis_comparison_plotting_v0613.py

**Interfaces:**
- Consumes: validated system color pairs in ComparisonRequest.
- Produces: pairwise overlay PNG/SVG plus existing PDF/TIFF formats, plot style provenance, and color-only rerender function.

- [ ] **Step 1: Write failing request/color tests**

Extend request fixtures to exercise:

    request = ComparisonRequest(
        reference_dataset_id="WT",
        comparator_dataset_ids=("M1",),
        metrics=("rmsd",),
        output_root=tmp_path,
        system_colors=(("WT", "#123456"), ("M1", "#ABCDEF")),
    )
    request.validate()
    assert request.color_for("WT") == "#123456"
    assert request.color_for("M1") == "#ABCDEF"

Reject malformed colors such as red, #12345, #GG0000, blank explicit values, duplicate dataset color rows, and color rows for datasets outside the request.

Render a result whose reference spans 0-100 ns and comparator spans 20-80 ns. Inspect Matplotlib line objects before saving and assert:

- exactly two series;
- x ranges are both cropped to 20-80 ns;
- colors are #123456 and #ABCDEF;
- first line is solid and second dashed;
- labels identify WT and M1;
- one shared axes object and no secondary y-axis.

- [ ] **Step 2: Run color tests and verify RED**

Run:

    python -m pytest tests/test_analysis_comparison_colors_v0614.py -q

Expected: ComparisonRequest rejects system_colors or plots retain hard-coded colors.

- [ ] **Step 3: Implement request color validation**

Add:

    _HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")

    @dataclass(frozen=True)
    class ComparisonRequest:
        reference_dataset_id: str
        comparator_dataset_ids: tuple[str, ...]
        metrics: tuple[str, ...]
        output_root: Path
        bootstrap_seed: int = 20260909
        bootstrap_replicates: int = 2000
        block_length: int | None = None
        system_colors: tuple[tuple[str, str], ...] = ()

        def color_for(self, dataset_id: str) -> str | None:
            return dict(self.system_colors).get(dataset_id)

Normalize valid colors to uppercase only in serialized request payloads; keep the frozen request deterministic.

Copy colors into ComparisonResult.metadata["plot_style"] and comparison_request.json. Do not use colors in comparison identity, statistical calculations, or result_set_digest.

- [ ] **Step 4: Implement common-range plotting and rerender**

Change _overlay_figure to accept reference_color and comparator_color and use solid/dashed lines. Crop native series independently to:

    common_start = max(min(reference_x), min(comparator_x))
    common_end = min(max(reference_x), max(comparator_x))

Return no overlay with reason NO_COMMON_PLOT_RANGE when common_start >= common_end. Do not interpolate overlay curves.

Add:

    def rerender_pairwise_plots(
        results: Sequence[ComparisonResult],
        output_root: Path,
        system_colors: Mapping[str, str],
        *,
        cancelled: Callable[[], object] | None = None,
    ) -> dict[str, object]:

This function uses existing ComparisonResult series and changes plot artifacts only. Register selected colors, line styles, common range, source result keys, source run IDs, and output hashes in the plot manifest.

Write overlay artifacts under this pairwise layout, using the existing hashed _component sanitizer for every user-controlled component:

    comparison/plots/<reference>_vs_<comparator>/<metric>__<target>_overlay.png
    comparison/plots/<reference>_vs_<comparator>/<metric>__<target>_overlay.svg

Retain existing difference, distribution, heatmap, PDF, and TIFF artifacts in their established locations so v0.6.13 report links and consumers remain compatible.

Keep save_figure_formats so PNG/SVG are mandatory and existing PDF/TIFF output remains compatible.

- [ ] **Step 5: Run plotting regressions**

Run:

    python -m pytest tests/test_analysis_comparison_colors_v0614.py tests/test_analysis_comparison_plotting_v0613.py -q

Expected: all tests pass.

- [ ] **Step 6: Record Task 12 checkpoint**

Record line colors, common-range evidence, and PNG/SVG hashes from the fixture. Do not claim a commit.

---

### Task 13: Expose per-system colors in the Qt comparison panel

**Files:**
- Modify: app/gui/analysis_comparison_panel.py
- Modify: app/gui/main_window.py:7270-7317, 7494, 10748-10767, 11229-11460
- Modify: app/gui/comparison_worker.py
- Create: tests/test_analysis_comparison_color_gui_v0614.py
- Modify: tests/test_analysis_comparison_gui_v0613.py
- Modify: tests/test_analysis_comparison_lifecycle_v0613.py

**Interfaces:**
- Consumes: QColorDialog selections and cached ComparisonResult values.
- Produces:
  - AnalysisComparisonPanel.system_colors() -> dict[str, str]
  - AnalysisComparisonPanel.set_system_color(dataset_id, color)
  - colorsChanged signal
  - ComparisonRequest.system_colors
  - color-only rerender without StandaloneAnalysisWorker or GROMACS

- [ ] **Step 1: Write failing Qt tests**

Using offscreen Qt:

- create WT and M1 ready datasets;
- set WT to #123456 and M1 to #ABCDEF;
- switch reference WT→M1→WT and assert colors remain attached to dataset IDs;
- remove and re-add a dataset and assert retained color only for the same stable ID;
- assert _build_comparison_request freezes colors in dataset order;
- change a color after comparison completion and assert rerender_pairwise_plots is called;
- assert StandaloneAnalysisWorker, AnalysisProgressRunner, and CommandRunner are not created during color-only rerender;
- assert invalid programmatic color raises ValueError and the previous color remains.

- [ ] **Step 2: Run GUI color tests and verify RED**

Run:

    $env:QT_QPA_PLATFORM = "offscreen"
    python -m pytest tests/test_analysis_comparison_color_gui_v0614.py -q

Expected: panel has no color API.

- [ ] **Step 3: Add color controls**

In AnalysisComparisonPanel:

- maintain _system_colors: dict[str, str];
- show a reference color button and a current-comparator color button;
- use QColorDialog.getColor only from button clicks;
- update button swatches through style sheets after validating #RRGGBB;
- when multiple comparators are checked, selecting a comparator row changes which comparator color button edits;
- retain colors by dataset_id while that ID remains discovered;
- load and save the validated mapping through QSettings key analysis/comparison_system_colors_v1 as compact JSON, so rescanning or restarting the application preserves colors for the same dataset ID;
- expose colorsChanged exactly once per actual color change.

Default colors are COLORBLIND-derived and deterministic. Different line styles remain the non-color distinction, so identical user colors are allowed.

- [ ] **Step 4: Wire request freezing and color-only rerender**

main_window._build_comparison_request passes:

    system_colors=tuple(
        (dataset_id, colors[dataset_id])
        for dataset_id in (reference, *comparators)
        if dataset_id in colors
    )

Extend ComparisonRunResult with:

    results: tuple[ComparisonResult, ...] = ()

Store the completed results only in the current comparison generation. On colorsChanged after success, rerender from that immutable tuple in the comparison worker thread, update plot manifest/report, and retain the comparison summary/CSV numbers unchanged.

Generation guards, cancellation, safe-stop, clear, and window-close behavior must remain identical to v0.6.13.

- [ ] **Step 5: Run GUI and lifecycle regressions**

Run:

    $env:QT_QPA_PLATFORM = "offscreen"
    python -m pytest tests/test_analysis_comparison_color_gui_v0614.py tests/test_analysis_comparison_gui_v0613.py tests/test_analysis_comparison_lifecycle_v0613.py -q

Expected: all tests pass.

- [ ] **Step 6: Record Task 13 checkpoint**

Record offscreen color persistence and proof that color-only rerender did not start MD/GROMACS. Do not perform interactive GUI control.

---

### Task 14: Version, documentation, full verification, and paired release

**Files:**
- Modify: version.py
- Modify: pyproject.toml
- Modify: packaging/installer.nsi
- Modify: packaging/installer.iss
- Modify: tests/test_release_v0612.py
- Modify: tests/test_server_release_v0612.py
- Modify: tests/test_dual_platform_release_v0612.py
- Create: tests/test_release_v0614.py
- Create: docs/releases/v0.6.14.md
- Create: MODIFIED_FILES_V0614.md
- Create: PYTHON_TEST_REPORT_V0614.md

**Interfaces:**
- Consumes: the complete verified source tree.
- Produces: synchronized v0.6.14 identity, release evidence, Windows ZIP, Linux TAR.GZ, checksums, and release manifest.

- [ ] **Step 1: Write failing release tests**

tests/test_release_v0614.py must assert:

    current = "0.6.14"
    assert version.__version__ == app.__version__ == workflow.__version__ == current
    assert project_version(ROOT) == current

Also assert:

- pyproject, NSIS, and Inno Setup versions equal 0.6.14;
- all six new trust modules and four schemas enter source_paths();
- release notes name RunProvenance, ArtifactManifest, AnalysisResult, stale-rerun protection, report consistency, LEGACY_UNVERIFIED, pairwise overlays, user-selected colors, and both archive names;
- the paired-release verifier still requires exactly one Windows ZIP and one Linux TAR.GZ.

Make historical v0.6.13 tests future-safe: use the current project version only when checking synchronized current metadata, but keep v0.6.13 fixture strings where the test intentionally builds a historical fake archive.

- [ ] **Step 2: Run release tests and verify RED**

Run:

    python -m pytest tests/test_release_v0614.py tests/test_release_v0612.py tests/test_server_release_v0612.py tests/test_dual_platform_release_v0612.py -q

Expected: v0.6.14 identity and documents are absent.

- [ ] **Step 3: Synchronize version and write release evidence**

Set exactly 0.6.14 in:

    version.py
    pyproject.toml
    packaging/installer.nsi
    packaging/installer.iss

docs/releases/v0.6.14.md must state the P0 scope and known limitations without claiming PBC repair, ligand dissociation, binding affinity, thermodynamic convergence, or new statistical significance.

MODIFIED_FILES_V0614.md lists every created and modified source/test/document file grouped by task.

PYTHON_TEST_REPORT_V0614.md records command, interpreter, date, passed/skipped/failed counts, and platform for each focused, related, full, packaging, and archive smoke run. Only record commands actually executed.

- [ ] **Step 4: Run all focused P0 tests**

Run:

    python -m pytest tests/test_analysis_result_model_v0614.py tests/test_analysis_provenance_v0614.py tests/test_analysis_artifact_manifest_v0614.py tests/test_analysis_result_registry_v0614.py tests/test_analysis_legacy_adapter_v0614.py tests/test_report_consistency_v0614.py tests/test_analysis_scientific_report_trust_v0614.py tests/test_analysis_trust_standalone_v0614.py tests/test_analysis_trust_pipeline_v0614.py tests/test_final_report_trust_v0614.py tests/test_analysis_comparison_trust_v0614.py tests/test_analysis_comparison_colors_v0614.py tests/test_analysis_comparison_color_gui_v0614.py tests/test_release_v0614.py -q

Expected: zero failures and errors.

- [ ] **Step 5: Run related regression suites**

Run:

    $env:QT_QPA_PLATFORM = "offscreen"
    python -m pytest tests/test_scientific_report_v0524.py tests/test_real_report_regressions_v0533.py tests/test_figure_reporting_v0533.py tests/test_standalone_analysis_v055.py tests/test_ensemble_analysis_v0593.py tests/test_resume_recovery_v0571.py tests/test_analysis_comparison_v0613.py tests/test_analysis_comparison_plotting_v0613.py tests/test_analysis_comparison_reporting_v0613.py tests/test_analysis_comparison_gui_v0613.py tests/test_analysis_comparison_lifecycle_v0613.py tests/test_analysis_comparison_acceptance_v0613.py -q

Expected: zero failures and errors.

- [ ] **Step 6: Run the complete test suite**

Run:

    $env:QT_QPA_PLATFORM = "offscreen"
    python -m pytest -q

Expected: zero failures and errors. Every skip shown by pytest -ra must have a platform or optional-dependency reason.

- [ ] **Step 7: Build the formal paired release**

Run from the source root:

    powershell -NoProfile -ExecutionPolicy Bypass -File .\build-windows-exe.ps1

Expected outputs:

    dist/release-v0.6.14/AutoGMX-Windows-v0.6.14.zip
    dist/release-v0.6.14/AutoGMX-Windows-v0.6.14.zip.sha256
    dist/release-v0.6.14/AutoGMX-Linux-v0.6.14.tar.gz
    dist/release-v0.6.14/AutoGMX-Linux-v0.6.14.tar.gz.sha256
    dist/release-v0.6.14/RELEASE_MANIFEST.json

If either platform fails, stop and do not present the other archive as a completed release.

- [ ] **Step 8: Verify archives and startup boundaries**

Run:

    python -m pytest tests/test_release_v0614.py tests/test_server_release_v0612.py tests/test_dual_platform_release_v0612.py -q
    python packaging/build_platform_releases.py --source-root . --windows-artifact-dir dist --output-dir dist/release-v0.6.14-verify

Open both archive tables programmatically and verify:

- exactly one expected top-level product per archive;
- no duplicate members;
- all required trust modules/schemas/release notes are present;
- Linux archive has no Windows-only binaries/scripts;
- Linux launch scripts retain executable bits;
- embedded version.py reports 0.6.14;
- archive and checksum contents match RELEASE_MANIFEST.json.

- [ ] **Step 9: Final evidence checkpoint**

Update PYTHON_TEST_REPORT_V0614.md with actual counts and SHA-256 values. Update MODIFIED_FILES_V0614.md with the final complete file list. Report the absolute paths, sizes, and hashes of both archives. State explicitly that the source tree is not a Git repository and no commit was created.

---

## Self-Review Checklist

Before execution begins, verify:

- Every approved design section maps to at least one task.
- No task changes the v0.6.13 numerical engine.
- Report renderers never parse XVG in the trusted path.
- The failed-rerun test uses the same run_id and a different execution attempt.
- Old artifacts remain on disk in the stale test and still do not enter current reports.
- COM resolution has one exact precedence order.
- Legacy trust files fail closed.
- Both report traces carry the same frozen result-set digest.
- Comparison math regression fixtures remain unchanged.
- Overlay colors are per stable dataset ID and color-only rerender cannot start MD.
- Formal output is a Windows ZIP plus a Linux TAR.GZ, never one platform alone.
- All implementation checkpoints use real test results and do not claim Git commits.
