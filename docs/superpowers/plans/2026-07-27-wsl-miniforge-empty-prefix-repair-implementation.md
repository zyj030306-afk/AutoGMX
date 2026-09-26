# AutoGMX WSL Miniforge 空安装前缀修复实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在下载前可靠解析 WSL Linux home 和绝对 Miniforge 前缀，阻止空前缀安装，并把安装失败与项目旧结果诊断分开。

**Architecture:** `installer.wsl_ligand_installer` 新增可单测的只读 home 探针、标记解析对象和安装脚本验证；执行 payload 只接收已验证绝对路径。GUI 对 `project-environment` 运行模式不再套用 MD 输出目录诊断，状态 JSON 保存失败阶段和安全诊断字段。

**Tech Stack:** Python 3.10+、标准库 dataclasses/shlex/pathlib、WSL bash、PySide6、pytest。

## Global Constraints

- 目标版本为 AutoGMX `0.5.46`。
- Miniforge 版本、GitHub→USTC 顺序和固定 SHA256 不变。
- Linux home 与 conda root 必须是非空绝对路径；可用空间必须至少 4 GiB。
- 不完整 `~/miniforge3` 返回 `NEEDS_REPAIR`，不得删除、覆盖、移动或重命名。
- 不记录代理密码、令牌或完整环境变量。
- 不修改 GROMACS、系统 Python、MD 项目、轨迹或项目旧结果保护规则。
- 源码目录不是 Git 仓库，每个任务以聚焦测试通过为检查点。

---

### Task 1: WSL home/前缀探针与严格解析

**Files:**
- Modify: `installer/wsl_ligand_installer.py:20-145`
- Create: `tests/test_wsl_install_location_v0546.py`

**Interfaces:**
- Produces: `WslInstallLocation`、`_home_probe_payload()`、`_parse_home_probe(text, distribution)`、`_probe_install_location(runner, wsl, distribution)`。
- Consumes: 现有 `_invoke` 和 `InstallerError`。

- [ ] **Step 1: 写解析成功/失败测试**

```python
def test_passwd_home_has_priority_and_builds_absolute_root() -> None:
    location = _parse_home_probe(
        "AUTOGMX_UID:1000\nAUTOGMX_USER:lpy\n"
        "AUTOGMX_PASSWD_HOME:/home/lpy\nAUTOGMX_ENV_HOME:/wrong\n"
        "AUTOGMX_HOME_WRITABLE:1\nAUTOGMX_FREE_KIB:8388608\n"
        "AUTOGMX_ROOT_STATE:missing\n",
        "Ubuntu",
    )
    assert location.home == "/home/lpy"
    assert location.conda_root == "/home/lpy/miniforge3"

@pytest.mark.parametrize("passwd_home,env_home", [("", ""), ("relative", "also-relative")])
def test_invalid_home_is_rejected(passwd_home, env_home) -> None:
    text = (
        f"AUTOGMX_UID:1000\nAUTOGMX_USER:lpy\n"
        f"AUTOGMX_PASSWD_HOME:{passwd_home}\nAUTOGMX_ENV_HOME:{env_home}\n"
        "AUTOGMX_HOME_WRITABLE:1\nAUTOGMX_FREE_KIB:8388608\n"
        "AUTOGMX_ROOT_STATE:missing\n"
    )
    with pytest.raises(InstallerError, match="absolute Linux home"):
        _parse_home_probe(text, "Ubuntu")
```

增加不可写、`AUTOGMX_FREE_KIB < 4194304`、根目录 `/` 和缺字段测试。

- [ ] **Step 2: 运行测试确认接口不存在而失败**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_wsl_install_location_v0546.py -q`

- [ ] **Step 3: 实现冻结位置对象**

```python
@dataclass(frozen=True)
class WslInstallLocation:
    distribution: str
    uid: str
    linux_user: str
    home: str
    home_source: str
    conda_root: str
    free_kib: int
    root_state: str
