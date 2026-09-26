# AutoGMX v0.5.47 WSL Probe Output Compatibility Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the WSL ligand-environment home probe reliably parse valid markers from stdout, stderr, noisy/encoded output, or one safe fallback probe, then publish AutoGMX v0.5.47.

**Architecture:** Keep all behavior inside `installer/wsl_ligand_installer.py`: one pure output-normalization layer, one primary `bash -lc` probe, and one `/bin/sh -c` fallback used only after a zero-exit primary result lacks required markers. Extend the existing result record with bounded, redacted probe diagnostics while preserving v0.5.46 JSON compatibility and every existing path/space/incomplete-prefix safety gate.

**Tech Stack:** Python 3.10+ standard library, pytest, Windows `wsl.exe`, POSIX shell probes, PySide6 offscreen regression tests, PowerShell release verification.

## Global Constraints

- Only WSL ligand-environment read-only probe parsing may change; do not modify GROMACS, MD, analysis, VMD, co-solvent, or user WSL files.
- Do not install, delete, rename, move, or overwrite `~/miniforge3` during probe handling.
- Preserve absolute-home, non-root, writable-home, minimum 4 GiB free-space, installer-file, and incomplete-prefix checks.
- Do not add dependencies; use the Python standard library and argument arrays without shell-string construction on Windows.
- All diagnostic excerpts must pass through `installer.common.redact` and be bounded to 1200 characters.
- Existing v0.5.46 result JSON without new fields must remain readable.
- Automated tests must not call real network, WSL, GROMACS, or modify user environments.
- Release version is exactly `0.5.47`; the clean release directory contains exactly one source ZIP and one SHA256 file.

---

### Task 1: Normalize and parse WSL marker output from both channels

**Files:**
- Modify: `installer/wsl_ligand_installer.py`
- Modify: `tests/test_wsl_install_location_v0546.py`

**Interfaces:**
- Consumes: `CommandResult.stdout: str`, `CommandResult.stderr: str`.
- Produces: `MissingProbeMarkers(InstallerError)`, `_combined_probe_output(result: CommandResult) -> str`, `_probe_markers(text: str) -> dict[str, str]`.
- `_probe_markers` accepts BOM, NUL, ANSI CSI/OSC, CRLF, and non-marker line prefixes.
- Conflicting non-empty values for `AUTOGMX_RESOLVED_HOME`, `AUTOGMX_HOME_WRITABLE`, `AUTOGMX_FREE_KIB`, or `AUTOGMX_ROOT_STATE` raise `InstallerError`.

- [ ] **Step 1: Write failing dual-channel and normalization tests**

```python
def test_probe_markers_accept_stderr_bom_nul_ansi_and_prefix() -> None:
    result = _result(
        ["wsl.exe"],
        stdout="launcher noise\r\n",
        stderr=(
            "\ufeff\x1b[32mtrace: AUTOGMX_RESOLVED_HOME=/home/tester\x1b[0m\r\n"
            "AUTOGMX_HOME_WRITABLE=1\x00\r\n"
            "AUTOGMX_FREE_KIB=8388608\r\n"
            "AUTOGMX_ROOT_STATE=missing\r\n"
        ),
    )
    markers = _probe_markers(_combined_probe_output(result))
    assert markers["AUTOGMX_RESOLVED_HOME"] == "/home/tester"
    assert markers["AUTOGMX_HOME_WRITABLE"] == "1"


def test_probe_markers_reject_conflicting_security_values() -> None:
    text = "AUTOGMX_RESOLVED_HOME=/home/a\nAUTOGMX_RESOLVED_HOME=/home/b\n"
    with pytest.raises(InstallerError, match="冲突"):
        _probe_markers(text)
```

- [ ] **Step 2: Run the new tests and confirm failure**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_wsl_install_location_v0546.py -q
```

Expected: FAIL because `_combined_probe_output` does not exist and marker parsing requires a clean line prefix.

- [ ] **Step 3: Implement bounded output combination and tolerant marker parsing**

```python
ANSI_ESCAPE_RE = re.compile(
    r"\x1B(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))"
)
SECURITY_MARKERS = {
    "AUTOGMX_RESOLVED_HOME",
    "AUTOGMX_HOME_WRITABLE",
    "AUTOGMX_FREE_KIB",
    "AUTOGMX_ROOT_STATE",
}
MARKER_RE = re.compile(r"(AUTOGMX_[A-Z0-9_]+)=([^\r\n]*)")


class MissingProbeMarkers(InstallerError):
    """The probe ran, but did not return the required location markers."""


