# Automatic Release Version Synchronization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add one explicit release-time command that synchronizes AutoGMX's active version metadata from `version.py`, verifies consistency, and makes all release builders fail closed on drift.

**Architecture:** `packaging/versioning.py` owns strict version parsing, repository-wide consistency checks, and transactional synchronization. Runtime modules import `version.__version__` instead of embedding release numbers; build entry points call the shared checker and optionally invoke an explicit version update before creating artifacts.

**Tech Stack:** Python 3.10+, standard library (`argparse`, `dataclasses`, `os`, `pathlib`, `re`, `tempfile`), pytest, existing ZIP/TAR release builders.

## Global Constraints

- `version.py` remains the single authoritative runtime and release version source.
- Only a caller-supplied `X.Y.Z` may change the version; ordinary source edits never bump it.
- Do not run Git commands or create commits.
- Do not install packages or introduce a versioning dependency.
- Preserve Windows GUI, Linux/server packaging, Portable HPC, P450/heme, MCPB, checkpoint/resume, and the current `project.yaml` schema.
- Historical release notes are immutable inputs; `docs/releases/vX.Y.Z.md` must exist before a formal build.
- Every task ends with an explicit test checkpoint in place of a Git commit.

---

### Task 1: Transactional versioning core

**Files:**
- Create: `packaging/versioning.py`
- Create: `tests/test_release_versioning.py`

**Interfaces:**
- Consumes: repository root containing `version.py`, `pyproject.toml`, Windows installer definitions, runtime capability metadata, and release notes.
- Produces: `VersionSyncError`, `validate_release_version(value: str) -> str`, `authoritative_version(root: Path) -> str`, `check_version_consistency(root: Path, *, require_release_notes: bool = True) -> VersionCheck`, `set_release_version(root: Path, value: str) -> VersionCheck`, `prepare_release_version(root: Path, requested_version: str | None = None) -> str`, `format_issues(check: VersionCheck) -> str`, and CLI operations `set`/`check`.

- [ ] **Step 1: Add failing strict-parser and drift tests**

```python
@pytest.mark.parametrize("value", ["0.6.18", "1.0.0", "12.34.56"])
def test_validate_release_version_accepts_three_numeric_components(value):
    assert versioning.validate_release_version(value) == value

@pytest.mark.parametrize("value", ["v0.6.18", "0.6", "0.6.18rc1", " 0.6.18", "0.-1.0"])
def test_validate_release_version_rejects_non_release_values(value):
    with pytest.raises(versioning.VersionSyncError):
        versioning.validate_release_version(value)

def test_check_names_each_drifted_consumer(repo_fixture):
    (repo_fixture / "pyproject.toml").write_text('[project]\nversion = "9.9.9"\n')
    result = versioning.check_version_consistency(repo_fixture, require_release_notes=False)
    assert not result.ok
    assert any(issue.path == "pyproject.toml" for issue in result.issues)
```

- [ ] **Step 2: Run the parser/drift tests and confirm the module is missing**

Run: `python -m pytest -q tests/test_release_versioning.py -k "validate_release_version or drift"`

Expected: collection/import failure because `packaging/versioning.py` does not yet exist.

- [ ] **Step 3: Implement typed parsing and read-only checks**

```python
VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")

@dataclass(frozen=True)
class VersionIssue:
    path: str
    field: str
    expected: str
    actual: str | None

@dataclass(frozen=True)
class VersionCheck:
    version: str
    issues: tuple[VersionIssue, ...]

    @property
    def ok(self) -> bool:
        return not self.issues
```

Define one exact regular-expression replacement contract for each derived field. Require exactly one match per file. `check_version_consistency` must only read files and must report a missing `docs/releases/v<version>.md` as a `VersionIssue` when `require_release_notes=True`.

- [ ] **Step 4: Add failing transactional, rollback, and idempotence tests**

