# AutoGMX v0.6.19 Analysis V9 Pre-Repair Audit

Date: 2026-09-24  
Scope: dual scientific trajectories, metric-specific periodic geometry, canonical SASA surface, trust/cache/comparison identity, and real-tool gates.

This audit was made against the current v0.6.19 source before V9 implementation edits. The requested `01_AUTOGMX_HANDOFF_CONTEXT.md` and `02_NEXT_CHAT_STARTER_PROMPT.txt` are absent. `ANALYSIS_SCIENTIFIC_CORRECTNESS_V8_REPORT.md` and `RELEASE_NOTES_v0.6.19.md` were read in full. This extracted source directory has no `.git` metadata. No host `gmx`/`gmx_mpi` is discoverable; Ubuntu WSL has neither the requested `/data/Software/gromacs-gpu-2020.3/bin/gmx_mpi` nor a `gmx`/`gmx_mpi` on PATH. Thus the real GROMACS gate is presently `NOT RUN`.

## Existing behavior to preserve

- `analysis/trajectory.py::preprocess_trajectory` reconstructs monomer frames in the order `whole → effective first-frame reference → nojump → mol/center → rot+trans fit`, with no pre-nojump downsampling. The nojump GRO and `-pbc mol` TPR roles are separate. The multimer `whole → cluster → mol/center → fit` branch has its own policy.
- V8's independent RMSD zero bound and trust gate, backend fingerprint before resume, EDR parser, resolved command/provenance equality, H-bond backend/fallback trust, PCA covariance eigenvector overlap, SASA isolated/context labels, heavy-contact fallback, FEL/XVG validation and P450 Fe–S coordination taxonomy remain in place.
- `prepare_full_viewer_trajectory()` already uses the effective GRO for nojump and the original TPR for `-pbc mol`. No V9 viewer rewrite is warranted.
- `reference_roles["rmsd_reference"]` in `preprocess_trajectory()` contains one `"effective_analysis_trajectory_frame_0"` literal. The duplicated-string defect described in the V9 request is absent in this source. Add an exact regression only.

## Source-grounded findings

### 1. One effective trajectory is routed to every standard metric — P0

- **Module/file/function:** `analysis/trajectory.py::preprocess_trajectory`; `analysis/pipeline.py::_analyze_replica`; `analysis/standalone.py::run_standalone_analysis`; `analysis/standard.py::run_standard_analyses`.
- **Current trajectory/command:** preprocessing already writes `md_center.xtc` before the `trjconv -fit rot+trans` command writes `md_fit.xtc`. It returns `centered` and `fitted`. Integrated and standalone coordinators pass `processed["fitted"]` as the sole standard-analysis trajectory. The GROMACS `-f` arguments for distance, mindist, H-bond and SASA therefore point at the fitted trajectory.
- **Reconstruction versus measurement PBC:** canonical reconstruction occurs upstream, but a rotational fit then changes the coordinate frame used for periodic geometry. Tool-level measurement PBC is chosen separately by the generic command resolver, without a trajectory-role check.
- **Scientific observable/provenance/trust:** `processed["centered"]` is already a usable geometry-stage artifact, yet the plan, realized definition, provenance and validators describe one fitted effective trajectory. A geometry metric can be marked produced/trusted without proving the input box-relative geometry.
- **Defect/risk:** periodic distances and contacts can be calculated from coordinates that were rotated relative to box vectors. **P0.**
- **Correction/regression:** expose `geometry = centered` and `aligned = fitted` with path/hash/frame/time/atom/parent evidence; route metrics centrally; prove geometry has no `rot+trans` command and aligned is derived only from geometry. Preserve old aliases for readers.

### 2. Capability discovery is confused with metric PBC policy — P0

- **Module/file/function:** `analysis/capabilities.py::probe_analysis_features`; `analysis/standard.py::resolve_optional_command`; `analysis/commands.py::resolve_analysis_command`.
- **Current trajectory/command:** the capability probe assigns `-normpbc` when help mentions `rmpbc`, otherwise `-nopbc` when help exposes `pbc`. For every coordinate input, the resolver appends that disable flag regardless of metric.
- **Reconstruction versus measurement PBC:** `-rmpbc` concerns tool molecule reconstruction, while `-pbc` controls periodic distance measurement in selection-based tools; the current single `pbc_disable_flags` map cannot represent both roles. Official current GROMACS help documents separate `-[no]rmpbc` and `-[no]pbc` switches for `distance`, modern `hbond` and `sasa`.
- **Scientific observable/provenance/trust:** the exact appended argv is faithfully recorded, but there is no formal `MetricPBCPolicy` or validator checking that the flags implement the intended observable.
- **Defect/risk:** a syntactically valid command can have the wrong scientific definition, and exact argv/provenance parity does not catch it. **P0.**
- **Correction/regression:** resolve tool switches from a metric policy plus help capabilities. Record trajectory role, reconstruction owner, measurement minimum-image policy, rmpbc policy, effective defaults, actual flags and rationale. Validate them before trusted interpretation.

