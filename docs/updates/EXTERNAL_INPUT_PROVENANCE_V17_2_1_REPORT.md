# AutoGMX v0.6.28 — External Input Provenance V17.2.1 Report

日期：2026-09-30（Asia/Singapore）。最终门禁与运行限制见
[回归报告](V17_2_1_REGRESSION_REPORT.md)。

## 历史错误与本轮范围

历史真实日志的 `Path is outside provenance root` 发布失败源于 source 与
generated 混用 root-relative policy。但本轮 v0.6.27 基线已经有 schema-2
external TPR/XTC/GRO 支持（既有 `1fb5e30` / `e42c418`），sibling publication
回归已能通过。本轮没有把早已存在的支持伪称为全新修复，也没有在真实用户
GROMACS workload 中重跑该历史失败。

本轮闭合独立 source/generated builder、EDR/user NDX schema-3 来源记录、
早期无 SHA preflight、整轮 source identity 检查、派生产物准入、精确 analysis
checkpoint 与跨 worker 强哈希复用。integrated provenance 的 root 对齐本 replica
既有 analysis_root；不将 project/drive root 当作放宽 generated containment 的手段。

## 路径政策

| Role | Outside output root allowed | Root containment required |
| --- | ---: | ---: |
| source TPR | YES | NO |
| source XTC/TRR/TNG | YES | NO |
| source GRO/PDB | YES | NO |
| source EDR | YES | NO |
| user NDX | YES | NO |
| md_whole.xtc | NO | YES |
| md_nojump.xtc | NO | YES |
| md_center.xtc | NO | YES |
| md_fit.xtc | NO | YES |
| heavy_uniform.xtc | NO | YES |
| generated geometry/aligned/receptor-relative/SASA trajectories | NO | YES |
| generated index/XVG/CSV/XPM/PNG/PDB/run-owned cache artifacts | NO | YES |
| reports/manifests/publication files | NO | YES |

source 的准入角色与存储 path_scope 是两层概念：source 在 run root 内时仍可
保存兼容的 relative_path，root 外保存 external_input 与 sanitized logical_path；
两者的信任都使用 exact SHA/size。generated 永远走 strict builder，绝不能因
basename 或“external_input”标记越过其安全边界。

integrated 既有 sibling `project/plots` 是 presentation 输出。本轮不重定位绘图
或扩展整个绘图架构；这不使 external scientific input policy 变成 generated
artifact escape 许可。可信 scientific manifest 登记仍使用当前 analysis_root。

## 附件要求的十三个问题

| # | 问题 | 答案与证据 |
| ---: | --- | --- |
| 1 | 原错误为何发生？ | 历史统一 helper 要求 GRO/TPR/source trajectory 都 relative_to(output root)，把合法 sibling scientific input 当成 escape。当前基线已将 primary sources 分离，本轮修复剩余 source stability、lineage、role coverage、checkpoint 与提前失败缺口。 |
| 2 | external/generated 原在哪里混淆？ | 历史 run-provenance builder 将不同 file roles 送入同一 strict normalization；当前正式拆为 `build_external_scientific_input_provenance` 与 `build_root_scoped_artifact_provenance`，避免未来角色扩展再混用。 |
| 3 | normalize_relative_path 是否仍 strict？ | 是，函数实现未改；解析后的路径必须 relative_to(root)，不接受 ../、allow_escape、盘根替换。 |
| 4 | ArtifactManifestWriter 是否仍 strict？ | 是，artifact_manifest.py 未改。`_root/_safe_path/_no_links`、register、symlink/reparse/traversal 和 publication consistency 检查保留，新增 boundary 复用同一 strict helper。 |
| 5 | External input 如何生成 provenance？ | canonical target 的 exact SHA256 与 size 经 before/after `_stamp` 复核，role 由 run 字段定义，科学元数据由 object registry/time/atom 等字段提供。位置在 plan/diagnostic/frozen request 中；external provenance 只存安全 logical basename，不把绝对路径当身份。 |
| 6 | Source path 是否进入 run_id？ | 否。`build_run_id` 实现未改，既有 primary keys 为 identity schema、TPR/source/aligned SHA、time window、atom count、object registry digest。新增 EDR/NDX 与 GRO 的完整证据进入 scientific definition/checkpoint 等对应身份，而不是偷偷改 run_id 合约。 |
| 7 | relocation 是否保持科学身份？ | 同 bytes、source roles、settings、backend 与命令投影时，run_id/analysis checkpoint scientific identity 保持；execution/location 字段可以变化。正式测试搬移源和已物化 output，复用 exact marker 且不改 marker 内容。不是说只搬一个缺失 output 文件仍可复用。 |
| 8 | changed bytes 是否改变 identity？ | primary TPR/XTC/analysis bytes 变化改变 run_id；任何 frozen role 的内容变化改变相应 scientific definition/command checkpoint。65 MiB XTC 的 4 MiB 内部修改并恢复 mtime 仍失效，不能只相信头/中/尾抽样。 |
| 9 | cross-volume 是否支持？ | source policy 不使用 commonpath 判非法；Windows D:/E: path-policy 单测通过。实际不同卷 stat/read/GROMACS IO 尚未运行，USER_VALIDATION_REQUIRED。 |
| 10 | StrongFileIdentityRegistry 是否复用？ | 是。freeze/inspect IO worker 创建 live registry，page/dialog 明确交给实际 numerical worker，并在目标线程进入 scope；standalone/pipeline/standard/command/provenance 共用该注册表。持久化 digest 不能 seed registry，检查需本会话真实内容读取。 |
| 11 | 是否增加大轨迹重复 hash？ | 可靠 stamp 的稳定 source 在同一 live registry 内只完整读取一次，后续消费/lineage/checkpoint/publication 请求命中。preflight 仅 existence/readability/role/root/basic stat；实际消费才读取 exact SHA。stamp 不可靠时宁可重读以保持安全，不承诺所有文件系统永远一次；5+ GiB 实测性能未验证。 |
| 12 | legacy schema 是否兼容？ | 新 writer 为 RunProvenance schema 3，读 1/2/3。v1 无 scope 仍解释 root，v1 禁止 external；v2 primary external records 仍可读/原形序列化。EDR/user_index 仅 v3 可 populated。trusted loader 接受 3，不重写旧 provenance；numerical/artifact schema 不因 source role 被放宽。 |
| 13 | publication 是否 fail closed？ | 是。缺失/不可读/hash error、source mutation、binding/lineage mismatch、generated escape、不一致 manifest、untrusted checkpoint 都不转为 SUCCEEDED。standalone/integrated 在 trusted return/transaction 内复核来源；batch comparison 仍要求两套 verified successful publications。 |