```python
def test_set_updates_every_consumer_and_is_idempotent(repo_fixture):
    first = versioning.set_release_version(repo_fixture, "0.6.18")
    before = {p: p.read_bytes() for p in repo_fixture.rglob("*") if p.is_file()}
    second = versioning.set_release_version(repo_fixture, "0.6.18")
    after = {p: p.read_bytes() for p in repo_fixture.rglob("*") if p.is_file()}
    assert first.ok and second.ok and before == after

def test_prewrite_validation_failure_changes_nothing(repo_fixture):
    target = repo_fixture / "packaging" / "installer.nsi"
    target.write_text("missing version definition\n", encoding="utf-8")
    before = _tree_bytes(repo_fixture)
    with pytest.raises(versioning.VersionSyncError):
        versioning.set_release_version(repo_fixture, "0.6.18")
    assert _tree_bytes(repo_fixture) == before

def test_replace_failure_rolls_back_all_destinations(repo_fixture, monkeypatch):
    before = _tree_bytes(repo_fixture)
    real_replace = versioning.os.replace
    calls = 0
    def fail_second(source, destination):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("simulated replace failure")
        return real_replace(source, destination)
    monkeypatch.setattr(versioning.os, "replace", fail_second)
    with pytest.raises(versioning.VersionSyncError, match="rollback"):
        versioning.set_release_version(repo_fixture, "0.6.18")
    assert _tree_bytes(repo_fixture) == before
```

- [ ] **Step 5: Implement pre-rendering, atomic replacement, and rollback**

Read every original byte string first, render every destination in memory, validate all replacements, then create sibling temporary files. Replace destinations one at a time with `os.replace`; on failure, restore already-replaced paths from their retained original bytes via new sibling temporary files. Always remove unused temporary files. Re-run `check_version_consistency` after a successful set and raise if any issue remains.

Implement `prepare_release_version` as the only builder-facing gate: when
`requested_version` is present it calls `set_release_version`; it then performs
a release-note-requiring check and returns `check.version`, or raises
`VersionSyncError(format_issues(check))` on drift.

- [ ] **Step 6: Implement the non-interactive CLI**

```python
parser = argparse.ArgumentParser()
sub = parser.add_subparsers(dest="operation", required=True)
sub.add_parser("check")
set_parser = sub.add_parser("set")
set_parser.add_argument("version")
parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
```

Print a bounded JSON result containing `version`, `status`, and field-specific issues. Exit `0` only when the final check passes; exit `2` on invalid input, drift, missing release notes, or a transaction failure.

- [ ] **Step 7: Verify the complete core**

Run: `python -m pytest -q tests/test_release_versioning.py --basetemp .pytest-versioning-core`

Expected: all core versioning tests pass.

---

### Task 2: Remove active hard-coded runtime version duplicates

**Files:**
- Modify: `server/portable_bundle.py`
- Modify: `app/__init__.py`
- Modify: `workflow/__init__.py`
- Modify: `tests/test_release_v0617.py`
- Create: `tests/test_release_identity.py`

**Interfaces:**
- Consumes: `version.__version__` and Task 1's read-only consistency check.
- Produces: one active runtime identity across app, workflow, server bundle manifests, and packaging metadata; v0.6.17 tests become historical rather than the active version authority.

- [ ] **Step 1: Add a failing dynamic identity test**

```python
def test_active_release_identity_has_one_authority():
    current = authoritative_version(ROOT)
    check = check_version_consistency(ROOT)
    assert check.ok, check.issues
    assert version.__version__ == app.__version__ == workflow.__version__ == current
    assert portable_bundle.BUNDLE_VERSION == current
```

- [ ] **Step 2: Run the identity test and confirm the server constant is still independent**

Run: `python -m pytest -q tests/test_release_identity.py`

Expected: failure until `server.portable_bundle.BUNDLE_VERSION` imports the authority and the consistency module exists.

- [ ] **Step 3: Replace active embedded versions**

Use `from version import __version__` in `server/portable_bundle.py` and assign `BUNDLE_VERSION = __version__`. Change the import-failure fallbacks in `app/__init__.py` and `workflow/__init__.py` to `"0+unknown"`; a missing authority must never impersonate a real release.

