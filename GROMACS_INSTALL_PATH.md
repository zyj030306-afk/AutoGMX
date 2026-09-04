# 自定义 GROMACS 安装目录

AutoGMX 安装窗口中的 **GROMACS 安装目录** 支持浏览选择。

## 行为

| 安装模式 | 所选目录的用途 |
|---|---|
| auto / WSL | 转换为 WSL 路径，并传递给 Linux 安装器 |
| micromamba | 作为包含 GROMACS 的隔离科学环境目录 |
| source | 作为 GROMACS 的 `CMAKE_INSTALL_PREFIX` |
| existing | 复用已有 `gmx`，不会复制或移动 |
| system | 由操作系统包管理器决定，不能重定向 |
| docker | GROMACS 位于容器镜像内，不能重定向 |

## 命令行

```powershell
python install.py plan --mode wsl --prefix "D:\AutoGMX-runtime" --gromacs-prefix "D:\GROMACS-AutoGMX"
python install.py install --mode wsl --prefix "D:\AutoGMX-runtime" --gromacs-prefix "D:\GROMACS-AutoGMX" --yes
```

不要选择磁盘根目录或用户主目录本身。安装器会拒绝这类高风险路径。
