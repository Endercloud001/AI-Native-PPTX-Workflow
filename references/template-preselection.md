# 大纲前按阅读任务预选原页

没有指定模板时直接研究。请求中省略 `sources` 或传空数组，`preselect` 返回
`skipped`，不会打开模板库或校准文件。指定模板时，先选能容纳内容结构的原页。
`ready_for_trial` 只表示可以试排。门 1 通过后仍须按获批标题、正文、媒体和实际字体测量。

## 在共享库外校准一张原页

主控根据原页 SVG、实图和可用容量表制作以下输入，存到本项目的 01_sources，校准与试排均由代理完成。用户只需指出模板。

缺几何记录时，可先按原页 ID 在库外生成草稿。指定尚不存在的输出文件。

```powershell
& $py scripts/template_onboard.py auto-calibrate 03 --template $name --output "$d/01_sources/03-cal.json" --json
```

对照原图复核标题、各槽宽高、基线、行数和保留区。确认后将草稿作为下文的 `--calibration` 输入。遇到复杂变换、遗漏槽位或错误标题时，按下面的几何格式手工校准。大纲提示 LAYOUT_UNUSED 时用 `visual_strategy.discarded_layouts` 逐项说明 template_id、layout_id 和 reason。

从已入库的 `brand.json` 读取模板 ID 和画布。校准输入沿用
`layout_capacity.json` 中的一条版式记录。只给本次使用的原页增加
`title_slot`。槽位 `rect` 按左、上、宽、高记录，`padding` 按上、右、下、左记录，
`baseline` 是画布坐标，单位均为 px。可选的 `max_term_chars` 是维护者给出的
单个必留词的字符上限，仅用于初筛，不能证明某款字体排得下。

下面是一份配合 1280 × 720 四区原页的 `geometry.json`。标题区不占四个正文槽，
禁入区为水平、竖直两条带。

```json
{
  "layout_id": "15",
  "template_layout_ref": "layouts/layout_15.svg",
  "reading_task": "directory",
  "relation": "independent",
  "main_visual": [0,0,1280,720],
  "reserved": [[638,0,4,720],[0,358,1280,4]],
  "title_slot": {"slot_id":"title","rect":[48,8,470,72],"padding":[4,8,4,8],"baseline":62,"max_lines":1},
  "slots": [
    {"slot_id":"s1","rect":[70,150,470,72],"padding":[4,8,4,8],"baseline":204,"max_lines":1,"max_term_chars":9},
    {"slot_id":"s2","rect":[710,150,470,72],"padding":[4,8,4,8],"baseline":204,"max_lines":1,"max_term_chars":9},
    {"slot_id":"s3","rect":[70,480,470,72],"padding":[4,8,4,8],"baseline":534,"max_lines":1,"max_term_chars":9},
    {"slot_id":"s4","rect":[710,480,470,72],"padding":[4,8,4,8],"baseline":534,"max_lines":1,"max_term_chars":9}
  ]
}
```

```powershell
.\.venv\Scripts\python.exe scripts\template_onboard.py calibrate .\geometry.json --template 试点 --templates-root .\templates --output .\decks\demo\01_sources\toc-calibration.json --json
```

输出包含 `source`、`canvas` 和 `layout`。来源由 `template_id`、`revision_sha256`、
`layout_id` 联合定位，`template_layout_ref` 是库内原页路径。修订摘要覆盖原页
SVG 字节及所引本地图片的相对路径和字节摘要。同名换图也要重新校准。
标题、正文互相覆盖或碰到禁入区时，命令退出 1，不会写出新校准。
共享库禁止作为校准输出位置。

## 指定阅读任务

将以下内容作为 `task.json`。必留词的 `block` 按阅读顺序从 1 开始。
如果版式需要时间顺序、共同维度或中心主题，预选会把需要正文才能核实的判断列在
`pending` 中。

```json
{
  "sources": [{"template_id":"试点"}],
  "canvas": {"width_px":1280,"height_px":720},
  "reading_task": "directory",
  "relation": "independent",
  "estimated_blocks": 4,
  "required_terms": [{"block":1,"text":"氧气"}]
}
```

```powershell
.\.venv\Scripts\python.exe scripts\template_onboard.py preselect .\task.json --templates-root .\templates --calibration .\decks\demo\01_sources\toc-calibration.json --json
```

多库时在 `sources` 列出各库，按需要重复 `--calibration`。要锁定某次结果，
把该次返回的整个 `source` 对象放入 `sources`。某一来源缺校准时，可指定
`template_layout_ref` 点名要查看的原页。仅给库名时，按文件名顺序展示首张原页供人工判断，
不会把整份装饰清单或内置演示当作原版。

| 返回状态 | 下一步 |
|---|---|
| `ready_for_trial` | 查看 `preferred` 和至多一个 `alternative`。并列时先选待核项较少的原页，再按模板 ID 和版式 ID 排序。 |
| `uncalibrated` | 从 `manual` 核对原页。若提示 `STALE_CALIBRATION`，重新校准。允许人工改编时需记录原页、结构、理由并复核实图。 |
| `no_match` | 查 `rejected` 中的画布、任务、关系、槽数、必留词或来源冲突。不得删掉条件以填槽。 |
| `skipped` | 没有指定模板，直接研究。 |

上述状态均退出 0。无效输入、跨库路径、损坏的原页或断链退出 1。
后续交接可调用 `scripts.template_preselect.verify_calibration(root, calibration)`
从原页复核校准。旧的单品牌 `layout_fit.py` 和内置 `--trials` 的行为保留。

## 门 1 前核对目录

目录任务可在上述 `task.json` 顶层增加 `"action_title": "学习路线"` 和 `"title_size_px": 32`。字号为正数，默认 32 px。未传标题时仍检查槽位是否有容量，无法据此确认具体文案能放下。

从 `directory_compatibility` 按 `source` 查目录候选。核对 `kind`、正文槽数 `slots`、标题列数 `title_columns`、预计总字数 `title_capacity`、`compatible` 和拒绝原因 `reason`。几何错误时部分容量字段可能缺失。遇到 `TITLE_CAPACITY` 先调整候选或标题，遇到 `TOC_GEOMETRY` 先对照原图复核校准。

- `cross_quadrant` 核对十字分隔与四区顺序，`list_strip` 核对横排标题和条目顺序，`custom` 需对照原页确认结构。
- 竖排须在校准的版式记录中明确写入 `"skeleton_kind": "vertical_columns"`。标题槽高大于宽，位于全部正文槽左侧，右侧条目自上而下排列。高窄槽本身不会触发竖排。
- 竖排标题限纯汉字。含空格、标点、数字或拉丁字母时，保留原文可改选横排。门 1 后仍要按[批准的文字和实际字体测量](template-measurement.md)，再生成[目录骨架](template-skeleton.md)。

## 自制样本复跑

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_v6_template_preselect.py -q
```

测试会自建两套同名第 15 页及一张未选中的损坏原页，覆盖交换库顺序、
换同名原页、换同名媒体、三章和五章、必留词过长、禁入区冲突和零模板分支。


先看原页总览，只展开候选页的素材。检查入选页是否缺字体或引用 WDP 图片，可用 `preselect --probe-convert` 试转。四条目录保留实测槽位，损坏的十字布局仍须核查分隔线。门 1 展示替代映射与模板职责数量变化。