- [ ] **Step 4: Make v0.6.17 tests historical**

Keep the v0.6.17 archive/release-note boundary assertions, but move the active identity assertion to `tests/test_release_identity.py`. The historical file must not assert that the current runtime is forever `0.6.17`; it should continue checking `docs/releases/v0.6.17.md` and the v0.6.17 marker.

- [ ] **Step 5: Verify runtime identity and historical evidence**

Run: `python -m pytest -q tests/test_release_identity.py tests/test_release_v0617.py --basetemp .pytest-versioning-identity`

Expected: dynamic identity and v0.6.17 historical tests pass together.

---

### Task 3: Integrate source, Windows, server, and Linux release builders

**Files:**
- Modify: `packaging/build_release_archives.py`
- Modify: `packaging/build_server_release.py`
- Modify: `packaging/build_windows_exe.py`
- Modify: `packaging/build_platform_releases.py`
- Modify: `tests/test_release_versioning.py`
- Modify: `tests/test_server_release_v0612.py`
- Modify: `tests/test_dual_platform_release_v0612.py`
- Modify: `tests/test_deploy_layer_v055.py`
- Modify: `tests/test_packaging_fusion_v055.py`

**Interfaces:**
- Consumes: `authoritative_version`, `check_version_consistency`, and `set_release_version` from Task 1.
- Produces: `--release-version X.Y.Z` on Python release entry points; no-argument builds validate and use the current authority.

- [ ] **Step 1: Add failing build-gate tests**

```python
def test_release_preflight_blocks_version_drift(tmp_repo):
    _seed_release_tree(tmp_repo)
    (tmp_repo / "pyproject.toml").write_text('[project]\nversion = "9.9.9"\n')
    with pytest.raises(VersionSyncError):
        versioning.prepare_release_version(tmp_repo)

def test_explicit_release_version_syncs_before_build(tmp_repo):
    _seed_release_tree(tmp_repo, release_notes="0.6.18")
    value = versioning.prepare_release_version(tmp_repo, "0.6.18")
    assert value == "0.6.18"
    assert check_version_consistency(tmp_repo).ok
```

- [ ] **Step 2: Run the build-gate tests and confirm the helper functions are absent**

Run: `python -m pytest -q tests/test_release_versioning.py -k "builder or build or explicit_release"`

Expected: failures naming missing release preflight helpers.

- [ ] **Step 3: Add shared builder preflight behavior**

Each entry point follows this exact flow before touching `dist/`:

```python
if args.release_version:
    set_release_version(root, args.release_version)
check = check_version_consistency(root)
if not check.ok:
    raise VersionSyncError(format_issues(check))
release_version = check.version
```

Change builder-local readers to delegate to `authoritative_version(root)`. Add `--release-version` only to entry points that build formal release artifacts; library functions retain explicit arguments where existing tests rely on them, but reject an argument that differs from the authoritative version.

- [ ] **Step 4: Ensure artifact publication happens after preflight**

Verify source ZIP, Windows ZIP, server ZIP/TAR.GZ, and Linux TAR.GZ paths are computed only after preflight. Keep current temporary-file/archive reopen validation and checksum generation. A failed check must leave pre-existing output artifacts untouched.

- [ ] **Step 5: Add artifact-name and manifest tests**

```python
def test_synced_version_drives_source_manifest(tmp_path, synchronized_repo):
    output = build_source_archive("0.6.18")
    assert output.name == "AutoGMX-Source-v0.6.18.zip"
    manifest = verify_source_archive(output, "0.6.18")
    assert manifest["version"] == "0.6.18"

def test_server_builder_rejects_requested_version_different_from_authority(synchronized_repo):
    with pytest.raises(RuntimeError, match="differs from project version"):
        build_linux_release(synchronized_repo, synchronized_repo / "dist", "0.6.19")
```

- [ ] **Step 6: Verify all packaging integrations**

