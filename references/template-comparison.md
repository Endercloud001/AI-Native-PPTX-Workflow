# 1.3 样页代表性与两轮看图

主控按选页命令的 `next_step` 行动。`prepare_pilot` 允许把 `pilot_slides` 写入规格。2 至 3 页样稿至少留一页给整稿。目录和导航可由同一张样页代表。

自动选样先最大化必需职责覆盖，再优先考虑目录、竖排和高密度图表等风险页。使用[共享条件](claim-evidence.md)时，另查选中的主张是否在样稿中有完整的条件说明。自动选样不保证包含承载说明的页面。

- 新建项目默认采用 `visual_strategy.pilot_policy = representative`。选页器优先覆盖最多种必选职责，再优先页数少、页码靠前的组合。手选可用覆盖数相同的其他组合。`covered` 列出已抽中的原页，`missing` 列出完全未抽中的职责。`deferred` 逐项列出未展示的必选职责和页码，包含只抽到部分目标页的职责。
- 已有项目缺少该字段或显式设置 `strict` 时，样稿必须覆盖每一种必选职责。`reselect_or_reapprove_gate1` 表示当前组合无法通过，需重新选页或回门 1 调整策略。
- 门 2 展示 `show-2` 返回的样页和 `pilot_coverage.deferred` 全部条目。例如某职责指定第 2、5、8 页，样稿只展示第 2 页，仍需列出第 5 和 8 页。终稿三页都要逐页对照，包括第 2 页。更改策略须重新展示大纲。

```powershell
$python = '.\.venv\Scripts\python.exe'
$deck = 'decks\<slug>'
& $python scripts\review_packet.py $deck --select-pilot --json
```

## 第一轮只交成品

按[独审派发](critic-dispatch.md)派发及收件。主控本地派发时（签名项目准备 `--binding` 时），系统从已核验修订和原页 SVG 读取本地素材，转成原生 PPTX，再调用真实宿主输出参考图。第一轮只传递包中允许的附件。规格与原图索引只给摘要，不向首轮独审开放项目目录。已知上下文可能透露品牌，不能声称匿名盲评。

首轮独审必须逐页写清对象、位置、实际查看尺寸和观察。主控执行 `--observe-file`（签名项目用 `--observe`） 固化这份消息。无模板项目一样要完成首轮，`reference_sha256` 为空时无须第二轮。

## 第二轮逐特征对照

```powershell
& $python scripts\review_packet.py $deck --comparison-binding --json
& $python scripts\review_packet.py $deck --compare-file "$deck/comparison.json" --json
```

第一条命令核对首轮原件，返回 `first_sha256`、`opened_at` 和 `pairs`。每一项包含职责、原页、目标页、必留特征、原图相对路径与两张图的摘要。把对应原图交给同一位隔离独审。独审在 JSON 顶层原样带回 packet_id、context、opened_at 和 comparisons，主控把原文存入 comparison.json 并执行第二条。仅签名项目用 `--compare <comparison-event-id>` 替代第二条，受信服务以这份输出为 `binding` 签发 `comparison` 事件，沿用首轮的 `actor`、`context` 和看图能力凭据。下方示例展示 `text` 中的 JSON 内容。实际需逐一覆盖 `pairs` 及每项的 `required_features`。

```json
{
  "packet_id": "<本轮编号>", "context": "<独审会话>", "opened_at": "<本轮对照开放时间>",
  "comparisons": [{
    "duty_id": "toc",
    "slide_number": 2,
    "features": [
      {"feature":"四区顺序","result":"pass","location":"左上至右下","observation":"Ⅰ、Ⅱ 沿上排排列，Ⅲ、Ⅳ 沿下排排列"},
      {"feature":"十字交点","result":"pass","location":"画布中心","observation":"横线与竖线在两行标题之间相交"}
    ]
  }]
}
```

必需特征出现 `gap` 时仍记录对照，阻止展示为可批准。主控完成原图复核再按现有 `render_qa.py --record-review` 入口写评。有效批次由 `approvals.py show-2` 归档首轮消息、对照绑定与回执、双方原图、QA 中的主控逐页判断以及复验历史。输出中的 `comparisons[].path` 是左原版、右样页的并排图，`original` 和 `pilot` 指向原尺寸图片。原件或已归档对照图被替换时，审批读回拒绝继续。

对照案例见 [test_v6_template_comparison.py](../tests/test_v6_template_comparison.py)。该组使用真实 SVG 转换和隔离的图像导出夹具，生产路径的原图由 `scripts.template_comparison.render_original` 在本机实际宿主上生成。
