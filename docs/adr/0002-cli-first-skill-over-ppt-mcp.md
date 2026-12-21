# 采用 Harness 无关的 SKILL.md + 本地 CLI，不自建 PowerPoint MCP

我们决定将全部工作流规则沉淀为本地 Git 仓库中的渐进式披露 `SKILL.md` 与确定性 Python CLI 脚本，仅对外部联网搜索保留可选 Search MCP 槽位，而不搭建本地 PowerPoint MCP Server。原因是本地文件解析、JSON 校验、SVG 转 PPTX 和渲染转图均属于确定性本地操作，走 CLI 比 MCP 逐页调工具更省 token、更易调试、无状态漂移，且能同时被 Codex、Antigravity 和 DeepSeek Harness 原生驱动。

## Considered Options

- **自建 PowerPoint MCP Server**：每次画框、改样式都要经过协议往返，上下文消耗大，且不同 Harness 的 MCP 配置与稳定性差异会放大维护成本。
- **绑定单一 Harness 插件体系**：会锁死在某一个工具内，无法把低成本文本任务交棒给 DeepSeek Harness 或在 Orca 中混用多模型。
