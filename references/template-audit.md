# 逐页核对模板声明

## 1.3 三源审核

先按 [门 1 职责](duties-gate1.md) 锁定来源、修订和原页。每个来源从项目内整套
`01_sources/templates` 取证，未提供隔离库时使用仓库模板库。以下第 2 页同时引用
结构和徽标，规格只增加实际使用的元素路径。

```json
{
  "duty_refs": ["toc", "seal"],
  "template_elements": [
    {"duty_id": "seal", "element_ref": "elements/decor_02_08.svg"}
  ]
}
```

```xml
<g data-duty-id="toc" data-template-layout="目录库/layouts/layout_15.svg">
  <text x="80" y="80" data-slot-id="title">四章目录</text>
  <g data-duty-id="seal" data-template-ref="徽标库/decor_02_08">
    <image id="seal-02" x="8" y="8" width="12" height="12" href="assets/seal.png"/>
  </g>
</g>
```

- 每个结构或风格职责标记一个外层对象。元素同时标明职责与提取器生成的
  `data-template-ref`。同一处仅抵扣同页一项，`elements/el_<hash>.svg` 使用相同规则。
  遗留 `element_refs` 字符串按原主题目录解释，不能代替多源职责。
- 原件位图逐一追至原版、元素、页内图、原生图片关系和包内字节。图片要给唯一
  `id`。多处使用同一图片可共用媒体文件。确实缩放时在元素声明填写
  `"resize_px": [12, 12]`，按原图用 Pillow LANCZOS 重采样，保存为 PNG 后校验完整字节。
- 对获批的 `adapted` 元素，原位图需要去旧字重画为矢量时，可在元素声明给出
  `"adapted_object": "redrawn"`。对应页必须有且仅有一个未被占用的同名矢量对象，
  保留获批改编理由，随后独审对照原页。纯文本、无校准、透明、复杂裁切和结构相似
  都需要实图复核。隐藏、重复同色底和确定的完全遮挡不能抵扣职责。

```powershell
& .\.venv\Scripts\python.exe scripts\template_audit.py "decks\demo" --package "decks\demo\06_output\pilot.pptx" --pages 1 2 --json
& .\.venv\Scripts\python.exe scripts\template_audit.py "decks\demo" --package "decks\demo\06_output\deck.pptx" --json
```

`--pages` 按包内顺序列原页，省略时核查所有原页。命令退出 1 表示声明、来源、
关系或实测存在硬错误。退出 0 仍须查看 `pages[].duties[]`。
`verified` 仅代表可证明的元素贡献，`review` 要求查看渲染和原版，`none` 没有新增贡献。
不传包时只能诊断 SVG。任何状态都不授予独审或交付资格。

## 1.1 和 1.2 单品牌核对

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
