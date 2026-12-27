# 搬家后沿用来源编号

整份项目搬家后，先在新目录重跑一次摄取。只把 `00_raw` 目录交给 Python 枚举，文件名里的中文弯引号不会进入 PowerShell 命令行。

```powershell
$project = 'decks\季度 进度汇报'
.\.venv\Scripts\python.exe scripts\ingest.py "$project\00_raw" --deck "$project"
```

若原件是 `00_raw/北区/数据 ‘最终’.md`，`01_sources/manifest.json` 中的 `original_ref` 和对应 Markdown 文件头都应保留这条项目相对路径。摄取时会从已有大纲或设计规格读取 `project_slug`。两者都还没声明标识时，脚本不会拿目录名填充它。项目外文件保留绝对路径，网页与研究笔记沿用来源 URL。

| 再次摄取的输入 | 如何核对结果 |
| --- | --- |
| 移动整个已使用相对路径的项目 | 原编号、文件名和 Markdown 字节保持不变。 |
| 旧清单记录了绝对路径 | 仅在旧项目 `00_raw` 下的完整相对位置与原始字节 SHA-256 同时匹配时迁移。只改文件头的路径，保留正文批注。暂缺原件时保留旧位置，待下次核对。 |
| 原位修改 S01 | `updated` 列出 S01 和新摘要，`warnings` 返回 `SOURCE_REVIEW_REQUIRED`。复核引用此编号的锚点、必留数字和限定条件。 |
| 增加相同内容的副本 | `skipped` 指向已有编号。即使副本比原件先被枚举，也按本批改版后的摘要去重。 |
| 两个已有编号的文件变得相同 | 两条引用都保留。之后再加入独立来源，按已有最大编号顺延。 |

若旧项目搬家时原件也已改版，脚本会在写入前报出编号、路径和 `sha256 mismatch`。保留改版文件，先用迁移前的原件核对位置，再在同一路径摄取新版。仅改文件头也会改变 Markdown 摘要，已展示过的引用须重新走门 1。详见[来源与批准记录](source-research-contract.md#7-gate-1-source-comparison)。
