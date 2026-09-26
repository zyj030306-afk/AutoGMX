# AutoGMX WSL Miniforge 镜像回退设计

日期：2026-07-27  
目标版本：AutoGMX 0.5.44  
状态：用户已批准方案；等待书面规格复核

## 1. 问题证据

用户提供的 `install(1).rar` 显示：

- Windows 私有 Python 环境、PySide6、完整分析依赖和 GROMACS 2025.1 CUDA 均已验证通过。
- WSL2 Ubuntu 可运行，项目目录也能通过 `/mnt/f/...` 访问。
- WSL 配体环境缺少 `acpype`、`antechamber`、`parmchk2`、`tleap` 和 `obabel`，因此进入首次安装。
- 安装器固定从 GitHub 下载 `Miniforge3-26.3.2-2-Linux-x86_64.sh`，连续三次以 Windows 10060 连接超时结束。
- `gmx help do_dssp` 返回 2 是 GROMACS 2025 不提供旧 `do_dssp` 命令的正常兼容结果；当前 `gmx dssp` 已通过，不属于本次故障。

USTC GitHub Release 镜像只保留被收录仓库的最新版本。2026-07-27 的目录显示 Miniforge 最新资产为 `26.3.2-3`，而 AutoGMX 0.5.43 清单仍固定 `26.3.2-2`，因此不能仅给旧版本追加 `LatestRelease` 镜像地址。

## 2. 目标

1. 把 WSL Miniforge 固定版本更新到官方 `26.3.2-3`。
2. 下载顺序固定为：已验证本地缓存 → GitHub 官方版本地址 → USTC `LatestRelease` HTTPS 镜像。
3. 所有来源共用来自 Miniforge 官方发布资产的固定 SHA256；来源切换不能放宽校验。
4. GitHub 不可达时自动回退，不要求用户重新点击或手动改 URL。
5. GUI/CLI 日志显示当前尝试来源、失败原因和最终使用来源。
6. 所有来源失败时，给出可直接执行的本地缓存补救路径和精确文件名。
7. 不重装已经正常的 GROMACS、Windows Python 或分析环境。

## 3. 非目标

- 不把约 100 MiB 的 Miniforge 安装器加入普通源码 ZIP。
- 不取消联网安装 AmberTools/ACPYPE 所需的 conda-forge 软件包。
- 不改变 GROMACS、MD、配体电荷、力场或分析参数。
- 不增加非 HTTPS 下载、不关闭 TLS 校验、不接受动态或缺失 SHA256。
- 不自动写入系统代理、Windows 管理员设置或 WSL 全局网络配置。
- 不把 `do_dssp` 缺失误判为安装失败。

## 4. 下载清单

`config/download_manifest.yaml` 的 `miniforge` 项调整为：

- `version`: `26.3.2-3`
- `base_url`: GitHub 官方固定版本发布目录
- `fallback_base_urls`: 仅包含 USTC Miniforge `LatestRelease` HTTPS 目录
- `assets`: Linux x86_64 与 Linux aarch64 的 `26.3.2-3` 文件名
- `sha256`: 两个安装器各自的官方固定摘要
- `checksum_policy`: 明确摘要取自 Miniforge 官方 GitHub Release 资产 digest，并与镜像提供的 `.sha256` 文件交叉核对

安装器不从 `LatestRelease` 动态推断版本或摘要；镜像目录内容变化时，如果固定资产不存在就失败并继续给出本地缓存提示。

## 5. 下载数据流

`installer/wsl_ligand_installer.py::_download_miniforge` 保持为唯一的 WSL Miniforge 获取入口：

1. 根据 `uname -m` 选择固定资产和 SHA256。
2. 构建去重后的候选 URL：官方 `base_url` 在前，`fallback_base_urls` 按清单顺序在后。
3. 对每个候选调用现有 `Downloader.download`。
4. `Downloader` 首先检查 `<prefix>/downloads/<asset>`；摘要正确就直接复用，不产生网络请求。
5. 官方源失败后保留安全的 `.part` 文件，并尝试镜像。若镜像不支持 Range，现有下载器会删除不兼容的断点并从头下载。
6. 任一来源下载完成后执行相同 SHA256 校验；通过才返回安装器路径。
7. 摘要不匹配的完整或部分文件由现有下载器删除，不能进入 WSL 执行阶段。

不修改通用 `Downloader` 的 TLS、重试和代理语义，避免影响 GROMACS、Micromamba及其他依赖下载。

## 6. 日志与错误处理

每个候选源使用稳定的展示名称：`GitHub 官方源`、`USTC 镜像`。日志记录：

- 开始尝试的来源和固定资产名；
- 来源失败的已脱敏原因；
- 回退到下一个来源；
- 最终使用缓存、官方源或镜像；
- SHA256 已验证。

如果所有来源均失败，抛出的 `InstallerError` 必须包含：

- 每个来源的简短失败原因；
- 固定资产名；
- 本地缓存目录 `<prefix>\downloads`；
- 操作提示：“把同名官方安装器放入该目录后重新点击安装，程序会先校验 SHA256”。

失败仍写入现有 `wsl-ligand-environment.json` 和历史 JSONL；不得覆盖已有 PASS 记录为虚假成功，也不得删除其他已安装环境。

## 7. 安全边界

- URL 必须通过现有 `Downloader._require_https`。
- SHA256 在清单中固定，镜像不能提供或替换运行时信任值。
- URL 和异常进入日志前沿用现有脱敏规则；代理认证信息不得出现在记录中。
- 外部命令继续使用参数数组；不增加 `shell=True`。
- 只有通过摘要校验的安装器才转换为 WSL 路径并传给 `bash -b -p`。
- 不读取或修改用户项目、GROMACS 安装目录和已完成模拟结果。

## 8. 测试设计

新增 WSL Miniforge 回退测试，至少覆盖：

1. 有效缓存存在时零网络调用并直接返回。
2. GitHub 首次成功时不访问 USTC。
3. GitHub 超时、USTC 成功时返回镜像文件，并保留来源顺序证据。
4. GitHub 与 USTC 都失败时，错误列出两个来源、文件名和本地缓存路径。
5. 镜像内容 SHA256 不匹配时拒绝返回或执行。
6. x86_64 与 aarch64 均选择 `26.3.2-3` 的正确资产。
7. 清单只含 HTTPS 地址，摘要长度和十六进制格式正确。
8. 现有 WSL PASS 缓存、项目页一键安装和安装后自动继续预检测试保持通过。

聚焦测试通过后运行 `compileall`、安装器/项目预检相关测试和完整 pytest 测试集。

## 9. 交付

- 版本统一升级为 0.5.44。
- 更新安装说明，解释自动镜像回退、固定 SHA256 和手动缓存补救路径。
- 生成一个 `AutoGMX-Source-v0.5.44.zip` 与一个对应 `.sha256` 文件。
- 源码包继续排除测试虚拟环境、缓存、旧 ZIP、运行环境和用户项目结果。

