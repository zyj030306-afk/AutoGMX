# AutoGMX v0.6.17 portable Linux/HPC execution bundle

## Architecture

The Windows project designer remains the only scientific configuration owner.
`config/project.yaml` is copied with schema-aware relative path rewrites; no
force field, pH, salt, box, heme state, ligand state, QM setting, or MD value
is changed.  `config/server_profile.yaml` is a separate execution-only profile
for scheduler/resource/bootstrap discovery.  The target-side
`server_bootstrap.sh` prepares the explicitly confirmed shell environment,
then `launcher/bundle_runner.py` calls the installed `autogmx-workflow`,
`autogmx-server`, or target `md_workflow.py`.

The bundle does not copy `workflow/`, Python, GROMACS, AmberTools, CUDA, or a
second checkpoint/scheduler implementation.  Existing AutoGMX owns validation,
preparation, run, status, resume, active-job detection, orphan reconciliation,
and CPT compatibility.  The first Linux check writes a bounded
`reports/runtime_environment.json` containing host/runtime provenance only.

## Bundle layout

```text
<project>-linux-job/
├── run.sh
├── status.sh
├── resume.sh
├── server_bootstrap.sh
├── config/project.yaml
├── config/server_profile.yaml
├── inputs/...
├── launcher/bundle_runner.py
├── launcher/bundle_verify.py
├── manifest.json
├── SHA256SUMS
├── BUNDLE_VERSION
└── README.txt
```

The archive writer enforces UTF-8/LF, safe archive members, `0755` for shell
entry points, and `0644` for other files.  Duplicate basenames receive a
content-derived suffix.  Symlink references are resolved and copied as data;
external symlinks are never emitted into the archive.

## Scientific safety gates

Export is new-run only and side-effect-free.  It invokes the existing
side-effect-free project validator, collects only referenced inputs, hashes
them, and builds a path-free scientific projection.  An incomplete heme/P450
state or MCPB/protein force-field mismatch is `BLOCK EXPORT`.  HEM Fe–Cys is
kept as heme b metal coordination (`is_metal_coordination: true`,
`is_covalent_crosslink: false`) and is never moved into ordinary ACPYPE/GAFF2
ligands.  `server_profile.yaml` rejects scientific overrides and obvious
secret fields.

## Verification evidence

- Full repository regression: **PASS — 3560 passed, 33 skipped, 53
  warnings, 12 subtests passed**. The final run used an isolated temporary
  directory; skipped cases require Windows symlink/POSIX privilege, real
  GROMACS, or native HPC tools and remain explicitly skipped/NOT RUN.
- Portable v3 / Task 5–7 / P450/heme/CPT/archive focused tests: **PASS — 434
  passed, 8 skipped**.
- Python compile check for `app`, `workflow`, `server`, and `md_workflow.py`:
  **PASS**.
- WSL shell harness with mocked Python/GROMACS/AutoGMX tools: **PASS** —
  `run.sh --check`, `run.sh --dry-run`, `status.sh`, and `resume.sh` all
  returned zero and produced `reports/runtime_environment.json`.
- Real target Linux GROMACS/AutoGMX/Slurm/MCPB execution: **NOT RUN** in this
  Windows environment.  Run `bash run.sh --check` on the target and treat
  `REQUIRED/MISSING` as a blocking result.
- Long MD, checkpoint continuation, and active scheduler-job behavior are
  delegated to the existing target AutoGMX and remain **NOT RUN** here.

## Final artifacts

Built and reopened on 2026-09-22:

```text
dist/AutoGMX-Source-v0.6.17.zip
SHA256: see `dist/AutoGMX-Source-v0.6.17.zip.sha256`

dist/AutoGMX-Linux-v0.6.17.tar.gz
SHA256: see `dist/AutoGMX-Linux-v0.6.17.tar.gz.sha256`
```

The source archive manifest re-opened with 885 files (886 ZIP entries). The
Linux archive re-opened with 763 TAR.GZ entries, safe POSIX paths and
executable bits on its server entry scripts; CRLF script bytes were absent.
