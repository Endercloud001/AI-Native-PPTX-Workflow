# 以 hugohe3/ppt-master 为 Native PPTX 主基线并裁剪封装

我们决定以 `hugohe3/ppt-master`（MIT）作为本地 PPT 工作流的核心渲染与模板底座，裁剪其配音等冗余模块，并嫁接严格 JSON 阶段契约与视觉巡检门禁，而不是从零自研或以 HTML-native 路线为主线。原因是当前核心诉求是产出 PowerPoint 可直接编辑的原生 `.pptx` 并灵活复用用户导入的模板元素，而 `ppt-master` 的纯 Python 管线、SVG 转原生 DrawingML 转换器以及 `/create-template` 元素拆解机制在 Windows 上依赖最轻、覆盖面最广。

## Considered Options

- **Akxan/ppt-agent-skill**：26 套现代风格与 JSON 契约很强，但强依赖 Node + Puppeteer（约 600MB Chrome）且不支持导入已有 `.pptx` 模板。因此仅借鉴其 JSON 契约和 8 类失败模式清单，不采用其重渲染栈。
- **Anthropic 官方 `pptx` skill (`PptxGenJS`)**：零转换损耗，但无内置设计系统与模板元素拆解能力，冷启动视觉上限低。
- **tristan-mcinnis/pptx-from-layouts-skill**：适合严格字节级锁定规范母版的机构模板，但无法处理缺乏规范占位符的普通精美 PPT 模板；保留为 Phase 2 可选旁路。

## Consequences

- MVP 阶段仅支持视觉与拓扑级保真的模板元素复用，不保证字节级保留源 `.pptx` 的底层母版 XML。
- 依赖栈收口在 Python 3.10+，显著降低 Windows 本地与 Orca 多 worktree 的环境维护成本。
