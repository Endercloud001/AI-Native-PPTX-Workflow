# 1.3 会话记录与签名

默认由主控保存当前展示后用户的原话。先完整展示 `show-1` 或 `show-2` 返回的内容并结束当轮。仅接受用户随后对这次展示的直接回复，不能使用引用、转述、其他项目消息、预授权或上次的同意。用户不必输入编号或口令。

```powershell
& $py scripts/approvals.py approve-1 $d --snapshot $snapshot --reply $reply
& $py scripts/approvals.py approve-2 $d --snapshot $snapshot --reply $reply
```

两条分别在相应门使用。主控逐字传入原消息，核对 decision 和批准标志。只有 approve 可推进。modify、reject 和 clarify 均不批准，按原话改稿或澄清后重新展示。相同快照相同回复可恢复中断，冲突须重新展示。只改布尔值、丢失或篡改回执都无法交付。

本地事件的 channel 是 local，项目、门次、快照、展示内容摘要、登记时间和原话保存在 `06_output/review/local/`，独审流程见[派审](critic-dispatch.md)。这是会话留痕，登记时间来自本机。它无法认证说话人、证明消息实际到达时间或抵御能改写全项目的操作者。宿主负责真实展示、会话隔离和原文传递。

## 仅严格项目

建稿时显式选择 `--signed` 或恢复无策略字段的历史 1.3 时，所有消息继续走下列验签流程。两道门分别使用 `scripts/approvals.py approve-1 DECK --snapshot TOKEN --event EVENT` 和 `scripts/approvals.py approve-2 DECK --snapshot TOKEN --event EVENT`。缺少签名时不能改走本地路径。

独立的批准者或上游消息网关持有 OpenSSH 私钥，制稿环境仅可读。管理员在 Windows 的 C:/Program Files/PPTWorkflow/events 或 Unix 的 /etc/ppt-workflow/events 配置只读 allowed_signers，每行写入「项目摘要.decision.获权账号 公钥类型 公钥」，仅使用精确主体，隔离审查使用独立的 reviewer、observation 身份。保护目录和工具、禁止作者写入或提交任意待签载荷。测试密钥不得登记。每个项目摘要来自 show-1 返回的 binding.project（规范化项目路径），迁址需要重新绑定。

上游将 show-1 或 show-2 展示内容和完整 binding 一起交给目标用户，保留消息 ID binding.reply。仅当已登录用户实际回复那条消息，按原文生成 UTF-8 的 EVENT.json，包含 channel production、project、kind decision、id EVENT、actor 获权账号、at 带时区实际事件时间、text 原句、binding 原对象。账号和 ID 用 1 至 128 个 ASCII 字母、数字、下划线或连字符。上游对事件 ID 去重且拒绝覆盖，使用 `ssh-keygen -Y sign -f PRIVATE_KEY -n ppt-workflow-production EVENT.json`，将原文及 EVENT.json.sig 原子投递到受保护目录。隔离看图还要绑定 context 与 can_view。相同 ID 不可分配给其他事件。

主控执行 `python scripts/approvals.py approve-1 DECK --snapshot TOKEN --event EVENT`，门 2 同理。没有签名或信任根时保持待核。断开时停止投递，保留历史验证材料只读。凭证损毁时从可信备份恢复后重试，撤销签名者会阻断依赖它的历史复核。隔离测试替换受信目录与签名命名空间，不提供生产切换参数。
