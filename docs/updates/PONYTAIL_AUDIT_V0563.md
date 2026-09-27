# AutoGMX v0.5.63 Ponytail 全库精简审计

日期：2026-07-28

1. `delete`：运行依赖中的 Pydantic、Typer、Rich 没有生产代码导入，删除并直接使用现有标准库/Qt/YAML 实现。
2. `move`：pytest 只服务测试和打包，从四份用户运行环境清单移到 `requirements-build.txt`。
3. `stdlib`：Python、GROMACS 子命令和可选软件逐个串行探测等待过长，改用有上限的 `ThreadPoolExecutor`，输出顺序保持不变。
4. `reuse`：`virtualization/manager.py` 重复判断配体后端，复用 `workflow.wsl_backend.ligand_backend_mode`。
5. `reuse`：性能基准重复实现 SHA256，复用 `installer.downloader.sha256_file`。
6. `delete`：删除无调用的环境管理私有方法、GUI 配体重建方法和 8 个未使用导入。
7. `correctness`：Windows 构建依赖缓存的旧 MSVC 路径可能已被卸载，构建前改为实时调用 `find_msvc_installation()`。
8. `shrink`：源码发布清单逐版枚举历史修改/测试报告，改为只携带当前报告与总修改记录。
9. `yagni`：不拆分约 7600 行的 `MainWindow`，因为仅增加跨文件跳转和抽象层，不能直接降低总复杂度或运行时间。
10. `yagni`：不在 Python 层重写 GROMACS 数值计算；MD 速度继续由短基准选择真实 `mdrun` CPU/GPU 参数，避免改变科学结果。

净结果：生产 Python 文件仍为 142 个，生产 Python 代码由 50,191 行降至 50,135 行（净减 56 行）；用户运行环境少安装 4 个非运行期包。29 个短命令探测的受控基准由约 1.450 秒降至 0.307 秒，约 4.7 倍。