def _combined_probe_output(result: Any) -> str:
    return "\n".join(part for part in (result.stdout, result.stderr) if part)


def _probe_markers(text: str) -> dict[str, str]:
    normalized = ANSI_ESCAPE_RE.sub("", text.replace("\ufeff", "").replace("\x00", ""))
    values: dict[str, str] = {}
    for match in MARKER_RE.finditer(normalized):
        key, value = match.group(1), match.group(2).strip()
        previous = values.get(key)
        if key in SECURITY_MARKERS and previous and value and previous != value:
            raise InstallerError(f"WSL 探针返回冲突的安全标记：{key}")
        if value or key not in values:
            values[key] = value
    return values
```

Change only the “home is absent/not absolute because the marker is missing” branch in `_parse_home_probe` to raise `MissingProbeMarkers`. A present but relative home, `/`, an unwritable home, insufficient space, invalid root state, or conflicting marker remains an immediate `InstallerError` and must never trigger a retry.

- [ ] **Step 4: Run the focused tests and confirm pass**

Run the Step 2 command. Expected: all tests in the file PASS.

- [ ] **Step 5: Record the review checkpoint**

Because this source directory is not a Git repository, append the completed task and test command to `MODIFIED_FILES_V0547.md` instead of fabricating a commit.

### Task 2: Add one safe `/bin/sh` fallback probe

**Files:**
- Modify: `installer/wsl_ligand_installer.py`
- Modify: `tests/test_wsl_install_location_v0546.py`
- Modify: `tests/test_wsl_ligand_installer_v055.py`

**Interfaces:**
- Consumes: primary `CommandResult` from `[wsl, "-d", distribution, "--", "bash", "-lc", payload]`.
- Produces: `_fallback_home_probe_payload() -> str`, `WslProbeDiagnostic`, `WslProbeError`, and `_probe_install_location(runner: Callable[..., Any], wsl: str, distribution: str) -> tuple[WslInstallLocation, WslProbeDiagnostic]`.
- `WslProbeDiagnostic` fields: `attempt`, `returncode`, `stdout_chars`, `stderr_chars`, `output_tail`.

- [ ] **Step 1: Write failing fallback behavior tests**

```python
def test_home_probe_retries_with_sh_when_primary_success_has_no_markers() -> None:
    commands = []
    def runner(command, **_kwargs):
        commands.append(list(map(str, command)))
        if command[4] == "bash":
            return _result(command, stdout="")
        return _result(command, stderr=_home_output())
    location, diagnostic = _probe_install_location(runner, "wsl.exe", "Ubuntu")
    assert location.home == "/home/test user"
    assert diagnostic.attempt == "sh-fallback"
    assert [command[4] for command in commands] == ["bash", "sh"]


def test_home_probe_does_not_retry_when_primary_markers_are_complete() -> None:
    calls = []
    def runner(command, **_kwargs):
        calls.append(command)
        return _result(command, stderr=_home_output())
    location, diagnostic = _probe_install_location(runner, "wsl.exe", "Ubuntu")
    assert location.home == "/home/test user"
    assert diagnostic.attempt == "bash-login"
    assert len(calls) == 1
```

- [ ] **Step 2: Run the focused tests and confirm failure**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_wsl_install_location_v0546.py tests/test_wsl_ligand_installer_v055.py -q
```

Expected: FAIL because no fallback payload or diagnostic object exists.

- [ ] **Step 3: Implement the fallback probe and diagnostic object**

```python
@dataclass(frozen=True)
class WslProbeDiagnostic:
    attempt: str
    returncode: int
    stdout_chars: int
    stderr_chars: int
    output_tail: str


class WslProbeError(InstallerError):
    def __init__(self, message: str, diagnostic: WslProbeDiagnostic) -> None:
        super().__init__(message)
        self.diagnostic = diagnostic


def _fallback_home_probe_payload() -> str:
    # The payload already treats getent failure as empty and falls back only to HOME.
    # Executing it with `sh -c` avoids login-startup behavior without guessing /home/$USER.
    return _home_probe_payload()


def _probe_diagnostic(result: Any, attempt: str) -> WslProbeDiagnostic:
    combined = _combined_probe_output(result)
    return WslProbeDiagnostic(
        attempt=attempt,
        returncode=int(result.returncode),
        stdout_chars=len(result.stdout or ""),
        stderr_chars=len(result.stderr or ""),
        output_tail=redact(combined[-1200:]),
    )
```

