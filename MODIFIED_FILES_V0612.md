# AutoGMX 0.6.12 修改记录

- `workflow/config.py`、`workflow/system_builder.py`：新增明确的 bulk salt `enabled` 语义；禁用时不生成 NaCl/KCl 盐对，自动中和保持独立。
- `app/gui/main_window.py`：新增“无任何外加盐（快捷设置）”，同步关闭体相盐和附加盐。
- `workflow/reporting.py`、`workflow/quality_control.py`：报告区分体相盐、分子离子反离子和中和离子，不再把 0 mM 占位写成 NaCl。
- `server/`：增加 Linux CLI 安装、诊断、运行、Slurm 模板、示例配置和文档。
- `packaging/build_server_release.py`：从项目元数据读取版本，生成正式 Linux TAR.GZ 与 SHA-256。
- `packaging/build_release_archives.py`：Windows ZIP 构建支持独立输入与临时输出目录。
- `packaging/build_platform_releases.py`：统一构建、验证并原子发布 Windows ZIP 与 Linux TAR.GZ 交付对。
- `build-windows-exe.ps1`、`Build-AutoGMX-Windows.bat`、`Build-AutoGMX-Releases.bat`：所有正式一键构建都产出两个系统包。
- `tests/test_no_external_salt_v0612.py`、`tests/test_gui_no_external_salt_v0612.py`、`tests/test_server_package_v0612.py`、`tests/test_server_release_v0612.py`、`tests/test_dual_platform_release_v0612.py`：覆盖本版行为、双平台交付、归档边界和失败回滚。
