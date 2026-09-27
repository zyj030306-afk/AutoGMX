# 配体参数缓存完整性修复

## 根因与修改

workflow/topology.py 的恢复入口原先仅检查 result.json 的 PASS 和拓扑净电荷，未核验缓存内容身份。修改同电荷 ITP/GRO、混入旧 PRM 仍可复用；标量/列表 JSON 会因调用 .get 崩溃。

现有缓存结构已升级为 schema_version=2，清单绑定缓存键以及 ITP/GRO/可选 PRM 的 SHA-256 和大小。恢复时先校验清单类型、版本、缓存键和完整文件集合，再运行原有拓扑验证。旧 schema 1 无完整性证据，视为缓存未命中，不删除用户输入。

写入前撤销旧成功清单；新输入没有 PRM 时清理缓存中的旧 PRM。清单最后写入，因此中途复制失败不再留下旧 PASS。指纹不包含项目绝对路径，保留整个项目迁移后的缓存复用。

## 测试证据

新增 tests/test_ligand_cache_integrity.py 共 13 项测试。修复前首批测试 10 failed / 1 passed；修复后连同配体、拓扑、溶剂、分子离子相关回归：73 passed in 8.99s。compileall 退出码 0。

覆盖内容被更改但电荷不变、非对象 JSON、旧版清单、缓存目录身份变化、项目迁移、额外 PRM、旧 PRM 清理以及复制失败后的清单失效。

## 边界

本轮复用 checkpoint.file_fingerprints，未新建平行缓存系统（ponytail）。这是缓存文件完整性修复，不是化学身份验证，也不是并发事务实现；并发写入/读取同一缓存目录仍需锁或不可变发布机制。

AUTO resolver 尚未进入 cache lookup 之前；完整 canonical state、质子/图身份、参数化 provenance、checkpoint/resume、GUI/report 闭环仍未完成。整体保持 LIGAND_CHEMICAL_STATE_CHAIN_BROKEN，不宣称 V3 完成。

未执行真实 ACPYPE 或用户 MD，未重建发行 ZIP。
