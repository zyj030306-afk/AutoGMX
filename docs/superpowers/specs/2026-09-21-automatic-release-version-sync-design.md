# AutoGMX Automatic Release Version Synchronization Design

## Goal

Provide one explicit release-time command that accepts a target `X.Y.Z`
version, updates every active version consumer atomically, verifies the result,
and lets the existing release builders produce consistently named artifacts.
Ordinary source edits do not change the version.

## Scope and constraints

- `version.py` is the authoritative runtime and release version source.
- The release operator supplies the new version explicitly; AutoGMX does not
  infer major, minor, or patch changes from Git history.
- No Git command is required or executed.
- Existing Windows, Linux/server, source archive, Portable HPC, P450/heme,
  MCPB, checkpoint/resume, and `project.yaml` behavior remains unchanged.
- Historical release notes and historical release assertions remain records of
  the version they describe and are not rewritten to the new version.
- A formal release requires `docs/releases/vX.Y.Z.md` for the requested
  version. Missing release notes block packaging.

## Version ownership

`version.py::__version__` is the sole authoritative value. The following are
derived release metadata and must match it:

| Consumer | Synchronized field |
| --- | --- |
| `pyproject.toml` | `[project].version` |
| `packaging/installer.iss` | `AppVersion` |
| `packaging/installer.nsi` | `APP_VERSION` |
| `workflow/runtime_capabilities.py` | `compatibility_generation` |
| Source/Windows/Linux builders | artifact names and manifest version read from the authority |

Versioned release-note filenames are inputs, not generated metadata. Tests
that describe v0.6.17 continue to describe v0.6.17; a new dynamic release
identity test verifies the active version without embedding the current value
in a test name.

## Public commands

The versioning module exposes two non-interactive operations:

```text
python packaging/versioning.py set 0.6.18
python packaging/versioning.py check
```

`set` performs these steps in order:

1. Validate the supplied value as exactly three non-negative numeric
   components (`X.Y.Z`) with no prefix, suffix, or whitespace.
2. Read and validate every known destination before changing any file.
3. Render all replacements in memory and ensure each expected field has
   exactly one match.
4. Write temporary files beside their destinations.
5. Atomically replace all destination files.
6. Run the same consistency checks used by `check`.

`check` is read-only. It compares all derived fields with `version.py`, checks
that the matching release-note file exists, and exits nonzero with a
field-specific diagnostic on any mismatch.

Existing build commands continue to work with the already configured version.
They invoke the read-only consistency check before creating artifacts. Release
entry points also accept an explicit `--release-version X.Y.Z`; when supplied,
they run the equivalent of `set X.Y.Z`, then build from the synchronized
authority. A failed synchronization prevents archive creation.

## Failure and atomicity policy

- Invalid versions fail before any write.
- Missing, duplicated, or unrecognized metadata fields fail before any write.
- A write failure preserves the original destination whenever the platform's
  atomic replace succeeds for the other files; the synchronizer retains the
  original bytes and rolls back already replaced destinations. A rollback
  failure is reported explicitly with every affected path.
- Reapplying the current version is successful and byte-for-byte idempotent.
- Builders never silently repair a mismatch unless the caller explicitly
  supplied `--release-version`.
- Temporary files are confined to the destination directory and contain no
  project/runtime data beyond the rendered metadata file.

## Integration with release builders

`packaging/build_release_archives.py` and
`packaging/build_server_release.py` obtain their version through the shared
versioning module. The source ZIP manifest, Windows ZIP, server ZIP/TAR.GZ,
Linux TAR.GZ, checksums, and visible release notes therefore use the same
value. Build validation happens before an existing output is replaced.

The Windows batch/PowerShell entry points pass through an optional release
version but remain compatible with no-argument use. No source archive or
Portable HPC project bundle triggers a version increase on its own.

## Test design

Automated tests cover:

- acceptance of valid `X.Y.Z` values and rejection of prefixes, suffixes,
  partial versions, negative values, and whitespace;
- synchronization of every active metadata consumer;
- read-only drift detection with a diagnostic naming the mismatched field;
- no file changes after invalid input or a pre-write validation failure;
- rollback after a simulated replacement failure;
- idempotent repeated synchronization;
- missing current-version release notes blocking a build;
- source and Linux/server artifact names and manifests using the synchronized
  version;
- dynamic runtime/app/workflow identity consistency;
- preservation of the v0.6.17 historical release tests.

The final regression also runs `python -m compileall` and the relevant release
test suites. Real Windows installer compilation and real Linux/HPC scientific
execution remain reported as `NOT RUN` when those environments are absent.

## Acceptance criteria

The feature is complete when one explicit release command can set a new
version, every active metadata consumer agrees with `version.py`, all builders
refuse drift, release artifacts use the synchronized version, invalid or
partially applicable updates leave the tree unchanged, and no ordinary source
edit changes the version automatically.
