# AutoGMX v0.6.07 未定义名称热修复设计

## 背景与目标

AutoGMX v0.6.06 在远端 Windows/GROMACS 2025.1 环境中对真实 `best.pdb` 执行预检时，进入盒型候选测量分支后抛出 `NameError: name '_runner' is not defined`。当前函数已由 `create_runtime()` 创建局部变量 `runner`，但该分支的条件判断和 `measure_box_candidates()` 调用误用了 `_runner`。

本次发布定为 v0.6.07，目标是修复此回归、增加能够实际进入该分支的测试、对全部 Python 源码做未定义名称审计，并在本机及 UU 远程真实环境验证后发布压缩包和 GitHub 仓库。

## 范围

### 包含

- 将 `workflow/pipeline.py` 中两处错误的 `_runner` 引用改为该函数已经创建的 `runner`。
- 新增预检回归测试，必须同时覆盖：`require_gmx=True`、检测到 GROMACS 可执行文件、输入是 `.pdb`、`runner.dry_run=False`，并断言盒型候选测量收到同一个 `runner`。
- 对 `workflow/`、`analysis/`、`app/`、`installer/`、项目根目录入口脚本和 `tests/` 下全部 Python 文件执行静态未定义名称检查；生产代码中的 F821 类问题必须为零。
- 将用户可见版本、包版本和回退版本统一升级到 `0.6.07`，并新增发布变更说明与测试报告。
- 运行专项测试、版本一致性测试和完整 pytest 测试套件。
- 构建 `D:\gromacs\AutoGMX-Source-v0.6.07.zip` 及对应 SHA-256 文件，并验证压缩包可解压、关键文件齐全且版本一致。
- 通过 UU 远程把新包放入 `F:\gromacsWin\autogmx\1`，独立解压并启动 v0.6.07；使用 `C:\Users\LPY\Desktop\best.pdb` 只运行预检。
- 核对远端输出的 `complex_input.repaired.pdb`、`structure_repair.json` 和 `structure_repair.txt`，确认重复的 `F/1/NAP/HO3/` 被审计为 `HO3 -> HO3A` 与 `HO3 -> HO3B`，且不再出现 `_runner` NameError 或重复原子标识阻断。
- 将验证通过的源码和发布说明保存到用户 GitHub 账号。

### 不包含

- 不改变原子修复算法、盒型候选算法或 MD 参数。
- 不启动正式 MD 生产模拟；远端仅做预检和修复验证。
- 不覆盖 v0.6.06 安装目录或用户原始 `best.pdb`。
- 不做与未定义名称和本次发布无关的重构。

## 代码设计

### 运行器引用修复

`_validate_project_uncached()` 保持现有运行时创建方式：

```python
root, runner, checkpoints, environment = create_runtime(...)
```

盒型候选分支只引用 `runner`：条件判断使用 `not runner.dry_run`，调用 `measure_box_candidates(..., runner=runner, ...)`。不引入别名或新的运行器对象，确保取消状态、命令日志、环境信息和 dry-run 状态保持一致。

### 回归测试

测试使用临时项目和受控替身，不依赖本机真实 GROMACS。替身必须使分支的四个进入条件全部成立，并记录传给 `measure_box_candidates()` 的运行器。测试先能在 v0.6.06 复现 `NameError`，修复后断言：

1. 预检能够完成；
2. 盒型候选测量被调用；
3. 收到的对象就是 `create_runtime()` 返回的 `runner`；
4. 非目标分支的既有行为不变。

### 静态审计

使用隔离安装的 Pyflakes 或等价、可复现的静态检查器扫描所有项目 Python 文件。发布门槛为生产代码未定义名称诊断为零。测试代码也扫描并记录结果；若发现真实问题则做最小修复，若是框架动态名称导致的误报，则保留具体文件、行号和原因，不使用全局忽略掩盖生产错误。

除工具检查外，再用文本搜索复核 `_runner`：生产代码不得残留未定义的 `_runner`，测试中的同名形参仅在定义清晰时允许保留。

## 版本与发布物

所有活动版本源必须统一为 `0.6.07`，至少包括 `version.py`、`pyproject.toml`、`app/__init__.py`、`workflow/__init__.py` 及打包/启动器中的回退版本。版本一致性测试负责防止遗漏。

发布物沿用现有归档脚本和源文件清单，输出：

- `D:\gromacs\AutoGMX-Source-v0.6.07.zip`
- `D:\gromacs\AutoGMX-Source-v0.6.07.zip.sha256`

压缩包验证包括 SHA-256 重算、干净目录解压、版本导入、关键文件存在性和专项测试。

## 验证流程

### 本机

1. 运行新增回归测试和结构自动修复测试。
2. 运行全仓库静态未定义名称审计。
3. 运行完整 pytest；要求无失败，跳过项和警告需记录。
4. 构建并在干净目录验证 v0.6.07 发布包。

### UU 远程

1. 传输并独立解压 v0.6.07，不覆盖旧版。
2. 启动后确认窗口标题显示 `AutoGMX GROMACS MD Studio · v0.6.07`，且识别 GROMACS 2025.1/CUDA。
3. 选择 `best.pdb` 与新的空输出目录，只执行预检。
4. 检查修复后的 PDB 和两种审计报告，确认两个 HO3 重命名结果。
5. 确认预检成功通过，且没有 `_runner` NameError、重复原子错误或新的 traceback。

## GitHub 发布

当前本机源码目录没有 `.git`，已连接账号内也未检索到名称包含 `AutoGMX` 或 `autogmx-workflow` 的仓库。书面规格获批且全部验证通过后，默认在用户已连接的 GitHub 账号下创建私有仓库 `AutoGMX`，初始化本地 Git 历史并推送一个经过验证的 v0.6.07 基线。仓库不包含测试输出、缓存、临时解压目录、用户结构文件或其他个人数据。

如果用户在规格审阅时指定不同仓库名或公开性，以该明确选择为准。GitHub 写入只在测试和 UU 远程复核通过后执行，避免发布未经验证的版本。

## 失败处理与完成标准

- 任一专项测试、静态检查、全量测试、压缩包验证或远端预检失败，均停止发布并保留诊断证据。
- 远端验证使用新建输出目录，失败后不改动原始输入和旧版本目录。
- 仅当代码修复、回归测试、静态审计、本机全量测试、发布包校验、远端 `best.pdb` 验证和 GitHub 上传全部成功时，v0.6.07 才算完成。

