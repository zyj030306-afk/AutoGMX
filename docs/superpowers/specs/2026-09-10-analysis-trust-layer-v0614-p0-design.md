# AutoGMX v0.6.14 P0 Analysis Trust Layer Design

Date: 2026-09-10  
Status: User-approved design, awaiting written-spec review  
Target baseline: AutoGMX v0.6.13

## 1. Goal

AutoGMX v0.6.14 P0 adds a trustworthy structured layer between the existing MD analysis producers and all report or comparison consumers. The change must make every reported result traceable to the current inputs and execution, prevent stale files from being interpreted as current success, and make the two report formats render one shared result snapshot.

This is a gradual migration. Existing numerical analysis implementations remain in place during P0. They publish structured outcomes through adapters, after which reports consume only the structured result registry.

The same release also adds a bounded enhancement to the existing v0.6.13 comparison renderer: the user can select two systems, overlay the same metric from both systems in one plot, and choose the color assigned to each system.

## 2. Confirmed Current-State Findings

The read-only audits established the following:

- final_report.md is produced through workflow/reporting.py.
- MD_analysis_report.md is produced through analysis/scientific_report.py.
- The two report paths do not currently share one AnalysisResult object or validate a common run identity.
- General artifact-lineage and stale-artifact validation do not exist.
- A failed rerun can leave successful files from an earlier execution in place, and current report code can discover those files by existence.
- The COM producer writes distance/receptor_ligand_com.xvg while one report lookup expects distance/protein_ligand_com.xvg.
- H-bond warning and fallback paths can expose conflicting states and numbers.
- PCA/FEL dependencies are primarily inferred from file existence.
- Clustering subsampling is probably intentional, but result-level sampling metadata is incomplete.
- The observed ligand RMSD near 22 nm mean and 47 nm maximum is not trustworthy enough to interpret as ligand dissociation. It must be treated as suspect pending later PBC, fitting, and indexing work.

These findings justify a provenance and result-contract change rather than a report-wording patch.

## 3. Scope

### 3.1 Included in v0.6.14 P0

- RunProvenance and deterministic run_id.
- A unique execution_id for every analysis attempt.
- ArtifactManifest with run and execution lineage.
- Unified AnalysisStatus.
- Unified AnalysisResult.
- AnalysisResultRegistry as the report source of truth.
- Stale-artifact and failed-rerun protection.
- Both reports rendering the same frozen result snapshot.
- ReportConsistencyValidator.
- Correct COM filename resolution.
- Explicit legacy-unverified compatibility.
- An adapter that keeps the v0.6.13 comparison engine usable.
- Pairwise, same-metric overlay plots for two selected systems.
- User-selected colors for the two plotted systems.
- Regression, integration, full-suite, packaging, and cross-platform tests.

### 3.2 Deferred from P0

The following remain separately reviewed P1-P3 work:

- Replacing or scientifically redesigning the numerical analysis engines.
- A complete shared trajectory-preprocessing pipeline.
- General PBCSanityChecker and automatic PBC correction.
- Full multi-ligand object-registry migration.
- PCA-to-FEL protocol redesign and complete dependency-graph migration.
- H-bond chemistry validation redesign.
- General stable-window detection.
- Residue contact occupancy, delta RMSF, and delta contact occupancy.
- Active-site geometry.
- New scientific ranking, evidence grading, or binding-state classification.
- Replica-level inference and binding free-energy calculations.

P0 may conservatively downgrade a clearly anomalous ligand RMSD to SUSPECT, but it will not claim to repair the trajectory or determine the physical cause.

## 4. Architecture

The architecture is:

    Existing analysis producers
            |
            v
    RunProvenance
            |
            v
    ArtifactManifestWriter
            |
            v
    AnalysisResultRegistry
            |
            v
    ReportConsistencyValidator
            |-- final_report renderer
            |-- MD_analysis_report renderer
            |-- analysis_results.json
            +-- v0.6.13 Comparison adapter

The new modules are Qt-free:

