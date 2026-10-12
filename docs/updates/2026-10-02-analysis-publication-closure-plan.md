# Analysis Publication Closure v0.6.31 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking. 本会话采用顺序实施；executing-plans 不在当前可用技能目录中，按以下检查点执行，不创建子代理。

**Goal:** 修复真实运行的 Path 发布缺口、失败回滚与两个 GROMACS 命令，生成可核对的新版本包并准备真实复测。

**Architecture:** 显式运行时元数据边界把文本 Path 转为 JSON 字符串，而冻结模型与全局 writer 保持严格。standalone/integrated 共用 realized builder 规则；报告至 cache 的发布故障恢复旧控制文件，数值产物不受影响。

**Tech Stack:** Python 3.14 本地 pytest、Qt/PySide6、GROMACS 2025.1 远端、现有源码和 Linux 打包器。

## Global Constraints

- 不改变轨迹采样、帧数、PBC、空间组装、范德华半径、力场、配体状态、SASA 科学门禁、P450/heme 或已生成的数值结果。
- 所有 INVALID/SUSPECT/BLOCKED 状态继续真实保留。
- `freeze_json()`、`canonical_json()`、frozen registry 和全局 `atomic_write_json()` 仍拒绝 Path 与其他非 JSON 对象。
- 不纳入仓库外原始运行日志；保留输入、旧失败目录与既有 dirty worktree。
- 本轮不提交或推送 Git。新传输软件的远端启动仍需当时确认。

## Task 1: 有限元数据规范化与协调器发布

**Files:** Create `analysis/runtime_metadata.py`, `tests/test_analysis_publication_metadata_v0631.py`; modify `analysis/plan.py`, `analysis/standalone.py`, `analysis/pipeline.py`, `analysis/scientific_report.py`。

**Interfaces:** `normalize_runtime_metadata(value: Any) -> Any` 只把文本 PathLike 转成原字符串位置；返回独立 dict/list；未知类型用 `freeze_json(value)` 保持原严格规则。`build_realized_analysis_definition()` 产生此规则下的 JSON 载荷。

- [x] 写失败单测：实际 builder 携带嵌套 `Path`；摘要须等于显式字符串版本，输入对象不变。

```python
raw = {"spatial_analysis": {"sasa_analysis_trajectory": Path("spatial/sasa.trr")}}
definition = build_realized_analysis_definition(planned={}, realized=raw)
assert realized_analysis_definition_digest(definition) == realized_analysis_definition_digest(
    build_realized_analysis_definition(planned={}, realized={"spatial_analysis": {
        "sasa_analysis_trajectory": "spatial/sasa.trr"}}))
assert isinstance(raw["spatial_analysis"]["sasa_analysis_trajectory"], Path)
```

- [x] `py -3.14 -m pytest tests/test_analysis_publication_metadata_v0631.py -q`，记录旧代码 WindowsPath 失败。
- [x] 实现 Mapping/sequence 递归，PathLike 用 `os.fspath`；bytes 路径拒绝，叶值用 freeze_json 验证，不 resolve、不转换未知对象。
- [x] builder 的返回载荷用 helper；两条 summary 在严格 writer 前用 helper。report 的描述性 frame sources 和最终 payload 共用 helper，冻结统计不变。
- [x] 用既有 `_patch_coordinator`/`_setup` fixture 注入 spatial 成功分支的 Path 字段，并调用真实报告/严格 writer/可信 verifier；Path 与等价 string 的结果集 digest 不受此表示转换改变。
- [x] 测试 object、set、bytes、非字符串键、NaN/Infinity 仍失败；全局 writer 直接收到 Path 仍失败。单测通过后运行 standalone、integrated、report trust 与复用相邻测试。

## Task 2: 补齐 standalone 发布事务

**Files:** Modify `analysis/standalone.py`; tests in `tests/test_analysis_publication_metadata_v0631.py` and existing trust modules。

**Interfaces:** 原 `rollback_publication_bundle()` 的字节恢复合同不变；从渲染至最终 cache 返回的所有异常路径进入恢复处理。

- [x] 对 definition/digest、最终 plan 写入故障增加首次运行/已有发布的注入用例；不 mock writer/verifier 为成功。

```python
def fail_digest(*args, **kwargs):
    raise RuntimeError("injected realized digest failure")
monkeypatch.setattr(sa, "realized_analysis_definition_digest", fail_digest)
with pytest.raises(RuntimeError, match="injected realized digest"):
    sa.run_standalone_analysis(inputs, root, ["pca"], runner=_TrustRunner())
assert _bundle_bytes(root) == before
```

- [x] 跑对应用例，确认旧代码留下报告。
- [x] 在现有事务内包含该构建块的异常；保留异常类型、科学执行顺序和数值 checkpoint。不引入通用事务框架。
- [x] 扩展故障矩阵至 summary、manifest、mirror、cache；旧 bundle 恢复，新 report/table 文件消失，数值文件保留。
- [x] 运行现有跨树来源 checkpoint 重试测试，确认失败后仍可经内容校验复用数值命令。

## Task 3: Custom index Rg 与总能量提取

**Files:** Modify `analysis/standard.py`; create `tests/test_analysis_remote_commands_v0631.py`。

**Interfaces:** modern `gyrate_args` 增加 `-n str(index)`，既有 `run()` 所持 required_inputs 已含 index；provenance argv 必须包含实际索引。total energy 名称 `Total-Energy`。

- [x] 写 runner：现代 `group "Complex"` 无 `-n` 返回组匹配错误；`energy` stdin 仅精确 `Total-Energy\n0\n` 提取对应项，其余错误继续 failed。
- [x] 在旧代码下跑测试，确认 complex/total energy 缺失。
- [x] 改 modern gyrate argv 与 energy term，保留原 selection、PBC flag、时间范围、单位和 legacy 路径。
- [x] 断言现代自定义组产物/provenance/required_inputs、legacy stdin 及总能量不存在仍 failed；回归既有独立 energy 和 hbond fallback 警告。