### 3. Generic contacts disable minimum-image measurement — P0

- **Module/file/function:** `analysis/standard.py` batched and per-ligand `gmx mindist` branches; `analysis/scientific_validation.py::ContactScientificValidator`.
- **Current trajectory/command:** `mindist -f md_fit.xtc` is built, then `resolve_optional_command()` can add `-nopbc` because `mindist` exposes `-[no]pbc` but not the selection framework's separate `rmpbc` toggle.
- **Reconstruction versus measurement PBC:** `gmx mindist` documents `-pbc` default **yes** for the minimum atom-pair distance/contact calculation. `-nopbc` disables that measurement, independent of upstream molecule reconstruction.
- **Scientific observable/provenance/trust:** contact provenance records heavy/all-atom basis and configurable cutoff; the validator checks the atom basis only. It does not reject aligned `-f` or `-nopbc`.
- **Defect/risk:** receptor/ligand atoms across a periodic boundary can be reported as distant and not in contact. **P0.**
- **Correction/regression:** use the geometry trajectory and effective measurement PBC; reject generic contact evidence with aligned trajectory or `-nopbc`. Add a synthetic orthorhombic boundary fixture and, when a real tool is available, compare against manual `gmx mindist` with the old disabled path as a negative control.

### 4. Distance and H-bond use fitted geometry — P1

- **Module/file/function:** `analysis/standard.py` batch/fallback `gmx distance` and modern/legacy `gmx hbond` branches; `analysis/capabilities.py` help probe.
- **Current trajectory/command:** both analyses use `-f md_fit.xtc`. Modern `distance`/`hbond` may get `-normpbc` from help, while measurement `-pbc` remains an unrecorded backend default. Legacy H-bond has version-specific options; current dispatch and semantic-fallback warning are already present.
- **Reconstruction versus measurement PBC:** geometry metrics need the prefit, canonically reconstructed trajectory. Current GROMACS documents separate `rmpbc` and distance `pbc` switches for modern tools; 2020 H-bond uses legacy `-r/-a/-da/-nitacc` options and must not be assigned modern switches by assumption.
- **Scientific observable/provenance/trust:** backend geometry/element defaults and exact argv are recorded, but neither geometry trajectory role nor effective periodic measurement is a trust contract.
- **Defect/risk:** COM distances and donor/acceptor geometry may be interpreted from a frame/box mismatch; backend-specific periodicity is not fully captured. **P1.**
- **Correction/regression:** route both to geometry, preserve measurement PBC, resolve `rmpbc` separately where supported, record help/version-backed legacy behavior, and retain modern-to-legacy `SUSPECT` downgrade. The separate selected-residue interaction path already uses MDAnalysis minimum-image distances and records heme Fe–S as metal coordination; no distinct GROMACS Fe-to-carbon catalytic-distance command was found in standard analysis.

### 5. The SASA surface can omit ligands/cofactors or include bulk solvent — P1 high

- **Module/file/function:** `analysis/standard.py` SASA block; `workflow/system_builder.py::write_analysis_index` and `build_project_analysis_atom_groups`; `analysis/standalone.py` index construction.
- **Current trajectory/command:** `gmx sasa -f md_fit.xtc -surface group "Complex"` is the normal branch; `System` is the fallback. Project `Complex` is explicitly receptor plus **primary** ligand. Standalone index construction also limits `Complex` to the primary ligand when one is selected. A second selected ligand, HEM/HEME cofactor, or bound component is not guaranteed to be in the surface.
- **Reconstruction versus measurement PBC:** SASA sees the fitted trajectory; `-normpbc` may be appended if exposed, while its measurement `-pbc` remains a backend default rather than an explicit policy. GROMACS requires a complete non-solvent surface and output groups that are subsets of it.
- **Scientific observable/provenance/trust:** complex-context/isolated labels and probe/ndots provenance exist, but no atom-membership proof, surface component list, output-subset test, or bulk-solvent exclusion check exists. The current validator only rejects an obvious self-surface mislabel.
- **Defect/risk:** secondary ligand or heme can fail to occlude the reported complex-context SASA; `System` can count water/solvent. **P1 high.**
- **Correction/regression:** create `SASA_Surface` from topology-derived molecular solute plus explicitly identified bound metal/cofactor members; exclude bulk solvent. Verify every required ligand/cofactor and `output ⊆ surface` before `gmx sasa`. Fail closed on an unavailable/invalid surface. Test multi-ligand, P450/HEME, structural metal and water-containing `System` fixtures; keep isolated outputs distinct.

### 6. `Solute` alone cannot classify bound metals — P1