- analysis/provenance.py owns canonical identity input, hashing, and RunProvenance validation.
- analysis/artifact_manifest.py owns artifact records, hash validation, history, and atomic publication.
- analysis/result_model.py owns AnalysisStatus, AnalysisResult, sampling data, warnings, and failure details.
- analysis/result_registry.py owns result uniqueness, dependency lookup, freezing, and canonical serialization.
- analysis/report_consistency.py owns render traces and cross-report consistency decisions.
- analysis/legacy_result_adapter.py owns explicit conversion of old projects and existing comparison data.

Each module has one responsibility and exposes typed, platform-independent data. None imports the GUI.

## 5. Identity and Core Models

### 5.1 RunProvenance

RunProvenance includes:

- schema_version
- run_id
- project_id
- workflow_version
- analysis_version
- input structure relative path and SHA-256
- TPR relative path and SHA-256
- source trajectory relative path and SHA-256
- analysis trajectory relative path and SHA-256
- system atom count
- trajectory frame count
- selected start and end times
- analysis-object registry digest
- execution_id
- generation timestamp

run_id is the SHA-256 of canonical JSON containing the identity schema version, TPR hash, source-trajectory hash, analysis-trajectory hash, selected time range, system atom count, and object-registry digest. Canonical JSON uses sorted keys, stable number encoding, and UTF-8.

Paths, drive letters, host names, and timestamps are metadata and never participate in run_id. Copying the same project from Windows to Linux therefore preserves its run identity.

execution_id is a new UUID for each actual invocation. It distinguishes a failed rerun from an earlier successful execution even when run_id is unchanged.

Verified results require all identity-critical fields. Missing critical identity is never silently converted to success.

### 5.2 ArtifactManifest

Every artifact record includes:

- artifact_id
- run_id
- execution_id
- analysis_id
- object_id when applicable
- normalized relative path
- file SHA-256 and size
- AnalysisStatus
- producing method and version
- analysis-definition digest
- dependency result or artifact identifiers
- relevant source hashes
- creation timestamp

An artifact becomes current only after it exists, is readable, hashes successfully, remains inside the analysis root, and is registered by the current execution. File existence alone is never evidence of success.

### 5.3 AnalysisResult

AnalysisResult is immutable after registration and contains:

- analysis_id
- object_id
- run_id
- execution_id
- status
- statistics
- sampling metadata
- warning records
- optional failure record
- method and method version
- analysis-definition digest
- dependency identifiers
- artifact identifiers

The registry key is the pair of analysis_id and object_id. Duplicate registration for the same key in one execution is rejected rather than resolved by order.

LEGACY_UNVERIFIED is the only status for which verified run identity may be absent. The legacy adapter may attach a legacy grouping identifier, but it must not synthesize a verified run_id.

### 5.4 AnalysisStatus

The only accepted statuses are:

| Status | Meaning | Report behavior |
|---|---|---|
| SUCCESS | Primary analysis completed and validation passed | Display and interpret |
| WARNING | Result remains usable with a stated limitation | Display with warning |
| SUSPECT | A result exists but magnitude, source, or consistency is questionable | Preserve diagnostics; suppress scientific conclusion |
| INVALID | Schema, hash, data, or lineage validation failed | Do not present as valid |
| FAILED | This analysis was attempted and failed | Show failure reason |
| BLOCKED | A hard dependency was unusable | Show dependency reason |
| SKIPPED | Configuration intentionally disabled the analysis | Show skip reason |
| NOT_APPLICABLE | The analysis does not apply to this system | Show as not applicable |
| LEGACY_UNVERIFIED | Legacy data is readable but provenance cannot be verified | Compatibility display only |

Only SUCCESS and WARNING permit normal numeric scientific interpretation. WARNING content must be visible anywhere the corresponding number is visible.

SUSPECT diagnostic numbers may be included in an explicitly labelled diagnostics section, but they cannot support conclusions, rankings, or normal comparison plots.

## 6. Execution and Publication Flow

Each execution follows a transactional sequence:

