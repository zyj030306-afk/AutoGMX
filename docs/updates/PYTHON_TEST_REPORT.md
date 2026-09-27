# AutoGMX 0.5.40 测试与审查报告

本次在通过 0.5.39 回归的源码上，按用户确认的设计增加 VMD 完整轨迹会话。最终完整回归为 `525 passed, 11 subtests passed`，无跳过、失败或错误。没有下载或安装 VMD，也没有修改用户现有 GROMACS、Python、Conda/WSL 环境或模拟项目。

审查日期：2026-07-26

本轮完整回归没有警告摘要、跳过或失败。打包前删除 Python 缓存、pytest 缓存和 GUI 预览文件。外部 GROMACS/WSL/CUDA/VMD 的真实硬件运行边界仍按下文明确列为未验证。

## 0.5.40 新增验证

| 项目 | 方法 | 结果 |
| --- | --- | --- |
| VMD 发现与验证 | PATH、平台常见目录、手动路径、文本 Tcl marker 与版本解析 | 有边界扫描、去重、失效拒绝和记录复用通过 |
| 完整帧语义 | 检查四条 GROMACS 命令与生成 Tcl | 无 `-skip/-dt`；`first 0 / last -1 / step 1`；nojump 与 fit 分离 |
| 可复现会话 | 真实临时文件、输入/输出指纹、VMD 路径变化 | 同输入直接复用；科学输入变化才重做轨迹 |
| 组分表示 | 蛋白、核酸、多配体、水、离子、其他组分与干燥体系 | 研究对象默认显示；溶液组分可切换；空溶剂索引通过 |
| 路径与进程安全 | 空格路径、argv Tcl、假 VMD Popen、Windows 隐藏控制台策略 | 无 shell 字符串；启动 argv 与日志正确 |
| 资源与故障 | 原子数不一致、磁盘估算、内存预警、原始 TNG、防止并发大轨迹读取 | 提前阻止或明确确认；不静默跳帧 |
| GUI 与线程 | 真实 PySide6 offscreen 构造、1440 px 宽屏渲染、worker 生命周期 | 扫描/准备/停止/目录/日志按钮和滚动布局通过 |
| VMD 定向回归 | 后端、轨迹、GUI、启动与既有布局/worker 测试 | 30 passed |
| 完整回归 | Windows 隔离 CPython + PyYAML/NumPy/Matplotlib/PySide6 | `525 passed, 11 subtests passed`，0 skipped、0 failed |
| 版本一致性 | `version.py`、应用、工作流、Docker 与安装器 | 全部读取 0.5.40 |

## 0.5.39 历史验证

| 项目 | 方法 | 结果 |
| --- | --- | --- |
| 真实 Qt 路径 | 日志中的 `qquickfluentwinui3focusstroke_p.h` 完整路径 | v0.5.38 为 261 字符；新用户短缓存预算约 244 字符 |
| 缓存隔离 | 两个 runtime 的 SHA256 短标识 | 路径短、当前用户可写、不同 runtime 不共享包状态 |
| 卸载范围 | 私有 env、隔离残留、mamba-root、旧/新缓存、bin/cache/self-test | 全部删除；安装记录失效，允许干净重装 |
| 保留边界 | 外部 GROMACS、MD 轨迹、源码、未知 runtime 文件、日志 | 哨兵内容与路径保持不变 |
| 自删保护 | 当前 `sys.executable` 指向待删 env | fail-closed 并提示从新包引导安装器操作 |
| 可视入口 | Tk 按钮、PySide6 复选框、CLI 参数 | 三种入口均传递同一受保护后端命令 |
| 安装定向回归 | 缓存、锁、旧环境卸载、CLI 与两套 GUI 入口 | 40 passed |
| 完整回归 | Windows 隔离 CPython + PyYAML/NumPy/Matplotlib/PySide6 | `514 passed, 11 subtests passed`，0 skipped、0 failed |
| 版本一致性 | `version.py`、应用、工作流、Docker 与安装器 | 全部读取 0.5.39 |

## 0.5.38 历史验证

