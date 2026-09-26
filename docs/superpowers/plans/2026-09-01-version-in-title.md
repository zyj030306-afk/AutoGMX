# 主窗口标题显示版本号 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 在 AutoGMX 主窗口名称后显示来自 `version.py` 的当前版本号。

**Architecture:** 主窗口继续使用现有 Qt `setWindowTitle`，只在构造标题时
拼接统一版本源的值。通过一个离屏 Qt 回归测试验证窗口标题，不引入新的
配置、状态或 UI 控件。

**Tech Stack:** Python 3.10+, PySide6, pytest。

## Global Constraints

- 标题格式必须是 `AutoGMX GROMACS MD Studio · v<version>`。
- 版本值必须读取项目唯一版本源 `version.py`，不得在标题逻辑中硬编码。
- 安装向导、分析页内标题和其他独立窗口保持不变。
- 不修改 GROMACS、轨迹分析、报告、PBC 或多聚体逻辑。

---

### Task 1: 接入版本标题并添加回归测试

**Files:**
- Modify: `app/gui/main_window.py:16-25,11640-11644`
- Create: `tests/test_main_window_title_v0604.py`

**Interfaces:**
- Consumes: `version.__version__` from the existing top-level version module.
- Produces: `MainWindow.windowTitle()` equal to
  `AutoGMX GROMACS MD Studio · v<version>`.

- [ ] **Step 1: Write the failing test**

```python
def test_main_window_title_includes_single_source_version(keep_qapplication_alive):
    from app.gui.main_window import MainWindow
    import version

    window = MainWindow()
    assert window.windowTitle() == (
        f"AutoGMX GROMACS MD Studio · v{version.__version__}"
    )
    window.deleteLater()
```

- [ ] **Step 2: Run the test to verify it fails**

Run from the source root:

```powershell
.\.test-venv\Scripts\python.exe -m pytest -q `
  --basetemp .\.tmp\pytest-v0604-title-red `
  -o cache_dir=.\.tmp\pytest-cache-v0604-title-red `
  tests\test_main_window_title_v0604.py
```

Expected: FAIL because the current title omits the version suffix.

- [ ] **Step 3: Write the minimal implementation**

Add `from version import __version__` with the other module imports and replace
the existing title assignment with:

```python
self.setWindowTitle(f"AutoGMX GROMACS MD Studio · v{__version__}")
```

- [ ] **Step 4: Run focused tests**

```powershell
.\.test-venv\Scripts\python.exe -m pytest -q `
  --basetemp .\.tmp\pytest-v0604-title-green `
  -o cache_dir=.\.tmp\pytest-cache-v0604-title-green `
  tests\test_main_window_title_v0604.py `
  tests\test_release_v0604.py `
  tests\test_analysis_worker_lifetime_v0529.py `
  tests\test_analysis_batch_thread_affinity_v0604.py
```

Expected: all selected tests pass.

- [ ] **Step 5: Run the complete test suite and record the result**

```powershell
.\.test-venv\Scripts\python.exe -m pytest -q `
  --basetemp .\.tmp\pytest-v0604-full-final `
  -o cache_dir=.\.tmp\pytest-cache-v0604-full-final
```

Record pass/skip counts in `PYTHON_TEST_REPORT_V0604.md`. Any Windows-only
symlink skip must remain clearly identified as an environment limitation.

- [ ] **Step 6: Rebuild the source archive**

```powershell
.\.test-venv\Scripts\python.exe packaging\build_release_archives.py --source-only
```

Verify the generated `AutoGMX-Source-v0.6.04.zip` and its SHA256 sidecar, then
copy the immutable handoff archive to `dist/final_v0604/` without overwriting
the existing 0.6.03 package.
