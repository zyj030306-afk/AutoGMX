# AutoGMX v0.5.48 WSL 直接 Python 主目录探针设计

日期：2026-07-27  
状态：用户已批准并完成规格复核  
范围：只替换 WSL 配体环境的主目录/空间/Miniforge 状态探针

## 1. 真实证据与根因

用户提供的 v0.5.47 状态记录显示：

- `probe_attempt = sh-fallback`
- `probe_returncode = 0`
- `probe_stdout_chars = 171`
- `probe_stderr_chars = 0`
- stdout 中九个 `AUTOGMX_*` 标记全部存在，但值全部为空。

因此 stdout 捕获和编码解析正常。连脚本中直接赋值的 `home_source=passwd`、`root_state=missing` 都在打印时变为空，说明 `wsl.exe` 的额外命令解析层在真正执行探针前提前展开了 `$uid`、`$home_source` 等 Shell 变量。继续合并通道、增加编码规则或写临时交换文件都不能解决根因。

## 2. 目标与非目标

### 目标

1. 主目录检测不再使用 Shell 变量、`$()`、`getent`、`awk` 或 `df` 命令拼接。
2. 使用已验证存在的 WSL `python3`，通过 Python 标准库读取同一组数据。
3. 保留 v0.5.47 的双通道、BOM/NUL/ANSI、冲突标记和脱敏诊断能力。
4. 保留所有安全门：绝对主目录、不得为 `/`、目录可写、至少 4 GiB 可用、Miniforge 完整/残缺/缺失判断。
5. v0.5.47 与更早状态 JSON 继续可读。

### 非目标

- 不新增 Python 包；只使用 WSL Python 标准库。
- 不安装、升级或修复 WSL 自带 Python。
- 不创建临时交换文件。
- 不修改 `HOME`、`/etc/passwd`、Shell 配置或默认 WSL 用户。
- 不删除、移动或覆盖 `~/miniforge3`。
- 不修改 Miniforge 下载、Conda 环境创建、GROMACS、MD、分析、VMD 或共溶剂逻辑。

## 3. 探针架构

### 3.1 直接执行形式

使用参数数组：

```text
[wsl.exe, -d, <distribution>, --exec, python3, -c, <python source>]
```

`--exec` 明确要求 WSL 绕过默认 Linux Shell 并直接启动 `python3`。Windows 端也不通过 `cmd.exe`、PowerShell 或 `shell=True`。探针源码作为单个 argv 元素传给 `python3 -c`，不包含 Shell `$变量`，因此不会受额外 Shell 展开层影响。普通 `--`、`bash -lc` 和 `sh -c` 不再用于主目录探针。

### 3.2 数据来源

Python 探针使用：

- `os.getuid()`：UID；
- `pwd.getpwuid(uid)`：Linux 用户名与 passwd 主目录；
- `os.environ.get("HOME", "")`：仅在 passwd 主目录缺失或不是绝对路径时回退；
- `os.path.isdir()` 与 `os.access(..., os.W_OK)`：主目录存在和写权限；
- `shutil.disk_usage(home).free // 1024`：可用 KiB；
- `os.path.exists()`、`os.path.isfile()`、`os.access(..., os.X_OK)`：判断 `<home>/miniforge3` 状态。

优先级仍是有效的绝对 passwd 主目录，其次才是有效的绝对 `HOME`。程序不猜测 `/home/<user>`。

### 3.3 输出协议

继续输出现有九个标记：

```text
AUTOGMX_UID
AUTOGMX_USER
AUTOGMX_PASSWD_HOME
AUTOGMX_ENV_HOME
AUTOGMX_HOME_SOURCE
AUTOGMX_RESOLVED_HOME
AUTOGMX_HOME_WRITABLE
AUTOGMX_FREE_KIB
AUTOGMX_ROOT_STATE
```

每个标记占一行并使用 UTF-8。解析继续合并 stdout/stderr，并保留 v0.5.47 的规范化与冲突检测。

### 3.4 错误处理

- Python 探针退出码非零：返回 `WslProbeError`，记录 `python-direct`、退出码、通道字符数和脱敏尾部。
- 退出码为零但缺少标记或值为空：明确报告“直接 Python 探针没有返回完整值”，不再运行已证实会被提前展开的 Shell 探针。
- passwd 查询失败：探针自身捕获异常，留下空 passwd 值并尝试绝对 `HOME`。
- `disk_usage` 或权限检查失败：输出安全默认值，使 Windows 侧现有安全验证停止安装并报告具体原因。
- 任何相互冲突的安全标记仍立即停止。

## 4. 数据流

1. 现有 WSL 发行版选择器确认 `bash` 与 `python3` 可用。
2. 运行直接 Python 探针。
3. 合并并规范化输出通道。
4. 解析九个标记并执行现有安全验证。
5. Miniforge 缺失：继续下载、WSL 文件路径校验和安装。
6. Miniforge 完整：复用并验证 `autogmx-ligand` 环境。
7. Miniforge 残缺：返回 `NEEDS_REPAIR`，不修改旧目录。
8. 探针失败：写入带 `python-direct` 诊断的 FAIL 记录。

## 5. 测试要求

1. 检查命令数组精确使用 `--exec python3 -c`，不包含 `bash`、`sh` 或 Shell 变量。
2. 在 Windows 测试环境使用 `compile(source, ..., "exec")` 验证探针源码语法，并断言源码不含 `$`；通过假 runner 的完整标记输出模拟 passwd 主目录、HOME 回退、写权限、磁盘空间和三种 Miniforge 状态。Windows 测试不导入 Linux 专用 `pwd` 模块。
3. 复现真实状态记录：Shell 风格标记值全部为空时解析必须失败；直接 Python 标记有值时成功。
4. Python 探针标记位于 stderr、带 BOM/NUL/ANSI/CRLF 时仍能解析。
5. 非零退出只调用一次，不运行 Shell 备用探针。
6. Python 直接探针失败记录包含 `probe_attempt=python-direct` 和脱敏诊断。
7. v0.5.47/v0.5.46 状态 JSON 无损加载。
8. 空间不足、相对路径、根目录、不可写、冲突标记、残缺 Miniforge 和安装脚本路径测试继续通过。
9. 项目环境预检、完整回归和源码包独立校验通过。

自动测试不得调用真实网络、真实 WSL 或真实 GROMACS。受影响电脑的最终外部验证是重新点击同一项目预检：日志应只显示 `wsl.exe -d Ubuntu --exec python3 -c ...` 的主目录探针，并继续进入已有环境检测、下载或明确的 `NEEDS_REPAIR`。

## 6. 发布要求

- 活动版本统一更新为 0.5.48。
- 文档明确记录 v0.5.47 的真实空值证据和直接 Python 修复。
- 只生成 `AutoGMX-Source-v0.5.48.zip` 及对应 SHA256。
- 发布目录不包含旧 ZIP、测试环境、缓存、运行时或用户项目。
