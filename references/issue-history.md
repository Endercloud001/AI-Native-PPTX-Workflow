# 按原页追溯审查问题

第 7 页第一次复看发现装饰线穿过数字，重新渲染后新报告的 `p0_count` 可能为 0。主控仍须核对上一轮的原页、问题编号和处置理由。旧问题不会随 `05_qa` 一起清掉。

## 主控提交

按本轮审查包完成独审和主控复看，把问题标识列入相应原页的 `pages[].issues`。例如，第 7 页包含 `["Q7"]`。把下面的记录放入同一审查文件的 `dispositions` 数组。

```json
{
  "issue_id": "Q7",
  "slide_number": 7,
  "code": "FM-06",
  "severity": "P1",
  "description": "右侧装饰线与表头相接",
  "action": "retain",
  "evidence": "原页右上可见六行与表头对齐，分隔线在文字下方。",
  "reason": "六行数据共用表头，保留分隔线有助于逐行对读。",
  "recheck": "已打开原第 7 页，确认分隔线止于表头下沿，未压到第三行数字。"
}
```

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\render_qa.py "decks\<slug>" --record-review --render-id "<本轮 render_id>" --review-file "decks\<slug>\review.json" --json
```

提交者须为本轮绑定的 `coordinator`，`inspected_pages` 须包含处置涉及的原页码。`reason` 记录判断依据，`recheck` 记录在本轮图上复看到了什么。可另附 `location`、`evidence`、`fix`。同一问题沿用原来的 `issue_id`、原页和 FM 编号。不同位置出现相同描述时分别编号。

| action | 计数与后续处理 |
| --- | --- |
| `open` | 新发现或仍待处理。计入本轮对应级别，等待下一次明确处置。 |
| `retain` | 仅用于有理由保留的 P1，仍计入本轮 P1。V6 须匹配本轮独审原话，填写 evidence 和 reason。下一轮复看须重新说明。 |
| `escalate` | 提升至 P0，阻断交付。不能借用原来的 P1 记录把级别改回去。 |
| `resolve` | 复看后结清已登记的问题。本轮不再计数，原记录继续保留。V6 各级问题都需重建、重新渲染和[独审复验](critic-dispatch.md)，保留原级别。 |

FM-01、FM-02、FM-03、FM-04 和 FM-08 固定为 P0。FM-05、FM-06、FM-07 默认 P1，可提到 P0。每次提交覆盖本轮各原页的未决项，漏交、空理由、错批次或重复标识指向不同问题都会拒绝整批。原样重试不新增历史记录。已登记的样稿和正式包使用绑定的审查文件，不能通过 `--clear-slide` 消掉争议。

## 查阅记录

`06_output/review/issue_history.json` 中的 `events` 按提交顺序保存处置、复看人、时间、原页、构建和渲染标识以及页面 PNG 摘要。`unresolved` 按问题标识保留最新未结项。`retain` 的 P1 仍可追溯。核对同一原页时，对照 `05_qa/qa_report.json` 的 `pages[].issues`，该列表只计本轮。

同目录的 `issue_history_head.json` 保存最近一次历史记录的摘要。只换回旧历史文件、删掉其中一份或手改未决项都会触发历史核对失败。恢复时要找回同一次提交的两份文件。

`scripts.issue_history.record_dispositions(deck, report, review)` 返回以原页整数为键的本轮问题列表。`unresolved_blockers(deck, report)` 列出未复看的历史问题、未结 P0、缺少保留决定的 P1 以及报告与历史不一致的页。未入样的页保留历史，待全稿覆盖该页时复看。问题历史检查不单独授予展示或签收资格。
