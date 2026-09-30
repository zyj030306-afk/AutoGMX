# Cross-tree comparison provenance: pre-repair audit

**Status:** confirmed pre-repair failure.  This document records source, a
minimal executable reproduction, and the separately supplied user-archive
observations.  It does not claim that the archive inputs or checkpoint reuse
were validated in this checkout.

## Source-backed cause chain

`analysis.standalone.run_standalone_analysis` performs provenance construction
only after it has completed numerical processing and assembled the publication
snapshot.  Its finalization call at `analysis/standalone.py:2823` invokes
`build_run_provenance` with `root=output_dir.parent` and these four file roles:

| Role | Current argument |
| --- | --- |
| `input_structure` | `coordinates` |
| `tpr` | `Path(inputs.topology)` |
| `source_trajectory` | `Path(inputs.trajectory or coordinates)` |
| `analysis_trajectory` | `Path(processed["fitted"])` |

The comment beside that call says that input files commonly live beside the
output tree, but using `output_dir.parent` only works while every resolved role
remains below that one parent.  In `analysis/provenance.py:199`,
`build_run_provenance` sends each of the four roles through its local
`file_provenance` helper.  That helper first calls
`normalize_relative_path(root, path)` (`analysis/provenance.py:213-221`).
`normalize_relative_path` resolves both values and calls
`resolved.relative_to(root)`; on an escape it raises
`ValueError("Path is outside provenance root: {path}")`
(`analysis/provenance.py:144-152`).  Consequently, no role-specific exception
exists in the current builder: a sibling input fails before provenance or the
publication bundle can be produced.

The GUI worker does not suppress this error.  `StandaloneAnalysisWorker.run`
calls `run_standalone_analysis` (`app/gui/main_window.py:7143`) and its general
exception handler emits `failed(str(exc))` (`app/gui/main_window.py:7362-7363`).
`BatchTerminalRelay.on_failed` forwards that to `_on_batch_item_failed`
(`app/gui/main_window.py:7389-7393`), which writes the failure log and marks the
active item `BatchItemStatus.FAILED` (`app/gui/main_window.py:11762-11792`).
After the batch terminal snapshot is built, `_comparison_non_start_reason`
returns `ANALYSIS_FAILED` when no comparator succeeded and a comparator failed
(`app/gui/main_window.py:11901-11920`); the completed-batch path records that
reason rather than scheduling comparison (`app/gui/main_window.py:11997-12028`).

This is a publication-finalization/provenance failure.  The separately logged
one-frame `gmx cluster` process crash is an independent command/runtime issue:
it must not be treated as the cause of the outside-root exception or repaired
by changing provenance containment.

## User archive evidence and its limits

The following facts are observations from the previously inspected
user-provided `any.rar` archive, not an input-hash validation performed by this
checkout:

- The Comparator failure log reached 83.1% and recorded the provenance error
  for `wt/06_em/em.gro`.
- The batch summary recorded both planned items as failed and zero as
  succeeded.  Their source inputs were in sibling `wt/` and `M5/` trees,
  whereas generated outputs were under sibling `any/` directories.
- The archive contained no Reference/Comparator publication result artifacts
  and no comparison-result artifacts.  That is consistent with publication
  never completing; it does not establish any alternative comparison outcome.
- Each dataset contained 26 command-checkpoint metadata files with output
  fingerprints.  Those files are candidates for reuse only: their presence
  does not prove that the current validator accepts or reuses the checkpoints.
- The source input files themselves were absent from the archive, so their
  hashes and runtime readability cannot be independently verified.  The batch
  summary also does not preserve whether automatic comparison was enabled.

## Minimal executable reproduction

The current builder was run against a temporary, machine-independent fixture:

```
project/
  wt/06_em/em.gro
  wt/06_em/em.tpr
  wt/06_em/em.xtc
  any/13_em-603b397b/processed/md_fit.xtc
```

The fixture called `build_run_provenance` with `root=output.parent` and all
four roles above.  The observed result was exactly:

```
ValueError: Path is outside provenance root
```

No temporary absolute path is retained here.  The first external role
(`input_structure`) fails during normalization, so the current all-role builder
does not proceed to hash or publish any of the remaining roles.

## Verification record

The fixture command completed with the expected error text.  The relevant
source call sites were inspected in `analysis/provenance.py`,
`analysis/standalone.py`, `analysis/pipeline.py`, `analysis/batch_analysis.py`,
and `app/gui/main_window.py`.  At audit time, `git diff --` for those source
files was empty and `git diff --check` was clean; this audit changes no
production behavior.

## Post-repair implementation disposition

The source repair now scopes the standalone publication root to `output_dir`.
Run provenance schema 2 records `input_structure`, `tpr`, and
`source_trajectory` as `external_input` when they resolve outside that root;
the records contain exact SHA-256 and byte size plus a sanitized basename hint,
not an absolute path. `analysis_trajectory` remains root-scoped. The trusted
publication loader accepts run-provenance schemas 1 and 2, validates the
nested provenance model, and continues requiring results snapshots to remain
schema 1. Schema-1 file records without a scope continue to mean `root`.

`normalize_relative_path`, artifact-manifest path validation, the artifact
manifest schema, pipeline root selection, `build_run_id`, and scientific
algorithms are unchanged. The final release-gate results and any remaining
limitations are recorded in `COMPARISON_PROVENANCE_V16_REPORT.md` after the
test and compilation gates complete; the archive still cannot establish
source input hashes or a real Windows/GROMACS replay.
