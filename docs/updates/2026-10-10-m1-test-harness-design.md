# M1 测试夹具与 JUnit 证据边界设计

用户于 2026-10-10 确认书面方案 `D:\autogmx\reports\M1-preflight-20261010-01.md`。本文件落实该批准范围，不新增生产修复或发行授权。

## 目标与边界

仅隔离事务/发布测试中已模拟的轨迹采样，消除占位 XTC 误入真实 reader 的析构告警；修正 RMSD integration test 的 xunit2 证据记录。不得改变科学算法、参数、依赖、生产解析器、全局 warning/JUnit 配置或版本 0.6.34。真实科学等价性仍需要独立校准、真实 GROMACS 与真实输入；缺条件仍 skip。

所有新增运行日志、缓存、诊断脚本、报告、快照与 JUnit 存 D:\autogmx。源码及跟踪文档留在既有 feature checkout。不提交、不推送、不打包、不运行 UU/BAT/MD；保留 dirty 前序修改和全部失败证据。

## 诊断与实现边界

新 `m1-reader-callers-20261010-01` 的两例事务测试通过并产生两项未抑制 warning。五次 XTC 构造全部报 `XDR read error = magic`：standalone.choose_analysis_sampling 一次，standalone/pipeline 的 actual_sampling_from_role_evidence 各一次，standard.run_standard_analyses 的 PCA 时间窗 fallback 各一次。原始 reader 构造原样调用/重抛，未修改 destructor；1106 文件 SHA256 在诊断前后一致。此诊断不是全量归因。

共享事务夹具通过测试层 narrow sampling helper 隔离这些边界。actual sampling 以 OSError 表示不可用，让真实 coordinator/standard 捕获并保留 UNAVAILABLE/fail-closed；不提供伪造时间、坐标、元素、validated role evidence。standalone 的未观测帧数保持未知；pipeline 已有模拟 planned frame count 保持模拟属性，不升级为实际时间证据。不得全局 patch MDAnalysis、全局 autouse fixture 或科学 validator。TPR unknown-elements、hbond fallback 与原科学状态门禁继续执行。

采样/geometry 专项仍用真实有效或明确模拟的专用 fixture；需要真实 reader/writer 时完整关闭。对库的无效构造析构缺陷保留诊断，不在本范围修生产 destructor。

RMSD integration 改用 pytest 的 xunit2-compatible testsuite property，包含准确 test owner 和 JSON evidence 路径/内容归属。保留独立 calibration、full-series 比较、JSON evidence 与 skip 前提。用独立子进程的 xunit2 XML 回归验证缺环境 skip 和 suite evidence recording，不能把模拟 unit check 当成真实 GROMACS 等价性。

## 验收与残留

新回归用禁读 reader spy 验证占位 XTC 不被解析、真实事务仍发布且失败仍回滚，actual evidence 未被伪造。精确 scoped PytestUnraisableExceptionWarning-as-error 与 PytestWarning-as-error 验证；不添加 blanket filter。覆盖六个原告警文件及新夹具回归；另跑真实 sampling/reference/capability 的专用源码测试，保留平台与环境 skips。

SASA type/mass、非有限几何 offset reload、V15 unknown-mass、预期 TPR parser 日志、netCDF4 performance log 与 Git 换行提示分别分类，不默认扩范围。若覆盖中残留安全问题，报告具体来源；不声称整个测试噪声全清、all-fullGREEN 或部署验证。

spec 自审：无占位需求；事务模拟与科学证据分离；已批准文档是权威 spec；本版不发行。执行方式沿用用户已选的逐任务子代理＋独立审查。
