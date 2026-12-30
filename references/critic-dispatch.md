# 1.3 独审派发与改派

主控按构建、渲染和原始页序发包。同一份样稿的两张图可能对应第 3 页和第 1 页。示例中的整页 PNG、联系表、事实锚点、规格和检查表都与本轮包绑定。包内只填附件、原页、尺寸、锚点 ID、未决编号和分工，不预填观察、结论或评分。独审只读。

## 返工的原始指令

跨会话返工先建 `revision_NN` 台账。主控按原顺序逐条转录消息，独立核对总条数和末条，再运行以下命令。输入为非空 JSON 数组，元素示例为 `{"id":1,"verbatim_text":"保留图注","category":"layout","target_slides":[2],"acceptance_check":"对照原图核对图注全文","design_conflict_note":""}`。整稿范围用空页码数组。设计冲突填入备注，Gate 1 展示风险和替代方案。

```powershell
& $py scripts/revision_directives.py "$d/revision_01" $requests
& $py scripts/recover_delivery.py $d --json
```

初始化按 1 起连续编号锁定六个字段。只在 `revision_directives.json` 更新状态和证据。逐项复核终稿后填 `"status":"verified","evidence":{"render_id":"本轮终稿编号","observation":"第 2 页图注第二行保留了单位和日期"}`。重渲染后各轮仍有效的要求都要复核。原文、编号或验收标准变化须回查原始输入，不能覆盖归档。独立摘要防止单改台账，不能证明首次转录完整或鉴别同时改写台账与归档。

仅在用户明确回复后记录豁免。对编号 N 接受逐字的“同意豁免第N条”或“I waive request N”。本地使用 `scripts/revision_directives.py "$d/revision_01" --waive 1 --reply "$reply"`。签名项目改传 `--event <id>`，事件种类为 `revision_waiver`，actor 为 `user`，绑定 `revision` 目录名、整数 `id` 和 `directive_sha256`（归档中对应条目的摘要）。交付时重新核对事件。仅把状态改为 `user_waived` 无效。

## 默认本地派发

作者和主控用实际上下文 ID。先取得全新只读看图会话的 ID，确认能打开图片，再执行派发。每个作者重复一次 --author。所有步骤由主控完成，不让用户准备文件。缺少独立会话或看图能力时保持待审。

```powershell
& $py scripts/review_packet.py $d --author $authorId --critic $viewerId --coordinator $ownerId --isolation fresh_read_only --can-view --viewer-brief --json
& $py scripts/review_packet.py $d --observe-session $viewerId --host orca --inspect --json
```

第一条准备原页参考图并保存完整派发包。只把 `viewer`、`instructions` 分类提示和对应的[只读附件](orca-parallel-guide.md)交给独审。联系表、锚点和 `page_facts[].png_path` 相对项目目录，检查表相对仓库根目录。首轮只给规格摘要，屏蔽原版和评分。独审自行打开联系表及每张原图，按下文 pages 格式回复 JSON，顶层原样带回 packet_id 和 context。

主控保留 `coordinator`，按 `packet_path` 从项目内读取完整包用于评分，核对本轮 packet_id、render_id 及 pending_ids。省略 `--viewer-brief` 仍直接返回完整包。先保存第一条的完整返回和退出码。解析失败时运行 `--status --packet-id <id>` 核对是否已经派发，禁止因二次加工失败而申请新包。原样传递 `viewer.page_facts`，独审自行填入实际查看尺寸。逐页检查本轮返回的 pages、findings 和 errors，仅在状态 ready 时继续。把 event_id 填入主控 review.json 的 observation_id。若 `coordinator.reference_sha256` 非空，必须再执行[第二轮对照](template-comparison.md)。每次重建重新渲染，再派新的隔离上下文。改派在第一条追加 `--supersedes <原 packet_id> --reason "改派原因"`。本地记录只证明内容绑定，真实隔离由宿主负责。

新派发包的 `viewer.attachments.design_checklist` 绑定[整稿设计与编排清单](design-review-checklist.md)及其摘要，和原检查表一起阅读。按 `contact_sheet` 及可用时的 `allsteps` 路径打开本轮图片，禁止从其他轮次补图。FM-09 至 FM-12 默认 P1，严重损害可读性或违反明确指令升 P0。

