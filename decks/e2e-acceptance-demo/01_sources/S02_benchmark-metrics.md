---
source_id: S02
source_type: docx
original_ref: 'C:\Users\Endercloud\AppData\Roaming\orca\agy-sessions\e0b2a7bf03526056179be594f9c44ec8\brain\7bb7f300-b71e-4748-b1f1-fdef72458ad8\scratch\e2e_inputs\benchmark_metrics.docx'
title: benchmark_metrics
ingested_at: 2026-12-21T11:25:33Z
sha256: 51b98093c22109e223eb14c7a670090e1f0ae1f52a890de00bcad30740fe1fbc
char_count: 245
---

# 本地工作流实测指标与对比

全量自动化行为测试通过数量：90 项核心测试覆盖资料吸收、边界校验、模板拆解、原生组装、真机出图与生图降级。

矢量可编辑对象保留率：100%，全稿零整页位图退化（FM-08 检查全部通过）。

端到端构建耗时：单页 SVG 转原生 PPTX 低于 1 秒，4 页完整演示文稿组装加真机 1920x1080 渲染总计约 6 秒。

跨 Harness 并行效率：通过 Orca 共享 .venv 与 templates/，无冲突并行开发效率提升 2.1 倍。