| 项目 | 方法 | 结果 |
| --- | --- | --- |
| 缓存归属 | 源码与 runtime 位于不同目录/磁盘语义 | `CONDA_PKGS_DIRS=<runtime>\pkgs`，不再使用 `<source>\pkgs` |
| 源码防删 | 强制把旧 `<source>\pkgs` 注入缓存修复 | fail-closed 拒绝，哨兵源码文件保持不变 |
| 重复安装 | 两个 EnvironmentManager 同时申请同一 runtime | 第二个明确停止；首个释放后锁可正常复用 |
| 真实缓存错误 | `Invalid package cache`、无有效解压缓存、`Error when extracting`、`remove_all` | 正确分类；只清理 runtime 私有缓存并最多重试一次 |
| 长步骤反馈 | 20 秒心跳的可控短间隔测试 | 日志持续包含“仍在运行”、已耗时和禁止重复启动提示 |
| 能力失败证据 | 非零 Python 能力探针 | 日志记录退出码与末尾 traceback，不再只有退出码 1 |
| 安装定向回归 | 环境状态机、缓存恢复、进度、复用、安全 UI | 43 passed |
| 完整回归 | Windows 隔离 CPython + PyYAML/NumPy/Matplotlib/PySide6 | `508 passed, 11 subtests passed`，0 skipped、0 failed |
| 版本一致性 | `version.py`、应用、工作流、Docker 与安装器 | 全部读取 0.5.38 |

## 0.5.37 历史验证

| 项目 | 方法 | 结果 |
| --- | --- | --- |
| 4 fs/HMR 安全策略 | 2/4 fs、约束、HMR 系数和 GROMACS MDP 生成组合 | 4 fs 缺 HMR/约束时拒绝；合格配置写 `mass-repartition-factor = 3`；2 fs 默认不启用 HMR |
| 盒型规划 | 紧凑、细长、核酸、膜体系与手动选择 | 自动推荐、四盒型估算、最终局限说明和 Markdown/JSON 可追溯 |
| 盒边距与生产限制 | 截断距离、专家覆盖理由、平衡/生产 POSRES | 不安全边距和无理由生产限制拒绝；NVT/NPT 与生产策略分离 |
| EM 质量门 | 合成 GROMACS 日志的收敛、最大力超限与达到最大步数 | 不合格 EM 阻止后续阶段，并写明确原因 |
| NPT 窗口与 ESS | 稳定/漂移合成能量序列 | 生成 JSON、窗口 CSV、ESS CSV 与 HTML；压力仅作信息项；可选硬门行为正确 |
| 可复现记录 | 多重复、种子、MD 计划、阶段状态、软件版本和文件指纹 | 计划与状态原子更新；项目清单、版本和限制说明完整 |
| Qt 参数页 | 无头实例化盒型、HMR、EM/NVT/NPT、POSRES 与稳定性门 | 控件联动、默认值和配置保存一致 |
| 完整回归 | Windows 隔离 CPython + PyYAML/NumPy/Matplotlib/PySide6 | `503 passed, 11 subtests passed`，0 skipped、0 failed |
| 版本一致性 | `version.py`、应用、工作流、Docker 与安装器 | 全部读取 0.5.37 |

论坛案例已作为独立来源层进入 `config/md_reference_evidence.yaml`；测试只验证其采用/拒绝策略与产物可追溯，不把论坛经验值当成通用科学真值。

## 0.5.36 历史验证

| 项目 | 方法 | 结果 |
| --- | --- | --- |
| 阶段误匹配 | 状态文字包含 `PCA、聚类、DCCM` | 仅更新状态，不再从 32.8% 跳到 96%；真实“绘制 DCCM 矩阵”才进入对应阶段 |
| 加权进度 | 15 个 help、RMS、SASA、PCA、`mdmat` | help 总权重小于科学分析权重 1%；分钟级任务不再与亚秒探测等量 |
| 实测 ETA | 首次启动、首个有效样本、持续命令、熔断转后处理 | 校准前不显示伪精确值；按实测单位耗时中位数估算并显示置信度；超时与阶段切换文案正确 |
| PCA PBC | `anaeig` 命令输入审计 | `-s analysis_reference.gro`，不再对原始 TPR 重复分子重建 |
| 完整回归 | Windows 隔离 CPython 3.12 + PyYAML/NumPy/Matplotlib/PySide6 | `491 passed, 11 subtests passed`，0 skipped、0 failed |
| 版本一致性 | `version.py`、应用、工作流、Docker 与安装器 | 全部读取 0.5.36 |