Primary execution remains `bash -lc`; fallback execution is `[wsl, "-d", distribution, "--", "sh", "-c", _fallback_home_probe_payload()]`. Catch only `MissingProbeMarkers` from a zero-exit primary result. A nonzero primary exit, conflicting markers, relative/root/unwritable home, insufficient space, or invalid root state remains an immediate `InstallerError` with its diagnostic.

Implement those immediate errors as `WslProbeError(message, diagnostic)`. When the fallback also lacks markers, raise `WslProbeError` with the fallback diagnostic and the approved “两种输出模式” message. This preserves the last attempted channel statistics for Task 3 without global variables or mutable output parameters.

- [ ] **Step 4: Update existing fake runners for the new tuple result and command sequence**

Change test runners to identify probes by `AUTOGMX_ROOT_STATE` in the payload and return marker text through either stdout or stderr. Assert that normal existing-environment and install flows still use one home probe.

- [ ] **Step 5: Run focused WSL tests and confirm pass**

Run the Step 2 command plus:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_wsl_miniforge_mirror_v0544.py -q
```

Expected: all focused tests PASS.

### Task 3: Persist useful, redacted probe diagnostics

**Files:**
- Modify: `installer/wsl_ligand_installer.py`
- Modify: `tests/test_wsl_install_location_v0546.py`
- Modify: `tests/test_wsl_ligand_installer_v055.py`

**Interfaces:**
- Extends `WslLigandEnvironmentResult` with optional `probe_attempt`, `probe_returncode`, `probe_stdout_chars`, `probe_stderr_chars`, and `probe_output_tail`.
- `_from_payload` reads absent fields as `None` so v0.5.46 records remain valid.

- [ ] **Step 1: Write failing persistence, compatibility, and redaction tests**

```python
def test_failed_probe_record_has_bounded_redacted_channel_diagnostics(tmp_path: Path) -> None:
    selection = WslSelection("Ubuntu", "/mnt/c/project", 2)
    secret = "proxy=http://user:secret-value@example.test"
    def runner(command, **_kwargs):
        if "AUTOGMX_ROOT_STATE" in str(command[-1]):
            return _result(command, stdout="", stderr=secret)
        raise AssertionError(f"unexpected command: {command}")
    with pytest.raises(InstallerError, match="两种输出模式"):
        ensure_wsl_ligand_environment(
            tmp_path / "runtime",
            tmp_path,
            windows=True,
            wsl_executable="wsl.exe",
            selector=lambda *_args, **_kwargs: (selection, [], []),
            runner=runner,
        )
    payload = json.loads((tmp_path / "runtime/install/wsl-ligand-environment.json").read_text("utf-8"))
    assert payload["failure_stage"] == "home_probe"
    assert payload["probe_attempt"] == "sh-fallback"
    assert payload["probe_stdout_chars"] == 0
    assert payload["probe_stderr_chars"] > 0
    assert "secret-value" not in payload["probe_output_tail"]
    assert "<redacted>" in payload["probe_output_tail"]
    assert len(payload["probe_output_tail"]) <= 1200


def test_v0546_record_without_probe_fields_still_loads(tmp_path: Path) -> None:
    record = tmp_path / "runtime/install/wsl-ligand-environment.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({
        "status": "PASS",
        "detail": "legacy ready",
        "checked_utc": datetime.now(timezone.utc).isoformat(),
        "distribution": "Ubuntu",
        "tools": {name: f"/usr/bin/{name}" for name in REQUIRED_TOOLS},
    }), encoding="utf-8")
    result = recent_wsl_ligand_environment(tmp_path / "runtime")
    assert result is not None and result.ok
    assert result.probe_attempt is None
```

- [ ] **Step 2: Run tests and confirm failure**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_wsl_install_location_v0546.py tests/test_wsl_ligand_installer_v055.py -q
```

Expected: FAIL because the result model does not store probe fields.

- [ ] **Step 3: Add optional result fields and propagate the latest diagnostic**

Add the five optional dataclass fields with `None` defaults, load them in `_from_payload`, and copy them into PASS, NEEDS_REPAIR, and FAIL records whenever a home probe ran. In `ensure_wsl_ligand_environment`, retain the diagnostic returned by a successful location probe; when catching `WslProbeError`, take it from `exc.diagnostic` before writing the FAIL record. Keep cached legacy PASS behavior unchanged.

- [ ] **Step 4: Make the missing-marker error precise**

Use this user-facing shape:

