# 独立分析动画 XDR 读取失败恢复设计

## 背景

独立分析的数值任务已完成时，`trajectory_animation` 读取处理后的 XTC 可能抛出 `XDR read error = notfound`。动画是可选后处理，不应让已经完成的 RMSD、RMSF、SASA、PCA、聚类和其他结果无法绘图或生成报告。

## 目标

1. 在动画读取和逐帧渲染失败时保留明确、可复现的诊断。
2. 不删除、覆盖或静默修补原始/处理后的轨迹。
3. 跳过不可用动画后继续绘图、CSV 导出和报告生成。
4. 完整可读的轨迹仍保持现有 MP4 和预览输出。

## 方案

- `analysis/animation.py` 将轨迹打开和关键帧读取包在有限的 XDR/IO 异常边界内；读取失败转换为结构化 `AnimationUnavailable` 异常，包含输入路径、阶段和原始错误。
- `analysis/standalone.py` 捕获该异常，只记录动画 warning，写入 `trajectory_animation.json` 的 `status=unavailable`、`stage` 和 `error`，然后继续已有绘图/报告流程。
- 带有 `status=unavailable` 的分析摘要不作为完整缓存命中，后续运行可以重试动画；成功动画仍可按原指纹复用。
- 不删除坏轨迹，不丢弃坏帧生成“看似完整”的动画。用户可据诊断重新生成 processed XTC 或取消动画选项重跑。
- 兼容既有成功结果：成功时返回结构和输出字段不变；失败时 `animation` 只返回不可用诊断，不包含 MP4/预览，报告不添加动画图。

## 错误边界

- 捕获 `OSError`、`EOFError`、`ValueError` 以及 MDAnalysis/XDR 读取异常的运行时异常文本；不捕获取消异常或 `KeyboardInterrupt`。
- 只把发生在动画输入打开、帧采样/渲染和编码前读取阶段的错误标为动画不可用。FFmpeg 配置错误仍作为环境错误返回，避免掩盖安装问题。

## 验证

- 模拟 Universe 在首帧/末帧读取时抛出 XDR 错误，确认独立分析返回完成状态并写入诊断。
- 模拟完整可读 Universe，确认 MP4/预览行为不变。
- 运行既有 standalone、animation 和报告测试。
