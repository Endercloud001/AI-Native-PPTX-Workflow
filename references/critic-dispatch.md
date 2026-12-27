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

## 先存原话，后交评分

独审的 `observation` 事件把逐页 JSON 的原始字符串保存在 `text`。下面只展示其中一页。按 `page_facts` 里的原页码、PNG 摘要和实际分辨率填写，每页出现一次。无问题的页面将 `issues` 填成空数组。

```json
{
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

主控先执行 `--observe`，再用 `--observations --json` 查看每批的 `raw_path`、原消息摘要、逐页记录、问题和格式错误。无法解析的原话仍在原路径，状态为 `pending_organization`。签名原话不可直接修改，证据需补全时重新派审并保留旧记录。中断后以同一事件重试收件。

`ready` 只表示可以提交评分。涉及细字、颜色或压线争议时须回到原尺寸 PNG，`viewed_px` 填实际查看尺寸。仅写“已覆盖”“ok”等内容会被拦截。主控的 `--review-file` 须带上当前 `observation_id`，逐页列出原问题编号和对应处置。错误取色导致写评失败时，从原图重取相邻像素，只修正评分文件。原有的 Q17、Q26 仍可从 `--observations` 查到，重交相同处置不会重复入账。回归见 [观察与评分测试](../tests/test_v6_critic_observations.py)。
