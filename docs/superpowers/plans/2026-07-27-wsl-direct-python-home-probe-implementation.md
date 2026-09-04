# AutoGMX v0.5.48 Direct WSL Python Home Probe Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the WSL home-location Shell probes whose variables are expanded to empty values with one direct `--exec python3 -c` standard-library probe, then publish AutoGMX v0.5.48.

**Architecture:** Keep the existing Windows-side marker parser, safety validation, diagnostic record, Miniforge installer, and project preflight unchanged. Replace only `_home_probe_payload` plus the two-attempt `bash/sh` execution with `_home_probe_python_source()` and a single direct WSL exec command; fake-runner tests provide Linux marker output while Windows tests compile but do not import the Linux-only `pwd` module.

**Tech Stack:** Python 3.10+ standard library, Linux Python `pwd`, `os`, and `shutil`, Windows `wsl.exe --exec`, pytest, PowerShell, PySide6 offscreen regression tests.

## Global Constraints

- The home probe command is exactly `[wsl, "-d", distribution, "--exec", "python3", "-c", source]`.
- The probe source contains no `$`, Shell substitution, `getent`, `awk`, `df`, `bash`, or `sh` invocation.
- Do not add packages, install or repair WSL Python, or create an exchange file.
- Preserve stdout/stderr combination, BOM/NUL/ANSI normalization, conflicting-marker rejection, redaction, and 1200-character diagnostic bound from v0.5.47.
- Preserve absolute-home, non-root, writable-home, minimum 4 GiB free-space, installer-file, and incomplete-Miniforge safety gates.
- Never create, delete, move, rename, or overwrite the user's WSL home or `~/miniforge3` during probing.
- Existing v0.5.47 and older state JSON remains readable.
- Automated tests do not call real WSL, network, GROMACS, or user environments.
- Release version is exactly 0.5.48 and the clean release directory contains only the source ZIP and SHA256 file.

---

### Task 1: Define and test the direct Python probe protocol

**Files:**
- Modify: `installer/wsl_ligand_installer.py`
- Modify: `tests/test_wsl_install_location_v0546.py`

**Interfaces:**
- Produces: `_home_probe_python_source() -> str`.
- The returned source compiles with `compile(source, "<autogmx-wsl-home-probe>", "exec")` on Windows without executing imports.
- The source emits the existing nine `AUTOGMX_*` markers and contains no `$` character.

- [ ] **Step 1: Replace the old Shell-source test expectations with failing Python-source tests**

```python
from installer.wsl_ligand_installer import _home_probe_python_source


def test_direct_home_probe_source_compiles_and_has_no_shell_expansion() -> None:
    source = _home_probe_python_source()
    compile(source, "<autogmx-wsl-home-probe>", "exec")
    assert "$" not in source
    for forbidden in ("getent", "awk", "df -", "bash", "sh -c"):
        assert forbidden not in source
    for marker in (
        "AUTOGMX_UID", "AUTOGMX_USER", "AUTOGMX_PASSWD_HOME",
        "AUTOGMX_ENV_HOME", "AUTOGMX_HOME_SOURCE",
        "AUTOGMX_RESOLVED_HOME", "AUTOGMX_HOME_WRITABLE",
        "AUTOGMX_FREE_KIB", "AUTOGMX_ROOT_STATE",
    ):
        assert marker in source
```

