# WSL 发行版兼容性

此版本不再把运行环境固定为 `Ubuntu-22.04`。

## 支持范围

- Ubuntu（Microsoft Store 通用名称）
- Ubuntu 22.04
- Ubuntu 24.04
- 后续版本，例如 Ubuntu 26.04
- Debian 及其他具备 `bash`、`python3` 的 WSL2 发行版

Docker Desktop 自动创建的 `docker-desktop`/`docker-desktop-data` 不会被当作 AutoGMX Linux 环境。

## 自动选择规则

1. 用户通过 `AUTOGMX_WSL_DISTRIBUTION` 指定的发行版；
2. Windows 当前默认的可用 WSL2 发行版；
3. 从新到旧的 Ubuntu WSL2 发行版；
4. 其他可用 WSL2 发行版；
5. 旧配置指向的发行版不能启动时，自动尝试其余发行版。

选择前会实际验证：

- 发行版可以启动；
- 存在 `bash` 和 `python3`；
- 能访问 AutoGMX 所在的 Windows 目录；
- 能完成 Windows 路径到 WSL 路径的转换。

## 查看已安装发行版

```powershell
wsl --list --verbose
```

推荐结果示例：

```text
  NAME            STATE           VERSION
* Ubuntu-24.04    Running         2
  Ubuntu-22.04    Stopped         2
```

## 指定发行版

临时指定：

```powershell
$env:AUTOGMX_WSL_DISTRIBUTION = "Ubuntu-24.04"
.\AutoGMX.bat
```

设置默认 WSL 发行版：

```powershell
wsl --set-default Ubuntu-24.04
```

## 安装当前 Ubuntu

```powershell
wsl --install -d Ubuntu
```

`Ubuntu` 是通用名称，不固定到 22.04；Windows 会安装当前可用的 Ubuntu 版本。

安装指定版本：

```powershell
wsl --list --online
wsl --install -d Ubuntu-24.04
```

首次安装后需要启动发行版并完成 Linux 用户名和密码设置。

## WSL1 转换为 WSL2

```powershell
wsl --set-version Ubuntu-24.04 2
```
