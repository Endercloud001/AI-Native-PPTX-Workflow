---
source_id: S01
source_type: markdown
original_ref: 'C:\Users\Endercloud\AppData\Roaming\orca\agy-sessions\e0b2a7bf03526056179be594f9c44ec8\brain\7bb7f300-b71e-4748-b1f1-fdef72458ad8\scratch\e2e_inputs\architecture_notes.md'
title: architecture_notes
ingested_at: 2026-12-21T11:25:33Z
sha256: 36309a609c2402da0934313020cd0fb3865c1b8f86a3350618c3e1c7fe748835
char_count: 378
---

# AI Native PPTX 本地工作流设计要点

## 核心目标
- 在 Windows 本地实现 Harness 无关的端到端 PPTX 制作链路，兼容 Codex、Antigravity 与 DeepSeek Harness。
- 最终交付物必须是真正的原生可编辑 DrawingML PPTX，包含可改字文本框与可编辑矢量图表。
- 通过两道人工门禁（门禁 1 锁大纲、门禁 2 锁标杆样页）与真机视觉巡检消除方向跑偏和版式溢出。

## 工程底座
- 裁剪 hugohe3/ppt-master（MIT）保留原生 SVG 转 DrawingML 与模板拆解核心，移除 edge-tts 等冗余模块。
- 使用 JSON Schema Draft 2020-12 严守阶段边界，每页独立 SVG 适配 Orca 多 worktree 并行写入。
