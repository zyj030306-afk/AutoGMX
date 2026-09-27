# CURRENT_LIGAND_CHEMICAL_STATE_DATAFLOW

审计时间（UTC）：2026-09-15
源码基线：`.autogmx-v0611-source-133104`（无 Git 仓库，无法给出 commit；以当前文件内容为准）
本文件按 V4 规范第 1、2 节要求，只报告当前源码真实行为，不引用旧报告。

## 0. 当前真实数据流

```text
PDB/HETATM 输入
  ↓ identify_pdb_components / identify_components
组件（Component）
  ↓ GUI: _confirm_ligand_formal_charge（人工）+ estimate_component_charge_automatically（提示）
config["ligands"][<id>] = { net_charge, charge_source, net_charge_override, parameterization, itp/gro/prm, ... }
  ↓ config["ligand"] = 第一个配体的镜像
build_topology()                       workflow/topology.py:521
  ↓ 逐配体写 ligand_00N.pdb，并合并 config["ligand"] 与该组分 override
ligand_cfg["net_charge"] → expected_charge        topology.py:657
  ↓ _ligand_parameter_cache_key（当前不含 chemical state）topology.py:39
缓存查找 _restore_cached_ligand                    topology.py:86
  ↓ 命中即复用旧 ITP/GRO，不再运行 Open Babel/ACPYPE
未命中 → prepare_ligand()                          workflow/ligand.py:1295
  ├─ 原生：obabel <ligand_pdb> -O <mol2> -p <ph>  ligand.py:1341
  │        normalize_mol2_for_acpype → _validate_mol2_electronic_parity(mol2, charge)  ligand.py:1343
  │        手写 acpype 命令（-n 只有 charge，无 -m）  ligand.py:1352
  └─ WSL ：_run_acpype_via_wsl(...)                ligand.py:877
           obabel（-p ph）→ normalize → parity → 手写 acpype（-n，无 -m）  ligand.py:893-931
  ↓ _collect_acpype_outputs → ligand_00N.itp/.gro     ligand.py:935
validate_ligand_files(itp, gro, expected_charge)      ligand.py:591
  ↓ rename_ligand_moleculetype → install_ligands_in_topology
topol.top
  ↓ resolve_component_topology_charges（从真实 topol 解析）charge.py
topology_components.json（component_charges[].net_charge_e）    topology.py:786
  ↓ _configured_coordinate_charge 读取该文件          workflow/system_builder.py:420
genion 离子规划（neutralize / bulk salt）             system_builder.py:451
```

## 1. ordinary ligand 的 charge 从哪里进入？

两层，且都是“旧字段”：

1. GUI 人工确认或自动估计 → `config["ligands"][<component id>]["net_charge"]`（整数）与 `["net_charge_override"]`。
2. 构建时 `workflow/topology.py:657` 读 `ligand_cfg.get("net_charge")` 得到 `expected_charge`。

`config["ligand"]` 是第一个配体配置的镜像（`app/gui/main_window.py:4516-4525`），构建时再与每组分 override 合并（`topology.py:646-650`）。

## 2. GUI 中的 charge 最终写到哪个 config 字段？

```text
config["ligands"][<id>]["net_charge"]        int，来自 charge_results
config["ligands"][<id>]["charge_source"]     "confirmed" / "user-net-charge-override" 等
config["ligands"][<id>]["net_charge_override"] 仅当勾选“手动指定净电荷”
config["ligand"]                             第一个配体的镜像
```

证据：`app/gui/main_window.py:4516-4525`、`:4261-4270`、`:4346-4355`、`:3190`、`:3209-3214`。

## 3. prepare_ligand() 当前从哪里读取 charge？

`workflow/ligand.py:1305-1306`：

```python
expected_charge = ligand_cfg.get("net_charge")
expected_charge = int(expected_charge) if expected_charge is not None else None
```

即只读 config 的 `net_charge`。若调用方显式传入 `selected_state`，当前源码会用状态电荷覆盖它（`ligand.py:1308-1311`），但生产调用方从不传（见第 8、9 问）。

## 4. Open Babel 在什么阶段运行？

在 ACPYPE 之前、缓存未命中之后，位于 `prepare_ligand` 内部：

- 原生：`runner.run([obabel, ligand_pdb, "-O", mol2, "-p", ph])` — `ligand.py:1341`
- WSL ：`_run_acpype_via_wsl` 内构造 `obabel ... -p <ph>` — `ligand.py:900-908`

