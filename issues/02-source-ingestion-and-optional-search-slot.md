# 02: 打通本地资料确定性解析与可选联网调研落盘

**What to build:** 实现阶段 1 的资料吸收能力，将用户丢入的 PDF、DOCX、Markdown、纯文本或网页链接统一转换为带唯一来源编号（`S01`、`S02`）的 `01_sources/*.md` 与 `manifest.json`，并约定无本地资料时通过 Harness 原生搜索或可选 Search MCP 槽位补齐素材的落盘规范。

**Blocked by:** 01: 初始化本地仓库骨架并裁剪封装 ppt-master 核心底座

**Status:** ready-for-agent

- [ ] 运行本地解析 CLI 可将至少 PDF、DOCX、Markdown 三类本地文件转为 UTF-8 Markdown，并自动生成 `01_sources/manifest.json` 记录编号、源文件名与提取时间。
- [ ] 对重复运行同一目录保持幂等（相同源内容不产生重复编号或损坏索引）。
- [ ] 针对纯主题输入，文档与 CLI 明确定义外部调研结果的落盘格式（必须带来源 URL 与编号 `SNN`），且不强依赖任何单一 Search MCP。
- [ ] 配套自动化测试覆盖合法多格式输入与损坏/空文件的明确错误提示。
