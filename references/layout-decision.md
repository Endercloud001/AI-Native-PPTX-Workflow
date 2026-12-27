# 选版、交接与重排

门 1 批准后，主控先把每页选用的版式和理由写入 `03_spec.json`，再交接制页。试排候选留在项目的临时目录。作者只拿指定页、选定版式、正文和必留条件。

## 选一个版式

先按[试排说明](layout-fit.md)准备请求。以下示例用第 2 页的四个内容块试排三案。`layout_request.json` 的每个 `block_id` 和 `content.text` 必须与设计规格一致。用 Python 的 UTF-8 输出和 PowerShell 的显式编码保存整份候选与淘汰清单。

```powershell
$deck = "decks\<slug>"
$report = "$deck\.tmp\proof\fit.json"
$rows = .\.venv\Scripts\python.exe -X utf8 scripts\layout_fit.py "$deck\layout_request.json" --trials "$deck\.tmp\proof" --json
if ($LASTEXITCODE -ne 0) { throw "试排失败" }
$rows | Out-File -LiteralPath $report -Encoding utf8
.\.venv\Scripts\python.exe -X utf8 scripts\layout_decision.py $deck --slide 2 --select axis --report $report --reason "单轴能沿顺序定位调用，授权条件完整保留在第二行" --json
```

只接受清单中唯一入选且没有超限的方案。命令同时记录 `template_layout_ref` 和 `layout_decision`。本地模板保留相对 SVG 路径，内置几何用空字符串。选版记录保存槽位与块的对应关系、选择理由、报告摘要、页面内容摘要和画布主题摘要。更换正文、槽位、模板引用、字体或画布后必须重测。

选版误报或无库时由主控人工匹配，保留能复核的理由。例如第 2 页有三个对齐的共用步骤，余下三个动作只属于其中一条流程。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\layout_decision.py $deck --slide 2 --manual dual_flow --reason "共用三列，独有动作各自单列，右侧留出工单实例" --json
```

人工模式保留已指定的本地引用。规格中用 `{"mode":"manual","layout_id":"dual_flow","reason":"共用三列，独有动作各自单列"}` 表示这一决定。两种方式都重新核对门 1、页序、标题、正文与子断言。选版不会替主控批准样稿。

## 交接单页

全部页面都有决定后，执行以下命令。返回值中包含 `layout_decision` 和 `required_claims`，不包含其他页或落选方案。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\layout_decision.py $deck --slide 2 --handoff --json
```

双流程页用 `layout_pattern = dual_flow`。每个步骤占一个块，`content.flow` 分别写 `upper` 或 `lower`，`step_id` 表示步骤，`text` 保留标签，`keep_together` 列出应完整显示的词组。相同的步骤标识和标签共用一列，独有步骤各占一列。在对应的 SVG 文字上写 `data-block-id`，两行都使用一致的水平锚点。右侧另放一个 `content.role = acceptance_example` 的块，原文逐行列入 `content.lines`。

| 工具流 | 撰稿流 | 对齐依据 |
| --- | --- | --- |
| 背景事实 | 背景事实 | 共用输入 |
| 拆分任务 | 拆分任务 | 共用任务边界 |
| 人工授权 | 空列 | 只发生在调用工具前 |
| 外部调用 | 空列 | 撰稿流程不调用工具 |
| 空列 | 撰写文本 | 只在撰稿流程出现 |
| 核对结果 | 核对结果 | 共用验收点 |

原生构建按原页检查标记和坐标。“背景事”与“实”分到两行，或把“撰写文本”放在“外部调用”正下方，都会返回原页和冲突块。人工匹配同样要经过证据核对、原生字号检查、真实宿主渲染、独审和两次批准。

## 确实需要拆页时

`REFLOW` 先退回重排。精简冗余后尝试宽列、重组或共用表头，再调整装饰，保留“仍须人工授权”的原字和字号。把重试后的清单保存到项目内。只有仍然没有候选时，主控才用下列命令记录拆页请求。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\layout_decision.py $deck --slide 2 --split --report $report --reflow-note "已共用表头、改宽第三栏并移除装饰，授权条件仍多出一行" --reason "分开介绍执行步骤与验收条件" --json
```

这会撤销两处批准值并保留原快照和 `split.json`，正文和页序不变。主控修改大纲、重新展示并等待门 1 回复。旧快照和手工改回的批准值不能批准新页。
