# 核对落版位置与连续三页构图

第 7 页把样张 09 的第二栏向右移 128 px，第三栏缩窄一半，工具会分别指出第二栏的横向偏移和第三栏的面积变化。把整页从 1280 × 720 等比放大到 1920 × 1080，结果仍然匹配。

## 准备已选方案

在目标项目根目录建 UTF-8 文件 `layout_geometry.json`。从[版式筛选结果](layout-fit.md)中取主控已选的 `layout_id`、`template_layout_ref` 和 `assignments`。`reading_task` 填本页实际阅读任务，沿用同一任务名，避免把标题差异当成任务差异。`slide_number` 用原页码，样稿里的第二张图可能对应第 7 页。

```json
{
  "template_dir": "谢拉格风",
  "slides": [
    {
      "slide_number": 7,
      "output_svg": "slide_07.svg",
      "reading_task": "compare",
      "layout_id": "09",
      "template_layout_ref": "layouts/layout_09.svg",
      "assignments": {"column1": "east", "column2": "west", "column3": "north"}
    }
  ]
}
```

每个槽位对应一个内容块。在 `04_slides/slide_07.svg` 里标记实际占据槽位的 `rect` 或 `image`。也可把 `data-block-id` 标在只含一个此类图形的父组上。每块只标一个矩形，文字可共用该块编号。下面三个外框对应 09 登记的 `rect`，包括内边距。

```xml
<rect data-block-id="east"  x="165.85" y="529.03" width="224.12" height="61.39" fill="#EDF3F7"/>
<rect data-block-id="west"  x="530.59" y="529.03" width="224.12" height="113.09" fill="#EDF3F7"/>
<rect data-block-id="north" x="905"    y="529.02" width="224.12" height="113.1" fill="#EDF3F7"/>
```

## 运行与复核

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\layout_geometry.py "decks\<slug>\layout_geometry.json" --json
```

`--templates-root` 指向本地模板库。也可用 `--template` 指定品牌，须与清单一致。Python 入口为 `scripts.layout_geometry.audit_layout_geometry(request_path, *, templates_root=..., template=None)`。命令只读取清单、对应的 SVG 和模板目录。

- `pages` 按原页码排序。每页 `rectangles` 记录左上角、宽、高和面积占画布的比例。横向值除以画布宽度，纵向值除以画布高度，面积除以画布面积。绝对差不超过 0.0001 时视为坐标舍入。仅改颜色、图层次序或 `layout_pattern` 不影响几何判断。
- `matches=false` 时查 `deviations`。`LAYOUT_DRIFT` 给出槽位、块、登记值 `expected`、实测值 `actual` 和超出容差的 `delta`。差值按实测减登记计算，`x=0.1` 表示右移了画布宽度的 10%。`MISSING_BLOCK` 表示缺少可测矩形。回到原页核实，不能用空白矩形补证。
- `warnings` 中的 `REPEATED_LAYOUT` 只在原页连续、三个阅读任务两两不同且实测矩形相同的三页出现。缺页、缺块、换了构图都打断判断。同系列比较表可在各页填写同一 `series_id`，仅 `same_dimension` 版式采用该豁免。
- 退出码 0 表示诊断已运行，偏差和重复提示留给主控复核，不单独阻断交付。输入无效、模板引用不一致或同块有多个可见矩形时退出 1。脚本不改批准记录，不替代原生字号检查、试排或宿主实图验收。

几何读取支持无单位数值、px、祖先组和本地的 `translate`、`scale`、无旋转或倾斜的 `matrix`。行内样式优先于同名属性。填充和描边均不可见的矩形不计入落版。三页的矩形在容差内逐一配对，同列矩形相差 0.01 px 仍可对应。使用有旋转、遮挡、复杂样式或无框文字的版式时，须在实图上另查可见范围。