1. Validate input availability and calculate hashes.
2. Build RunProvenance, run_id, and a fresh execution_id.
3. Create a draft execution manifest and empty result registry.
4. Run the existing producers.
5. Convert each producer outcome through a bounded adapter.
6. Validate and register newly produced artifacts.
7. Register exactly one AnalysisResult for each expected analysis/object key.
8. For an expected result that never reports an outcome, synthesize FAILED with reason code RESULT_NOT_RECORDED.
9. Freeze the registry and write canonical analysis_results.json.
10. Render both reports from that exact frozen registry.
11. Validate both render traces against the same registry and each other.
12. Atomically publish the current manifest, result snapshot, reports, and consistency record.

Old files are not deleted. They are simply absent from the current execution manifest and therefore invisible to current consumers.

If the process stops before the registry is frozen, the last fully published current snapshot remains intact. The incomplete attempt may remain in history for diagnostics, but cannot become the current report source.

An analysis-level FAILED result does not by itself prevent a truthful report from being published. The report must show the failure and suppress unsupported interpretation. Trust-layer corruption, provenance failure, registry corruption, or report-consistency failure does prevent official publication.

## 7. Dependency and Failure Semantics

Consumers request dependencies from AnalysisResultRegistry by result key, never by expected filename.

- SUCCESS satisfies a dependency.
- WARNING may satisfy a dependency, but the relevant warning propagates and cannot silently disappear.
- FAILED, INVALID, SUSPECT, and LEGACY_UNVERIFIED do not satisfy a hard scientific dependency.
- A derived result whose hard dependency is unusable becomes BLOCKED.
- Every dependency declaration states required=true or required=false. If a required dependency is SKIPPED or NOT_APPLICABLE, the downstream result is BLOCKED. If an optional dependency is unavailable, processing may continue, but the downstream result becomes WARNING with DEPENDENCY_OMITTED recorded.
- An artifact claimed by a SUCCESS or WARNING result that is missing, hash-mismatched, outside the root, from another run, or from another execution makes that result INVALID.

Every failure record contains:

- reason_code
- user-readable message
- analysis_id
- dependency_id when applicable
- downstream_effect
- log location

Broad exception swallowing is prohibited. Exceptions must become explicit results or abort the trust-layer publication when no truthful result can be created.

## 8. Shared Reports and Consistency Validation

final_report.md and MD_analysis_report.md receive the same immutable registry snapshot. The detailed report may display more fields than the final report, but both record the same run_id, execution_id, and complete result-set digest.

Renderers are presentation-only. They must not:

- discover artifacts by scanning directories
- parse raw XVG to recompute statistics
- infer success from file existence
- independently reinterpret an analysis status

Each renderer produces an in-memory structured RenderTrace containing the result keys and exact values it rendered. ReportConsistencyValidator compares traces without reparsing Markdown.

The following are hard consistency failures:

- run_id, execution_id, or complete result-set digest differs
- the same result has different status
- overlapping numeric fields differ beyond the configured serialization precision
- frame count, time range, object_id, or warnings differ
- a renderer gives normal scientific interpretation to a suppressed status
- a report references an artifact outside the current execution

For arbitrary historical reports with different provenance, the validator returns REPORT_SOURCE_MISMATCH and does not run strict numeric comparison. It does not mislabel the difference as a calculation bug. During one current execution, a source mismatch is a publication-blocking error.

The combined validator outcome is stored in analysis/evidence/report_consistency.json.

## 9. Output and Legacy Compatibility

Existing numerical artifact and report locations remain usable. The trust layer adds:

    analysis/
    |-- manifest/
    |   |-- run_manifest.json
    |   |-- artifact_manifest.json
    |   +-- history/<execution_id>/
    |-- results/
    |   +-- analysis_results.json
    |-- evidence/
    |   +-- report_consistency.json
    +-- report/
        |-- final_report.md
        +-- MD_analysis_report.md

The top-level JSON files describe the most recently published snapshot. Immutable execution history supports audit without allowing old data to become current.

Publication uses temporary files followed by atomic replacement. A snapshot containing honest FAILED or BLOCKED analysis statuses may be published. A partially written or internally inconsistent snapshot may not.

Legacy resolution is fail-closed:

1. If a valid new manifest exists, use only the manifest.
2. If a new manifest exists but is invalid or incomplete, return INVALID. Do not fall back.
3. If no new manifest exists, enter legacy compatibility and mark imported results LEGACY_UNVERIFIED.

