# v0.6.10 文件清单锁冲突修复与验证

日期：2026-09-07。范围：本机源码修复；未部署到 UU 远程电脑，未发布 GitHub，未覆盖现有 ZIP。

## 原因与修复

工作流在整个执行期间持有 `.autogmx-control/project.run.lock`。
生成 `file_manifest.csv` 时，原实现扫描全部文件，并通过另一句柄读取被 Windows
锁定的字节，触发 `PermissionError: [Errno 13] Permission denied`。

现在只在 `workflow/project_manifest.py` 中按项目根的相对路径排除四个内部同步锁：
`.workflow_state.lock`、`.autogmx-control/project.run.lock`、
`.autogmx-control/admission.lock`、`.autogmx-control/restart.lock`。

保留项目互斥、控制元数据和审计文件；保留 CSV 格式和全部科学文件的指纹算法。
其他目录中的同名文件仍被纳入清单；真实数据不可读仍抛错，不伪造哈希，
读取失败不会覆盖已有清单。本修复不保证所有外部权限或占用问题都消失。

## 验证证据

环境：Windows，Python 3.14.5（pythoncore-3.14-64）。

- 修复前新增测试：5 failed、1 passed；5 个失败均在实际锁定字节读取时复现同样的 PermissionError。
- 最终清单、项目锁、检查点、科学清单及分析缓存相关回归：38 passed，5.05 秒。
- 独立分析、控制台命令、runner 检查点及检查点间隔相关回归：48 passed，2 warnings，22.97 秒。
- 合计 86 项测试通过，包含 7 项新增测试。两条警告来自既有 MDAnalysis XTCReader 析构缺少 `_xdr` 的路径。
- 新增 resume 流程测试真实持有 native 项目锁并生成清单，验证随后进入 analyze、report；数值 MD 和数值分析使用替身，不是完整真实模拟验收。
- 没有运行全仓库测试，没有重跑用户 100 ns，没有读取或改写远程生产文件。
- 两个改动 Python 文件的 AST 语法检查和实现文件 `git diff --check` 通过；未运行不适用于本项目的 Yarn 格式工具。

测试 XML 保存于：

- `D:/gromacs/manifest-lock-red-20260907.xml`
- `D:/gromacs/manifest-lock-final-20260907.xml`
- `D:/gromacs/manifest-lock-related-20260907.xml`

## 当前结果与用户操作

用户提供的 md.log 已记录 50,000,000 步、100,000 ps、最终检查点和 Finished mdrun。
这说明该次生产命令正常完成，不等于已审核轨迹完整性或科学收敛。

独立分析模块不调用本次出错的 `write_file_manifest()`，可以直接选择同一次
生产目录中的 md.tpr、md.xtc，以及可选 md.edr、md.gro，使用新的独立输出目录。
多聚体需核对链和已选配体；重点残基与大论文图等按需要显式选择。
不要混用 benchmark 文件或不同项目的拓扑、轨迹。

如果要修复远程原程序：确认它没有运行中的任务并退出 AutoGMX，备份原
`workflow/project_manifest.py`，将本次修复的同名文件放到程序的 workflow 目录，
不是 md_project 目录。其他文件不需要替换。随后重新启动并使用原配置继续，
已完成阶段是否复用仍由原有检查点和输入输出校验决定。

现有发布 ZIP 未包含本补丁；本次不更改版本号，仍为 v0.6.10 本地热修复。
