# 距离拉伸与 PMF 的最小示例

这是两粒子谐和键的快速工作流验证。窗口仅运行数 ps。

1. 打开「高级科研工作流 → 任务与执行」，导入本目录的 pulling-pmf.json。
2. 选择可运行的本机 GROMACS，并设定新的输出目录。
3. 勾选 smd、us、wham、plot 后运行。第一个伞形窗口使用本目录结构，第二个通过 SMD 路径取帧。
4. 可以在同一输出目录里只重新勾选 wham 或 plot。对 plot 双击任务修改图题并保存后，可仅重新生成图表。

相对距离 PMF 仅用于检验工作流和参数绑定。此短采样示例没有经过收敛验收。

## 三窗口 REUS

导入 reus-mpi.json，把 mpi_launcher 改为与所选 GROMACS 配套的 mpirun 绝对路径。Windows 使用 WSL 时，Linux 路径可写作 wsl:/绝对路径。直接在 Linux 启动桌面版时，写普通绝对路径。勾选 reus 与 estimate 可试运行交换和 PMF，或在已有交换输出后只运行 estimate。

## 新增 MetaD 示例

- [infrequent-events.json](infrequent-events.json) 使用两粒子体系，演示逐步加速因子、首次到达和右删失统计。示例重复数只用于运行验证。
- [pose-funnel.json](pose-funnel.json) 使用四原子体系，演示独立的姿势采样、接触保持率和漏斗采样。可继续添加「漏斗轴向自由能」任务，选择两个互不重叠的轴向区间，如 `[0.10,0.28]` 和 `[0.35,0.60]`，并指定已有 PLUMED 命令行程序。样例不适用于定量结合自由能。
- 在 Windows 使用 WSL 时，选用现有 PLUMED GROMACS 构建。需要显式内核的环境，在采样任务的 PLUMED 内核栏填写 `wsl:/.../libplumedKernel.so`。分析任务可以按需独立运行。

## 固定端点势能路径

导入 [potential-path.json](potential-path.json)，选择本机 GROMACS，勾选 NEB 或零温弦方法。示例固定前三个原子，只优化第 4 个原子经过的图像。两项可独立运行。路径文件是按图像编号排列的 G96，势能表和残力表可用来比较优化过程。末端是人为指定的构象，用于测试流程。