```text
WSL 主目录探针已成功启动，但两种输出模式都没有返回完整标记；阶段=home_probe，主探针/备用探针输出通道统计已写入状态记录。
```

Do not include the complete shell payload or unlimited process output in the exception.

- [ ] **Step 5: Run focused tests and confirm pass**

Run the Step 2 command. Expected: all tests PASS.

### Task 4: Update version, user documentation, and release metadata

**Files:**
- Create: `MODIFIED_FILES_V0547.md`
- Create: `PYTHON_TEST_REPORT_V0547.md`
- Modify: `MODIFICATION_NOTES.md`
- Modify: `README.md`
- Modify: `INSTALLATION.md`
- Modify: `USER_GUIDE.md`
- Modify: `version.py`
- Modify: `pyproject.toml`
- Modify: `app/__init__.py`
- Modify: `workflow/__init__.py`
- Modify: `install.py`
- Modify: `docker-compose.yml`
- Modify: `packaging/installer.iss`
- Modify: `packaging/installer.nsi`
- Modify: `packaging/build_release_archives.py`

**Interfaces:**
- All active version sources expose exactly `0.5.47`.
- Historical v0.5.46 sections remain historical; current installation instructions name `AutoGMX-Source-v0.5.47.zip`.

- [ ] **Step 1: Add v0.5.47 documentation sections**

Document the observed zero-exit/missing-marker failure, dual-channel parsing, one fallback probe, diagnostic JSON fields, and the fact that neither probe mutates WSL. State that `NEEDS_REPAIR` still requires manual backup/move of an incomplete Miniforge directory.

- [ ] **Step 2: Update every active version source**

Set all version constants and installer fallbacks listed above to `0.5.47`; add the v0.5.47 report files to `SOURCE_FILES` in `packaging/build_release_archives.py`.

- [ ] **Step 3: Verify version consistency**

Run:

```powershell
rg -n "0\.5\.46|0\.5\.47" version.py pyproject.toml app/__init__.py workflow/__init__.py install.py docker-compose.yml packaging/installer.iss packaging/installer.nsi README.md INSTALLATION.md USER_GUIDE.md
```

Expected: active sources and current instructions use 0.5.47; 0.5.46 appears only in explicitly historical text or compatibility notes.

### Task 5: Full regression and clean source release

**Files:**
- Modify: `PYTHON_TEST_REPORT_V0547.md`
- Produce: `dist/AutoGMX-Source-v0.5.47.zip`
- Produce: `dist/AutoGMX-Source-v0.5.47.zip.sha256`
- Produce: sibling clean directory `AutoGMX-v0.5.47-release/`

**Interfaces:**
- Source archive prefix: `AutoGMX-Source-v0.5.47/`.
- Release directory contains exactly ZIP and SHA256.

- [ ] **Step 1: Run compile checks**

```powershell
& '.\.test-venv\Scripts\python.exe' -m compileall -q workflow analysis app installer tests install.py md_workflow.py
```

Expected: exit code 0 and no syntax errors.

- [ ] **Step 2: Run complete regression**

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest -q
```

Expected: zero failures and zero skips. Copy the actual pass/subtest count and duration into `PYTHON_TEST_REPORT_V0547.md`; never reuse the v0.5.46 count.

- [ ] **Step 3: Build and verify the source-only archive**

```powershell
& '.\.test-venv\Scripts\python.exe' packaging\build_release_archives.py --source-only
```

Expected: the builder reports version 0.5.47, archive path, size, and SHA256.

- [ ] **Step 4: Create a new clean release directory without deleting older releases**

Create `AutoGMX-v0.5.47-release` beside the source directory only if it does not already exist. Copy the new ZIP and SHA256 into it. If the directory exists, stop rather than deleting unknown files.

- [ ] **Step 5: Independently verify the release**

Recompute SHA256 with `Get-FileHash`; inspect ZIP entries through `System.IO.Compression.ZipFile`. Assert:

- recorded SHA256 equals recomputed SHA256;
- release file count is exactly 2;
- archive includes `version.py`, `MODIFIED_FILES_V0547.md`, and `PYTHON_TEST_REPORT_V0547.md`;
- no `.test-venv`, `.pytest_cache`, `__pycache__`, `*.pyc`, `dist`, `runtime`, `md_project`, old ZIP, or SHA file is embedded.

- [ ] **Step 6: Hand off the verified artifacts**

Report absolute clickable paths for the ZIP, SHA256, test report, modified-files report, design, and implementation plan. Include the exact SHA256 and full regression count. State that a real WSL retry on the affected computer remains the final external validation.
