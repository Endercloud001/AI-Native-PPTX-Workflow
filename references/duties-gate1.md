# 1.3的模板职责与门 1

模板承诺只写在 `02_outline.json` 的 `visual_strategy`。不指定模板时省略下列字段即可。
门 1 同时展示 [样页抽样规则](template-comparison.md) 和完整职责清单。修改样页策略保留原有必选职责及目标页。
指定模板时先做[原页预选](template-preselection.md)，复制返回的整个 `source`。
示例中的摘要格式有效，必须换成本次自制或获授权原页的真实修订摘要。

```json
{
  "template_mode": "template_fusion",
  "template_duties": [
    {
      "duty_id": "toc",
      "source": {
        "template_id": "试点",
        "revision_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "layout_id": "15",
        "template_layout_ref": "layouts/layout_15.svg"
      },
      "target_slides": [2],
      "role": "structure",
      "reuse": "original",
      "required_features": ["按左上、右上、左下、右下阅读", "十字交点保留在画布中心"],
      "required": true,
      "calibration": "01_sources/toc.json"
    }
  ],
  "discarded_templates": [
    {"template_id": "备选", "reason": "面板带有不可移除的示例字"}
  ],
  "require_native_master": false
}
```

- `strict_template` 至少要有一项必需的 `structure`。结构须沿用原版，附本稿 `01_sources` 下的校准 JSON。缺映射、改编或舍弃指定模板会阻止展示。
- `template_fusion` 允许多个结构、元素与风格来源，按页面的 `page_type` 确定主要结构模板。同类型页面可以使用同库系列中的不同原页，每张页只允许一个主要结构职责。舍弃建议来源时写清原因。
- `visual_reference` 只允许 `role: style` 与 `reuse: reference`。原件复用用 `original`，结构或元素改编用 `adapted` 并写明 `reason`。改编保留原页，仍需实图核对。
- 当前转换路径无法承诺原生母版继承。只要 `require_native_master` 为真，展示前就会报告能力缺口。不得自行改成风格参考。
- 原页默认在仓库的 `templates/<template_id>`。隔离项目可提供 `01_sources/templates/<template_id>`，这时仅从本稿的整套库读取。原页路径与媒体按 #66 重核。如填写 `calibration`，展示和回复还会绑定该文件的字节摘要。

## 分开上屏内容和揭示时机

以下字段都在大纲的单页内。第一条必显条件随标题或要点出现在首屏。讲者提示不会替代必显条件，预测答案需在 Spec 正文块中保留并安排揭示。

```json
{
  "action_title": "两组样本中哪一组会先变色",
  "key_points": ["两组样本保持同温，只有光照不同"],
  "must_show": ["保持同温"],
  "speaker_notes_hint": "请听众先预测，停顿五秒",
  "prediction_answers": ["受光组先变色"]
}
```

`must_show` 必须逐字包含在标题或要点中，后续原生文字检查继续核对这些完整文本。
`prediction_answers` 不得直接出现在首屏标题或要点里。单靠文字检查无法证明实际放映时机。

## 展示与恢复

```powershell
.\.venv\Scripts\python.exe scripts\validate.py outline decks\demo\02_outline.json --sources-dir decks\demo\01_sources --json
.\.venv\Scripts\python.exe scripts\approvals.py show-1 decks\demo
```

展示完整大纲、来源核查和 `changes`，随后停在门 1。差异按页列出新增、改写、删除、移入讲稿的内容。
职责以稳定的 `duty_id` 对照两次展示，目标页、必留特征、来源、模式及舍弃理由的前后值都可回查。
历史展示留在 `06_output/review/gate1/<snapshot>/shown.json`。旧事件不能批准修改后的大纲、换过的原页或校准文件。

获批后，Spec 仅在相应页写 `"duty_refs": ["toc"]`。必需职责的全部目标页都要引用，不能用同名的其他版式抵扣。
变更获批承诺须重回门 1。原件发生变化时先复做预选和校准，核对新修订和受影响的承诺，再展示差异。

可在隔离项目下验证双快照和故障场景。

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_v6_duties.py -q
```

仅在 Stage 2 按 scenario 试读大纲，以下提示不进入逐页独审。
- training（教程、工作坊）用一次实操串起输入、判断和产物。
- executive_review 将待决事项与结论放到证据前面。
- live_talk（技术分享）用一个反例交代适用边界与取舍。