```

`root_state` 只允许 `missing`、`complete`、`incomplete`。解析器选择 passwd 绝对 home，否则选择环境绝对 home；其余情况抛出带发行版的 `InstallerError`。

- [ ] **Step 4: 实现常量 shell 探针**

```bash
uid=$(id -u)
user=$(id -un)
passwd_home=$(getent passwd "$uid" | awk -F: 'NR==1 {print $6}')
env_home=${HOME:-}
home="$passwd_home"
case "$home" in /*) home_source=passwd ;; *) home="$env_home"; home_source=environment ;; esac
printf 'AUTOGMX_UID:%s\n' "$uid"
printf 'AUTOGMX_USER:%s\n' "$user"
printf 'AUTOGMX_PASSWD_HOME:%s\n' "$passwd_home"
printf 'AUTOGMX_ENV_HOME:%s\n' "$env_home"
```

探针继续输出 writable、free_kib 和 root_state 标记；不打印其他环境变量。

- [ ] **Step 5: 运行位置测试**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_wsl_install_location_v0546.py -q`

---

### Task 2: 安装脚本路径验证与绝对前缀 payload

**Files:**
- Modify: `installer/wsl_ligand_installer.py:220-355`
- Modify: `tests/test_wsl_install_location_v0546.py`
- Modify: `tests/test_wsl_ligand_installer_v055.py`

**Interfaces:**
- Consumes: Task 1 的 `WslInstallLocation`。
- Produces: `_installer_path_probe_payload(path: str) -> str`、`_validated_wsl_installer_path(runner, wsl: str, distribution: str, source: Path) -> str`、`_install_payload(installer_path: str, conda_root: str) -> str`。

- [ ] **Step 1: 写路径与 payload 失败测试**

```python
def test_install_payload_uses_explicit_root_and_clears_polluting_variables() -> None:
    script = _install_payload("/mnt/c/cache folder/Miniforge.sh", "/home/lpy/miniforge3")
    assert "unset PREFIX CONDA_PREFIX CONDA_DEFAULT_ENV" in script
    assert "-p /home/lpy/miniforge3" in script
    assert "'$HOME/miniforge3'" not in script

def test_invalid_manual_wsl_path_stops_before_installer() -> None:
    source = Path(r"C:\cache\Miniforge.sh")
    def fake_runner_missing(command, **_kwargs):
        return CommandResult([str(item) for item in command], 1, stderr="missing")
    with pytest.raises(InstallerError, match="not readable"):
        _validated_wsl_installer_path(fake_runner_missing, "wsl.exe", "Ubuntu", source)
```

- [ ] **Step 2: 运行测试确认当前 payload 仍依赖 `$HOME` 而失败**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_wsl_install_location_v0546.py tests/test_wsl_ligand_installer_v055.py -q`

- [ ] **Step 3: 修改 payload 签名并使用安全引用**

```python
def _install_payload(installer_path: str, conda_root: str) -> str:
    installer = shlex.quote(installer_path)
    root = shlex.quote(conda_root)
    return f"""set -eu
unset PREFIX CONDA_PREFIX CONDA_DEFAULT_ENV
root={root}
profile="$root/etc/profile.d/conda.sh"
test -n "$root"
case "$root" in /*) ;; *) echo 'AutoGMX conda root is not absolute' >&2; exit 42 ;; esac
if [ ! -f "$profile" ]; then
    bash {installer} -b -p "$root"
fi
. "$profile"
export CONDA_AUTO_UPDATE_CONDA=false
if [ -d "$root/envs/autogmx-ligand/conda-meta" ]; then
    conda install -n autogmx-ligand -c conda-forge -y python=3.11 ambertools acpype openbabel
else
    conda create -n autogmx-ligand -c conda-forge -y python=3.11 ambertools acpype openbabel
fi
"""
```

禁止把用户值拼入未引用 shell 片段。

- [ ] **Step 4: 调整安装顺序**

`ensure_wsl_ligand_environment` 按以下顺序运行：发行版选择 → 已有环境探针 → home/前缀探针 → `NEEDS_REPAIR` 提前返回 → `uname -m` → 下载与 SHA256 → WSL 文件路径验证 → 安装/创建环境 → 工具复测。

home/前缀失败必须发生在 `_download_miniforge` 之前；测试以 fake downloader 的 `calls == []` 证明。

- [ ] **Step 5: 运行安装器聚焦回归**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_wsl_install_location_v0546.py tests/test_wsl_ligand_installer_v055.py tests/test_wsl_miniforge_mirror_v0544.py -q`

---

### Task 3: 状态记录扩展和 GUI 日志分流

**Files:**
- Modify: `installer/wsl_ligand_installer.py:30-83,260-355`
- Modify: `app/gui/main_window.py:3643-3658,3984-4010,6233-6257`
- Modify: `tests/test_wsl_install_location_v0546.py`
- Modify: `tests/test_main_window_startup_v0514.py`
- Modify: `tests/test_project_environment_preflight_v0542.py`

**Interfaces:**
- Produces: `WslLigandEnvironmentResult` 新字段 `failure_stage`、`linux_user`、`resolved_home`、`installer_path`、`repair_path`；`project-environment` 模式不调用通用 MD `diagnose()`。

- [ ] **Step 1: 写状态 JSON 和诊断分流失败测试**

```python
def test_incomplete_root_returns_repair_state_without_install_command(tmp_path) -> None:
    commands = []
    selection = WslSelection("Ubuntu", "/mnt/c/project", 2)
    def runner(command, **_kwargs):
        argv = [str(item) for item in command]
        commands.append(argv)
        if "AUTOGMX_LIGAND_READY" in argv[-1]:
            return CommandResult(argv, 1, stderr="missing tools")
        if "AUTOGMX_PASSWD_HOME" in argv[-1]:
            return CommandResult(argv, 0, stdout=(
                "AUTOGMX_UID:1000\nAUTOGMX_USER:lpy\n"
                "AUTOGMX_PASSWD_HOME:/home/lpy\nAUTOGMX_ENV_HOME:/home/lpy\n"
                "AUTOGMX_HOME_WRITABLE:1\nAUTOGMX_FREE_KIB:8388608\n"
                "AUTOGMX_ROOT_STATE:incomplete\n"
            ))
        return CommandResult(argv, 0)
    result = ensure_wsl_ligand_environment(
        tmp_path / "runtime", tmp_path, windows=True, wsl_executable="wsl.exe",
        selector=lambda *_args, **_kwargs: (selection, [], []), runner=runner,
    )
    assert result.status == "NEEDS_REPAIR"
    assert result.repair_path == "/home/lpy/miniforge3"
    assert not any("rm " in command[-1] or "mv " in command[-1] for command in commands)

def test_project_environment_output_skips_workflow_diagnose() -> None:
    source = (ROOT / "app/gui/main_window.py").read_text(encoding="utf-8")
    assert 'if self.run_mode != "project-environment":' in source
```

- [ ] **Step 2: 运行测试确认当前状态和分流缺失**

Run: `$env:QT_QPA_PLATFORM='offscreen'; .\.test-venv\Scripts\python.exe -m pytest tests/test_wsl_install_location_v0546.py tests/test_main_window_startup_v0514.py tests/test_project_environment_preflight_v0542.py -q`

- [ ] **Step 3: 扩展状态对象和记录往返**

所有新字段提供 `None` 默认值，保持旧 JSON 可读取。每个异常分支填入准确 `failure_stage`：`home_probe`、`disk_check`、`download`、`installer_path`、`miniforge_install`、`conda_environment` 或 `tool_probe`。

- [ ] **Step 4: 分离 GUI 实时诊断**

把 `_read_process_output` 的通用诊断循环包在：

```python
if self.run_mode != "project-environment":
    for item in diagnose(text, include_fallback=False, require_failure_evidence=True):
        if item["cause"] not in self._diagnosed_causes:
            self._diagnosed_causes.add(item["cause"])
            self.log.appendPlainText(
                f"  ⚠ 实时诊断：{item['cause']} → {item['suggestion']}"
            )
```

安装器原始输出仍完整显示；状态记录与错误详情仍写入 `preflight_gui.log`。项目预检真正运行时，旧结果目录诊断保持原行为。

- [ ] **Step 5: 运行 GUI/安装状态回归**

Run: `$env:QT_QPA_PLATFORM='offscreen'; .\.test-venv\Scripts\python.exe -m pytest tests/test_wsl_install_location_v0546.py tests/test_main_window_startup_v0514.py tests/test_project_environment_preflight_v0542.py tests/test_install_environment_states_v0533.py -q`

---

### Task 4: 两个子系统联合回归、版本与唯一源码包

**Files:**
- Modify: `version.py`
- Modify: `pyproject.toml`
- Modify: `app/__init__.py`
- Modify: `workflow/__init__.py`
- Modify: `install.py`
- Modify: `docker-compose.yml`
- Modify: `packaging/installer.iss`
- Modify: `packaging/installer.nsi`
- Modify: `packaging/build_release_archives.py`
- Modify: `README.md`
- Modify: `INSTALLATION.md`
- Modify: `USER_GUIDE.md`
- Modify: `MODIFICATION_NOTES.md`
- Create: `MODIFIED_FILES_V0546.md`
- Create: `PYTHON_TEST_REPORT_V0546.md`

**Interfaces:**
- Consumes: 本计划 Tasks 1–3 和配体/GPU 计划 Tasks 1–4。
- Produces: 唯一 `AutoGMX-Source-v0.5.46.zip` 与 `.sha256`。

- [ ] **Step 1: 编译与联合聚焦测试**

Run: `.\.test-venv\Scripts\python.exe -m compileall -q workflow app installer install.py md_workflow.py`

Run: `$env:QT_QPA_PLATFORM='offscreen'; .\.test-venv\Scripts\python.exe -m pytest tests/test_components.py tests/test_gui_safe_defaults_v0546.py tests/test_gromacs_benchmark_v0523.py tests/test_wsl_install_location_v0546.py tests/test_wsl_ligand_installer_v055.py tests/test_wsl_miniforge_mirror_v0544.py tests/test_project_environment_preflight_v0542.py -q`

- [ ] **Step 2: 完整回归**

Run: `$env:QT_QPA_PLATFORM='offscreen'; .\.test-venv\Scripts\python.exe -m pytest -q`

记录实际通过、失败、跳过和 subtests 数量；不得复制 0.5.45 的历史数字。

- [ ] **Step 3: 统一版本和文档**

所有活动版本源更新为 `0.5.46`。历史 0.5.45 章节保留；当前安装/用户说明解释自动配体选择、CUDA 100 的真实语义、WSL 空前缀诊断和不完整环境不删除策略。

- [ ] **Step 4: 把 v0.5.46 报告加入源码包清单**

在 `SOURCE_FILES` 加入：

```python
"MODIFIED_FILES_V0546.md", "PYTHON_TEST_REPORT_V0546.md",
```

- [ ] **Step 5: 生成并验证唯一正式源码包**

Run: `.\.test-venv\Scripts\python.exe packaging/build_release_archives.py --source-only`

重新打开 ZIP，验证 manifest、逐文件 SHA256、新模块/测试/报告存在，并确认不含 `.test-venv`、`.pytest_cache`、`__pycache__`、`*.pyc`、`dist`、旧 ZIP/SHA 或用户项目结果。

- [ ] **Step 6: 创建干净交付目录**

在源码目录旁创建 `AutoGMX-v0.5.46-release`；目录中只复制：

```text
AutoGMX-Source-v0.5.46.zip
AutoGMX-Source-v0.5.46.zip.sha256
```
