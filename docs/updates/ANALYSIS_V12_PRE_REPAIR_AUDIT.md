# AutoGMX v0.6.23 — Analysis V12 Pre-Repair Audit

Updated: 2026-09-26, before V12 source-level corrections.

## Scope and evidence boundary

The required `01_AUTOGMX_HANDOFF_CONTEXT.md` and `02_NEXT_CHAT_STARTER_PROMPT.txt` files are absent. `ANALYSIS_SCIENTIFIC_CORRECTNESS_V11_REPORT.md` and `RELEASE_NOTES_v0.6.22.md` were read in full. The current v0.6.22 source tree is the controlling evidence; historical release text is not treated as runtime behavior. No real GROMACS executable or fixture is run by this audit or by V12 source tests.

## Findings by source boundary

| File / function | Current algorithm and identity evidence | Trajectory / fit / PBC semantics | Planned / realized / provenance / cache / comparison / trust issue | V12 correction and tests |
|---|---|---|---|---|
| `analysis/periodic_assembly.py`: `SASA_IMAGE_POLICY`, `resolve_sasa_assembly_policy`, `_write_periodic_assembly_trajectory_impl`, `validate_frame_image_diagnostics` | Numeric SASA writer already uses per-frame nearest-image assembly. The policy is duplicated as free strings; assembly metadata still records `frame_continuous_minimum_image_relative_to_anchor` and `continuous minimum-image relative to receptor anchor`. | `SASAAnalysisTrajectory` is spatial and unfitted. Ligand trajectory remains temporal and cumulative. The shared time/continuity status currently marks a one-frame SASA output `INSUFFICIENT_DATA` and overall `INVALID`. | Planned/realized/evidence/digest/comparison can disagree on the policy field. SASA geometry validation calls a temporal diagnostics contract requiring two frames. | Centralize `ANALYSIS_IMPLEMENTATION_GENERATION` and `SASA_IMAGE_POLICY_PER_FRAME_NEAREST_IMAGE`; add `image_policy_id`, `mapping_description`, `component_image_reference`, `time_axis_status=SINGLE_FRAME`, `temporal_status=NOT_APPLICABLE`, and a SASA-specific spatial validator. Keep `validate_frame_image_diagnostics` for temporal ligand evidence. Add one-frame protein/ligand and P450 fixtures. |
| `analysis/plan.py`: `planned_metric_definitions` | Planned SASA definition stores `periodic_image_policy` with the old temporal phrase and separately stores `image_policy`. Observable digests do not expose one canonical machine ID. | SASA role is correctly `SASAAnalysisTrajectory`; isolated SASA remains `geometry`. | A plan digest can differ from realized evidence and comparison identity only because field names/values differ. | Use the canonical ID and explicit `mapping_description`, `assembly_policy`, and component image reference in spatial and observable definitions. Test planned/realized/evidence/digest equality. |
| `analysis/standard.py`: `make_provenance`, `with_command_evidence`, geometry metric calls | Commands for distance, contacts, H-bond, DSSP and mdmat use the geometry trajectory, but many calls pass `fit_group="Backbone"` and `reference="Backbone-fitted preprocessed trajectory"`. `with_command_evidence` also writes the geometry trajectory description into `fit.reference`. | These metrics do not perform metric-specific rot+trans fitting. Aligned RMSD/RMSF/PCA and other aligned metrics do fit. | Machine provenance claims a fit that the actual command does not apply; `_fit_identity` can interpret the top-level reference as fit identity. Distance/H-bond parameter identity is incomplete. | Add `trajectory_definition` separate from `fit`; force geometry metrics to `fit_applied=false`, null group/reference, and validate actual command fit flags with `TrajectoryRoleProvenanceValidator`. Add complete `DistanceScientificIdentity` and `HbondScientificIdentity` payloads. Preserve aligned fit evidence. |
| `analysis/scientific_validation.py` | Existing SASA compactness validator reopens final coordinates and checks topology, image mapping, atom translations, and representative contacts. | Its surrounding geometry validator still requires temporal frame diagnostics. | Single-frame SASA is rejected before the final-coordinate validator; status/code contracts are not uniformly enforced. There is no trajectory-role/fit consistency validator. | Split SASA spatial evidence from temporal diagnostics, retain final-coordinate checks, add `TrajectoryRoleProvenanceValidator`, and enforce `status/code/allows_scientific_interpretation` consistency for V12 validations. |
| `analysis/pipeline.py`, `analysis/standalone.py` | Both active paths hard-code `v0.6.19-analysis-scientific-correctness-v8` in scientific definitions/cache payloads. | Cache signature includes the generation, so a correct bump is a global cache boundary reset. | Two hard-coded sources can diverge; reports cannot prove one implementation identity. | Import one canonical V12 generation constant in both paths and record `CACHE_INVALIDATED_BY_IMPLEMENTATION_GENERATION` as expected cache behavior. Add cache-generation regression. |
| `analysis/comparison.py`: `_sasa_scientific_identity`, `_compatibility` | SASA identity checks context, surface, probe, ndots, role and PBC, but not canonical image policy, component image reference, or the complete assembly/compactness schema. | SASA spatial role is `SASAAnalysisTrajectory`; isolated role is `geometry`. | Old temporal SASA identity can compare equal to the current per-frame identity when the remaining fields match. Distance has no dedicated identity; H-bond has no effective semantic-family identity. | Add canonical SASA image identity and fail closed for old temporal policy. Add `_distance_scientific_identity` and `_hbond_scientific_identity`; comparison requires exact effective scientific definitions and emits `DISTANCE_COMPARISON_INCOMPATIBLE` / `HBOND_COMPARISON_INCOMPATIBLE`. GROMACS version remains provenance unless it changes semantic family. |
| `analysis/standard.py`: `sasa_trust` | Aggregates produced outputs and catches `SUSPECT`, but a produced output with scientific validation `INVALID` can aggregate as `VALID`; unknown status is not fail-closed. | Applies to complex and isolated SASA. | Trust precedence is not `INVALID/FAILED/BLOCKED > SUSPECT > VALID`. | Normalize all item and provenance validation states with fail-closed precedence. Add produced+INVALID, VALID+SUSPECT, all-VALID and unknown-status tests; inspect other aggregators for evidence-backed corrections only. |
| `packaging/*`, `version.py`, `pyproject.toml`, release metadata | Active release identity is v0.6.22 and archive builders enumerate V11 evidence files. | Not a numerical algorithm. | V12 artifacts and version metadata are absent. | After source gate only, synchronize v0.6.23, add V12 report/release/checklist to both archive payload lists, build source and Linux archives with checksums, reopen and inspect them. |

## Canonical V12 contracts

```text
ANALYSIS_IMPLEMENTATION_GENERATION =
    "v0.6.23-analysis-scientific-correctness-v12"

SASA_IMAGE_POLICY_PER_FRAME_NEAREST_IMAGE =
    "PER_FRAME_NEAREST_IMAGE_ASSEMBLY"

SASAAnalysisTrajectory:
    trajectory_role = "SASAAnalysisTrajectory"
    fitting_applied = false
    image_policy_id = PER_FRAME_NEAREST_IMAGE_ASSEMBLY
    temporal_status = "NOT_APPLICABLE"
    frame_count >= 1

geometry metrics:
    trajectory_role = "geometry"
    fit_applied = false
    fit_group = null
    fit_reference = null

aligned metrics:
    trajectory_role = "aligned"
    fit_applied = true when the actual aligned command applies the configured fit
```

V12 source tests must prove the planned, realized, trajectory-evidence, observable-digest, cache and comparison identities agree. `SCIENTIFIC_RUNTIME_VALIDATION_GATE` remains `USER_VALIDATION_REQUIRED` / `NOT RUN` until the user executes real GROMACS 2020.3 and modern fixtures.