Run: `python -m pytest -q tests/test_release_versioning.py tests/test_release_identity.py tests/test_release_v0617.py tests/test_server_release_v0612.py tests/test_dual_platform_release_v0612.py tests/test_deploy_layer_v055.py tests/test_packaging_fusion_v055.py --basetemp .pytest-versioning-packaging`

Expected: all listed release-builder tests pass; unavailable real installer toolchains remain skipped or `NOT RUN`.

---

### Task 4: Document and expose the release workflow

**Files:**
- Modify: `docs/releases/v0.6.17.md`
- Modify: `README.md`
- Modify: `Build-AutoGMX-Releases.bat`
- Modify: `build-windows-exe.ps1` only if its argument forwarding does not already preserve `--release-version`.
- Test: `tests/test_release_versioning.py`

**Interfaces:**
- Consumes: Task 1 CLI and Task 3 builder flags.
- Produces: one documented operator workflow and compatible Windows wrapper forwarding.

- [ ] **Step 1: Add a failing documentation/entry-point contract test**

```python
def test_release_docs_expose_explicit_sync_and_read_only_check():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "python packaging/versioning.py check" in text
    assert "python packaging/versioning.py set 0.6.18" in text
    assert "--release-version 0.6.18" in text
```

- [ ] **Step 2: Document exact commands and safety behavior**

Add this workflow to the release section:

```text
python packaging/versioning.py set 0.6.18
python packaging/versioning.py check
python packaging/build_release_archives.py --source-only
python packaging/build_server_release.py --output-dir dist/v0.6.18 --release-version 0.6.18
```

State that `set` is the only version-changing operation, regular builds are read-only checks, release notes must exist first, and ordinary development never increments the version.

- [ ] **Step 3: Preserve wrapper compatibility**

Keep the existing no-argument Windows paired-release path. When a version is supplied through the wrapper, forward it to the Python/PowerShell release entry point without evaluating or rewriting it in batch syntax.

- [ ] **Step 4: Verify documentation and wrappers**

Run: `python -m pytest -q tests/test_release_versioning.py -k "docs or wrapper or entry_point"`

Expected: command documentation and argument-forwarding contracts pass.

---

### Task 5: Final regression and handoff back to Portable HPC hardening

**Files:**
- No new source file is planned for this verification task.
- Record final results in: `docs/reports/FINAL_ARCHITECTURE.md` when the broader Portable HPC task reaches its final reporting phase.

**Interfaces:**
- Consumes: all completed tasks.
- Produces: verified version automation without changing the active release number, followed by resumption of the outstanding execution architecture work.

- [ ] **Step 1: Run compilation**

Run: `python -m compileall -q app workflow server packaging md_workflow.py`

Expected: exit code `0`; any inaccessible pre-existing cache directory is reported separately and not mislabeled as a source compile failure.

- [ ] **Step 2: Run focused version and release regression**

Run: `python -m pytest -q tests/test_release_versioning.py tests/test_release_identity.py tests/test_release_v0617.py --basetemp .pytest-versioning-final`

Expected: all focused tests pass.

- [ ] **Step 3: Run the existing release/portable test family**

Run: `python -m pytest -q tests/test_release_*.py tests/test_portable_*.py tests/test_scheduler_backends_v0617.py tests/test_execution_hardening_v0617.py --basetemp .pytest-versioning-release-regression`

Expected: no failures; environment-dependent real Windows, Slurm, GROMACS, MCPB, and long-MD checks remain `SKIPPED` or `NOT RUN`, never converted to `PASS`.

- [ ] **Step 4: Verify the active v0.6.17 tree without changing it**

Run: `python packaging/versioning.py check`

Expected: JSON status `PASS`, version `0.6.17`, and no modified file caused by the check.

- [ ] **Step 5: Resume the approved Portable HPC completion sequence**

Continue the existing v3 plan at execution-lock/status reconciliation, final architecture documentation, full regression, source archive build, Linux package build, archive reopen/hash/path/mode verification, and accurate `NOT RUN` reporting for unavailable real HPC/scientific tools.
