# 字节码缓存污染与清理后复验

## 关键发现

当前源码树内存在一批从 `D:\gromacs\AutoGMX-Source-v0.6.05`（另一棵旧源码树）复制来的 `.pyc` 字节码。它们的 `co_filename` 指向 D 盘，导致 pytest 在 mtime 允许时可能加载旧代码，而不是当前 C 盘 `.py`。

扫描确认：311 个 `.pyc` 指向 D 盘，覆盖 `workflow/`（charge、checkpoint、components、errors、mdp、md_restart 等核心模块）和 `tests/`。因此清理前的“回归通过”结论不可直接采信——未修改的模块可能实际执行了旧字节码，而修改过的模块因 `.py` 更新会重新编译，形成新旧代码混合。

## 处理

删除当前源码树内 15 个 `__pycache__` 目录（均为可再生编译缓存，不含源码）。范围仅限 workflow、tests、app、config、configs、analysis、compatibility、environment、installer、packaging、runtime、server、vendor、virtualization 及根目录；未触碰 `D:\gromacs`、`build`、`dist` 或 `.pytest-*` 临时目录。

清理后重新编译确认 `workflow.topology`、`workflow.md_restart`、`workflow.runner` 的 `__file__` 均为 C 盘当前源码。

## 清理后的真实复验

```text
V4 状态/配体/拓扑/诊断/GUI/RDKit/Open Babel/heme/缓冲/溶剂相关：
    255 passed in 51.47s

md_restart 全系列（preparation/state/transaction/planning/integration + resume）：
    175 passed, 8 skipped in 186.41s
    （8 个 skip 均为 Windows 无符号链接创建权限，属预期环境差异）
```

## 复验中发现的预先存在失败

`tests/test_console_runner_stream_v0610.py::test_stream_stop_waits_without_force` 在干净缓存下仍失败：`calls == []`，即安全停止请求未被记录。该文件与本次 V4 配体化学状态改动无关（本轮未修改 `workflow/runner.py`），属于既有的安全停止/进程控制问题，需单独处理。

## 结论

本次 V4 相关改动在干净缓存下通过；上述 runner 失败为预先存在且不在 V4 范围。真实 ACPYPE（本机无 AmberTools/WSL）与 Windows 冻结包中的 RDKit 仍未验证，不能据此宣称 V4 完成。