## 0.5.35 历史验证

| 项目 | 方法 | 结果 |
| --- | --- | --- |
| 真实 PBC 故障 | 模拟日志中的 127,744 原子 `inconsistent shifts` | 能力支持时加入 `-normpbc/-nopbc`；仍失败时只执行 1 个坐标命令即熔断 |
| 三配体 distance | 检查 selection 文件与批处理命令 | 三条 COM selection 均以分号终止，保持一次轨迹扫描 |
| DSSP 兼容 | `dssp` 失败且 `do_dssp` 不存在 | 不启动已删除命令，记录明确能力诊断 |
| 重型分析共享 | 3,334 帧、目标 1,000 帧 | 生成一条 834 帧共享轨迹，PCA/聚类/DCCM/`mdmat` 使用同一输入；全帧档不抽样 |
| 手动项目选择 | 父目录、相邻目录、TNG、显式文件覆盖 | 只读取选择根目录内有界路径，TNG 与优先级正确 |
| 缓存内容校验 | 同大小/同时间戳但内容变化 | 完整缓存与命令断点均失效并重算 |
| 响应式分析页 | PySide6 6.11.1 无头渲染 1920×1080、1120×900、760×650 | 1–4 列自适应、无横向溢出、垂直滚动、检测/日志区不裁切 |
| 完整回归 | Windows 隔离 CPython 3.12 + PyYAML/NumPy/Matplotlib/PySide6 | `485 passed, 11 subtests passed`，0 skipped、0 failed |

## 0.5.34 历史验证

0.5.34 发布候选曾通过 `472 passed, 11 subtests passed`，覆盖双组分独立导出、拓扑净电荷证据、安装前/后环境分类和 hbond 无供受体兼容。

## 0.5.33 历史验证

| 项目 | 方法 | 结果 |
| --- | --- | --- |
| 安装环境状态 | 未安装、完整、缺包、半安装、非 Conda、锁定、外部目录 | 分别执行新建、复用、原位修复、安全隔离或明确停止 |
| `install.log` 故障 | 合法 Conda 环境仅缺单个核心包 | `micromamba install -f` 原位修复；不删除整套环境 |
| 删除与 Non-conda 恢复 | 删除失败、前缀残留、Micromamba 报错 | 不吞错；重新分类/隔离后最多重试一次 |
| 真实分析报告 | L01/L02/L03、NH4、离子、缓冲剂及 anaeig/hbond | 目标对象正确；NH4 不冒充配体；无供受体为“不适用”；PCA 输入完整 |
| 图表元数据 | RMSD/RMSF/Rg/SASA/distance/contact/PCA/FEL/DCCM/矩阵 | 对象 A/B、组件 ID/角色、选择、参考、时间窗、单位和问题可追溯 |
| 非时间序列 | eigenvalue、cluster sizes、DCCM、残基距离矩阵 | 不再套用时间平台、持续漂移或逐帧自相关结论 |
| 发布一致性 | 版本源、分析计划、User-Agent、Docker/安装器、源码 ZIP | 历史 0.5.33 包已重新打开并逐项校验清单/大小/SHA256 |

## 0.5.32 历史验证

| 项目 | 方法 | 结果 |
| --- | --- | --- |
| 时间区间预处理 | 假 GROMACS runner 记录全部参数 | `-b 80000 -e 100000 -skip 5` 只出现在第一次 `trjconv`；后续 nojump/fit 不重复 |
| 区间采样 | 10,001 帧可控时间轴，选择 80–100 ns | 区间 2,001 帧、上限 500 帧时步长 5、预计 401 帧 |
| 冗余轨迹 | 默认与显式导出两条路径 | 默认 3 次 `trjconv` 且无 `complex`；显式选择时第 4 次生成 `complex_fit.xtc` |
| 配体识别 | ALA/NH4/TRIS/GOL/HEM/LIG 合成 GRO | 默认仅 HEM、LIG；显式覆盖后可选择 TRIS |
| 三配体批处理性能 | 支持能力的可控 runner | `distance` 3→1、`mindist` 3→1；默认 complex-only 1→0 |
| mindist 完整性 | 故意只写 `-od`、不写 `-on` | 批量任务不判成功，自动执行 3 个逐配体备用任务 |
| 批量结果一致性 | 乱序 legend 的合成多列 XVG | 按 ligand 名而非固定列号拆分；时间点和值与各目标列严格一致 |
| 批量回退 | 强制批量命令非零退出 | 保留失败原因并切到 `per_ligand_fallback`；不分析汇总 `Ligand` |
| 能力缓存 | 同路径 gmx 文件首次、复用、内容变化 | 首次 5 次探针；相同身份仅复查版本；可执行文件变化后重新探测 |
| 图内结果分析 | 实际 Matplotlib 3.11.1 导出 | 图内 n/均值±SD/趋势可读；SVG 文字可编辑；TIFF 600 dpi；同名 MD/JSON 解读完整 |
| Nature 风格 QA | 2026 Nature research figure guide + 实际 PNG/SVG | 双栏 183 mm、5–7 pt、无网格、色盲友好、PDF/SVG 矢量和 Type 42/可编辑文本策略通过 |

