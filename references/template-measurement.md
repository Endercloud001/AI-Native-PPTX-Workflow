# 1.3的获批原页试排

先在[门 1](duties-gate1.md)确认结构职责和原页校准。将 Spec 的
`duty_refs` 指向该职责，每个正文块用唯一的 `block_id`，正文写入 `content.text`。
目录正文块按批准的 `key_points` 顺序逐项放入，页标题用 `action_title` 单独测量。选版后按[目录和章节页骨架](template-skeleton.md)核对分隔线和左框中轴。

```powershell
$deck = "decks\demo"
$report = "$deck\04_slides\measurements\toc-fit.json"
.\.venv\Scripts\python.exe scripts\layout_fit.py measure $deck --slide 2 --output $report --json
```

命令从原项目重读门 1 回执、原页、校准、画布、主题和媒体。未通过门 1、原件变化、画布错误或目录文案不符时退出 1。无参数时标题和正文分别使用主题中的首选标题字体与正文字体，
默认 32 和 44 px，字重均为 400。需要指定实际字号或替代字体时，在上条命令后加
`--style "$deck\type.json"`。以下示例明确记录了字体替代的依据。

```json
{
  "title": {"size_px": 32, "weight": 400},
  "body": {"family": "Microsoft YaHei", "size_px": 44, "weight": 400},
  "substitution_reason": "委托方已指定该字体用于投影版"
}
```

按安装字体文件的本地化名称表解析中英文别名，按文件内实际字重选择字面。
无法定位指定字体或字重时不会自动替换。报告记录字体文件摘要、字面索引和测量结果。
退出 0 表示试排命令跑完。只有 `status=candidates` 下无冲突的实测结果可选。

| 诊断 | 如何定位 |
|---|---|
| `SLOT_UNFILLED`、`SLOT_OVERFLOW` | 查正文块数量，额外块列在 `conflict_blocks`，标题不能当作第五章。 |
| `MISSING_FONT`、`FONT_UNRESOLVED` | 前者未安装，后者已登记但文件或别名无法解析。 |
| `FONT_WEIGHT`、`FONT_SUBSTITUTION` | 查看可用字重或补齐明确的替代依据。 |
| `MISSING_GLYPH` | 查缺字块与 Unicode 码位。 |
| `TYPESET` | 查 `title_slot` 和正文各槽的 `lines`、`issues`、`overflow_lines`。 |

```powershell
.\.venv\Scripts\python.exe scripts\layout_decision.py $deck --slide 2 --select 15 --report $report --reason "四个章名均能单行落版" --json
.\.venv\Scripts\python.exe scripts\layout_decision.py $deck --slide 2 --handoff --json
```

选择前重新测量，再按报告摘要存档到 `04_slides/measurements`。交接和正式规格核对会重读报告并按当前输入复测。
如遇 `STALE_LAYOUT`，先核对当前批准内容，再重新测量和选择。旧的纯结构报告无法转作实测依据。
未经校准的人工改编仍须在大纲记录原页及理由，另做实图核对。

自制样本用 310 px 的单行正文槽，左右各留 9.6 px。Microsoft YaHei 400、
44 px 下，「释放的氧气究竟来自哪一种反应物」实际需要 3 行，首槽多 2 行。
其余环境读取实际测量值。用 `tests/test_v6_template_measure.py` 复跑。