- [ ] **Step 2: Run the focused test and confirm failure**

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_wsl_install_location_v0546.py -q
```

Expected: collection FAIL because `_home_probe_python_source` does not exist.

- [ ] **Step 3: Implement the standard-library probe source**

```python
def _home_probe_python_source() -> str:
    return """import os
import pwd
import shutil

def clean(value):
    return str(value).replace("\\r", " ").replace("\\n", " ")

def emit(key, value):
    print(f"{key}={clean(value)}")

uid = os.getuid()
try:
    passwd_entry = pwd.getpwuid(uid)
except KeyError:
    linux_user = ""
    passwd_home = ""
else:
    linux_user = passwd_entry.pw_name
    passwd_home = passwd_entry.pw_dir
env_home = os.environ.get("HOME", "")
if os.path.isabs(passwd_home):
    home_source = "passwd"
    resolved_home = passwd_home
elif os.path.isabs(env_home):
    home_source = "environment"
    resolved_home = env_home
else:
    home_source = "none"
    resolved_home = ""
home_writable = 0
free_kib = 0
root_state = "missing"
if resolved_home and os.path.isdir(resolved_home):
    home_writable = int(os.access(resolved_home, os.W_OK))
    try:
        free_kib = shutil.disk_usage(resolved_home).free // 1024
    except OSError:
        free_kib = 0
    root = os.path.join(resolved_home, "miniforge3")
    profile = os.path.join(root, "etc", "profile.d", "conda.sh")
    conda = os.path.join(root, "bin", "conda")
    if os.path.isfile(profile) and os.path.isfile(conda) and os.access(conda, os.X_OK):
        root_state = "complete"
    elif os.path.exists(root):
        root_state = "incomplete"
emit("AUTOGMX_UID", uid)
emit("AUTOGMX_USER", linux_user)
emit("AUTOGMX_PASSWD_HOME", passwd_home)
emit("AUTOGMX_ENV_HOME", env_home)
emit("AUTOGMX_HOME_SOURCE", home_source)
emit("AUTOGMX_RESOLVED_HOME", resolved_home)
emit("AUTOGMX_HOME_WRITABLE", home_writable)
emit("AUTOGMX_FREE_KIB", free_kib)
emit("AUTOGMX_ROOT_STATE", root_state)
"""
```

- [ ] **Step 4: Run the Task 1 test and confirm pass**

Run the Step 2 command. Expected: the source protocol test and existing marker parser tests PASS.

- [ ] **Step 5: Record the non-Git checkpoint**

The source directory is not a Git repository. Record the completed task and focused command in `MODIFIED_FILES_V0548.md`; do not fabricate a commit hash.

### Task 2: Replace both Shell attempts with one `--exec python3` call

**Files:**
- Modify: `installer/wsl_ligand_installer.py`
- Modify: `tests/test_wsl_install_location_v0546.py`
- Modify: `tests/test_wsl_ligand_installer_v055.py`

**Interfaces:**
- Consumes: `_home_probe_python_source() -> str` and the existing runner interface.
- Produces: `_probe_install_location(runner: Callable[..., Any], wsl: str, distribution: str) -> tuple[WslInstallLocation, WslProbeDiagnostic]`.
- Successful diagnostic uses `attempt="python-direct"`; every invocation count is one.

- [ ] **Step 1: Write failing exact-command and real-empty-marker regression tests**

```python
def test_home_probe_uses_one_direct_python_exec_and_accepts_stderr_markers() -> None:
    commands = []
    def runner(command, **_kwargs):
        commands.append(list(map(str, command)))
        return _result(command, stderr=_home_output())
    location, diagnostic = _probe_install_location(runner, "wsl.exe", "Ubuntu")
    assert location.home == "/home/test user"
    assert diagnostic.attempt == "python-direct"
    assert len(commands) == 1
    assert commands[0][:6] == ["wsl.exe", "-d", "Ubuntu", "--exec", "python3", "-c"]
    assert "$" not in commands[0][6]


def test_real_empty_value_output_fails_once_without_shell_retry() -> None:
    empty_values = "\n".join(f"{key}=" for key in (
        "AUTOGMX_UID", "AUTOGMX_USER", "AUTOGMX_PASSWD_HOME",
        "AUTOGMX_ENV_HOME", "AUTOGMX_HOME_SOURCE",
        "AUTOGMX_RESOLVED_HOME", "AUTOGMX_HOME_WRITABLE",
        "AUTOGMX_FREE_KIB", "AUTOGMX_ROOT_STATE",
    ))
    calls = []
    def runner(command, **_kwargs):
        calls.append(command)
        return _result(command, stdout=empty_values)
    with pytest.raises(InstallerError, match="直接 Python 探针没有返回完整值"):
        _probe_install_location(runner, "wsl.exe", "Ubuntu")
    assert len(calls) == 1
```

- [ ] **Step 2: Run WSL location/installer tests and confirm failure**

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_wsl_install_location_v0546.py tests/test_wsl_ligand_installer_v055.py -q
```

Expected: FAIL because current code calls `bash -lc`, then `sh -c`, and labels diagnostics `bash-login`/`sh-fallback`.

- [ ] **Step 3: Implement the single direct command**

Replace `_probe_install_location` with this flow:

```python
command = [
    wsl, "-d", distribution, "--exec", "python3", "-c",
    _home_probe_python_source(),
]
result = _invoke(runner, command, timeout=60)
diagnostic = _probe_diagnostic(result, "python-direct")
if not result.ok:
    detail = diagnostic.output_tail or "no output"
    raise WslProbeError(f"WSL 直接 Python 主目录探针失败：{detail}", diagnostic)
try:
    location = _parse_home_probe(_combined_probe_output(result), distribution)
except MissingProbeMarkers as exc:
    raise WslProbeError(
        "WSL 直接 Python 探针没有返回完整值；阶段=home_probe，"
        "输出通道统计已写入状态记录。",
        diagnostic,
    ) from exc
except InstallerError as exc:
    raise WslProbeError(str(exc), diagnostic) from exc
return location, diagnostic
```

Delete `_home_probe_payload` and all home-probe `bash -lc`/`sh -c` fallback code. Do not alter later environment activation or installer commands that legitimately require a shell.

- [ ] **Step 4: Update existing fake runners**

Continue detecting a home probe by `AUTOGMX_ROOT_STATE` in `command[-1]`, but assert the command prefix is `--exec python3 -c`. Replace expectations for `["bash", "sh"]` with exactly one `python3` invocation. Keep stdout and stderr marker variants.

- [ ] **Step 5: Run focused tests and confirm pass**

