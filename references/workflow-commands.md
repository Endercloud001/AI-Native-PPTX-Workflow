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

样稿和全稿分别检查所选页。有任一页使用 `choreography` 时，按阶段只运行对应的一行。逐击命令自行获取桌面锁。未编排的 1.3 可选抓帧，普通静态导出把 `--renderer wps --capture-steps` 换成 `--renderer auto`。1.1 和 1.2 只走静态路径。

```powershell
& $py scripts/render_qa.py "$d/06_output/pilot.pptx" --out-dir "$d/05_qa" --renderer wps --capture-steps --json
& $py scripts/render_qa.py $d --renderer wps --capture-steps --json
```

静态导出默认限时 120 秒。逐击导出省略 `--timeout` 时，在此基础上按各页首帧和点击次数追加放映与画面稳定时间。显式秒数覆盖整个导出预算。等待桌面锁的默认上限仍为 120 秒。

按 `05_qa/qa_report.json` 的相对路径从 `05_qa` 打开本轮图，1.3 的新图片在 `<render_id>/` 下。联系表、每页原图和可用的逐击图都要查。按[对比度分流](contrast.md)修复 `auto_failed`，仅对 `contrast_review` 逐项填报本轮人工取样。

下列本地命令使用真实会话 ID，须先确认独审能看图。收件、改派、旧版和签名路径见[独审派发](critic-dispatch.md)。主控在派审前绑定实际身份，每名作者分别提供一个 `--author`。隔离上下文逐张看图并返回可定位观察。主控另看原图后在项目内完成 [审查包字段](orca-parallel-guide.md) 和 [问题处置](issue-history.md)。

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


## 执行与故障恢复

- `--select-pilot` 非零时可能附重选指引。`--inspect` 成功仍可能要求在同一渲染中澄清。解析失败先用原包编号和 `--status` 查询，避免重复派发。原样传递 `viewer.page_facts`。
- 子进程继承 `LOCALAPPDATA`，分别记录启动、测量和选版耗时。排查字体前先查正文输入。保留首次错误和非阻断的媒体、密度告警，按讲解需要选图。
- `clean.py` 只处理单层项目名。遇到嵌套目录就停止，保留 `--deck` 限制。显式 `--apply` 会使 QA 失效。
