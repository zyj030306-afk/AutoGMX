# AutoGMX 0.5.72 修改文件清单

## 修复内容

- `workflow/pipeline.py`
  - 新增 PDB 结构记录比较。
  - 忽略旧版组件文件的 REMARK/TITLE 等非科学描述差异。
  - 严格比较 ATOM、HETATM、ANISOU、SIGATM、SIGUIJ、CRYST1、TER 顺序、MODEL 与 CONECT。
  - 将兼容恢复或结构冲突写入 `reports/resume_recovery.json`。
- `tests/test_resume_structure_recovery_v0570.py`
  - 新增旧标题差异可恢复测试。
  - 新增标题差异叠加坐标变化仍拒绝测试。
- `README.md`、`USER_GUIDE.md`、`MD_WORKFLOW_GUIDE.md`、`INSTALLATION.md`、`MODIFICATION_NOTES.md`、`PYTHON_COMPATIBILITY.md`
  - 版本及行为说明更新至 0.5.72。
- 版本、安装器和打包元数据统一更新至 0.5.72。

## 保持不变的安全边界

- 不改写旧 `component_*.pdb`。
- 不按文件存在直接恢复。
- 原子、坐标、链边界或连接记录变化时仍保护性停止。
- GROMACS、WSL、MD 项目和已有轨迹不由升级包修改。