- **Module/file/function:** `workflow/system_builder.py::write_analysis_index`; `workflow/components.py` residue classes.
- **Current trajectory/command:** `Solute` removes residues in `WATERS`, `IONS`, or configured dynamic solvents. `IONS` includes names such as `FE`, `ZN` and `MG`, while `COFACTORS` includes `HEM`, `HEME` and related residues. `build_project_analysis_atom_groups()` has topology component atom ranges but does not publish a SASA-specific canonical group.
- **Reconstruction versus measurement PBC:** this is an index membership defect before any SASA command; a correct periodic command cannot restore omitted atoms.
- **Scientific observable/provenance/trust:** no persisted bound-metal versus bulk-ion membership decision exists in the SASA definition or validator.
- **Defect/risk:** a structural/catalytic metal atom named as an ion may be excluded from the occluding surface; indiscriminately adding all ions would instead include bulk salt. **P1.**
- **Correction/regression:** add only identified bound component atom indices from project component metadata or explicit reviewed inputs to the molecular solute surface; record the component reason and membership hash. Unknown components fail closed for claims that require them.

### 7. Plan, digest, comparison and trust omit metric trajectory/PBC identity — P1

- **Module/file/function:** `analysis/plan.py::build_analysis_plan`; `analysis/pipeline.py::_planned_analysis_definition`, `_analyze_replica`; `analysis/standalone.py::_analysis_cache_signature`; `analysis/comparison.py` compatibility checks; `analysis/scientific_validation.py`.
- **Current trajectory/command:** the plan gives all standard analyses a `trajectory_fit` dependency and `processed/md_fit.xtc` input. The integrated realized payload has one `analysis_trajectory_sha256` for fitted coordinates; planned identity records a global PBC pipeline, contact basis/cutoff and SASA mode, but not per-metric trajectory role, measurement PBC, or SASA surface membership. Standalone scientific signature has the same conceptual gap. Contact comparison checks cutoff plus general selection/fit/object evidence; neither contacts nor SASA has a dedicated policy/surface compatibility check.
- **Reconstruction versus measurement PBC:** these distinct definitions are not separately represented in scientific cache and quantitative comparison identity.
- **Scientific observable/provenance/trust:** older results can be compared or resumed despite mismatched periodic measurement or surface membership; artifact command equality alone cannot establish semantic compatibility.
- **Defect/risk:** stale numerical reuse and false quantitative comparison. **P1.**
- **Correction/regression:** include role/metric PBC policies and planned SASA surface membership hash, then realized geometry/aligned hashes, frame/time evidence, actual commands and validator decisions. Cache changes in contact PBC, role or surface must miss. Contact and SASA comparison must refuse incompatible definitions.

### 8. V8 command regression fixture encodes the wrong PBC science — test defect

- **Module/file/function:** `tests/test_analysis_v8_commands.py::test_scientific_tool_argv_is_identical_to_each_output_provenance_argv` and adjacent tests.
- **Current trajectory/command:** the fake capability map assigns `-nopbc` to `distance`, `mindist`, `hbond`, `sasa` and aligned coordinate tools, then checks only that executed and recorded argv sets match. It has no periodic-boundary golden geometry.
- **Reconstruction versus measurement PBC:** `-nopbc` is precisely the wrong default for `mindist` minimum-image contacts. For modern selection tools, `rmpbc` and measurement `pbc` are separate toggles.
- **Scientific observable/provenance/trust:** the fixture proves wiring parity while blessing a scientifically incompatible contact command.
- **Defect/risk:** tests would protect a regression. **P1.**
- **Correction/regression:** replace default fixtures with version-specific help signatures and metric policies; add negative `-nopbc`/aligned contact tests and positive periodic geometry tests while preserving exact argv/provenance equality assertions.

## Runtime and scope boundary

The source environment contains Python dependencies (NumPy, MDAnalysis, PySide6, pytest) but no discoverable real GROMACS 2020.3 or modern executable. Real trajectory reconstruction, periodic contact, SASA, RMSD and PCA cross-version gates must remain `NOT RUN` until a compatible executable and fixtures are available. Optional shared-PCA-basis, H-bond distribution comparison and clustering sensitivity are outside the v0.6.20 source-correctness blockers.

## Primary scientific references

- [GROMACS 2026.3 `gmx mindist`](https://manual.gromacs.org/current/onlinehelp/gmx-mindist.html) and [GROMACS 2020 `gmx mindist`](https://manual.gromacs.org/documentation/2020/onlinehelp/gmx-mindist.html): minimum-distance/contact semantics and `-[no]pbc` default `yes`.
- [GROMACS 2026.3 `gmx distance`](https://manual.gromacs.org/current/onlinehelp/gmx-distance.html), [`gmx hbond`](https://manual.gromacs.org/current/onlinehelp/gmx-hbond.html), and [`gmx sasa`](https://manual.gromacs.org/current/onlinehelp/gmx-sasa.html): independent molecule reconstruction and periodic measurement switches on modern selection tools.
- [GROMACS 2020 `gmx hbond`](https://manual.gromacs.org/documentation/2020/onlinehelp/gmx-hbond.html): legacy donor/acceptor and geometry options; no modern flag can be assumed from its name.
- [GROMACS 2026.3 `gmx sasa`](https://manual.gromacs.org/current/onlinehelp/gmx-sasa.html): surface should contain all non-solvent atoms; each output selection must be a subset of the calculation group.
