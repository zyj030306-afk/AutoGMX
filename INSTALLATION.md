# AutoGMX 安装与环境维护手册

如果希望完全按图形界面操作，请优先阅读 [USER_GUIDE.md](USER_GUIDE.md)。本文件保留安装原理、平台差异和命令行维护方式。

当前软件版本为 **0.6.27**。逐版本变更、源码门禁、发行包清单和仍待人工执行的 GUI/GROMACS 验证集中记录在[更新与验证索引](docs/updates/README.md)；源码级测试通过不等同于真实 GROMACS 运行验证。

## 1. 软件做什么

AutoGMX 由两层组成：

1. **标准库引导安装器**：检测 Windows/Linux/macOS、WSL、CPU、内存、磁盘、NVIDIA/AMD GPU、CUDA/ROCm、已有 GROMACS、Micromamba、Docker、编译器和网络；随后生成可审阅的安装计划。
2. **分子动力学工作流**：在图形界面选择结构文件后，软件自动保留全部蛋白/核酸受体链，用户只勾选零个、一个或多个本次 Ligand。每个小分子独立设置参数，也可对单独的 SDF/MOL2 只生成拓扑。随后分层设置 pH、缓冲液、体相 NaCl/KCl、经审定的 NH₄Cl/自定义分子离子盐或有机共溶剂、力场兼容水模型、温度、压力、模拟时间和硬件参数，一键执行体系准备、EM、NVT、NPT、生产 MD、轨迹处理、常规分析和可选自由能分析。

安装器不会把“下载成功”当作“安装成功”。最终必须通过 `gmx --version`、`gmx mdrun -h`、Python 依赖检查，用户可再选择运行真实的 10 ps 双肽烟雾测试。

