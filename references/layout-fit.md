# 制页前筛选本地版式

三项工期可放在样张 09 的同一条基线上。再加一项，工具会列出第四项的 `block_id`，由主控决定改表还是重新分组。

## 单页请求

在目标项目内准备一份 UTF-8 的 `layout_request.json`。下例只描述一页的阅读任务和原文，不改动大纲、设计规格或批准记录。

```json
{
  "canvas": {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
  "reading_task": "compare",
  "relation": "same_dimension",
  "blocks": [
    {"block_id": "east", "content": {"dimension": "工期", "text": "东区 14 天"}},
    {"block_id": "west", "content": {"dimension": "工期", "text": "西区 18 天"}},
    {"block_id": "north", "content": {"dimension": "工期", "text": "北区 23 天"}}
  ]
}
```

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\layout_fit.py "decks\<slug>\layout_request.json" --template "谢拉格风" --json
```

省略 `--json` 可逐条阅读结果。省略 `--template` 时自动发现已登记容量的模板，`--templates-root` 可切换本地库。块按输入顺序逐个对应槽位，`block_id` 在页内唯一。把所有说明、论据和限定词逐字写入 `content.text`，用 `\n` 保留明确的换行。

| 样张 | reading_task | relation | 每块需提供的信息和淘汰条件 |
| --- | --- | --- | --- |
| 05 | `locate_events` | `chronological` | 四个事件各带 `content.date`，写为 `"2007"` 或 `"2007-10-24"`。缺日期或先后颠倒均淘汰。 |
| 09 | `compare` | `same_dimension` | 三项的 `content.dimension` 一致。把第三项换成“成本”就不能沿工期基线比较。 |
| 18 | `identify_labels` | `independent` | 四个可单独读懂的短标签，每个只容一行。加两行论证会报 `overflow_lines = 2`。 |
| 21 | `explore_aspects` | `shared_center` | 五个方面的 `content.center` 一致。按顺序执行的五步操作须写 `relation = directed`，不能套用发散布局。 |

## 读结果

- `candidates` 给出结构合适的模板目录、版式标识、`template_layout_ref` 和“槽位 → 内容块”的 `assignments`。省略 `typography` 只查关系、固定槽位数和显式换行。加入该字段会按下文的字体设置实测。工具不替主控定版。
- `rejected` 逐案记录首个淘汰原因、`code` 和 `conflict_blocks`。先查任务及关系，再查槽位，最后核对块内信息。同一固定版式缺项也会留下空槽，不能自行补造内容。
- `status = reflow` 表示已有容量表却找不到合适方案。可先调整列宽、表头或分组，保留原有条件。拆页须回门 1。
- `status = manual` 表示转人工匹配。无库返回 `NO_LIBRARY`，有库但没有容量表时通过原有元素检索返回 `LEGACY_LIBRARY` 和 `elements`，无索引也能从 `elements/*.svg` 检索。两种回退都保留两道批准门和真实宿主验收。
- 上述结果的退出码均为 0。明确指定的品牌不存在、模板引用失效、画布不符或输入无效时退出码为 1，JSON 的 `error` 给出原因，不返回候选。

## 用同一份四阶段文案试排三案

下面的命令直接生成三张 1280 × 720 试排图和三份逐槽清单。无需先做 PPTX，也无需安装本地模板。给不同试排轮次指定不同目录可以保留每次的图和清单。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\layout_fit.py --trials "decks\<slug>\.tmp\proof-28" --json
```

四个阶段依次为“识别请求，只读用户输入”“拟定步骤，尚未执行”“首次调用外部工具，仍须人工授权”“汇总执行结果，保留操作记录”。使用 Microsoft YaHei 正体、28 px、40 px 行距时，第三阶段在三案中的实测结果如下。

| 输出文件名（各有 .png 和 .json） | 可用宽度 | 需用行数 / 上限 | 读图要点 |
| --- | ---: | ---: | --- |
| `axis` 单轴 | 252 px | 2 / 2 | “首次调用外部工具，”刚好占满首行。 |
| `columns` 四栏 | 208 px | 3 / 2 | 槽宽 240 px，左右各扣 16 px。“仍须人工授权”超出一行，红字保留在原位。 |
| `stage_table` 阶段表 | 893 px | 1 / 1 | 操作和限制留在同一行。 |

把以下内容保存为 `style.json`，在命令中将该文件路径放在 `--trials` 前，可用固定文案复测粗体。也可传完整单页请求，填写四个块并在顶层加入同样的 `typography` 字段。用本地版式时沿用上面的 `--template` 命令，返回对应槽位的测量值。`--trials` 的三案独立于本地样张，不能与 `--template` 同用。

```json
{"typography": {"family": "Microsoft YaHei", "size_px": 28, "weight": 700, "line_height_px": 40}}
```

字体用 Windows 已安装的名称，正体为 400，粗体为 700。默认行距按字号的 1.4 倍向上取整。找不到对应字重或缺少实际字符时，`pending_review` 列出待核项，未测行数为 `null`，该轮不生成代用字体的图。实测按当前字体的字形宽度与边界框计算。中文词组可用 `content.keep_together` 声明，例如 `["首次调用", "外部工具", "仍须人工授权"]`。名单以外的汉字可逐字换行，英文单词作为整体测量。

逐案检查 `conflict_blocks` 和 `overflow_lines`，再看 `slots[]` 中的原文、实用宽度、所需行数、上限和 `issues`。`lines[]` 逐行记录宽度、基线、字形边框和碰到的槽位。日期有单独矩形时，测量值放在 `slots[].date`。

| 标记 | 如何核对 |
| --- | --- |
| `WORD_BREAK`、`WIDTH_OVERFLOW` | 检查 `broken_words` 中的保护词是否已被断开，或长词是否比槽位更宽。 |
| `LINE_OVERFLOW`、`BASELINE` | 检查额外行数、上下越界和相邻文字行的重叠。 |
| `RESERVED`、`NODE_COLLISION`、`DATE_COLLISION` | 检查字形边框压到的保留区、`collides_with` 所列相邻节点，或同一节点的日期和正文是否相叠。 |

没有合适方案时返回 `reflow`。先尝试拓宽第三栏或用表头吸收共用词，保留“仍须人工授权”的正文位置。试排图供主控选版，正式样页和全稿仍须真实宿主渲染及独立审查。

## 维护容量表

首批只登记 [谢拉格风](../templates/谢拉格风/layout_capacity.json) 的 05、09、18、21。仓库只收录手工数据，本机仍须导入对应模板。目录仅含容量表时可直接执行原有 `template_onboard.py` 导入命令。首次导入和 `--force` 重导都会在临时目录校验并保留原表。若新模板缺第 21 页，替换会中止，旧库不变。更换同尺寸、同页数的模板仍须人工复核槽位。

容量表内 `canvas` 与品牌和请求的像素画布相同。每个 `layouts[]` 条目的 `template_layout_ref` 指向当前品牌的 `layouts/*.svg`，候选筛选前检查所有引用及 SVG 的 `viewBox`。在 Python 中可先调用 `template_onboard.load_layout_catalog(templates_root, template)`，再将其返回值传入 `layout_fit.rank_layouts(slide, catalog, canvas)`。

矩形统一为画布像素 `[x, y, width, height]`。主视觉 `main_visual` 标出构图主体，`reserved` 列出标题、连接线或图示的保留区。每个槽位以 `slot_id` 标识，`rect` 扣除 `padding` 的上、右、下、左内边距后得到可用区，`baseline` 为首行基线在画布上的绝对 y，`max_lines` 是结构行数上限。05 另有 `date_rect` 和 `date_baseline`。09 的三个正文框从左到右分别容纳 2、4、4 行，共用 y = 553.82 px 的正文基线。
