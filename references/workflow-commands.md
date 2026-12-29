# 选版、独审与恢复命令

在仓库根目录执行。先设定目标目录，替换示例中的书名号内容。每条命令退出码非零时停在当前步骤，先处理错误。

```powershell
$py = ".\.venv\Scripts\python.exe"
$d = "decks\〈项目名〉"
```

需解析 JSON 时用新目录保存原始 stdout、stderr 和 process.json 中的退出码，再核对业务状态。命令名省略 .py。

```powershell
& $py scripts/run_logged.py "$d/06_output/logs/$([guid]::NewGuid())" recover_delivery $d --json
```

## 指定模板

大纲前先查库，按[原页预选](template-preselection.md)核对各库。仅在获准入库时导入新文件，已交接的共享库只读。门 1 后再提取到 `04_slides`。用模板目录验证原件的相对图片路径，交付页用项目内素材。

```powershell
& $py scripts\template_onboard.py "templates\_inbox\〈原件〉.pptx" --name "〈模板名〉"
& $py scripts\template_onboard.py search --template "〈模板名〉" --image-hash "〈图片摘要〉" --json
& $py scripts\template_onboard.py extract-element "templates\〈模板名〉\elements\el_〈摘要〉.svg" --prefix p03 --copy-assets-to "$d\04_slides\assets" --asset-href-prefix assets --json
& $py scripts\template_onboard.py extract-element "templates\〈模板名〉\elements\el_〈摘要〉.svg" --prefix p03 --embed-images --json
& $py scripts\validate.py svg "templates\〈模板名〉\elements\el_〈摘要〉.svg" --asset-root "templates\〈模板名〉"
```

两种提取方式择一。将返回的组放进对应页，实图核查旧字和署名。只有库维护者在获准更新字体诊断时运行 `scripts/template_onboard.py refresh-brand "〈模板名〉" --json`。原页选择和超限重排见 [选版交接](layout-decision.md)。

## 样稿和终稿分别写评

本次渲染含 choreography 时，按阶段只运行对应的一行。逐击命令自行获取桌面锁。

```powershell
& $py scripts/render_qa.py "$d/06_output/pilot.pptx" --renderer wps --capture-steps --json
& $py scripts/render_qa.py $d --renderer wps --capture-steps --json
```

每次渲染后先检查当前图和包。下列本地命令使用真实会话 ID，须先确认独审能看图。收件、改派、旧版和签名路径见[独审派发](critic-dispatch.md)。主控在派审前绑定实际身份，每名作者分别提供一个 `--author`。隔离上下文逐张看图并返回可定位观察。主控另看原图后在项目内完成 [审查包字段](orca-parallel-guide.md) 和 [问题处置](issue-history.md)。

```powershell
& $py scripts\validate.py qa $d --for-review --json
& $py scripts\review_packet.py $d --author "〈作者〉" --critic "〈独审者〉" --coordinator "〈主控〉" --isolation fresh_read_only --can-view --viewer-brief --json
```

首轮只转交 `viewer`、分类指令和指定附件。主控从 `coordinator.packet_path` 读取完整包。优先按独审派发说明从宿主收取原答，转录回退用 `--observe-file <file> --provenance transcribed --inspect`。逐页核对，确认 `ready` 后将 `event_id` 填入 `observation_id`。模板页另做第二轮对照。旧清单的 `--summary` 和 `--issue` 示例仅用于理解历史资料。登记稿使用本轮 `render_id` 和审查文件，以下三行按情况只选一行。样稿通过内部复看仍待门 2。终稿有未决问题时先修订。

```powershell
& $py scripts\render_qa.py $d --record-review --render-id "〈样稿编号〉" --review-file "$d\review.json" --status pending_visual_review --json
& $py scripts\render_qa.py $d --record-review --render-id "〈本轮编号〉" --review-file "$d\review.json" --status needs_fix --json
& $py scripts\render_qa.py $d --record-review --render-id "〈终稿编号〉" --review-file "$d\review.json" --status passed --json
```

终稿自动修订限两轮。先修原页再构建，每次都要重渲染和重新独审。最终签收用严格 QA 并核对交付恢复结果。

```powershell
& $py scripts\build_pptx.py $d --auto-repair --json
```

## 中断和历史

中断先只读检查 `next_step` 和 `blockers`。只有 `deliver` 才能交付当前包。换图见 [审批恢复](refresh-gates.md)，旧工具与激活点见 [历史恢复](history-v6.md)。

```powershell
& $py scripts\recover_delivery.py $d --json
& $py scripts\history.py 1.2
```

## 冷启动导航复测

基线取 `2337fa4` 的入口 Git 对象。按 UTF-8、LF 计 14,206 字节、143 行。静态查找六个带 `scripts/` 或 `scripts\` 路径的命令入口，原版能直接找到导入（第 34 行）和渲染（第 89 行）。选版交接、审查包、交付恢复、历史工具在入口没有直达命令。复测会打印每条路径首次出现的行号，逐项检查真实子命令帮助、链接、双门停顿及三镜像。

```powershell
& $py -m pytest tests/test_v6_navigation.py -q -s
```

自动结果仅说明命令能否找到、参数是否存在。真人首次操作耗时、翻查实现次数和返工成本需单独做配对观察。基线翻查次数为零时只检查是否新增翻查。


## V6.9 execution

Record raw output before parsing, immediately capture $LASTEXITCODE and inspect the business status. Stop dependent writes on failure. A nonzero --select-pilot can carry reselection instructions. A successful --inspect can still require same-render clarification. After a parse failure query --status and the original packet ID before any reassignment. Do not request a new packet just to recover a lost response. Forward viewer.page_facts without retyping hashes. Preserve nonblocking media and density warnings for visual review. Never fetch a photo just to silence a warning.

Inherit LOCALAPPDATA in subprocesses. Time process launch, measurement and layout selection separately. Check missing body input before diagnosing fonts. Keep the first error. A nested slug is ineligible for clean.py. Never retry without --deck. Explicit --apply invalidates QA.
