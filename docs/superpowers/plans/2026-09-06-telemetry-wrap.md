# 运行进度文字防截断实施计划

**Goal:** 让运行进度页长文本完整换行，日志独立滚动，停止按钮始终可达。

**Approved design:** 用户已同意自动换行方案；用户要求本机验证，不使用 UU、不干扰当前 MD。

**Architecture:** 原生 QLabel 换行 + QScrollArea + SetMinAndMaxSize 动态高度；操作按钮置于滚动区之外。保留双面板 splitter 及原 QSettings 保存，不增加定时器或定制布局信号。

**Tech Stack:** Python / PySide6 Qt Widgets / pytest offscreen。

## Tasks

- [x] 核对实际布局：QLabel 已换行，但 splitter 会压缩长状态卡片。
- [x] 复核失败测试：切至可见运行标签页才可采集有效几何数据。
- [x] 删除本次未完成的手动尺寸刷新尝试，采用原生布局限制。
- [x] 保持按钮固定、日志独立滚动；增加真实主题、窗口缩放、动态字体/文本测试。
- [x] 本机专项 12 passed；离屏截图已检查。
- [x] 完整回归与编译检查（1896 passed / 1 环境自检失败；该项短路径重测 1 passed，详见验证记录）。
- [ ] 构建独立 ui-wrap-20260906 发布包，校验清单、文件哈希，不覆盖旧版。

## Constraints

不修改模拟和分析逻辑、原始轨迹、检查点或运行参数；不操作 UU，不提交混有旧功能的整批工作树。
