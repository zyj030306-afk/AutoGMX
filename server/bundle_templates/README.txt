AutoGMX Linux/HPC Execution Bundle

This is a portable Linux/HPC execution bundle with target-environment validation.
It is a thin handoff: the target server must already provide compatible Python
3.10+, AutoGMX, GROMACS, and any conditional scientific dependencies.
No system dependency is installed automatically.  The bundle does not delete
checkpoints, logs, trajectories, or runtime metadata.  The target AutoGMX
installation is the authoritative workflow executor.

Usage:
  tar -xzf __PROJECT_ARCHIVE__
  cd <project-name>-linux-job
  # Deployment/bootstrap profile changes require an explicit re-export.
  bash run.sh --check
  bash run.sh --dry-run
  bash run.sh
  bash status.sh
  bash cancel.sh
  bash resume.sh

`--check` and `--dry-run` do not run prepare, grompp, mdrun, QM, MCPB, or
scheduler submission.  A new bundle run creates a new target runtime instance;
transfer of an existing Windows run is not implemented in this release.