再经 `normalize_mol2_for_acpype`（`ligand.py:210`）规范化，可选 `_write_obabel_descriptor_record`（`ligand.py:756`）产出 canonical SMILES / InChIKey 记录。

## 5. Open Babel 是否使用 -p <target_ph>？

使用。原生分支 `"-p", ph`；WSL 分支 `"-p", str(ph)`。`ph` 来源为 `config["environment"]["ph"]`（默认 7.4），见 `ligand.py:1317`。

SMILES 路线例外：`obabel -:<smiles> -O mol2 --gen3d`（`ligand.py:905`、`:1015`），不带 `-p`。结构路线带 `-p`。

## 6. 最终 ACPYPE 使用哪个 charge？

取决于是否存在 selected_state：

- 无状态（当前生产唯一情形）：手写命令里的 `-n <expected_charge>`，即 config 的 `net_charge`。`ligand.py:893-931`、`:1348-1358`、`:1139-1146`、`:1395-1408`
- 有状态：`build_acpype_command` 产出的 `-n <state.net_formal_charge> -m <state.multiplicity>`

## 7. multiplicity 当前是否真正传给 ACPYPE？

**生产路径没有。** 生产路径不存在 SelectedMolecularState，因此走手写的
`[acpype, "-i", mol2, "-b", basename, "-c", "bcc", "-a", "gaff2", "-n", charge]`，
命令中不含 `-m`。

只有显式传入 selected_state 时才会附加 `-m`（`workflow/acpype_command.py:19`），而当前没有任何生产调用方这样做。

## 8. SelectedMolecularState 当前在哪些 production path 被创建？

**没有。** 全仓库搜索 `SelectedMolecularState(` 的构造点只出现在 `tests/`。

`workflow/chemical_state.py` 定义了类与 `validate_selected_state`，`workflow/acpype_command.py` 会消费它，`workflow/ligand.py` 与 `workflow/topology.py` 提供可选入口，但 `workflow/pipeline.py`、`app/gui/main_window.py` 都不创建、也不传递它。

## 9. SelectedMolecularState 是否真正进入实际 ACPYPE subprocess？

**当前生产路径：否。** 入口存在但无人调用，所以生产 subprocess 仍是 legacy 命令。

## 10. build_acpype_command() 是否只是生成了 command_prefix，但没有被实际执行？

规范第 3 节描述的 `command_prefix` 断链**已经修复**：`command_prefix = build_acpype_command(...)` 这个未使用变量已删除，
改为在存在状态时把构建结果直接作为实际执行的命令（`ligand.py:928`、`:1059`、`:1143`、`:1407`）。

但结论仍是 STATE_TO_ACPYPE_COMMAND_DISCONTINUITY 的**镜像问题**：
`build_acpype_command` 在运行时确实会被调用（`ligand.py:893`/`:997`/`:1094`/`:1314` 先做校验），
可一旦 `selected_state is None` 就改用手写命令。由于生产永远是 None，实际 subprocess 仍不由状态驱动。

## 11. ITP charge 如何验证？

- `validate_ligand_files`（`ligand.py:591`）解析 `[ atoms ]` 第 7 列求和，要求接近整数（容差 0.05），并在给定 expected_charge 时比对。
- `_verify_itp_state_continuity`（`ligand.py:954`）在存在状态时额外要求 ITP 总电荷等于状态形式电荷，否则 `STATE_CONTINUITY_FAIL`。
- 两者都只是“存在状态才生效”，生产未接状态。

## 12. topology metadata 的 ligand charge 从哪里取得？

`resolve_component_topology_charges(selected, molecule_charges, ligand_metadata, ...)`（`topology.py:786`），
其中 `molecule_charges` 由 `parse_topology_molecule_charges(topol)` 从**真实 topol.top** 解析，
`ligand_metadata` 提供 atom 区间与 `net_charge`（来自 ACPYPE ITP）。

因此 metadata 的电荷来源是真实拓扑，而不是 config；这一点没有绕过证据链。

## 13. system total charge 从哪里取得 ligand charge？

`_configured_coordinate_charge`（`workflow/system_builder.py:420`）读取
`02_topology/topology_components.json` 的 `component_charges[].net_charge_e` 求和，
再加上坐标里显式离子与溶液组分的贡献。同样来自真实拓扑产物，不是 config。

