# 逐页核对模板声明

第 7 页手工复制了模板图片，图框却右移了画布宽度的 10%。这页可以确认复用了图片，仍要解释缺失的模板标记，并复核图框位置。三项结论分别记录。

## 运行

在仓库根目录运行。命令只读取目标项目的 `03_spec.json`、`04_slides/` 下指定的 SVG 和图片，以及 `theme.template_dir` 指向的本地模板。可用 `--templates-root` 指定模板库。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\template_audit.py "decks\<slug>" --json
```

适用于 `theme.source_type=user_template`。退出码 0 表示诊断已完成，缺标记与布局偏差留给主控逐项复核。缺少模板、引用文件损坏或缺失、路径越界、登记与槽位映射冲突时退出 1。命令不下载图片，不重建索引，也不修改审批或签收记录。

## 读结果

- **同页标记**。每个 `slides[].element_refs[]` 计一项。按 [extract-element](svg-authoring-guide.md) 写入的 `data-template-ref="<模板目录名>/<元素文件名去扩展名>"` 精确匹配。每个标记只抵扣本页的一项声明。重复声明、同名异品牌、其他页的标记都要分别核实。`declared_count` 为总项数，`marked_count` 为同页命中数。合成回归中，18 页的 49 项声明有 18 项命中，`missing_markers` 逐项列出其余 31 项的原页码、元素路径、JSON 位置和预期标记。
- **素材复用**。`pages[].image_sha256` 列出本页实际引用的图片摘要。每个 `declarations[]` 条目中的 `matching_image_sha256` 是该页与声明元素共有的图片摘要。只要有一张同图，`asset_reused` 就为真。改名复制和内嵌 Base64 均按原始字节比较。同名换图、目录里闲置的副本、隐藏的图片、过期索引中的摘要都不能充当证据。直接读取声明指向的元素，旧库无需 `elements_index.json`。
- **版式匹配**。`pages[].layout.matches` 依据 `template_layout_ref`、`layout_decision.layout_id`、`assignments` 和 [模板容量表](layout-fit.md) 核对可见的 `data-block-id` 矩形。沿用[落版检查](layout-geometry.md)的归一化位置、宽高和面积容差。偏差见 `deviations`。缺选版映射或容量表时返回 `null` 和原因，需在原页实图确认。仅有图片摘要或标记不能把它变成 `true`。

## 复核缺项

`validate.py svg --spec` 和渲染报告对检查范围内的每项缺标记声明给出 `UNUSED_TEMPLATE_REF_WARNING`。离线检查标记时可不带模板库。拿到原库后运行上面的命令，按 `missing_markers[].slide_number` 打开对应原页，再按 `path` 找规格中的声明。例如 `$.slides[1].element_refs[0]` 指向清单第二条记录的首项，样页的原页码可能是 7。手工复制的同图仍保留在缺项列表中，主控可据摘要解释复用范围，并在本轮 PNG 上核实裁切、旧品牌残留和图框偏移。