### 宿主来源与缺证

项目内的 `local` 原答优先从实际子任务收取。dsh 传 `--host dsh`，使用可选的 Python `zstandard` 解码器，Orca 使用只读 journal。收件时用精确会话 ID、包编号、阶段与时间窗核实，多个候选、截断和不匹配分别报错。首轮只收逐页观察。模板二读先用 `--comparison-binding` 开启，再用 `--compare-session $viewerId --host orca` 收件。配额耗尽后保留同一开启时间，原审可恢复时续收，不能获取原答时显式改派并重新完成两读。已知越界或两份原文冲突时保留记录并改派。宿主未完整记录上下文继承或间接读取时，披露 `unknown`。严禁把未经证实的上下文标作盲审通过。

宿主不能提供可核实原文时，保留转录原件，使用以下命令。交付和展示时附 `evidence_summary`，分别报告两轮总数、已核对数、未核对数及差异。首次接入宿主日志会在本地项目的 `.workflow.json` 写入 `review_protocol=host-v1`，旧工具将拒绝该项目，须在识别该标记的版本继续。

```powershell
& $py scripts/review_packet.py $d --observe-file "$d/first.json" --provenance transcribed --inspect --json
& $py scripts/review_packet.py $d --verify-raw "$d/first.json" --packet-id $packetId --kind observation --json
```

第二条只核对两份文本，可用于原件重放。数组顺序计入差异。仅换行或缩进不同会报告 `byte_difference`，此比较不能证明作者身份。每次保存工具返回、退出码和业务状态，`--inspect` 退出 0 也可能仍需整理。只有本轮就绪、无审计阻断、相关批次均完成整理、所需二读已收齐，才可评分。

1.1 和 1.2 沿用旧命令，省去 --can-view、--viewer-brief 与独审事件收件，仍需独立看图与主控复看。

## 仅签名项目的派发

在仓库根目录准备绑定。按实际署名重复 `--author`，涵盖当前批次的所有制稿人。

```powershell
$python = '.\.venv\Scripts\python.exe'
$deck = 'decks\<slug>'
$people = @('--author','Maker','--critic','Reader','--coordinator','Owner','--isolation','fresh_read_only')
& $python scripts\review_packet.py $deck @people --binding --json
& $python scripts\review_packet.py $deck @people --event <reviewer-event-id> --json
& $python scripts\review_packet.py $deck --status --json
```

两条派发命令之间，由有权核对项目、制稿分工和隔离会话的外部服务签发 `reviewer` 事件，把第一条输出原样放入 `binding`。验签配置见[签名项目说明](trusted-events.md)。除标准事件字段，必须含独审的可信 `actor`、隔离上下文 `context`、看图能力 `can_view: true` 以及 `creator_contexts`。最后一项以全部作者和主控身份为键、各自的上下文 ID 为值。服务必须从实际调度记录和授权范围核对这些字段，不能照签作者提供的角色表。无身份凭据、缺查看能力、独审与作者或主控共用上下文时保持待审。

第二条命令返回包含 `packet_id` 的完整包。也可仅在这一条追加 `--viewer-brief`，按上文分开转交独审资料。同一事件与参数重试返回原编号和首次签发时间。如在写入派发历史后中断，原命令可修复派生的审查包和渲染记录。换图或换包后重新渲染。旧请求不能恢复新批次的签发权。

## 仅签名项目的收件与改派

```powershell
& $python scripts\review_packet.py $deck --observation-binding --json
& $python scripts\review_packet.py $deck --observe <observation-event-id> --inspect --json
```

独审在隔离上下文返回消息。上游签发 `observation` 事件，绑定第一条输出，沿用独审身份、上下文和看图能力。主控执行第二条命令接收原始消息。收件只证明收到签名消息，仍须检查内容和逐页评分。主控写评时带上 `observation_id`。

