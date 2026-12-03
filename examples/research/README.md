# 距离拉伸与 PMF 的最小示例

这是两粒子谐和键的快速工作流验证。窗口仅运行数 ps。

1. 打开「高级科研工作流 → 任务与执行」，导入本目录的 pulling-pmf.json。
2. 选择可运行的本机 GROMACS，并设定新的输出目录。
3. 勾选 smd、us、wham、plot 后运行。第一个伞形窗口使用本目录结构，第二个通过 SMD 路径取帧。
4. 可以在同一输出目录里只重新勾选 wham 或 plot。对 plot 双击任务修改图题并保存后，可仅重新生成图表。

相对距离 PMF 仅用于检验工作流和参数绑定。此短采样示例没有经过收敛验收。

## 三窗口 REUS

导入 reus-mpi.json，把 mpi_launcher 改为与所选 GROMACS 配套的 mpirun 绝对路径。Windows 使用 WSL 时，Linux 路径可写作 wsl:/绝对路径。直接在 Linux 启动桌面版时，写普通绝对路径。勾选 reus 与 estimate 可试运行交换和 PMF，或在已有交换输出后只运行 estimate。