性能数字中的 3→1 是对子进程/轨迹扫描次数的确定性测试，不是特定硬件上的 wall-clock 加速倍数。当前机器没有真实 GROMACS，所以不能把合成 XVG 一致性测试表述为真实 GROMACS 2024/2025/2026 数值对照；真实小轨迹批量与逐配体对照仍标记为未验证。

## 已执行并通过

| 项目 | 环境/范围 | 结果 |
| --- | --- | --- |
| 全量 pytest | Windows，隔离 CPython | 525 passed，另有 11 subtests passed；0 skipped、0 failed |
| 图形与 PDF 实际渲染 | Windows，CPython 3.12 + Matplotlib 3.11.1 | 30 passed；PNG/SVG/PDF/TIFF、逐图解读、科学报告、矩阵与自由能测试通过 |
| Python 临时隔离测试 | 路径含空格，`python -m venv`、环境内 `python -m pip`、标准库导入、自动清理 | 通过 |
| Python 自动发现 | 实际探测 3.12.13、3.10.16、3.9.10 | 正确选择 3.12；3.10 标为隔离运行，3.9 标为过旧 |
| 兼容性报告 | JSON、Markdown、TXT | UTF-8 写入成功；NVIDIA 驱动与 WSL UTF-16 输出正确解析 |
| PowerShell 语法 | Windows PowerShell 5.1.26100.8655，12 个 `.ps1` 文件及动态生成的 `gmx-proxy.ps1` | 全部通过；关键启动器保持 ASCII |
| 源码静态解析 | 全部 Python、JSON、环境定义与发布源文件 | 无 Python 语法错误；分析环境策略和发布文件清单可完整枚举 |
| GROMACS CPU/CUDA 与命令代理 | NVIDIA/无 GPU 模拟配置、CPU/CUDA MatchSpec、Windows→WSL 参数与路径转换 | 自动选择、显式拒绝、CPU 回退入口和 `gmx.cmd` 记录测试通过 |
| GROMACS 版本选择 | auto、年份、精确版本、版本不匹配、Docker 不支持指定版本 | MatchSpec、复用规则与安装后真实版本检查通过 |
| 自动分析环境 | 12 个 Python/绘图/报告/动画模块、私有 FFmpeg、GROMACS 子命令、旧环境修复、GUI/CLI 入口 | 缺包只安装到私有环境并复检；ImageIO 附带编码器执行文件真实存在；状态记录和自动继续分析通过 |
| Matplotlib 自动安装 | 打开分析页后的只读探针、缺包自动修复、选择性 Conda 包解析 | 缺少 Matplotlib 时自动安装 `matplotlib>=3.6` 到私有环境并复检；不会安装到系统 Python或重装无关包 |
| 分析依赖清单一致性 | 12 项核心包、三个 Conda YAML、requirements、pyproject、真实导入探针 | NumPy/SciPy/Pandas/Matplotlib/Seaborn/Plotly/Pillow/Jinja2/Markdown/MDAnalysis/ImageIO/imageio-ffmpeg 全部声明并验证；可选 MM/GBSA 保持隔离 |
| MD/分析安全停止与续算 | 停止请求原子文件、命令运行中轮询、Windows 隐藏控制台进程组、退出码 130、GUI 状态 | 停止不误报失败；GROMACS 检查点、命令输出指纹和动画帧缓存均保留并可继续 |
| 整体轨迹动画 | 首末帧覆盖、均匀抽样、逐帧缓存、MP4 签名复用、私有 FFmpeg | 帧数限制和完整时间范围采样通过；GUI 显示帧/编码进度、耗时与 ETA |
| 科研出图契约 | Python/Matplotlib 单一后端、字体、配色、边框、矢量与高分辨率导出 | SVG 保留文本、PDF Type 42、600 dpi TIFF、300 dpi PNG；动画预览带可追溯图形契约和解释边界 |
| 分析环境下载反馈 | 自动检测期间点击修复、进度事件、子进程启动失败、Micromamba 长步骤 | 修复请求排队执行；阶段/百分比/耗时持续可见；失败恢复按钮并给出原因 |
| 独立分析进度与 ETA | GROMACS 命令计数、阶段权重、兼容回退、耗时和预计剩余 | 百分比不倒退；当前命令、已耗时和动态 ETA 可见；完成或失败状态保留 |
| 分析线程存活与实时日志 | PySide 工作对象强引用、启动握手、5 秒空转检测、命令日志增量读取 | 不再出现计时持续而进度永久为 0%；运行、命令和失败日志均有可见入口 |
| 分析失败日志 | 环境退出码/缺包/子进程输出、旧记录隔离、任务失败命令记录、复制/打开入口 | 环境区自动展开失败证据；独立分析写入 `analysis_failure.log`；正常成功状态自动隐藏 |
| GROMACS 官方兼容自查 | 2026.3 CMake/编译器/CUDA，SYCL/HIP/OpenCL 复用，trjconv/hbond/covar/sham 边界 | CUDA 12.1+、GCC 11+/Clang 14+、后端识别和第三方 MM/GBSA 拦截均有回归 |
| “下一步”启动交接 | 隐藏 WSL 子进程、GUI 日志、错误弹窗、可视修复页和重试按钮 | 静默退出路径已封堵 |
| 首页启动与两类电脑 | 执行 `MainWindow._home()`；无安装记录、已有 GROMACS 2025.1/CUDA；自动安装计划 | `runtime_status` 先定义后使用；已有环境复用、无环境安装两条路径均通过 |
| 多电脑安装路线 | 已有 GROMACS/无 WSL、显式配体环境/无 WSL、已有 WSL2；Tk 与 PySide6 安装向导 | 核心路线无管理员/重启；可选 WSL 路线按系统状态请求权限；两套界面参数一致 |
| 宿主机原生与跨平台路线 | Windows 无/已有 GROMACS、自定义本机目录、Linux、macOS、显式 WSL 兼容 | Windows auto 不生成 WSL/Docker 命令；Linux/macOS 保持本机环境；旧 WSL GUI 记录进入迁移 |
| Windows 本地源码构建 | CMake 路径、Release 配置、FFTPACK、静态库、`gmx.exe`、CUDA Toolkit 检测 | 私有环境提供 CMake 3.28+；支持 `CUDA_PATH` 发现 nvcc；失败不静默回退虚拟机 |
| 宿主机文件选择 | 分子输入、项目/输出目录、独立分析输入、旧 `/mnt/c/...` 起始路径 | 原生对话框从当前电脑目录选择；旧 Windows 盘符路径可迁移 |
| GROMACS 快速测速 | 性能日志解析、最多 5 组候选、CPU/GPU 参数、缓存、排名、自动应用、CLI/GUI | 2000 步/组与 60 秒超时；最快 `ns/day` 组合写入 MD 命令；Markdown/CSV/JSON 完整列参 |
| 安装安全边界 | 卸载目录/安装记录、离线 Micromamba 固定摘要、离线清单越界、HTTPS 降级跳转、生成脚本路径、SSH 参数 | 危险目录和越界路径拒绝；校验失败关闭；脚本与远程参数保持引用安全 |
| 安装界面 UX | Tk/PySide6 源码、四阶段轨道、内联校验、滚动适配、日志与重试入口 | 关键设置按任务分为两个页签；低高度窗口可滚动；失败提供恢复路径；未新增 UI 依赖 |
| 实时错误诊断 | 用户提供的成功预检文本、真实 grompp 非零退出、GUI 调用参数 | PASS 结果中提到 `grompp` 不再误报；真实残基/参数失败仍正确分类 |
| CUDA 优先命令 | 单 GPU配置、EM 与动力学阶段 | 动力学包含 `-nb/-pme/-bonded/-update gpu`、GPU 0 与线程绑定；EM 不请求不支持的 PME/update 卸载 |
| 物理时间与 ETA | ACPYPE 准备步骤、GROMACS Step/Time、GPU 日志、进度速率样例 | CPU-only 阶段提示、MD 物理时间、GPU offload 确认、动态剩余时间均通过 |
| CPU/内存/GPU 资源控制 | 百分比/线程/GiB 换算、三档 GPU 任务策略、混合 mdrun 命令、GUI 控件源码 | CPU `-ntomp`、内存软上限、GPU 混合/全卸载与实时监测入口均通过 |
| 已有项目可视续跑 | 旧 `project.yaml` 读取、QProcess、阶段/物理时间/ETA、报告入口 | 跳过可信已完成阶段并复用 `.cpt`；成功打开最终报告，失败打开错误报告 |
| 检查点完整性 | 输入替换、输出同路径改写、输出列表变更、旧标记升级、大轨迹快速指纹 | 改动后不再静默跳过；旧项目首次读取自动升级，不覆盖既有模拟文件 |
| 源码/EXE 子进程分派 | 安装、扫描、分析环境、工作流、续跑 | 源码使用当前 Python；冻结 GUI 使用同目录 `autogmx-cli`，不会递归打开 GUI |
| MM/GBSA 工具选择 | 显式路径、注册分析环境、环境变量、PATH、无效路径 | 精确选择 `gmx_MMPBSA`；其目录前置到子进程 PATH；无效配置明确报错，不误用其他环境 |
| Windows 后台无黑框 | 工作流命令、环境探测、路径转换、安装器检测 | 可停止任务使用“隐藏控制台 + 独立进程组”以接收 `CTRL_BREAK`；其他后台子进程用 `CREATE_NO_WINDOW`；手动终端保持可见 |
| 外部终止诊断 | `3221225786` / `0xC000013A` | 正确标记为 Ctrl+C/窗口关闭/外部终止，不误报 CUDA 失败 |
| GROMACS 能力逻辑 | 模拟 2025.1-custom，逐子命令探测 | 核心命令决定可复用性；可选分析命令失败被明确记录 |
| 安全源码扫描 | 全部非测试 Python 源码 | 未发现 `distutils`、`imp`、旧 `collections` 别名、`os.system` 或 `shell=True` |

