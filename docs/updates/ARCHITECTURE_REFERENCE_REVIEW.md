# AutoGMX v0.6.17 — Architecture Reference Review

Date: 2026-09-21  
Scope: `AUTOGMX_V0617_PORTABLE_HPC_EXECUTION_ARCHITECTURE_V3`

This review is an architecture comparison, not a proposal to add a workflow
engine dependency. The references below are used to extract boundaries and
contracts that fit AutoGMX while preserving its existing project schema,
scientific workflow, checkpoint/resume implementation, P450/heme handling, and
Windows GUI.

## Executive decision

AutoGMX needs a small execution layer between the scientific project and a
target scheduler:

```text
project.yaml
  -> ScientificDefinition
  -> ExecutionPlan
  -> JobSpec
  -> SchedulerBackend (LocalBackend | SlurmBackend)
  -> EffectiveExecutionSnapshot
  -> RuntimeProvenance
```

`project.yaml` remains the only scientific source of truth. A deployment
profile describes target environment and resources only. The scheduler backend
owns submission and scheduler state, while the existing AutoGMX worker owns
stage execution, scientific identity, checkpoints, and resume. No Nextflow,
Snakemake, Parsl, TES, RO-Crate, BioCompute, or CWL runtime is added.

## Reference findings

### Nextflow