待收件时如需更换独审，在两条派发命令都加入 `--supersedes <原 packet_id> --reason "改派原因"`，并更换独审者和签名事件。改派后旧包不能再接收消息。上一个批次缺回执时，即使重建也要显式改派。状态查询列出历次 `pending`、`received` 或 `revoked`，附原页、身份与撤销理由。

派发历史保存在 `06_output/review/dispatches.json`，原始消息保存在 `06_output/review/observations/<packet_id>.json`。原事件与签名须由外部服务保留，校验时会重新核对。回归见 [派发测试](../tests/test_v6_critic_packets.py)。

## 先存原话，后交评分

独审的 `observation` 事件把逐页 JSON 的原始字符串保存在 `text`。下面只展示其中一页。按 `page_facts` 里的原页码、PNG 摘要和实际分辨率填写，每页出现一次。无问题的页面将 `issues` 填成空数组。

```json
{
  "packet_id": "<本轮编号>",
  "context": "<独审会话>",
  "pages": [{
    "slide_number": 26,
    "png_sha256": "<该页原图的 SHA-256>",
    "viewed_px": [1920,1080],
    "object": "第四章章名",
    "location": "右下角",
    "observation": "分隔线穿过章名最后两个字",
    "issues": [{
      "issue_id": "Q26",
      "code": "FM-02",
      "severity": "P0",
      "description": "第四章章名压线"
    }]
  }]
}
```

收件附加 `--inspect` 时，在同一把项目锁内回读归档并核对历史，只返回本次记录。省略该参数仍返回带 `id` 和 `text` 的原事件。用 `--observations --json` 查看每批的 `raw_path`、原消息摘要、逐页记录、问题和格式错误。无法解析的原话仍在原路径，状态为 `pending_organization`。归档原话不可直接修改，证据需补全时重新派审并保留旧记录。中断后以同一事件重试收件。

`ready` 只表示可以提交评分。涉及细字、颜色或压线争议时须回到原尺寸 PNG，`viewed_px` 填实际查看尺寸。仅写“已覆盖”“ok”等内容会被拦截。主控的 `--review-file` 须带上当前 `observation_id`，逐页列出原问题编号和对应处置。错误取色导致写评失败时，从原图重取相邻像素，只修正评分文件。原有的 Q17、Q26 仍可从 `--observations` 查到，重交相同处置不会重复入账。回归见 [观察与评分测试](../tests/test_v6_critic_observations.py)。

## 跨批次问题与复验

当样页从 1、6、26 换成 1、6、25，Q26 仍出现在新包 `pending_ids` 中。全项目先重放每份归档原件和处置，再检查本轮原页。未评分的发现、未整理原话、待复验 P0、缺少证据的 P1 都会阻断。旧的 `FM-01` 至 `FM-08` 沿用原定义。连续三页同色符号换义用 `code="SEMANTIC"`、`page_numbers=[14,15,16]` 和 `severity="P0"`，在主问题所在页记录一次。缺少必需模板职责用 `TEMPLATE` 和 `P0`。P1 若要保留，当前批次须有对应的独立观察，主控在 `retain` 处置里填具体 `evidence` 和 `reason`。

修复后重新构建、渲染和派审。独审在所涉及每一页的 `rechecks` 数组写入下列记录，`previous_event_sha256` 来自原发现所在的 `--observations` 条目。主控在对应页提交同一编号、级别、代码和 `action="resolve"`。仅换审或重渲染同一张图不会结案。

```json
{"issue_id":"Q26","previous_event_sha256":"<原事件摘要>","result":"resolve","observation":"右下角刻度与章名已相隔两行"}
```

原第 26 页移至第 25 页时，先按新页序重新通过门 1。独审复验和主控处置同时附 `page_mapping`，例如 `{"26":25}`，主控在 `evidence` 描述映射。系统核对新旧获批页标题。整页删除后用 `{"26":null}` 和 `withdraw`，在剩余页记录复核，须有新批准、原页标题消失、页数减少、撤销证据和独立复验。

