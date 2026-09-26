# ARCHITECTURE AUDIT — AutoGMX v0.6.17 Portable Linux/HPC Execution Bundle

Date: 2026-09-20  
Scope: read-only source audit before implementation of `AUTOGMX_V0617_PORTABLE_LINUX_HPC_EXECUTION_BUNDLE`.

## Existing ownership

| Concern | Current authoritative implementation | Reuse boundary |
| --- | --- | --- |
| Windows GUI entry | `app/gui/main_window.py`, `ProjectPage`, parameter navigation and run page | Add one export action/dialog; do not move scientific controls out of `ProjectPage` |
| Project YAML | `workflow/config.py:load_yaml`, `save_yaml`, `load_config` and `configs/default.yaml` | Preserve the complete existing schema, including `hardware`, `execution`, and `wsl` |
| Project creation | `md_workflow.py:init_project` plus `workflow.components.identify_components` | Export receives an already designed project; it must not re-run initialization or calculations |
| Scientific validation | `workflow.pipeline.validate_project`, `workflow.config.validate_config`, heme/MCPB validators | Export preflight calls side-effect-free validation and adds bundle-specific gates |
| Heme/P450 | `workflow/heme.py`, `workflow/heme_plan.py`, `workflow/heme_mcpb.py`, `workflow/heme_runner.py`, `workflow/p450/` | Serialize confirmed heme fields and route evidence without creating a second heme workflow |
| Preparation/run | `workflow.pipeline.prepare_project`, `run_project`, `status` and `md_workflow.py` dispatch | Linux launcher invokes the target installation's CLI/API; it never calls `gmx mdrun` itself |
| Checkpoint/resume | `workflow/checkpoint.py`, `workflow/resume.py`, `workflow/runtime_state.py`, `workflow/runtime_recovery.py`, `project_run_lock` | New bundle run starts a fresh runtime generation; `resume.sh` delegates to existing AutoGMX resume |
| Scheduler | `server/slurm/autogmx.slurm` is a template; `server/run_autogmx.sh`/`server/autogmx-server` forward to `md_workflow.py` | Bundle owns no scheduler state machine; scheduler detection/resource preview is wrapper-only |
| Runtime capability checks | `server/doctor.sh`, `workflow.runtime_capabilities`, `workflow.project_requirements` | Extend with bundle-side checks; require real `--version`/`-h` probes |
| Scientific identity | `workflow/scientific_identity.py` and checkpoint identity comparisons | Do not change existing checkpoint identity; add an independent path-free bundle scientific projection |
| Packaging | `packaging/build_release_archives.py` builds source/Linux releases | Add bundle templates/tests without copying `workflow/` or `server/` into each job archive |

## Configuration boundaries

1. `config/project.yaml` is the sole scientific configuration. Its existing keys and relative/absolute input semantics remain valid.
2. `config/server_profile.yaml` is a separate execution-only mapping. It may describe scheduler, resources, module/bootstrap commands, Python, AutoGMX and GROMACS discovery, but it cannot contain or override force fields, pH, salt, heme state, ligand charge, box, MD controls, or replicate definitions.
3. `reports/runtime_environment.json` is target-host provenance only. It records detected versions/capabilities and a timestamp, never the full environment or secrets, and is not included in the scientific projection.

## Existing gaps found

- There is no reusable exporter, portable path collector, bundle manifest, or SHA256 verifier.
- The current server Slurm file is a user-edited example and is not a shared execution backend.
- The current server wrapper can launch `md_workflow.py`, but there is no thin `run.sh --check/--dry-run` handoff layer.
- GUI has no Linux/HPC export action or confirmation summary.
- Server doctor checks core dependencies but does not derive conditional requirements from `project.yaml`, validate scheduler auto-detection, or perform the required MCPB `MCPB.py -h` probe.
- Existing scientific identities include absolute paths in some stage projections; a separate bundle projection is required for portable round-trip equivalence.
- No bundle-level active-job/completed-stage guard exists; those decisions must remain delegated to target AutoGMX runtime metadata/checkpoint APIs.

## Non-duplication decisions

- The exporter is a pure Python service callable from GUI and CLI.
- The archive contains only project inputs/configuration, server profile, manifest/checksums, four small scripts, and a small launcher/verifier. It does not contain `workflow/`, `server/`, a Python runtime, GROMACS, AmberTools, CUDA, or a second scheduler/checkpoint implementation.
- `run.sh`, `status.sh`, and `resume.sh` call the target AutoGMX executable/API discovered through the profile/environment. They do not implement `grompp`, `mdrun`, checkpoint deletion, Slurm submission bookkeeping, or log-derived status.
- Bundle scientific equivalence uses canonical content hashes and normalized scientific fields; host paths and execution profile values are excluded.

## Planned public interfaces

- `server.portable_bundle.export_execution_bundle(config_path, output_path, server_profile=None, mode="new-run") -> ExportResult`
- `server.portable_bundle.validate_server_profile(profile) -> list[Diagnostic]`
- `server.portable_bundle.build_bundle_scientific_projection(config, input_hashes) -> dict`
- `server.portable_bundle.inspect_project_inputs(config_path) -> CollectedInputs`
- Generated launcher entry: `python launcher/bundle_runner.py {check,dry-run,run,status,resume}`.

## Audit verdict

The additive design is feasible without changing `project.yaml`, Windows local execution, checkpoint files, scientific identity, or existing scheduler ownership. Implementation must proceed in phases with focused tests before packaging.