真实报告命令：

```powershell
python install.py python-test --python-path "<python.exe>" --prefix .compat-test
python install.py python-report --prefix .compat-test
python -m pytest -q
```

## 自动化矩阵

`.github/workflows/python-compatibility.yml` 定义 Windows/Ubuntu × Python 3.10、3.11、3.12、3.13、3.14 的编译和安装器安全测试。该定义随源码交付，但本地审查没有伪装成已在 GitHub 执行；远程运行结果应以 CI 页面为准。

## 未在本机宣称完成的真实运行验证

- 本机没有可用 GROMACS，因此没有执行真实 GROMACS 最小 MD；2024–2027+ 仅完成解析和能力检测单元测试。
- 审查用隔离 Python 安装了 PySide6 6.11.1，实际以 offscreen 平台构造分析页并渲染 1440 px 宽屏布局；该验证不等同于用户桌面上的交互式 VMD 图形播放。
- 本机没有安装 VMD；发现、验证、Tcl、argv、启动日志和立即退出诊断使用可控假 VMD 覆盖，真实 VMD 播放标记为用户电脑上的可选冒烟测试。
- 没有在本轮写入或重建用户 WSL、CUDA、Conda、Python 或 GROMACS；相关安装、恢复和故障路径由模拟测试覆盖。
- Python 3.13/3.14/3.15/3.16 没有本机真实解释器；假设的 3.16.6 仅完成版本解析、选择和隔离回退模拟，状态保持“需隔离测试”，不会标成完全验证。
- 本轮按用户要求交付源码 ZIP，不执行 PyInstaller/EXE 构建验证。

这些限制会出现在兼容矩阵和报告中，而不是被隐藏或改写为成功。
