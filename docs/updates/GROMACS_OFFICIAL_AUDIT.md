# GROMACS 官方注意事项与 AutoGMX 自查

审查日期：2026-07-23  
审查目标：GROMACS current/2026.3 官方发布、安装与分析命令文档。

## 结论

AutoGMX 的主工作流与 GROMACS 官方命令边界一致，但“能运行命令”不等于“体系在科学上正确”。程序已把可自动判定的要求落实为安装/运行前检查；质子化、配体参数来源、力场适用性、平衡是否充分以及结果解释仍需研究者复核。

## 已落实为代码检查

| 官方注意事项 | AutoGMX 处理 |
| --- | --- |
| 当前源码构建要求 CMake 3.28+；最低编译器为 GCC 11、Clang 14、MSVC 2019 | 源码构建前检查 CMake；Linux/macOS 对可解析的 GCC/Clang 版本提前拒绝过旧版本；Windows 明确要求 VS 2022 C++ Build Tools |
| GROMACS 2026 的 NVIDIA 构建要求 CUDA Toolkit 12.1+ | 选择 CUDA 源码构建时实际执行 `nvcc --version`；低于 12.1 或无法识别时停止并提示切换 CPU |
| 一个 GROMACS 构建只选择一种 GPU 后端，CPU 仍会参与工作 | 复用检测可识别 CUDA、SYCL、HIP、OpenCL 和 CPU；新建自动路线只在真实 NVIDIA/CUDA 条件满足时选 CUDA，否则选 CPU；界面不承诺 GPU 恒定 100% |
| `trjconv` 的 PBC、居中和旋转拟合并非所有组合都能在一次调用中工作 | PBC、`nojump` 和 `rot+trans` 拟合拆成独立步骤，保留原始轨迹 |
| GROMACS 2024 起 `gmx hbond` 是新实现 | 能力检测接受 `hbond` 或 `hbond-legacy`，不会只按一个旧命令名判断环境损坏 |
| `gmx covar` 的时间/内存至少按所选原子数平方增长 | PCA/DCCM 默认使用 C-alpha/Backbone；分析环境记录中提示大体系避免全原子协方差 |
| `gmx sham` 是直方图与 Boltzmann 反演得到的景观，不是严格结合自由能 | AutoGMX 把 PC1–PC2 FEL 标为概率自由能景观；MM/PBSA/GBSA 另列为第三方端点近似 |
| 官方 GROMACS 不包含 `gmx_MMPBSA` | 核心分析环境不把它冒充官方组件；当前第三方上游要求 `GROMACS <2026`，检测到 2026 时停止该步骤并给出独立兼容环境建议 |

## 自动分析环境

首次安装自动创建并验证 AutoGMX 私有分析环境，包含 NumPy、SciPy、Pandas、Matplotlib、Seaborn、Plotly、Pillow、Jinja2、Markdown 和 MDAnalysis。它还对 RMSD、RMSF、Rg、SASA、氢键、距离、能量、PCA、聚类和矩阵分析所用的 `gmx` 子命令逐项执行帮助探针。

旧环境可在“分析模块 → 分析软件与环境”中重新检测，并用“自动下载 / 修复”只修复 AutoGMX 私有环境。`只检查已有环境`仍保持只读，不会下载或修改。

## 仍需人工或真实硬件验证

- GPU compute capability、驱动/Toolkit/编译器的最终组合由 CMake 和真实 `gmx --version` 决定；仅看到 NVIDIA GPU 名称不足以证明 CUDA 构建可用。
- 安装器的快速自检验证版本、子命令和可选 10 ps 冒烟模拟，不等同于 GROMACS 源码树完整回归测试。
- 对生产体系必须检查输入结构、质子化状态、拓扑总电荷、力场与水模型相容性、约束和时间步长、温压耦合、平衡长度及重复模拟。
- 任何自由能结果都必须说明方法、采样区间、重复、误差和适用边界；概率景观不能直接解释为实验结合自由能。

## 官方来源

- [GROMACS Installation Guide](https://manual.gromacs.org/documentation/current/install-guide/index.html)
- [GROMACS release notes](https://manual.gromacs.org/current/release-notes/index.html)
- [`gmx trjconv`](https://manual.gromacs.org/current/onlinehelp/gmx-trjconv.html)
- [`gmx hbond`](https://manual.gromacs.org/current/onlinehelp/gmx-hbond.html)
- [`gmx covar`](https://manual.gromacs.org/current/onlinehelp/gmx-covar.html)
- [`gmx sham`](https://manual.gromacs.org/current/onlinehelp/gmx-sham.html)

第三方兼容边界参考：

- [gmx_MMPBSA installation](https://valdes-tresanco-ms.github.io/gmx_MMPBSA/dev/installation/)
