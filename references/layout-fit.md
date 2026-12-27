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

- `candidates` 给出结构合适的模板目录、版式标识、`template_layout_ref` 和“槽位 → 内容块”的 `assignments`。只检查声明的关系、固定槽位数和显式换行。长句自动折行、字体缺失和相邻节点遮挡仍需后续实测。工具不替主控定版。
- `rejected` 逐案记录首个淘汰原因、`code` 和 `conflict_blocks`。先查任务及关系，再查槽位，最后核对块内信息。同一固定版式缺项也会留下空槽，不能自行补造内容。
- `status = reflow` 表示已有容量表却找不到合适方案。可先调整列宽、表头或分组，保留原有条件。拆页须回门 1。
- `status = manual` 表示转人工匹配。无库返回 `NO_LIBRARY`，有库但没有容量表时通过原有元素检索返回 `LEGACY_LIBRARY` 和 `elements`，无索引也能从 `elements/*.svg` 检索。两种回退都保留两道批准门和真实宿主验收。
- 上述结果的退出码均为 0。明确指定的品牌不存在、模板引用失效、画布不符或输入无效时退出码为 1，JSON 的 `error` 给出原因，不返回候选。

## 维护容量表

首批只登记 [谢拉格风](../templates/谢拉格风/layout_capacity.json) 的 05、09、18、21。仓库只收录手工数据，本机仍须导入对应模板。目录仅含容量表时可直接执行原有 `template_onboard.py` 导入命令。首次导入和 `--force` 重导都会在临时目录校验并保留原表。若新模板缺第 21 页，替换会中止，旧库不变。更换同尺寸、同页数的模板仍须人工复核槽位。

容量表内 `canvas` 与品牌和请求的像素画布相同。每个 `layouts[]` 条目的 `template_layout_ref` 指向当前品牌的 `layouts/*.svg`，候选筛选前检查所有引用及 SVG 的 `viewBox`。在 Python 中可先调用 `template_onboard.load_layout_catalog(templates_root, template)`，再将其返回值传入 `layout_fit.rank_layouts(slide, catalog, canvas)`。

矩形统一为画布像素 `[x, y, width, height]`。主视觉 `main_visual` 标出构图主体，`reserved` 列出标题、连接线或图示的保留区。每个槽位以 `slot_id` 标识，`rect` 扣除 `padding` 的上、右、下、左内边距后得到可用区，`baseline` 为首行基线在画布上的绝对 y，`max_lines` 是结构行数上限。05 另有 `date_rect` 和 `date_baseline`。09 的三个正文框从左到右分别容纳 2、4、4 行，共用 y = 553.82 px 的正文基线。