## Task 4: GUI traceback 证据

**Files:** Create `analysis/failure_diagnostics.py`, `tests/test_analysis_failure_diagnostics_v0631.py`; modify `app/gui/main_window.py` 的 StandaloneAnalysisWorker 异常边界。

**Interfaces:** `write_analysis_traceback(output_dir: Path, error: BaseException) -> Path | None` 写 `logs/analysis_traceback.log`；文件权限/OSError 不盖掉原失败信号；不采集 locals。

- [x] 写单测：异常因果链中的函数名/类型被保留，诊断写入 OSError 返回 None；GUI worker 仍发出原 `failed` 消息，不发 finished 成功。
- [x] 实现用 `traceback.format_exception(error)` 与 `atomic_write_bytes()` 原子写入；失败允许 None。
- [x] worker except 调用诊断后保持 `self.failed.emit(str(exc))`；用 Qt worker 测试验证。

## Task 5: 验证、版本与发行

**Files:** `version.py`, `pyproject.toml`, installer metadata、runtime compatibility generation、README 与 `docs/updates/v0.6.31.md`、验证报告。

- [x] 跑新增和相邻门禁及全量 pytest（独立 basetemp）。首次 4177 passed / 1 failed / 34 skipped / 2 xfailed；失败是安全停止线程竞态，保留历史。Task 6 修复后全量 4191 passed / 0 failed / 34 skipped / 2 xfailed，已解除该封包门禁。
- [x] 用 apply_patch 将版本绑定更新为候选源码 0.6.31；`py -3.14 packaging/versioning.py check` 确认一致。
- [x] 用已有 builder 生成 `AutoGMX-Source-v0.6.31.zip` 与 `AutoGMX-Linux-v0.6.31.tar.gz`，不构建未请求的 Windows exe。
- [x] 检查 archive 文件清单/版本/修复源码，复算 SHA256，并将发行与本地验证状态写入 docs/updates。源码 1059 文件 + manifest，Linux 1002 文件 + notes；重开归档逐文件比较、manifest 哈希、排除项、tar 模式及 SHA256 旁文件核验 PASS。最终说明更新后重新封包复验；远端仍写“待复测”。
- [ ] 获得当次上传确认后，UU 上传独立目录；本版只交付源码，不通过 UI 调用终端/`.bat` 启动。需用户手动启动新版 GUI，再由代理使用独立输出、同数据与选择复测，下载 summary/manifest/mirror/report/logs，通过 verifier 并逐项列明科学状态。用户未手动启动新版时停止在可交付包。
- [x] 保留 SASA/PCA/DCCM/动画的待审计清单；不凭发布成功宣称全部分析科学有效。

## 自审与检查点

上文覆盖元数据、摘要、报告、cache、回滚、diagnostics、GROMACS 和发行/复测；没有修改科学参数的步骤。单个改动通过后才进入下一个任务。计划无自动提交步骤，以免把既有未提交工作一并提交。

## Task 6: 已批准安全停止竞态闭合（2026-10-03）

**Files:** Modify `workflow/runner.py` 的 `_run_streaming()` 收尾；Create `tests/test_console_runner_stop_race_v0631.py`；更新本版报告和发行状态。

**Interfaces:** `_stop_outcome()` 保持返回 ProcessStopOutcome；`_verify_checkpoint()` 使用原 filesystem verifier；`_run_streaming()` 保持 `(CommandResult, timed_out, cancelled, stop_outcome)`。不改变 interruptible runner、grace、force policy 或 checkpoint 科学语义。

- [x] 写确定性失败测试：fake process 的 pipe 等待 exit 事件；backend 设置退出后等待 release；Thread.join 释放 dispatcher。主线程读取 checkpoint 时断言 dispatcher 已完成，并调用真实 verifier。

```python
class JoinReleasedThread(threading.Thread):
    def join(self, timeout=None):
        if self.is_dispatcher:
            release.set()
        return super().join(timeout)
```

- [x] `py -3.14 -m pytest tests/test_console_runner_stop_race_v0631.py -q --tb=short -p no:cacheprovider --basetemp ../.pytest-v0631-race-red`；旧代码 5 failed / 8 passed，5 个延迟 dispatcher 用例均先读 checkpoint，确定性触发顺序断言。
- [x] 最小实现：显式初始化 checkpoint；若 child 已退出，在最终 outcome 分支之前 join stop_thread；删除后置 join。验证有 checkpoint 的 PROCESS_EXITED 分支仍调用 `_verify_checkpoint()`，无 stop outcome 分支仍调用 `_finalize_exited()`；不只初始化变量。新增用例及 console stream / safe-stop runner 共 32 passed。

```python
checkpoint = None
if process.poll() is not None:
    if stop_thread is not None:
        stop_thread.join()
    # 此处才执行既有 finalize / verify 分支。
```

- [x] 跑新增用例与全部安全停止/stream/checkpoint/crash 相邻测试，再全量 pytest，独立 basetemp 与仓库外 JUnit。相邻测试 262 passed / 1 skipped / 1 synthetic MDAnalysis warning（62.00 秒）；跳过项要求真实 GROMACS。修复后全量 4191 passed / 0 failed / 34 skipped / 2 xfailed / 149 warnings / 12 subtests passed（1636.87 秒）；保留首次 4177 passed / 1 failed 历史。
- [x] 审查仅排序修复、不绕过 invalid gate、不自动 force；更新验证报告后执行 Task 5 的源码/Linux 打包和 archive/hash 核验。无自动提交、推送、上传或启动。