## 哈希触发、复用与计数

| 位置 | 强哈希触发 | 稳定来源的复用 |
| --- | --- | --- |
| policy preflight | 不触发完整 SHA | 只 stat 与打开可读性；0 full reads |
| GUI freeze / 新会话 inspect | 本会话首次 exact content read | 同一个 live registry 传给 numerical worker，不从 JSON 中导入 digest |
| source consumption / scientific definition | 首次读取或 freeze 已有证据 | `_stamp` 包含 canonical path、file ID、size、mtime、可靠 ChangeTime；不一致失效 |
| generated lineage / command checkpoint | source 与 generated role exact SHA | 已读稳定源命中；每个派生文件自己的内容证据独立，不拿 source digest 代替 |
| publication / trusted cache return | 再次请求 source evidence 并与初始 content 比较 | 可靠未变 stamp 命中；无可靠 stamp 保守重新读取 |
| comparison | 校验发布的 generated artifacts | 不为每个 metric 重扫原始 source XTC |

正式计数断言（scaled/synthetic instrumentation，不是 5 GiB benchmark）：

- boundary + 四次 source identity/直接 hash 请求：**1 actual_full_read，7 cache hits**。
- freeze → 新 Python thread → inspect：**1 actual_full_read，2 hits**。
- 实际 IO freeze → `_prepare_frozen_single_analysis` → numerical worker scope seam：
  TPR/XTC 合计 **2 full reads**，随后 **1 hit**，没有增加 full read。
- 两次不写文件的完整 provenance snapshot：第二次 **0 extra full reads**。
- publication-only 故障后的 retry：**0 extra external launches**，completed command
  checkpoints 命中数等于初次成功命令数；trusted loader 为 SUCCESS。

这些保证不把 source/provenance SHA、sampling SHA 与 checkpoint SHA 分开各扫
一次。缓存必须以当前可靠 stamp 为准；无可靠 ChangeTime 的 conservative fallback
有专门 mutation 回归，不能用恢复 mtime 伪造“没变”。

## Checkpoint 与数值合约

analysis-only scope 下 executable、required inputs 与 expected outputs 是 exact
content evidence，schema-3 command identity 的 scientific projection 包含 frozen
source roles/content、command/stdin、backend 和 generated root-relative roles；raw
argv/cwd/source_paths 仅作为位置与检查诊断。generated-only command 也不能丢失
原 frozen source lineage。命令结束与 resumed return 前的 input stamp 复核阻止
运行中变化留下新可复用 marker。

legacy command marker 只有完整 required-input 证据、匹配 backend/command/output
才可 location-exact 复用；sampled-only 不升级为可信。legacy inspect/read-only
恢复保留旧文件，不借来源修复重写 Persistent Resume。

应用版本为 0.6.28，provenance schema 为 3。scientific implementation generation
仍是 `v0.6.27-trajectory-capability-v17`：本轮没有改数值/PBC/SASA/P450/sampling
算法，不能把存储 schema bump 冒充科学算法 generation bump。

## 尚需真实验证

Windows + GROMACS 2025.1 用户 F: sibling source/output、明确选择 WT 的完整
GUI 会话、Reference/Comparator 的真实 SUCCEEDED 与 comparison artifacts、
真实多卷 IO、symlink/junction IO、5+ GiB XTC 的计数/耗时/取消响应均为
**USER_VALIDATION_REQUIRED**。源码合成 fixture 不足以宣称真实运行 fully fixed。

本轮未复制源 XTC 进 output，未创建 symlink 伪装输入，未设盘根 provenance root，
未绕过 trusted publication 强行启动 comparison，未生成发行包或推送 GitHub。
