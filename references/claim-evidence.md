# 从必留子断言追到原生文字

第 7 页的“仍须人工授权”即使被标成 `source`，也要按正文检查。把 12 px 的这句话转换成 9 pt 后，构建会指出原页、内容块、子断言、来源、原生对象和文字段落。旁边真正的出处 `[S02]` 可以保留 9 pt。

## 把门 1 的原文交给制页者

门 1 逐页批准 `required_claims[]`。将每一项原样放入同一原页、唯一一个 `blocks[].evidence[]`，保留来源编号和能在来源中唯一定位的原文摘录。每个承载证据的 `block_id` 在该页只能出现一次。主张、数字、单位和时间范围同时写入该块的 `content`。讲者备注和证据元数据不能代替正文。

以下为 `03_spec.json` 的一个内容块。

```json
{
  "block_id": "permission",
  "kind": "text_card",
  "content": {"text": "首次调用外部工具，仍须人工授权"},
  "evidence": [{
    "claim_id": "K02",
    "source_id": "S02",
    "locator": "首次调用外部工具，仍须人工授权",
    "statement": "首次调用外部工具",
    "numbers": [],
    "unit": "",
    "time_range": "",
    "limitations": ["仍须人工授权"]
  }]
}
```

在对应原页的 SVG 中标明该块。组上的标记可由子元素继承，单独的 `id` 不能代替 `data-block-id`。

```xml
<g data-block-id="permission" font-size="16">
  <text x="80" y="100">首次调用外部工具</text>
  <text x="80" y="145" data-text-role="required_qualifier">仍须人工授权</text>
  <text x="80" y="200" data-text-role="source" font-size="12">[S02]</text>
</g>
```

## 分类与必显条件

1.3 可在上述主张中增加以下字段。门 1 前写入大纲，批准后连同原有字段一起复制到规格。只在规格中追加或改写会被拒绝。

```json
{
  "category_tags": ["权限管理"],
  "visible_conditions": ["仍须人工授权"],
  "condition_scope": "section_once"
}
```

`category_tags` 供归类，不能用来证明某句已上屏。`limitations` 仍保留原始限制。提供 `visible_conditions` 时按这份非空清单核对可见文字，省略时沿用 `limitations`。不要把会改变结论的限定词降为标签。若条件也列在该页的 [`must_show`](duties-gate1.md)，仍须按该页的标题或要点原文展示。

| `condition_scope` | 本轮如何证明观众能看到条件 |
| --- | --- |
| `slide`（默认） | 在主张所在页、同一内容块内展示。 |
| `section_once` | 在同一连续章节的一页完整展示。章节名变化或遇到 `section_divider` 即重新计章，同名章节也不能跨分隔页借用。 |
| `deck_once` | 在本稿任一页完整展示，只用于适用全稿的条件。 |

共享条件可分布在同一页的多个块，不能拆到几页拼齐。每个块要能通过 `data-block-id` 追到 SVG 与合格的原生文字。构建样稿或选页预览时，若选中了引用条件的主张，也要选中完整展示条件的页。例如第 7 页引用了第 3 页的范围说明，单独预览第 7 页可能报 `missing rendered conditions`。在已有批准允许的范围内一起构建第 3、7 页，核对 `claim_evidence.landings[].condition_objects`。变更获批主张或范围须重走门 1。

## 保存计数与报道口径

例如来源写“首周 336 / 3,016，通报 10.8%”。把原文中的 `336`、`3,016` 和 `10.8%` 作为字符串写进已批准的 `numbers`，并保存 `unit`、`time_range` 和 `limitations`。以下字段追加到同一条设计证据中，不能替换原先的八个字段。

```json
{
  "numerator": 336,
  "denominator": 3016,
  "reported_value": 10.8,
  "precision": 1,
  "computed_value": 11.1,
  "task": "首周完成率",
  "conflict_status": "unresolved"
}
```

百分数按画面上的数值登记，10.8% 对应 `10.8`。分子和分母成对提供，分母缺失就报告缺证，不填零。计数与通报百分比并存时须登记通报值、小数位数、任务与冲突状态。复算值可单独列出，不伪造来源摘录。此检查只追踪批准的主张、原始数字和口径，数值复算及图形是否误导仍需单独核验。

## 读构建报告

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\validate.py spec "decks\<slug>\03_spec.json" --outline "decks\<slug>\02_outline.json" --json
.\.venv\Scripts\python.exe -X utf8 scripts\build_pptx.py "decks\<slug>" --pilot --json
```

先通过门 1 的归档和摘要核验。设计校验覆盖全稿。若修改了来源或必留条件，重新展示大纲并取得批准。在样稿和 `--slides` 预览的 JSON 中按 `claim_evidence.landings[]` 查原页，不使用包内顺序推断页码。

| 结果 | 复核动作 |
| --- | --- |
| `planned` | 未纳入本轮构建，只核对全稿规格中的内容块。 |
| `mapped` | 已找到符合字号要求的原生文字，`objects[]` 给出 `shape_id`、`run_index`、`font_pt` 和原文。仍须在本轮 PNG 上检查遮挡、对比度和语义。 |
| `manual_review` | SVG 缺少明确标记、映射有歧义或字号不明。按同名数组逐项复核，不能用锚点总数代替。 |
| `errors` | 按原页和块修正缺字、错页、漏数或字号错误。只写在备注里的限制条件不会取得原生文字落点。 |


同一句“月末超出时取当月最后一天”可以同时满足要点、`must_show` 和必留主张。保留从 `claim_id` 经 `block_id` 到可见文字的对应关系即可，无需在页脚重复。制作说明写入 `author_notes`，`speaker_notes` 只放讲稿。