Nextflow separates process definitions from execution configuration. Its
profiles group infrastructure-specific configuration, and executor selection
changes how processes are launched without rewriting the workflow. The official
configuration documentation also provides a resolved-configuration view before
execution ([Nextflow configuration](https://www.nextflow.io/docs/latest/config.html)).

**Adopted idea:** keep scientific parameters in `project.yaml`, keep scheduler
and resource settings in `DeploymentProfile`, and resolve both into an
execution-only plan before launching. `--dry-run` will expose the resolved
plan.

**Not adopted:** Nextflow DSL, process cache, channel model, executor runtime,
or profile-merging semantics. AutoGMX has an existing stage/checkpoint model
that must remain authoritative.

### Snakemake

Snakemake treats non-local execution as an executor-plugin concern. Profiles
hold compute-environment defaults such as executor, jobs, and resource values;
the workflow rules do not emit scheduler directives directly. The Slurm plugin
is selected through the executor/profile interface
([Snakemake CLI and profiles](https://snakemake.readthedocs.io/en/stable/executing/cli.html)).

**Adopted idea:** scheduler-specific mapping belongs in `SlurmBackend`, not in
the GUI, scientific configuration, or a hand-authored scientific script.

**Not adopted:** Snakemake rule DAG, executor plugin package, storage plugin,
or rule-level scheduling. AutoGMX's dependency graph and stage semantics stay
in the existing workflow code.

### Parsl

Parsl's `ExecutionProvider` gives a compact contract for resource managers:
submit a command, query status for returned identifiers, and cancel identifiers.
The provider hides Slurm/Local command differences behind one interface
([Parsl ExecutionProvider](https://parsl.readthedocs.io/en/stable/stubs/parsl.providers.base.ExecutionProvider.html),
[Parsl provider overview](https://parsl.readthedocs.io/en/latest/userguide/configuration/providers/providers.html)).

**Adopted idea:** introduce `SchedulerBackend.submit/status/cancel`, typed
`SubmissionResult`, and normalized `SchedulerStatus`. A canonical job ID is
stored only by AutoGMX runtime metadata.

**Not adopted:** Parsl blocks, workers, polling loop, futures, or dependency.
AutoGMX submits one authoritative worker job and delegates stage/checkpoint
execution to its existing runtime.

### GA4GH TES

TES describes a task independently of a scheduler: command/executors, inputs,
outputs, resources, and metadata are represented in a portable task document.
The TES schema explicitly aims to provide a uniform way to execute batch tasks
across compute environments ([GA4GH TES](https://ga4gh.github.io/task-execution-schemas/)).

**Adopted idea:** AutoGMX `JobSpec` is a deliberately smaller internal task
description containing worker command, working directory, I/O paths, resource
request, scheduler-neutral environment, and provenance labels. A backend maps
`gpu_count`, memory, walltime, and CPU topology to Slurm flags.

**Not adopted:** TES REST API, service deployment, container executor model,
remote object-store URLs, or a TES state server.

### RO-Crate / Workflow Run Crate

RO-Crate separates a research object/data package from contextual workflow and
run entities. Workflow Run Crate distinguishes prospective workflow
description from retrospective execution/provenance (see the
[RO-Crate specification](https://www.researchobject.org/ro-crate/specification)
and [Process Run Crate profile](https://www.researchobject.org/workflow-run-crate/profiles/process_run_crate/)).

**Adopted idea:** keep the bundle manifest, scientific payload, effective
execution snapshot, runtime environment, logs, and outputs as distinct layers.
Manifest records are made RO-Crate-friendly (typed files, hashes, workflow/run
references) without claiming full JSON-LD conformance.

**Not adopted:** a complete `ro-crate-metadata.json`, JSON-LD context, or a
second provenance graph. The existing AutoGMX runtime metadata remains the
single state system.

### BioCompute Object

BioCompute groups metadata into domains. In particular, the parametric domain
describes parameters that can affect computational output, while execution
describes the environment and software used to run it, and I/O describes global
inputs/outputs ([BioCompute domains](https://docs.biocomputeobject.org/bco-domains/),
[execution domain](https://docs.biocomputeobject.org/execution-domain/)).

**Adopted idea:** scientific identity/hash covers project parameters and input
content; deployment override/provenance covers Python, AutoGMX, GROMACS,
modules, scheduler, and resources. These domains are never silently merged.

**Not adopted:** BCO JSON schema, digital-signature profile, or a BCO export.

### Common Workflow Language

CWL defines a portable data/execution model with explicit inputs, outputs,
requirements, and process validation, while leaving scheduling and runtime
platform concerns to the implementation ([CWL v1.2.1](https://www.commonwl.org/v1.2/Workflow.html)).

**Adopted idea:** declare required capabilities and resources, validate before
execution, and keep paths relative/portable where possible.

**Not adopted:** rewriting AutoGMX as CWL, CWL command-line tools, SALAD
schemas, or CWL runner behavior. AutoGMX must continue to support its existing
`project.yaml` schema and checkpoint semantics.

## Answers to the required questions

### A. Where is scientific workflow ownership today?

The authoritative scientific definition is the existing `project.yaml`, loaded
through `workflow.config` and validated by the existing pipeline. Scientific
stage ownership is in `workflow.pipeline`, heme/MCPB modules, scientific
identity comparison, checkpoint storage, and runtime state/lock modules. The
bundle exporter may copy and path-rewrite the project configuration, but may
not invent or correct scientific values.

### B. Where is scheduler execution ownership today?

Before v3, the bundle only detected scheduler tools and printed a preview; the
example `server/slurm/autogmx.slurm` was not an authoritative backend. Existing
AutoGMX runtime metadata owns workflow/process state, but no shared scheduler
submission abstraction existed. v3 moves scheduler ownership into
`server/execution.py` (`LocalBackend` and `SlurmBackend`) while leaving worker
and checkpoint ownership in the existing AutoGMX runtime.

### C. Is there a real submit/status/cancel abstraction?

Not in the pre-v3 bundle. `bundle_verify.detect_scheduler` only checks command
availability. The v3 `SchedulerBackend` contract provides the missing
authoritative operations and is used by local and Slurm execution paths.

### D. Is Server Profile a Nextflow-like profile or scientific configuration?

The intended boundary is a deployment profile, but the old bundle still kept
`modules`, `bootstrap_commands`, and `environment_scripts` next to scheduler
and resources. This is a split-brain risk because bootstrap values can be
rendered into another file. v3 gives pre-Python bootstrap one source and keeps
post-Python `server_profile.yaml` focused on scheduler, resources, executable
resolution, and structured scheduler options. Scientific keys are rejected.

### E. Does AutoGMX need JobSpec?

Yes. A typed, scheduler-independent `JobSpec` is the narrow boundary that
prevents GUI/scientific code from spelling `#SBATCH`, prevents login nodes from
running production work, and makes local and Slurm execution testable through
the same interface. It is intentionally smaller than TES and is not a public
workflow language.

### F. Which mature designs are worth adopting?

1. Profile/executor separation (Nextflow, Snakemake).
2. Uniform submission/status/cancel provider contract (Parsl).
3. Scheduler-neutral task/resource description (TES).
4. Prospective-vs-retrospective provenance separation (RO-Crate).
5. Parameter-vs-execution environment separation (BioCompute).
6. Explicit inputs/outputs/requirements and fail-closed validation (CWL).

### G. Which designs should not be adopted?

AutoGMX should not embed another workflow engine, copy its DSL, add a TES
server, introduce a REST control plane, replace its checkpoint system, or
duplicate the workflow tree in every bundle. Those changes would create a
second scientific/state authority and risk breaking P450/MCPB semantics and
Windows local runs.

## Resulting boundary contracts

| Layer | AutoGMX authority | Must contain | Must not contain |
| --- | --- | --- | --- |
| `ScientificDefinition` | `project.yaml` + existing pipeline | scientific inputs, chemistry, force field, simulation, analysis | scheduler, partition, module, host paths |
| `DeploymentProfile` | profile + one bootstrap source | Python/AutoGMX/GROMACS resolution, scheduler, resources, bootstrap reference | pH, salt, heme identity, MD parameters |
| `ExecutionPlan` | planner | execution instance, stages, dependency/capability plan, resume policy | `#SBATCH`, raw shell fragments |
| `JobSpec` | typed execution model | worker command, I/O, resource request, scheduler request | scientific overrides, scheduler syntax |
| `SchedulerBackend` | authoritative execution layer | validate/render/submit/status/cancel | checkpoint or scientific state machine |
| `EffectiveExecutionSnapshot` | immutable run record | resolved environment/resources, JobSpec, digests, job ID | mutable profile edits |
| `RuntimeProvenance` | sanitized target evidence | versions, capabilities, host/scheduler facts, timestamps | secrets or arbitrary environment dump |

## Implementation implications for AutoGMX

1. Add typed dataclasses and validation first; keep `project.yaml` unchanged.
2. Use the existing project lock/runtime metadata for execution-instance and
   duplicate-submit protection.
3. Make explicit `scheduler: slurm` fail closed when Slurm tools are absent;
   only `scheduler: auto` may choose local fallback.
4. Generate an immutable `effective_execution.json` at local start or after a
   successful Slurm submission. Later profile edits create a new override
   record and never rewrite the old snapshot.
5. Make `--check` pure preflight and `--dry-run` a real JobSpec/render
   preview; neither may submit, prepare, mutate checkpoints, or run `mdrun`.
6. Gate conditional dependencies from the scientific definition. Protein-only
   projects report MCPB as `NOT_APPLICABLE`; P450/MCPB projects block when
   MCPB/AmberTools or force-field identity is missing/mismatched.
7. Preserve existing P450/heme identity: heme b, axial Cys coordination,
   Fe–S metal coordination, no covalent crosslink, HEM outside ordinary ligand
   parameterization, and MCPB force-field mismatch blocking.

## Review conclusion

The reference architectures support a narrow additive execution layer. They do
not justify changing AutoGMX into a general workflow engine. The v3 plan below
therefore implements typed execution contracts, authoritative Local/Slurm
backends, frozen snapshots, sanitized provenance, capability gates, and bundle
portability while preserving the existing scientific and Windows authorities.

