# 02: 打通本地资料确定性解析与可选联网调研落盘

**What to build:** 实现阶段 1 的资料吸收能力，将用户丢入的 PDF、DOCX、Markdown、纯文本或网页链接统一转换为带唯一来源编号（`S01`、`S02`）的 `01_sources/*.md` 与 `manifest.json`，并约定无本地资料时通过 Harness 原生搜索或可选 Search MCP 槽位补齐素材的落盘规范。

**Blocked by:** 01: 初始化本地仓库骨架并裁剪封装 ppt-master 核心底座

**Status:** done

- [x] 运行本地解析 CLI 可将至少 PDF、DOCX、Markdown 三类本地文件转为 UTF-8 Markdown，并自动生成 `01_sources/manifest.json` 记录编号、源文件名与提取时间。
- [x] 对重复运行同一目录保持幂等（相同源内容不产生重复编号或损坏索引）。
- [x] 针对纯主题输入，文档与 CLI 明确定义外部调研结果的落盘格式（必须带来源 URL 与编号 `SNN`），且不强依赖任何单一 Search MCP。
- [x] 配套自动化测试覆盖合法多格式输入与损坏/空文件的明确错误提示。

## Implementation Notes

- `scripts/ingest.py`：确定性阶段 1 资料摄取 CLI 与可导入模块，支持本地 `.pdf`/`.docx`/`.md`/`.txt`/`.html`/`.htm` 文件与目录、可重复 `--url`，输出带 YAML frontmatter（`source_id`、`source_type`、`original_ref`、`ingested_at`、`sha256` 等）的 `S01_<slug>.md` 与原子写入的 `manifest.json`；支持 `register-research` 子命令（及 `--register-research` 别名 / 主模式 `--research-note --source-url`）登记 Harness 调研笔记，按 `sha256` 与规范化 `original_ref` 保证幂等与编号稳定递增。
- `references/source-research-contract.md`：Harness 无关的纯主题调研落盘契约（`SNN` 编号、来源 URL、访问时间戳、引用规则与可选 Search MCP 槽位）。
- `tests/test_ingest.py`：17 项行为测试（真实多页 PDF、DOCX、MD、TXT、HTML、本地 HTTP URL、调研登记、幂等/增量编号、空文件与损坏 PDF/DOCX 等错误不破坏 `manifest.json`），可通过 `.\.venv\Scripts\python.exe -m pytest -v tests/test_ingest.py` 复现。