## 14. ion planner 使用哪个 system charge？

`_run_planned_bulk_genion` 调用 `_configured_coordinate_charge(...)` 得到 `current_charge`，
再交给 `planned_bulk_ion_counts(..., current_net_charge_e=current_charge, neutralize=...)`
（`system_builder.py:472-488`）。结果写入 `preion_net_charge_e`。

所以离子规划用的是拓扑导出的体系电荷。风险点在于：该 JSON 是磁盘产物，若拓扑被重建而 JSON 未同步刷新，规划会读到旧值；当前未看到显式的“state 指纹 → JSON”绑定。

## 15. cache key 是否包含 ligand chemical state？

**包含，但代价是旧键失效、且生产不传值。**

`_ligand_parameter_cache_key`（`topology.py:39-73`）在 schema_version=3 加入
`"chemical_state": selected_state.fingerprint() if selected_state is not None else None`。

由于生产路径总传 None，实际缓存键对该字段恒为 null，因此**生产环境下缓存键仍不区分化学状态**。

## 16. resume 是否可能复用旧 charge 对应的 topology？

可能。`workflow/md_restart.py:594` 明确说明 solvate/genion 会在 topology 之后改写 `topol.top`，
续跑逻辑依赖已有拓扑产物。当前没有看到以 chemical-state 指纹为条件的自动失效判断，
因此改变化学状态后从中断点续跑存在复用旧拓扑的风险。

（对应 V4 第 41-43 节；尚未实现。）

## 17. error diagnostics 为什么会把 ordinary ligand parity error 映射成 Fe/MCPB 建议？

已用真实错误文本实测复现（`workflow/diagnostics.py`）：

```text
输入：ConfigurationError: ELECTRON_MULTIPLICITY_PARITY_MISMATCH: MOL2 contains 127 electrons
      at charge -1; multiplicity 1 is incompatible. Select a valid molecular state before ACPYPE.
输出：QM 电荷或自旋多重度与已确认化学状态冲突
      建议：逐个核对 Fe 氧化态、轴向配体质子化、QM 区总电荷和多重度；...
```

根因：`_RULES`（`diagnostics.py:37-190`）里该条规则是
`r"charge[/ ]multiplicity|电荷.*多重度|multiplicity.*charge"`。
普通配体的 traceback 里同时出现 `charge`、`multiplicity` 与 `_validate_mol2_electronic_parity(...)` 调用行，
字符串层面命中了这条**本意属于 QM/MCPB 上下文**的规则；规则没有要求 P450/MCPB/QM 上下文，也没有更靠前的普通配体规则来抢占匹配。

同一轮实测还发现三个缺口：

```text
OPEN_SHELL_REQUIRES_EXPERT_REVIEW                     → 无规则，落到通用兜底
STATE_CONTINUITY_FAIL                                 → 无规则，落到通用兜底
POST_NORMALIZATION_CHEMICAL_STATE_MISMATCH            → 无规则，落到通用兜底
Ligand charge ... does not match configured charge    → 无规则，落到通用兜底
```

## 附：本审计确认的其它事实

- `environment-python.yml`、`environment-python-win.yml`、`requirements.txt` 均**不含 RDKit**。
- 本机开发环境原先也没有 RDKit；本轮为真实验证已安装 `rdkit 2026.3.6`（cp314 wheel），但**环境定义文件尚未更新**，因此当前状态不满足 V4 第 52-56 节。
- 本机存在 Open Babel 命令行：`C:\Program Files\OpenBabel-3.1.1\obabel.exe`。
- 本机原生环境没有 `acpype` / `antechamber`（符合预期：走 WSL2 或导入路线）。
- `_validate_mol2_electronic_parity`（`ligand.py:36`）同时承担“数学奇偶校验”和“开壳层拦截”，
  对应 V4 第 28 节要求拆分职责的要求，当前**尚未拆分**。

## 当前状态判定

```text
LIGAND_CHEMICAL_STATE_CHAIN_BROKEN
```

理由（与 V4 第 93 节定义一致）：

- 解析状态在生产路径不存在（第 8 问）。
- 实际 ACPYPE 命令不由状态驱动（第 9、10 问）。
- 生产缓存键不区分化学状态（第 15 问）。
- resume 未按状态指纹失效（第 16 问）。
- 普通配体诊断错误建议 MCPB（第 17 问）。