Run the Step 2 command plus:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_wsl_miniforge_mirror_v0544.py tests/test_project_environment_preflight_v0542.py -q
```

Expected: all focused tests PASS.

### Task 3: Verify diagnostics and legacy record compatibility

**Files:**
- Modify: `tests/test_wsl_install_location_v0546.py`
- Modify: `tests/test_wsl_ligand_installer_v055.py`

**Interfaces:**
- Existing `WslLigandEnvironmentResult` fields remain unchanged.
- New failures store `probe_attempt="python-direct"`; existing v0.5.47 `sh-fallback` records remain loadable as historical strings.

- [ ] **Step 1: Update the failure-record test to the direct probe**

Use a fake runner returning exit code 0 and the real nine empty-value lines. Assert one command, `probe_attempt == "python-direct"`, stdout length equals the fixture length, stderr length is zero, and no Shell fallback appears in the recorded command.

- [ ] **Step 2: Add a historical v0.5.47 record test**

Write a PASS record containing `probe_attempt: "sh-fallback"`, the five probe diagnostic fields, a current timestamp, and all `REQUIRED_TOOLS`. Assert `recent_wsl_ligand_environment` loads it, keeps the historical attempt string, and marks the cached record reused.

- [ ] **Step 3: Run diagnostic and legacy tests**

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_wsl_install_location_v0546.py tests/test_wsl_ligand_installer_v055.py -q
```

Expected: all tests PASS and no real WSL process starts.

### Task 4: Update v0.5.48 version sources and documentation

**Files:**
- Create: `MODIFIED_FILES_V0548.md`
- Create: `PYTHON_TEST_REPORT_V0548.md`
- Modify: `MODIFICATION_NOTES.md`
- Modify: `README.md`
- Modify: `INSTALLATION.md`
- Modify: `USER_GUIDE.md`
- Modify: `MD_WORKFLOW_GUIDE.md`
- Modify: `PYTHON_COMPATIBILITY.md`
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
- Active version sources expose exactly 0.5.48.
- Historical v0.5.47 text and records remain explicitly historical.

- [ ] **Step 1: Document the verified root cause and fix**

Record the exact evidence: exit code 0, stdout 171 characters, stderr 0, nine marker names present, all values empty. Explain that `--exec python3 -c` bypasses the Shell expansion layer and does not add dependencies because distribution selection already verifies `python3`.

- [ ] **Step 2: Update active version constants and release manifest**

Set every active version fallback listed above to `0.5.48`. Add `MODIFIED_FILES_V0548.md` and `PYTHON_TEST_REPORT_V0548.md` to `SOURCE_FILES` in `packaging/build_release_archives.py`.

- [ ] **Step 3: Verify version consistency**

```powershell
rg -n "0\.5\.47|0\.5\.48" version.py pyproject.toml app/__init__.py workflow/__init__.py install.py docker-compose.yml packaging/installer.iss packaging/installer.nsi README.md INSTALLATION.md USER_GUIDE.md
```

Expected: active sources/current instructions use 0.5.48; 0.5.47 only describes history or compatibility.

### Task 5: Full regression and clean source release

**Files:**
- Modify: `PYTHON_TEST_REPORT_V0548.md`
- Produce: `dist/AutoGMX-Source-v0.5.48.zip`
- Produce: `dist/AutoGMX-Source-v0.5.48.zip.sha256`
- Produce: sibling directory `AutoGMX-v0.5.48-release/`

**Interfaces:**
- ZIP prefix is `AutoGMX-Source-v0.5.48/`.
- Clean release directory contains exactly ZIP and SHA256.

- [ ] **Step 1: Run compile checks**

```powershell
& '.\.test-venv\Scripts\python.exe' -m compileall -q workflow analysis app installer tests install.py md_workflow.py
```

Expected: exit code 0.

- [ ] **Step 2: Run complete regression**

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest -q
```

Expected: zero failures and zero skips. Record the actual count and duration in `PYTHON_TEST_REPORT_V0548.md` rather than copying v0.5.47 results.

- [ ] **Step 3: Build the source-only release**

```powershell
& '.\.test-venv\Scripts\python.exe' packaging\build_release_archives.py --source-only
```

Expected: version 0.5.48, source path, size, and SHA256.

- [ ] **Step 4: Create the clean release directory safely**

Create `AutoGMX-v0.5.48-release` beside the source only if absent; copy the ZIP and SHA256. If it already exists, stop without deleting or overwriting unknown files.

- [ ] **Step 5: Independently verify release contents**

Use `Get-FileHash` and `System.IO.Compression.ZipFile`. Require matching SHA256, exactly two release files, required version/report/spec/plan entries, and zero `.test-venv`, `.pytest_cache`, `__pycache__`, `*.pyc`, `dist`, `runtime`, `md_project`, embedded ZIP, or embedded SHA entries.

- [ ] **Step 6: Hand off for the affected-computer test**

Report absolute clickable paths, exact SHA256, and the full regression count. Tell the user to extract v0.5.48 into a new folder and retry the same project preflight; the expected log command is `wsl.exe -d Ubuntu --exec python3 -c ...` and the next stage should be environment reuse/download/installation or an accurate `NEEDS_REPAIR`.