VMD 是可选外部查看器，不属于 AutoGMX 私有 Python/分析环境。分析页会自动扫描 PATH 和平台常见安装目录，也可手动选择 VMD；未找到时只打开[官方下载页](https://www.ks.uiuc.edu/Development/Download/download.cgi?PackageName=VMD)。VMD 下载需要用户注册/登录并接受官方许可证，因此安装器不会捆绑、转发、代填账号或静默安装 VMD。缺少 VMD 不影响 MD、MP4、RMSD、自由能和图文报告。

0.5.97 默认隐藏 VMD 中的溶剂和离子，也可在启动前勾选显示；两种状态都保留全部原子和表示，不改变文件或内存大小。多帧会话从第 0 帧自动循环，暂停和速度由 VMD 控制。0.5.96 的自动内存安全步长保持不变，仍推荐官方 64 位 VMD；仅当处理字段完全一致且全部输出指纹有效时，旧会话才会不经 GROMACS 重算直接迁移。

## 2. 工作流流程图

```mermaid
flowchart TD
    A["Windows 双击 AutoGMX.bat"] --> A1["校验内置 Micromamba；创建/复用私有 Python"]
    A1 --> B["检测 OS、WSL、CPU、内存、磁盘、GPU、网络和已有工具"]
    B --> C{"已有并通过能力检查的 GROMACS 2020+？"}
    C -- 是 --> D["默认复用原生 GROMACS；可选安装 WSL2 配体环境"]
    C -- 否 --> E{"平台与用户选择"}
    E -- "Linux/macOS" --> F["下载已校验 Micromamba；创建私有 GROMACS 环境"]
    E -- "Windows" --> G["在所选 Windows 本机目录构建已校验 GROMACS 源码"]
    E -- "Docker" --> H["构建 CPU/GPU 容器镜像"]
    E -- "源码" --> I["校验 GROMACS 源码；CMake 用户目录构建"]
    F --> J["版本、自检与安装报告"]
    D --> J
    G --> J
    H --> J
    I --> J
    J --> K["启动桌面软件或 CLI"]
    K --> L["导入对接产物并识别组分"]
    L --> M["全部受体链自动保留；只选择本次 Ligand；每个小分子独立参数"]
    M --> M2["可选：只参数化并生成非溶剂化拓扑"]
    M --> N["设置 pH、缓冲液、体相盐、额外组分、力场、水模型、时间和硬件"]
    M2 --> N
    N --> U["结构/质子化/溶剂选择/多组分拓扑质量控制"]
    U --> V["可选：xTB 初始底物单点 QM"]
    V --> O["建盒、溶剂化、加离子"]
    O --> P["分级 EM → 独立升温/NVT/NPT → 3×100 ns Production MD"]
    P --> Q["去 PBC、居中、拟合"]
    Q --> R["RMSD/RMSF/Rg/H-bond/SASA/contacts/PCA/FEL"]
    Q --> S["可选 MM/PBSA 或 GBSA 端点近似"]
    R --> T["PNG/PDF 图、CSV/XVG、Markdown/HTML 报告和检查点"]
    S --> T
```

## 3. 最快安装方式

### Windows 0.6.00 默认一键入口

1. 解压 `AutoGMX-Source-v0.6.00.zip`，不要在压缩包预览窗口内运行。
2. 双击 `AutoGMX.bat`。不要求预装 Python，也不会调用 `winget` 修改系统 Python。
3. 启动器校验包内固定 SHA256 的 Micromamba，在所选运行目录中创建 Windows 私有 Python 3.14 和 Tcl/Tk/Qt 环境。包缓存和临时文件使用安装盘。若 C 盘空间不足或默认路径含中文，可用短英文目录启动，例如 `AutoGMX.bat -RuntimePrefix D:\AutoGMX`。
4. 找到通过实际命令/MDP 能力检查的原生 GROMACS 2020+ 时默认执行核心安装：直接复用，不安装 WSL，不要求管理员权限或重启；推荐使用当前仍受上游维护的版本。
5. 只有主动勾选“安装 WSL2 自动配体环境”时，才补齐 Miniforge、AmberTools、ACPYPE 与 Open Babel。若电脑尚未启用 WSL，界面会先确认并通过 UAC 重新启动安装器；完成系统步骤或重启后，再次双击同一个 `AutoGMX.bat` 可续做。
6. 核心路线只要求 Python、GUI 与 GROMACS 通过；可选配体路线还要求 WSL 配体工具通过。相应必需项全部通过后才写入成功报告并自动打开模拟界面。

默认入口会把最新状态写入运行目录的安装报告和日志。环境定义未变化且真实导入探针通过时直接复用；合法 Conda 环境只缺包时执行原位修复；没有环境时才新建；半安装/非 Conda 残留会在严格私有范围内隔离后重建。清理失败或目录被占用会明确停止，不会继续对非空目录盲目运行 `micromamba create`。24 小时内已经通过的 WSL 配体工具检查直接复用。

Windows 没有可复用的 `gmx.exe` 时由 Python 安装流程完成本机源码构建。0.5.68 在下载 GROMACS 之前检测 VS 2022 C++ Build Tools；安装界面可勾选`缺少时自动安装 VS 2022 C++ Build Tools`并明确允许管理员操作。检测到 winget 时优先使用；没有 winget 或 winget 安装失败时，由 Python 从微软官方 `https://aka.ms/vs/17/release/vs_buildtools.exe` 下载引导器，只接受微软下载域名的 HTTPS 重定向，并在执行前校验 PE 格式和 Windows Authenticode 信任链。两条路线均安装 `Microsoft.VisualStudio.Workload.VCTools` 与推荐组件。已有 Build Tools 即使 `cl.exe`/`nmake` 不在 PATH 也会通过 `vswhere` 或固定安装位置发现，CMake 使用 `Visual Studio 17 2022` x64 生成器。GROMACS 2026.3 配置关闭 `BUILD_TESTING`、`GMX_BUILD_UNITTESTS` 和 Windows 上未使用的实验 H5MD/HDF5 目标；编译并行度按内存约束，首次失败时自动减半增量重试，完整输出保存到 `<runtime>/logs/gromacs-source-build.log`。命令行对应 `--install-build-tools --allow-admin`；未授权时只报告缺失，不修改系统。

核心安装可以在未安装配体工具时成功，因为导入现成拓扑和蛋白单独模拟不需要 AmberTools。0.5.42 会在项目保存后重新计算本次项目依赖：只要任一配体、NH₄Cl 分子离子或有机共溶剂使用 ACPYPE，项目页就把 WSL 配体环境提升为本项目必需项，询问后调用统一安装器并在成功后自动继续预检。取消、失败或需要管理员安装 WSL 时只保留配置并显示 `<runtime>/install/wsl-ligand-environment.json`，不会静默提权。

0.5.39 起，Windows Conda 缓存使用 `%USERPROFILE%\.agx\p\<runtime哈希>`。这是当前用户可写、按 runtime 隔离的短目录，解决 AppData `runtime\pkgs` 加 Qt 6 内部路径达到 261 字符后反复损坏的问题。缓存清理前会验证目标与 runtime 哈希严格匹配；另一个安装器正在操作同一环境时会停止并显示锁信息。Micromamba 长步骤每 20 秒写一次“仍在运行”与已耗时。

安装界面“环境维护”区和主界面“环境管理”页提供“选择并卸载环境…”。扫描完成后可从多个 Windows/WSL Conda、Miniconda、Miniforge 环境中选择一项；外部环境和整个 base 分别增加明确确认。AutoGMX 私有环境会连同其 Micromamba 状态、隔离残留、专属包缓存和自检文件清理；外部子环境只通过其 Conda 管理器删除精确 `--prefix`，Windows base 只调用已发现的官方卸载器。GROMACS、WSL 发行版、源码、MD 项目、轨迹、分析结果、日志和其他未选择环境保留。若安装界面本身从待删除 Windows Python 环境运行，会安全拒绝；请关闭旧 AutoGMX，改从新源码包双击 `AutoGMX.bat`。若 Windows 临时文件锁阻止物理删除，0.5.58 会先隔离原目录并显示“残留等待清理”和清理 PID；关闭占用程序后再次扫描即可复查，不会把等待状态误报成完整成功。

GROMACS 版本默认设为 `auto`，也可选择安装清单中的版本或输入其他 2020+ 版本。2020+ 的已有安装可按能力检查复用；自动下载/源码构建仍只限清单中带固定 SHA256 的版本。Windows 自动模式只使用宿主机：先复用已验证的本机 `gmx.exe`，没有时再构建到所选目录；需要 Visual Studio 2022 C++ Build Tools。`auto` 在检测到本机 NVIDIA 驱动、工具链和兼容架构时选择 CUDA，否则选择 CPU。安装后从 `gmx --version` 与 `gmx mdrun -h` 记录真实版本、GPU 后端和可用卸载参数。

需要选择软件位置、代理、安装方式、已有 `gmx.exe` 或离线包时，双击 `Start-AutoGMX-Installer.bat`。图形向导提供“检测电脑 → 选择方案 → 安装组件 → 运行验证”轨道、已有 GROMACS 列表、AutoGMX 安装位置、实时日志和“下一步”按钮；代理、离线包和验证设置集中在“路径、网络与验证”页签。已有完整 AutoGMX 环境时，可点击“只检查已有环境”；它只读取记录并做 Python、Qt、主窗口、GROMACS 和配体环境检查，不创建环境。

本次正式交付为 `AutoGMX-Source-v0.6.00.zip` 与对应 SHA256，不构建也不要求 Windows EXE。请把 0.6.00 解压到新目录运行；已有 AutoGMX 私有环境、GROMACS、MD 项目及通过严格处理字段和输出指纹校验的旧结果可按各自缓存契约复用。0.6.00 新增的残基间数值分析默认不勾选，且不依赖 VMD。不要覆盖旧源码目录，也不要删除原始轨迹、能量、结构或检查点。

### 从 0.5.32 升级与回滚

1. 保留旧的 0.5.32 源码目录和所有项目目录，不要覆盖、删除或移动正在续算的项目。
2. 把 0.6.00 解压到新的本机目录，双击新目录中的 `AutoGMX.bat`。安装器会扫描并复用已有合格的 GROMACS；AutoGMX 私有环境会按健康状态复用、原位修复或安全重建。
3. 继续旧模拟时可选择原项目的 `config/project.yaml`，也可在首页扫描包含多个项目的上级目录；恢复证据写入 `reports/resume_recovery.json`。
4. 需要回滚时关闭 0.6.00，直接从保留的旧目录启动。不要用旧版本覆盖 0.6.00 的源码，也不要删除项目中的 GROMACS `.cpt`、`.checkpoints`、命令检查点或分析日志。
5. 0.5.68 不主动删除旧项目中的模拟或分析结果；旧项目按原参数导入，不会被静默改成新的 3×100 ns 默认值；输入或参数指纹变化时只重算受影响步骤。

### WSL 配体环境无法从 GitHub 下载时

AutoGMX 0.5.68 获取 Miniforge 的顺序是：SHA256 正确的 `<runtime>\downloads` 缓存、GitHub 官方固定版本地址、USTC `LatestRelease` HTTPS 镜像。三个入口使用同一个固定官方 SHA256，不会因切换镜像而降低校验要求。

下载前会从 WSL 的 passwd 记录优先解析真实 Linux 用户主目录，必要时才回退到绝对的 `$HOME`；随后检查目录可写、剩余空间至少 4 GiB，并判断 `~/miniforge3` 是缺失、完整还是残缺。下载后的安装脚本还会在 WSL 内验证为绝对路径、存在、可读且非空。安装命令使用解析后的绝对前缀，并清除继承的 `PREFIX`、`CONDA_PREFIX` 和 `CONDA_DEFAULT_ENV`，因此不会再把空目录传给 Miniforge。

若状态记录为 `NEEDS_REPAIR`，请查看 `<runtime>\install\wsl-ligand-environment.json` 中的 `repair_path`。程序不会自动删除或覆盖残缺环境；备份后手动移走该目录，再点击项目预检即可续装。记录还包含 `failure_stage`、`linux_user`、`resolved_home` 和实际安装脚本路径，便于区分下载、路径转换和 Conda 环境创建错误。

若日志显示 WSL 探针退出码为 0，但标记值为空或提示“无法确定主目录”，请使用 0.5.99 或更高版本重新预检。新版主目录探针运行 `wsl.exe -d <发行版> --exec python3 -c <探针>`；后续 `wslpath`、环境检查、Miniforge 安装和 ACPYPE 调用也全部显式使用 `--exec`，绕过会提前展开 `$变量` 的默认 Shell 层。状态文件中的 `probe_attempt` 应为 `python-direct`。这些探针不会修改用户项目。

### 选择卸载 Conda 环境，并与 GROMACS 卸载分开

1. 关闭 AutoGMX、`gmx` 和 `mdrun`，从当前源码目录双击 `Start-AutoGMX-Installer.bat`。
2. 点击 `选择并卸载环境…`。扫描表会列出 AutoGMX 私有环境，以及已发现的 Windows/WSL Conda base 和子环境；每次只能选择一个精确目标。
3. 外部环境需要第二次确认；base 需要再确认其中所有子环境都会删除。没有官方 Windows base 卸载器、不是常见安全根目录名或正在运行当前 AutoGMX/Python 的目标会保持“受保护”。
4. `卸载 GROMACS…` 是独立操作，只处理安装记录确认由 AutoGMX 创建的 GROMACS。扫描复用、手动指定、系统包和 Docker 版本不会被环境卸载逻辑顺带删除。
5. Conda 扫描/卸载报告位于 `<runtime>\logs\conda-environment-candidates.json` 和 `selected-environment-removal.json`；GROMACS 报告位于 `gromacs-removal.json`。失败时记录保留，可关闭占用进程后重试。
6. 命令行先执行 `python install.py list-conda-environments --prefix <runtime>`；再用返回的 ID 执行 `python install.py remove-conda-environment --prefix <runtime> --environment-id <ID> --yes`。外部目标增加 `--allow-external`，整个 base 再增加 `--allow-base`。GROMACS 命令仍为 `python install.py remove-gromacs --prefix <runtime> --yes`。

若全部来源失败，日志会显示所需的 `.sh` 文件名和缓存目录。可在其他网络环境下载该同名官方文件，复制到提示的 `<runtime>\downloads` 后重新点击安装；程序会先校验 SHA256，再决定是否执行。此操作不会重装已经正常的 GROMACS、Windows 私有 Python 或分析环境。

Linux/macOS 桌面：

```bash
sh ./AutoGMX.sh
```

首次启动需要可用的图形会话和带 Tk 的 Python。安装向导在你确认后下载组件。终端环境可先运行 `./install.sh plan` 查看方案，再显式运行 `./install.sh install`。

### 重新构建 Windows EXE

在 Windows PowerShell 中运行：

```powershell
python -m pip install -r .\requirements-build.txt
powershell.exe -ExecutionPolicy Bypass -File .\build-windows-exe.ps1 `
  -PythonExecutable [local Windows drive]\Path\To\Python312\python.exe
```

脚本会验证所选解释器为 64 位 Python 3.10+ 且 Tcl/Tk 可用，只复制 `payload-manifest.json` 列出的文件到隔离 staging 目录，复核每项大小与 SHA256，再用 `requirements-build.txt` 锁定的 PyInstaller 生成单文件 EXE、SHA256、构建报告及六文件 Windows ZIP。它还会自动运行冻结包自检、全新目录释放和 `check-resources`。构建前应先重算并审阅 payload 清单。Windows EXE 必须在 Windows 上构建，PyInstaller 不是跨平台交叉编译器。

Windows 的 `AutoGMX.bat` 不需要系统 Python。只有开发、测试或直接运行 Python 命令时才需要 Python 3.10+。

若本机 PowerShell 执行策略禁止本地脚本，可直接运行 `py -3 install.py detect`；或仅对这一次新进程使用：

```powershell
powershell.exe -ExecutionPolicy Bypass -File .\install.ps1 detect
```

### Windows 10/11

在 PowerShell 中进入项目目录：

```powershell
.\install.ps1 detect
.\install.ps1 plan
.\install.ps1 install
```

Windows 原生的 `auto` 在发现合格 `gmx.exe` 时默认执行核心路线，不会自动追加 WSL，也不会把“有 GROMACS”误判成“有 AmberTools/ACPYPE”。若只允许原生 GROMACS + 导入已审定 ITP/GRO，可显式选择 `existing`。需要自动配体参数化时再添加 `--with-ligand-environment`；尚未安装 Linux 发行版时，第一次启用 WSL 需要管理员权限和可能的重启，安装器只展示计划，确认后显式运行：

```powershell
.\install.ps1 install --mode existing --existing-gmx "[local Windows drive]\path\to\gmx.exe" --with-ligand-environment --allow-admin --yes
```

若已经装好 Ubuntu/WSL2，则不会再次启用系统功能，而是直接在该 Linux 环境中创建私有 Micromamba/GROMACS 环境。

平台环境文件也已分开：原生 Windows 使用 `environment-python-win.yml`（不声明无法在 win-64 获取的 AmberTools/ACPYPE），Linux/WSL 使用 `environment-python.yml`，完整私有 GROMACS 路线使用 `environment.yml`。选择 ACPYPE 时，项目预检必须同时找到 `obabel`、`acpype`、`antechamber`；仅安装 Open Babel 不算通过。

### Ubuntu / Debian / WSL2 / macOS

```bash
chmod +x install.sh run-autogmx.sh
./install.sh detect
./install.sh plan
./install.sh install
```

Linux/macOS/WSL 中默认 `auto` 的优先级是：已有且通过能力检查的 GROMACS 2020+ → 私有 Micromamba 环境。Windows 的平台策略见上一节。源码模式必须显式指定：

```bash
./install.sh install --mode source
```

源码模式使用官方 GROMACS 2026.4 压缩包、固定 SHA256、CMake 3.28+ 和 `GMX_BUILD_OWN_FFTW=ON`，安装到 `runtime/gromacs`，不调用 `sudo`。Linux/macOS 会提前检查可识别的 GCC 11+/Clang 14+；CUDA 构建会执行 `nvcc --version` 并要求 Toolkit 12.1+。GPU 架构与完整工具链仍以 CMake 配置和最终 `gmx --version` 为准。

### 使用代理

```bash
./install.sh install --proxy http://127.0.0.1:7890
```

代理凭据不会原样写入日志。请优先通过系统安全凭据存储或环境配置代理，不要把密码直接写进长期保存的命令历史。

## 4. 安装前只检测、不修改

```bash
python install.py detect --no-network
python install.py detect
python install.py plan --mode auto
```

输出同时保存到：

- `runtime/install/system-profile.json`
- `runtime/install/install.log`
- `runtime/logs/compatibility_report.{json,md,txt}`

需要单独审查 Python 3.10–3.14/未来 3.x 时，可执行：

```bash
python install.py python-scan
python install.py python-check --python-path "/path/to/python"
python install.py python-plan
python install.py python-test --python-path "/path/to/python"
python install.py python-report
```

`python-test` 只在 `runtime/cache/python-tests` 创建临时 venv，测试后清理，不向系统解释器安装依赖。需要修复环境时，`python install.py python-repair --yes` 也只处理 AutoGMX 私有科学环境。

### 扫描已经安装的软件

默认快速扫描 PATH、AutoGMX、Conda/Micromamba、用户目录、常见安装目录和 Windows 注册表：

```bash
python install.py scan --timeout 15 --max-directories 6000 --max-depth 5
```

扫描所有本地固定磁盘：

```bash
python install.py scan --full
```

只扫描你指定的位置，可以多次提供 `--root`：

```bash
python install.py scan --root [local Windows drive]\\software --root [local Windows drive]\\conda --timeout 300
```

扫描结果保存在 `runtime/install/disk-scan-report.json`。只有实际通过 `gmx --version`、版本为 2020 或更高且具备工作流所需基础子命令的候选项才会被自动复用；2020.x 至当前版本及未来采用年份编号的版本均先按版本识别，再由实际能力探针决定可用功能。扫描器不修改任何被扫描文件。安装前要求自动全盘查找时使用：

```bash
python install.py install --full-scan
```

图形安装器发现合格候选后会把它列入可选项；用户选择原生复用时会明确切换到 `existing`，并把候选路径通过 `--existing-gmx`交给安装命令。命令行也可明确指定：

```powershell
python install.py install --mode existing --existing-gmx "[local Windows drive]\GROMACS\bin\gmx.exe" --yes
```

该路径会重新执行版本与 `mdrun`验证，不能仅凭文件名绕过检查。复用模式不下载 GROMACS，但仍创建 AutoGMX 的私有 Python/GUI/分析环境；原生 Windows 下它只承诺导入参数路线，不承诺 ACPYPE。

核心分析环境包含 NumPy、SciPy、Pandas、Matplotlib、Seaborn、Plotly、Pillow、Jinja2、Markdown、MDAnalysis、ImageIO 和 `imageio-ffmpeg`。首次安装会自动求解并下载，随后真实导入每个 Python 模块、定位私有 FFmpeg，并对 RMSD/RMSF/Rg/SASA/氢键/距离/能量/PCA/聚类/矩阵等 GROMACS 子命令执行能力检查。旧环境可单独修复：

```bash
python install.py analysis-environment --prefix /path/to/runtime --repair
```

`gmx_MMPBSA` 是第三方端点自由能工具，不随核心环境静默安装。其当前上游安装说明要求 GROMACS `<2026`；需要时应建立独立且经验证的 GROMACS 2025/AmberTools 环境，并在高级参数中选择该环境的 `gmx_MMPBSA` 可执行文件（留空时自动查找已登记的分析环境和 PATH）。详见 `GROMACS_OFFICIAL_AUDIT.md`。

磁盘空间不足、HTTPS/DNS/证书错误、缺少 WSL/Docker、CMake 过旧、GPU 工具链不匹配都会在计划或安装阶段明确报告。

## 5. 完整安装与自检

普通安装：

```bash
python install.py install --mode auto
```

无人值守的**用户目录**安装可以加 `--yes`；它不会绕过管理员权限保护：

```bash
python install.py install --mode micromamba --yes
```

安装后重新检查：

```bash
python install.py verify
```

执行真实的最小 10 ps 双肽模拟（会比普通自检慢）：

```bash
python install.py install --mode micromamba --run-smoke-test
```

安装产物包括：

- `runtime/install/installation.json`：启动器使用的锁定路径；
- `runtime/install/environment-lock.txt`：Micromamba 实际求解出的显式包清单；
- `runtime/install/installation-report.{json,md,html}`：机器可读和人可读自检；
- `runtime/install/gui-launch.log`：桌面主界面启动命令、Qt/Python 错误及完整回溯；
- `runtime/cache/`：安装器自身已校验的下载缓存；
- `pkgs/`：Micromamba 软件包缓存，位于用户所选软件目录下并保持较短路径；
- `runtime/envs/autogmx/`：私有 Python/GROMACS 环境。

## 6. 离线安装

在同平台、有网络的 Linux/WSL 机器制作包：

```bash
python install.py prepare-offline-package --output /path/to/autogmx-offline
```

该命令下载锁定 Micromamba、GROMACS 源码和 Conda 包缓存，复制程序源码，并生成 `offline-manifest.json`。到离线机器后：

```bash
cd /path/to/autogmx-offline/source
python3 install.py install --offline /path/to/autogmx-offline --mode micromamba
```

安装前会逐文件复核 SHA256。离线包按操作系统和 CPU 架构区分，不能混用 Windows、Linux、x86-64 与 ARM64 包。

## 7. Docker

```bash
docker compose build
docker compose run --rm autogmx workflow --help
docker compose --profile gpu run --rm autogmx-gpu workflow --help
```

GPU 容器需要主机驱动、Docker GPU 支持和兼容的 NVIDIA Container Toolkit。容器配置不会替代主机驱动检查。

## 8. 启动软件

图形界面：

```powershell
.\run-autogmx.ps1
```

```bash
./run-autogmx.sh
```

命令行统一入口：

```bash
python launcher.py workflow --help
python launcher.py workflow init --input docking_complex.pdb --output md_project
```

也可以直接使用已有工作流 CLI：

```bash
python md_workflow.py init --input docking_complex.pdb --output md_project
python md_workflow.py validate --config md_project/config/project.yaml
python md_workflow.py prepare  --config md_project/config/project.yaml
python md_workflow.py run      --config md_project/config/project.yaml
python md_workflow.py analyze  --config md_project/config/project.yaml
python md_workflow.py report   --config md_project/config/project.yaml
```

`resume` 会根据配置摘要和输出文件继续未完成阶段：

```bash
python md_workflow.py resume --config md_project/config/project.yaml
```

## 9. 科学边界

- 目标 pH 用于选择**固定质子化状态**，当前不是 constant-pH MD。
- NaCl/KCl 以 mM 设置并自动加入；NH₄Cl/自定义分子离子盐必须导入经过验证、与系统力场家族一致且形式电荷匹配的单分子 ITP/GRO，程序再按化学计量加入单原子反离子。非零有机共溶剂同样要求审定参数。缺失参数时停止。
- 金属、共价配体、复杂辅因子、膜、糖链、非标准残基不会被“猜参数”。
- MM/PBSA/GBSA 是端点近似，不能代替严格的绝对/相对结合自由能计算，也不能把单条短轨迹解释成收敛结果。
- 自动化报告会保留警告、失败命令和质量控制状态，不会伪造缺失结果。

## 10. 故障排查

- **`Using private bootstrap Python: Using Cached Shard Index ...` 后提示“无法将该项识别为 cmdlet”**：这是 0.5.8 首次创建私有 Python 时的 PowerShell 返回值污染，已在 0.5.9 修复。不要删除已经成功创建的 `[local Windows user home]\AppData\Local\AutoGMX\bootstrap\python`；换用 0.5.9 后再次双击 `AutoGMX.bat`，程序会验证并复用它，继续准备完整环境。
- **`Installation passed but the recorded AutoGMX Python environment is not runnable`**：旧版只检查历史 PASS 报告，没有重新执行科学 Python。当前版会实际导入 Tk、PySide6、NumPy/Pandas/Matplotlib 等模块，并重新检查已记录的 GROMACS 2020+；失效后只在 AutoGMX 私有范围修复或重建。进度、耗时和检查结果实时显示，并保存在 `<运行环境目录>\install\install-progress.json`。
- **`传入的数组无效，应为“,”`，后面跟乱码的 WSL JSON**：这是 PowerShell 5.1 用 GBK/OEM 代码页读取 UTF-8 中文计划时吞掉 JSON 双引号。0.5.10 的 `plan` 机器输出无条件采用 ASCII `\uXXXX` 转义，并恢复普通双击直接打开全程可视化安装器。无需删除已下载的 Python、WSL 或 GROMACS，直接换包重试。
- **WSL 主界面中文都是方框**：WSLg/Linux 缺少中文字体。0.5.11 会加载 `/mnt/c/Windows/Fonts` 中已安装的中文字体，并把 `font-ttf-noto-cjk=2.004` 纳入 Linux 环境作为后备；GUI 探针会验证真实中文字形。
- **弹出黑色 `wsl.exe` 窗口并报 `Could not find ... wayland`**：0.5.11 使用无控制台窗口标志启动 WSL，并在 WSLg 下优先选择 Qt `xcb` 平台插件。无需手工保留或关闭终端窗口。
- **`[ASN1: NOT_ENOUGH_DATA]` 或 GitHub Micromamba 下载失败**：改用 0.4.6 或更高版本；Windows EXE 已内置并校验启动器，不再需要这次 GitHub 下载。后续 conda-forge 依赖仍需联网，可配置界面中的 HTTPS 代理或使用完整离线包。
- **`Invalid package cache` / `Cannot find a valid extracted directory cache` / `Package cache error`**：改用 0.5.39 或更高版本。Windows 包缓存位于 `%USERPROFILE%\.agx\p\<runtime 哈希>` 短路径，旧 0.5.38 的 `<runtime>\pkgs` 由“卸载旧环境”安全清理；若下载中断导致缓存损坏，安装器只清理该 runtime 专属缓存并重试一次。位于待删私有环境之外的已有 GROMACS 无需删除。
- **“主界面启动失败（代码 2）”**：0.4.9 会解除 PyInstaller 临时 DLL 目录对 Conda/PySide6 的影响，并在安装成功前创建真实主窗口。若仍失败，弹窗会直接显示错误摘要；完整信息位于 `<所选目录>\runtime\install\gui-launch.log`。
- **其他证书或代理失败**：先运行 `detect` 查看 GitHub、conda-forge 和 GROMACS 官方站点；检查系统时间和企业根证书，不要关闭 TLS 校验。
- **Windows 找不到 GROMACS**：使用 WSL2 或 Docker；不要把 Linux 二进制复制到 Windows 原生 PATH。
- **`ACPYPE/GAFF2 ... missing command(s)`**：错误会列出缺失的 `obabel`、`acpype`、`antechamber`。原生 Windows 请切换到 WSL2/Linux 完整安装，或选择“导入已审定 ITP/GRO”；不要只补一个 `obabel.exe` 后继续。
- **GPU 未启用**：确认 `nvidia-smi`/`rocminfo`、CUDA/ROCm 工具链与 GROMACS 构建选项；CPU 版本仍可运行。
- **摘要不匹配**：删除对应 `.part` 或缓存文件后重试；不要使用 `--no-check-certificate` 一类绕过。
- **安装中断**：重新执行同一命令，下载器会续传，Micromamba 会复用包缓存；不会删除已有项目结果。


## 自定义 GROMACS 安装目录

可视化安装器的主要计算环境页直接显示`GROMACS 新安装位置`并预填安全的本机目录；点击`浏览…`可改到其他磁盘。复用已有 GROMACS 时不会移动已有程序。管理员 UAC 重启后仍保留该位置、版本和 CPU/CUDA 选择。命令行等价用法为：

```powershell
python install.py install --mode auto --prefix "[local Windows drive]\AutoGMX-runtime" --gromacs-prefix "[local Windows drive]\GROMACS-AutoGMX" --yes
```

- **WSL 模式**：自动将 Windows 路径转换为所选 WSL 发行版内的路径。
- **Micromamba 模式**：GROMACS 与其科学依赖安装在所选隔离环境目录中。
- **源码模式**：所选路径直接作为 `CMAKE_INSTALL_PREFIX`。
- **existing/system/docker 模式**：不会移动外部或系统管理的 GROMACS；所选目录仅记录在计划中或被忽略。
- **冲突保护**：目标不能等于/包含 runtime，也不能进入源码、私有 Python、Micromamba、缓存、日志或安装记录目录；`<runtime>\gromacs-windows` 是允许的专用默认位置。
- **2026.3 TAR 链接**：官方源码包内的安全相对链接在校验后复制为普通文件/目录；越界或链接链仍拒绝，因此 Windows 不需要开启开发者模式或符号链接权限。
# Linux 服务器版（CLI）

服务器不需要启动 Windows GUI。当前 v0.6.13 请解压 `AutoGMX-Linux-v0.6.13.tar.gz` 后执行：

```bash
bash server/install_server.sh --prefix "$HOME/autogmx-runtime" --gmx "$(command -v gmx)"
"$HOME/autogmx-runtime/bin/autogmx-doctor"
```

服务器包使用服务器自己的 Python/GROMACS/CUDA 环境，不复制 Windows `runtime/`，并要求在目标节点重新执行 benchmark。完整命令、Slurm 模板和续跑注意事项见 `server/README.md`。
