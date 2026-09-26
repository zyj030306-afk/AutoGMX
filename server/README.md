# AutoGMX Linux Server Edition

This directory runs the existing resumable CLI workflow without the Windows GUI. It supports CPU nodes, NVIDIA CUDA nodes, existing GROMACS installations, optional `tmux`, and optional Slurm.

## Install

```bash
tar -xzf AutoGMX-Linux-v0.6.13.tar.gz
cd AutoGMX-Linux-v0.6.13
bash server/install_server.sh --prefix "$HOME/autogmx-runtime" --gmx "$(command -v gmx)"
"$HOME/autogmx-runtime/bin/autogmx-doctor"
```

Use `--no-deps` when the administrator has already provisioned the Python environment. The package does not contain Windows runtime files or a GROMACS binary.

## Project workflow

Keep project paths relative to the project directory. Upload the structure and its reviewed ITP/GRO/PRM files, then run:

```bash
autogmx-server validate --config projects/demo/config/project.yaml
autogmx-server prepare --config projects/demo/config/project.yaml
autogmx-server benchmark --config projects/demo/config/project.yaml
autogmx-server status --config projects/demo/config/project.yaml
autogmx-server analyze --config projects/demo/config/project.yaml
autogmx-server report --config projects/demo/config/project.yaml
```

`autogmx-server run` and `autogmx-server resume` are intentionally rejected at
the installed entry point. Production work must enter through a portable
bundle submission and its identity-bound `worker` command.

Production execution is admitted through the portable bundle launcher. It
performs preflight and planning on the login node, persists one execution
identity, and dispatches exactly one `autogmx-server worker` job;
`server/run_autogmx.sh` refuses direct `run`/`resume` production commands.
The compute allocation must present the recorded execution ID, stage,
scheduler job identity, and matching `JobSpec` before workflow writes are
allowed. `--project` accepts either a project directory or a YAML file. The
server must run its own benchmark; Windows CPU/GPU percentages and ns/day
values are not portable.

The worker publishes durable stage/output evidence. A scheduler `COMPLETED`
row alone never becomes workflow success, and unknown/stale scheduler states
remain blocking. Local cancellation is cross-process and verifies the
persisted PID, creation time, and owner token before signalling anything.

## GPU and Slurm

Run `nvidia-smi` and `autogmx-doctor` on the same compute node that will run GROMACS. Load the cluster's CUDA/GROMACS modules before installation. Copy `server/slurm/autogmx.slurm`, set `PROJECT_CONFIG`, request the desired CPU/memory/GPU resources, and submit with `sbatch`.

## Salt semantics

`environment.salt.enabled: false` means no bulk NaCl/KCl pair. Automatic neutralization remains controlled by `neutralize`; any ions needed for net-charge correction are reported as neutralization ions, not as NaCl. NH₄Cl creates Cl⁻ only when the molecular-ion solution is explicitly selected with nonzero concentration.

## Resume and portability

`resume` preserves verified checkpoints. Do not copy a Windows `.cpt` blindly to Linux: use the same GROMACS major/minor version and compatible topology, and make a backup first. If salt settings change, rebuild `05_ions` or use a new output directory; the workflow refuses to silently reuse an incompatible ionized system.

## Thin Linux/HPC execution bundle (v0.6.19)

The Windows GUI and CLI can export a portable handoff with:

```bash
python md_workflow.py export-linux \
  --config path/to/config/project.yaml \
  --output project-name-linux-job.tar.gz \
  --server-profile config/server_profile.yaml
```

The GUI action is **导出 Linux/HPC 任务**.  The archive is intentionally thin:
it contains the scientific `project.yaml`, an execution-only
`server_profile.yaml`, referenced input files, a manifest, SHA-256 checksums,
and small launch/verification scripts.  It does not contain Python,
AutoGMX, GROMACS, AmberTools, CUDA, or a second workflow/state machine.

On a compatible target host:

```bash
tar -xzf project-name-linux-job.tar.gz
cd project-name-linux-job
bash run.sh --check
bash run.sh --dry-run
bash run.sh
bash status.sh
bash resume.sh
```

`run.sh` delegates validation/planning and the admitted execution to the
installed target AutoGMX. The bundle never calls `gmx mdrun` directly and does
not submit an independent Slurm state machine. `scheduler: auto` checks
`sbatch`, `squeue`, and `scancel`; an explicit `slurm` setting fails closed if
they are unavailable, while `local` requires no scheduler.  The target check
records `reports/runtime_environment.json` without dumping the environment or
secrets.  Missing real dependencies are reported as `REQUIRED/MISSING`, not
silently installed.

For a new run use `bash run.sh --check`, then `bash run.sh --dry-run`, and only
then `bash run.sh` on the target host. Use `bash status.sh` for the persisted
execution state and `bash resume.sh` only when the existing CPT validator
reports `CPT_VALID`. `--check` and `--dry-run` do not create execution state,
submit Slurm work, prepare topology, or run MD.

The profile's single `bootstrap.steps` list is shown in the GUI before export
and is executed in its exact original order.  Step types are `module_init`,
`module`, `command`, `environment_script`, and `activation`.  The generated
`server_bootstrap.sh` is the only pre-Python launcher authority; it does not
parse YAML, install packages, or infer library paths.  The selected Python
executable is rendered from the confirmed profile (or can be supplied as
`AUTOGMX_PYTHON`).  Later profile edits are deployment overrides recorded by
the effective-execution provenance flow.
