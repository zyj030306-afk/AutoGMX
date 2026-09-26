# AutoGMX WSL Miniforge 空安装前缀修复设计

日期：2026-07-27  
目标版本：AutoGMX 0.5.46  
状态：用户已批准交互设计；等待书面规格复核

## 1. 日志结论

用户日志显示：

- GitHub 下载三次超时后正常回退 USTC；
- Miniforge3 26.3.2-3 安装器已通过固定 SHA256；
- Windows 路径的 `wslpath` 转换失败，但现有 `/mnt/c/...` 手动转换成功；
- 真正失败发生在 WSL 内执行 Miniforge 安装器时；安装器收到或形成空 `PREFIX`，因此执行 `mkdir ''` 并退出；
- 同期出现的“输出目录已存在未跟踪的旧结果”是项目数据保护诊断，不是 Miniforge 空前缀的原因。

本设计修复 WSL Linux home/前缀解析、安装前验证和日志分流，不降低下载校验或项目数据保护。

## 2. 分阶段流程

### 2.1 WSL home 探针

选择可用发行版后、下载 Miniforge 前执行只读探针。探针输出带固定标记的字段：

- Linux UID 和用户名；
- `getent passwd "$(id -u)"` 的 home；
- `$HOME`；
- 解析后的 home；
- home 所在文件系统可用空间；
- home/父目录是否可写。

解析优先级：

1. `getent passwd` 的非空绝对 home；
2. `$HOME` 的非空绝对路径；
3. 两者都无效时停止并返回精确错误。

不得使用 Windows `%USERPROFILE%`、当前 PowerShell 目录或空字符串替代 Linux home。

### 2.2 前缀构造与验证

最终前缀严格构造为：

```text
<resolved-linux-home>/miniforge3
```

Python 侧和 WSL shell 侧都检查：

- home 和前缀非空；
- 两者以 `/` 开头；
- 前缀不等于 `/`；
- 父目录存在或可安全创建；
- 父目录可写；
- home 所在文件系统可用空间至少为 4 GiB；低于该值在下载前阻断，并显示实际可用空间。该阈值覆盖 Miniforge 基础环境、AmberTools/ACPYPE/Open Babel 环境和 Conda 解包缓存，不依据错误文本中的单个基础安装器估值动态降低。

任何检查失败都在执行 Miniforge 前停止，错误包含发行版、用户名、字段来源和建议，不再只显示 `Could not create directory: ''`。

### 2.3 安装脚本路径

Windows 缓存文件继续先通过固定 SHA256。转换到 WSL 后检查：

- 路径为非空绝对 Linux 路径；
- 文件存在、可读且大小大于零；
- `wslpath` 命令失败时记录警告，并验证现有安全手动转换结果；
- 手动转换结果未通过文件探针时停止，不执行安装器。

### 2.4 执行隔离

安装 payload 使用 `shlex.quote` 固定引用安装器和解析后的绝对前缀。执行前清除可能污染 constructor 的继承变量：

```text
PREFIX
CONDA_PREFIX
CONDA_DEFAULT_ENV
```

随后执行官方非交互形式：

```text
bash <installer> -b -p <absolute-prefix>
```

日志在执行前输出非敏感诊断标记，包括发行版、Linux 用户、home 来源和最终前缀。日志不得输出代理密码、令牌或其他环境变量。

## 3. 现有环境策略

- `<prefix>/etc/profile.d/conda.sh` 和 `<prefix>/bin/conda` 均存在：复用现有 Miniforge；
- 前缀不存在：创建新安装；
- 前缀存在但关键文件不全：返回 `NEEDS_REPAIR`，保留原目录并显示绝对路径；
- 本修复不自动删除、覆盖、移动或重命名不完整目录；后续可由独立的“备份并重建”确认流程处理；
- `autogmx-ligand` 环境完整时更新/复测，缺失时创建；
- 最终仍必须实际找到 ACPYPE、Antechamber、Parmchk2、Tleap 和 Open Babel 才写入 PASS。

## 4. 下载与安全不变量

以下行为保持不变：

- 固定 Miniforge 版本和架构映射；
- 有效缓存优先；
- GitHub 官方源失败后才使用 USTC HTTPS 镜像；
- 所有来源共用清单中的固定官方 SHA256；
- 校验失败的文件不会进入 WSL；
- 不静默安装 WSL、提权或重启；
- 不修改 Windows GROMACS、系统 Python、MD 项目或轨迹结果。

## 5. 日志分流

WSL 安装进度区只显示安装器阶段、命令输出、下载来源、home/前缀诊断和最终复测。

“输出目录已存在未跟踪的旧结果”继续作为项目预检保护，但只显示在项目预检状态和 `preflight_gui.log`，不插入 WSL 安装命令的连续输出中。两个问题都保留，不互相覆盖错误原因。

失败状态记录 `wsl-ligand-environment.json` 增加可诊断字段：

- `failure_stage`；
- `distribution`；
- `linux_user`；
- `resolved_home`；
- `conda_root`；
- `installer_path`；
- `repair_path`（仅不完整旧环境）。

不得记录代理凭据。

## 6. 测试与验收

新增/更新测试覆盖：

1. passwd home 正常；
2. passwd home 缺失时使用绝对 `$HOME`；
3. 两者为空、相对或不可写时在下载前失败；
4. 路径含空格仍被安全引用；
5. `wslpath` 失败但手动路径有效时继续；
6. 手动路径不存在或为空时停止；
7. 安装 payload 清除三个污染变量并使用显式绝对 `-p`；
8. 完整现有 Miniforge 复用；
9. 不完整目录返回 `NEEDS_REPAIR` 且没有删除命令；
10. 正常安装后工具复测全部通过；
11. GitHub→USTC 与 SHA256 回归不变；
12. 项目旧结果诊断不混入安装输出；
13. 聚焦测试、安装器/项目预检回归、`compileall` 和完整 pytest 全部通过。
