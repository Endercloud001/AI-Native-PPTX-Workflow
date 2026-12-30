# 1.3 目录和章节页骨架与独立验包

完成[获批原文试排和选版](template-measurement.md)后，用原始页码生成目录。
下面的第 2 页已经登记为样页。非样页还需门 2 有效回执。

```powershell
$deck = "decks\demo"
.\.venv\Scripts\python.exe scripts\template_skeleton.py $deck --slide 2 --json
.\.venv\Scripts\python.exe scripts\layout_decision.py $deck --slide 2 --handoff --json
```

目录或 `section_divider` 使用左框右列的 `list_strip` 时，按可识别左框两边的中点对齐标题。无法识别外框时复核左侧标题槽的中点。对照 SVG 的 middle 锚点与原生标题框中轴，避免把内边距算进中心。

### 竖排标题

仅[已校准的竖排目录](template-preselection.md)和使用目录阅读任务的章节页可用。确认选版为 `selected`，实测 `title_slot.writing_mode` 为 `vertical-rl`，`required_lines` 为所需列数。生成器将完整标题写入一个带 `data-writing-mode="vertical-rl"` 的 `toc-title`。构建后核对原生文本框的 `a:bodyPr` 为 `vert="eaVert"`，并在实图检查列序、留白和末字。正文页自行添加该标记会被拒绝。

### 十字目录

下面的十字示例使用 1280 × 720 的四章目录。生成器从原页识别两条贯穿画布的水平、竖直
`line`，核对校准表中的两条禁入带，在画布边缘截短分隔线，交点保持在 (640, 360)。
标题用独立的 `title_slot`，四个正文槽依次为左上、右上、左下、右下。
每槽保留独立编号与章名。字号、字体和基线来自试排。原版的示例文字不会进入成品。

- `svg` 指向本稿 `04_slides/slide_02.svg`。来源标记放在画布上，避免整套标题、
  编号、章名和分隔线被转换器折成一个组。已登记在 `template_elements` 的原生元素
  分别带来源标记，所引图片以数据 URI 嵌入，可离线转换。
- `reference` 指向 `06_output/review/template-originals/<原页修订摘要>.svg`，
  保留原始文字并嵌入所引图片。它是离线核对用的原版副本。独审首轮只能看成品，
  不得把此副本加入首轮审查包。
- 已有文件与本次生成结果不同时，命令保留作者编辑并退出 1。若需更换获批章名，
  先更新大纲、重新展示、测量和选择，再另存旧 SVG 并生成新稿。
- 原件不是这种线段结构时不能宣称原版套用。未校准人工改编在门 1 记录
  `reuse=adapted` 和 `reason`。单页交接返回原页、理由、必留特征以及
  `compare_render=true`，仍需实图复核。

## 核对转换前后的对象

```powershell
.\.venv\Scripts\python.exe scripts\template_skeleton.py $deck --slide 2 --check --json
.\.venv\Scripts\python.exe scripts\build_pptx.py $deck --pilot --json
.\.venv\Scripts\python.exe scripts\template_skeleton.py $deck --slide 2 --check --package "$deck\06_output\pilot.pptx" --position 2 --json
```

`--slide` 指原稿页码，`--position` 指这张页在 PPTX 包中的位置，从 1 开始。
上述四章十字示例的验包会读回 9 个文字框和 2 条线的原生对象与坐标。测试中把第二章从
「光能的转化」改成「能量的转移」，另存并读回，检查其他 8 个文字框、全部对象位置和十字。
把竖线右移 8 px 会在构建前失败，直接移动包内竖线 1 px 也会在验包时失败。

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_v6_skeleton.py -q
```

回归使用自制原页、隔离事件和真实原生转换。直接改包的测试只验证对象独立性，
不产生宿主放映或真实用户确认记录。
