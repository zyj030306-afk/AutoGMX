# V4 GUI 自动模式保存修复

原先 AUTO 配体在写项目前仍调用 _confirm_ligand_formal_charge，该函数弹出确认框并在末尾把 manual 复选框勾上、写回 net_charge_override，导致“AUTO resolved”被固化为“手动”。本次把决策抽成 _finalize_ligand_state_request：AUTO 直接返回 ("auto", None)，不弹窗、不写 override；显式 override 归为 manual；manual 且无 override 才确认一次。非 acpype 原样返回。

新增 5 项 GUI 测试（test_ligand_gui_auto_state_v4.py）。连同 pH、手动请求、RDKit、Open Babel 往返、构建链、诊断与既有配体/溶剂/缓冲回归共 219 passed in 29.46s。compileall 对 main_window.py 通过。

仍保留：AUTO 保存时 net_charge 字段仍写 partial-charge 估计（带 charge_source 标注），构建时被解析器覆盖，未作为 authority；尚未做项目重载后的 requested/resolved 显示、resolved state 持久化、checkpoint/resume 与冻结包验证。整体仍 LIGAND_CHEMICAL_STATE_CHAIN_BROKEN，未重新打包。