Legacy projects are not rewritten in place. Users may view and export old results, but unverified data cannot participate in strict report consistency, trusted quantitative comparison, or automated scientific conclusions.

All manifest paths are root-relative, UTF-8, and serialized with forward slashes. Resolution uses the host platform path library and rejects traversal outside the declared analysis root.

## 10. COM Filename Resolution

COM distance resolution has this exact precedence:

1. The current valid manifest entry.
2. The canonical producer filename distance/receptor_ligand_com.xvg.
3. Only in legacy compatibility mode, the old alias distance/protein_ligand_com.xvg.

Modification time is never used to select scientific data.

If both filename variants exist and no manifest exists, the COM result is LEGACY_UNVERIFIED with reason code AMBIGUOUS_LEGACY_COM_SOURCE and contains no imported COM statistics. If a manifest exists but is invalid, the result is INVALID and legacy lookup is prohibited. In neither case is a file guessed from modification time.

## 11. Known Ligand RMSD Anomaly

The known ligand RMSD result near 22 nm mean and 47 nm maximum must not be presented as evidence of dissociation.

P0 applies a conservative audit at the result adapter:

- If existing box metadata shows RMSD exceeding the minimum box dimension, mark the result SUSPECT and attach a possible PBC/fitting/indexing-artifact warning.
- If the producer already reports a PBC, fitting, indexing, or source mismatch warning, preserve it and prevent automatic interpretation.
- If the old result lacks sufficient provenance or box metadata, keep it LEGACY_UNVERIFIED instead of upgrading it to SUCCESS.

These checks are warning heuristics. They do not identify the physical cause, repair the trajectory, or replace the later PBCSanityChecker.

## 12. Pairwise Overlay Comparison Plots

The user selects exactly two systems, such as WT and M1, plus one or more compatible metrics. For every selected metric, AutoGMX generates one figure containing the two systems' curves.

Supported P0 behavior:

- The two curves use one shared x-axis and one shared y-axis.
- Dual y-axes are prohibited.
- Time-series data retain their real timestamps.
- Only the common valid time range is shown.
- No extrapolation is allowed.
- Plotting does not require forced resampling; each curve may retain its valid sample coordinates.
- Residue-indexed metrics such as RMSF require a verified residue mapping.
- Both input results must be SUCCESS or WARNING and must use identical metric definitions and units. Every input WARNING is copied into the plot caption and plot artifact record.
- Suppressed or unverified results do not generate a normal comparison plot.
- Changing colors rerenders the plot only; it does not rerun MD or numerical analysis.

The GUI exposes one color selector for each selected system. Configuration also accepts hexadecimal RRGGBB colors keyed by stable system identifier. Missing colors use a color-vision-safe default palette. An invalid explicitly supplied color is a preflight validation error rather than a silent substitution.

Line style provides a second visual distinction: the first system defaults to solid and the second to dashed. The legend shows the user-visible system names.

Output is:

    comparison/plots/<system-a>_vs_<system-b>/
    |-- <metric>_overlay.png
    +-- <metric>_overlay.svg

System and metric identifiers are sanitized for cross-platform filenames. PNG is used by reports and ordinary viewing; SVG supports publication editing.

Every plot artifact records:

- both source run_ids and result keys
- metric definition and units
- plotted time or residue range
- selected colors and line styles
- plot-configuration digest
- PNG or SVG hash

The Markdown and HTML reports reference the same registered image artifacts. The v0.6.13 comparison numerical engine remains unchanged.

## 13. Migration Sequence

Migration occurs in five bounded steps:

1. Add models, canonical serialization, manifest writing, and unit tests in shadow mode without changing report output.
2. Add adapters around existing producers, including canonical COM resolution and conservative ligand-RMSD status handling.
3. Compare legacy report values with structured outputs in regression fixtures and correct field mappings.
4. Switch both report renderers together to one frozen registry and enable ReportConsistencyValidator.
5. Add the v0.6.13 comparison adapter and pairwise user-colored overlay rendering.