消息损坏时，原 PNG 保存在 `06_output/review/originals/<sha256>.png`。由新派独审核对这些原图，在新回复顶层 `clarifies` 数组加入 `{"event_sha256":"<原消息摘要>","original_pngs":{"26":"<原图摘要>"},"reason":"原消息被截断，按原图重新逐页复查"}`。原图映射须与旧条目的 `original_pngs` 完全匹配。新回复覆盖原批次每页，复述已知问题及原级别。更正只解除格式待整理状态，已报 P0 仍须单独复验。回归见 [跨批次问题测试](../tests/test_v6_critic_issues.py)。

### 当单页阅读顺序被误记为跨页语义问题

单页装饰线未传达阅读方向可报 `FM-06`。只有跨页语义冲突才报 `SEMANTIC`，至少列出两张不同原页并使用 P0。收件后检查本轮结果，跨轮追溯用 `--observations`。页组或级别不合法的原话保留全部发现，状态为 `pending_organization`，不得评分。

1. 若旧版曾显示 `ready` 而重放失败，在更换审查包或覆盖渲染前，将完全相同的原话用原收件命令再提交一次。核对事件 ID 未变并已保存全部原图。
2. 单页 `SEMANTIC / P1` 误分类时，请原独审单独回传 `packet_id`、`context`、`issue_id`、`slide_number`、`original_code`、`code`、`severity` 和 `reason`。仅可更正为符合定义的 FM-05、FM-06 或 FM-07。有效分类、原页、原编号与既有 P0 不能借此改变。
3. 在同次渲染上派一名新独审，先独立复读原图，再核对更正。新独审须在原页逐项复述全部发现，使用更正后的代码。在对应的 `clarifies` 条目内添加 `reclassifications` 数组，逐条附上原独审更正对象。若收件前报告分类冲突，核对原话后由独审重新提交，不能代写。
4. 确认新包为 `ready`，完成模板对照，把两次审查共同确认的问题登记为 `open`。修订并重新构建、渲染后另派独审。复验的 `previous_event_sha256` 使用确认更正的**新包观察摘要**。原回执永久保留。


### 本地两阶段更正与复验

待整理时按 `recovery_guide` 保留同一轮渲染和完整原图。对仅有级别错误的项，同一代码提升到规定级别，仍须换上下文同图确认。旧的无效分类必须先更正，再修图。缺页或损坏则按原件补证。

1. 只在需要改码时，由原审回复 `packet_id`、`context`、`first_sha256`（初读的 `event_sha256`）、`original_pngs`、`reason` 和逐条 `reclassifications`。主控使用 `--amend-session $oldId --host orca --packet-id $oldPacket` 收取。原审确实失联且用户已明确裁定范围时，才可把同样结构的用户原答交给 `--manual-adjudication $verbatim --packet-id $oldPacket`。这条记录只允许更正指定误码，不能批准、替代看图或结案。
2. 新独审先独立看图、报告全部发现并封存初读。此时才向该独审提供更正或待复验清单。补充答复带新包 `packet_id`、`context`、新初读 `first_sha256`，另附 `clarifies` 或按原页号分组的 `rechecks` 对象。使用 `--supplement-session $newId --host orca --packet-id $newPacket` 收取。保留两个原文，任何不符都不能用重写原话修补。
3. 旧渲染已覆盖时，先确定旧派发、原答和所有原图可核。用 `--historical-viewer $newId --packet-id $oldPacket` 取得专供澄清的原图清单，随后用 `--historical-observe-session $newId --host orca --packet-id $historicalPacket` 和上一项的补充入口。此路径不会变更当前批准和渲染，缺件时必须恢复原件，重画不能冒充原图。
4. 每轮派审前主控先对照联系表、原页和警告，集中检查箭头压字、孤字换行、低对比、重复讲解与原模板承托。导航标记按含义判断。独审每轮仍按完整原页检查，包括与上一轮摘要相同的页面。未批准的视觉偏好不作必需职责。

Orca / dsh 优先通过 scripts/review_packet.py 的 --observe-session 和 --host 提取原答，保留 host_extracted 来源。主控转录使用 transcribed，向用户明确标注“主控转录，未经宿主核验”。原答顶层可选 overall_visual_friction 只记录整体观感，不计入问题数。
