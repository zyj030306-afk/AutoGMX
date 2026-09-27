# 2026-09-27 仓库与文档更新

## 范围

- 将 178 份已跟踪的版本变更、发布、测试、科学审计和专项修复说明集中到 `docs/updates/`。原 `docs/releases/`、`docs/reports/`、`docs/superpowers/sdd/` 的说明文件也已迁入；通用指南、设计规格、实施计划和真实 GROMACS 人工验证清单保留原位。
- 修正相对链接，并把版本一致性检查、Windows/Linux/源码归档构建及相关测试中的发布记录路径改为 `docs/updates/v<version>.md`。软件版本仍为 `0.6.23`；本次不修改 Analysis 数值实现。
- 后续补齐根目录 README 的 0.6.14–0.6.23 逐版记录，并将本目录索引改为当前版本单列、历史版本从新到旧排列。摘要均链接原始发布记录，不改写各版验收边界。
- GitHub 私有仓库为 `zyj030306-afk/AutoGMX`，工作分支为 `autogmx-v0623-analysis-v12`。本机 Git 使用已经启用的 Windows 代理与凭据管理器中的 `zyj030306-afk` 账号；仓库本地 `.git/config` 保存代理地址和账号名，不保存访问令牌，也不随提交同步到其他机器。

## 验证边界

迁移前 v0.6.23 V12 源码验收的完整测试为 **3,799 passed、33 skipped、0 failed**，当时的源码 ZIP、Linux TAR.GZ 与 SHA-256 校验均通过。此次文档整理后，`packaging/versioning.py check` 通过；版本、Linux 发行和源码归档定向测试为 **58 passed、2 skipped**，打包清单测试为 **5 passed**，Windows payload 文档来源静态检查通过。306 个 Markdown 文件中的 74 个相对链接已检查，**0 个失效**。这些检查不是重新运行完整科学回归，也不是新的真实 GROMACS 验证。

更广的历史发行测试在 Windows payload 整树复制及完整 Windows/Linux 成对打包阶段耗时过长，未取得整轮完成结果；此处不将已输出的部分用例计入通过总数。文档整理后的完整成对发行包仍需单独构建和验收。

`SCIENTIFIC_RUNTIME_VALIDATION_GATE` 仍为 **USER_VALIDATION_REQUIRED / NOT RUN**。如需确认实际 MD 与 Analysis 运行，应按 [真实 GROMACS 验证清单](../../REAL_GROMACS_VALIDATION_CHECKLIST.md) 在具备 GROMACS 的环境中完成。

根目录的 `source-manifest.json` 保留为文档迁移前已验收源码包的历史清单；新归档应由构建脚本重新生成自己的清单和文件数，不能把历史清单当作当前工作树索引。

版本记录补齐后，再次执行 `packaging/versioning.py check`、README 本地 Markdown 链接检查和 `git diff --check`，均通过；未重新运行完整测试或真实 GROMACS 验证。