The two renderers are not left in a permanent mixed old/new state. Shadow validation precedes the coordinated cutover.

## 14. Tests

### 14.1 Unit Tests

- Identical content produces the same run_id across Windows and Linux path forms.
- Changing TPR, trajectory, analysis trajectory, time range, atom count, or object-registry digest changes run_id.
- Every invocation receives a new execution_id.
- Manifest and result JSON round-trip without information loss.
- Atomic publication never exposes partial JSON.
- All nine statuses obey their rendering and dependency rules.
- Duplicate result registration fails.
- Artifact hash, root containment, run lineage, and execution lineage are enforced.
- A damaged new manifest cannot fall back to legacy scanning.
- A project with no manifest imports only as LEGACY_UNVERIFIED.

### 14.2 Required Regression Tests

- A first execution has successful PCA/FEL/basins; a second execution with the same run_id fails PCA while old files remain. Current FEL and basins are BLOCKED, and no old file enters either report.
- Reports with different provenance return REPORT_SOURCE_MISMATCH and skip strict numeric comparison.
- Both renderers receive one AnalysisResult and render identical overlapping status, mean, standard deviation, range, frame count, time range, and warnings.
- FAILED, BLOCKED, SUSPECT, INVALID, and LEGACY_UNVERIFIED cannot produce normal scientific interpretation.
- The known ligand RMSD anomaly is SUSPECT when adequate box metadata exists and is never interpreted as dissociation.
- COM resolution follows manifest, canonical name, legacy alias, and ambiguity rules.
- The v0.6.13 comparison adapter preserves existing numerical outputs.
- A two-system overlay contains exactly two correctly labelled series, uses the selected colors and line styles, and registers matching PNG and SVG artifacts.
- Invalid explicit colors fail preflight.
- Color-only changes do not invoke numerical analysis.
- Incompatible units, metric definitions, time ranges with no overlap, or missing residue mapping suppress the plot with an explicit reason.

### 14.3 Integration and Full Regression

Fixtures cover:

- a normal verified project
- a failed rerun with stale files
- a project without manifests
- mismatched report provenance
- the known ligand-RMSD anomaly
- canonical and legacy COM filenames
- two compatible systems for overlay plotting
- incompatible pairwise data
- Windows and Linux path forms

The release candidate must pass:

- all new trust-layer tests
- both report-generation suites
- comparison regressions
- the complete existing test suite
- packaging tests
- Windows ZIP and Linux TAR.GZ extraction and startup smoke tests

All executed tests must have zero failures and errors. Every skip must state a real platform or optional-dependency reason.

## 15. Acceptance and Release

v0.6.14 P0 is complete only when:

- Both reports prove they were rendered from the same frozen result snapshot.
- Overlapping values and statuses are identical within serialization precision.
- Failed reruns cannot consume old successful artifacts.
- Unknown or unverified provenance never becomes SUCCESS.
- COM filename resolution is corrected and regression-tested.
- The known anomalous ligand RMSD is not interpreted as dissociation.
- Two selected systems can produce one same-metric overlay figure with two user-selected colors.
- Color changes rerender without rerunning analysis.
- Input TPR files, trajectories, existing MD data, and running simulations are not modified.
- Root-cause notes, schemas, tests, before/after report evidence, and known limitations are delivered.
- A Windows ZIP and Linux TAR.GZ are both generated with SHA-256 checksums.
- Both packages pass extraction and startup smoke tests.

Failure of either platform's build, tests, archive validation, or smoke test fails the entire formal release.

## 16. Known Limitations After P0

P0 establishes trustworthy lineage and consistent rendering; it does not make every existing scientific algorithm correct. In particular:

- Full trajectory PBC and fitting correction remains later work.
- SUSPECT ligand RMSD is withheld from interpretation rather than repaired.
- Legacy results remain viewable but unverified until reanalysis.
- Pairwise overlay plots describe compatible registered metrics; they do not imply causal effects, stronger binding, convergence, or statistical significance.
- Multi-system scientific comparison, common stable windows, replica statistics, residue mapping upgrades, and evidence grading remain later phases.

These limitations must remain visible in release notes and reports where relevant.
