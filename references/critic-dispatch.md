# 1.3 独审派发与改派

主控按构建、渲染和原始页序发包。同一份样稿的两张图可能对应第 3 页和第 1 页。示例中的整页 PNG、联系表、事实锚点、规格和检查表都在签名覆盖范围内。包内只填附件、原页、尺寸、锚点 ID、未决编号和分工，不预填观察、结论或评分。独审只读。

## 派发

在仓库根目录准备绑定。按实际署名重复 `--author`，涵盖当前批次的所有制稿人。

```powershell
$python = '.\.venv\Scripts\python.exe'
$deck = 'decks\<slug>'
$people = @('--author','Maker','--critic','Reader','--coordinator','Owner','--isolation','fresh_read_only')
& $python scripts\review_packet.py $deck @people --binding --json
& $python scripts\review_packet.py $deck @people --event <reviewer-event-id> --json
& $python scripts\review_packet.py $deck --status --json
```

两条派发命令之间，由有权核对项目、制稿分工和隔离会话的外部服务签发 `reviewer` 事件，把第一条输出原样放入 `binding`。适配器见 [trusted_events.py](../scripts/trusted_events.py)。除标准事件字段，必须含独审的可信 `actor`、隔离上下文 `context`、看图能力 `can_view: true` 以及 `creator_contexts`。最后一项以全部作者和主控身份为键、各自的上下文 ID 为值。服务必须从实际调度记录和授权范围核对这些字段，不能照签作者提供的角色表。无身份凭据、缺查看能力、独审与作者或主控共用上下文时保持待审。

第二条命令返回 `packet_id`。同一事件与参数重试返回原编号和首次签发时间。如在写入派发历史后中断，原命令可修复派生的审查包和渲染记录。换图或换包后重新渲染。旧请求不能恢复新批次的签发权。

## 收件与改派

```powershell
& $python scripts\review_packet.py $deck --observation-binding --json
& $python scripts\review_packet.py $deck --observe <observation-event-id> --json
```

独审在隔离上下文返回消息。上游签发 `observation` 事件，绑定第一条输出，沿用独审身份、上下文和看图能力。主控执行第二条命令接收原始消息。收件只证明收到签名消息，仍须检查内容和逐页评分。主控写评时带上 `observation_id`。

待收件时如需更换独审，在两条派发命令都加入 `--supersedes <原 packet_id> --reason "改派原因"`，并更换独审者和签名事件。改派后旧包不能再接收消息。上一个批次缺回执时，即使重建也要显式改派。状态查询列出历次 `pending`、`received` 或 `revoked`，附原页、身份与撤销理由。

派发历史保存在 `06_output/review/dispatches.json`，原始消息保存在 `06_output/review/observations/<packet_id>.json`。原事件与签名须由外部服务保留，校验时会重新核对。回归见 [派发测试](../tests/test_v6_critic_packets.py)。
