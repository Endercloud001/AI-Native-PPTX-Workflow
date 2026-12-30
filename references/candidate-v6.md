# V7.1 新稿与 1.3 数据契约

V7.1 沿用工具中称作 V6 的 1.3 格式。字体分槽、版式标记、逐击编排和制作备注继续可选。新字段按需使用，无需给已有项目批量补值。

| 文件 | 何时查看 |
| --- | --- |
| `02_outline.json`、`03_spec.json` | [区分分类和必显条件](claim-evidence.md)时，在门 1 确认 `category_tags`、`visible_conditions`、`condition_scope`，并将获批字段原样带到规格。 |
| `03_spec.json` | 正文需要[改编已批准的模板结构](layout-decision.md)时，查 `layout_decision.semantic_override`。 |
| `05_qa/qa_report.json` | 在[本轮实图](contrast.md)核对 `auto_contrast_checks` 与 `contrast_review`。旧报告沿用已有记录。 |

主控将大纲草稿放进项目的 01_sources/draft.json，省略 schema_version、evidence_mode、approved_by_user，自动执行一次 `scripts/contract_versions.py init DECK --outline DECK/01_sources/draft.json`。命令写入未批准的 02_outline.json 和 .workflow.json。规格沿用大纲版本，QA、两份多槽清单必须同版。沿用 image_slots、具名槽和 --role coordinator。指定模板先[选原页](template-preselection.md)，无模板直接写草稿。

默认使用[本地记录](trusted-events.md)。组织要求可验证身份时由代理在新建命令追加 --signed。既有项目保留原版本和文件，包括 .workflow.json。未标注的历史 1.3 仍需签名。禁止直接把旧大纲当新稿初始化或改写策略。历史 1.0 只读，1.1 和 1.2 使用各自的原流程。新稿默认值不改变迁移登记，1.3 不可用于 migrate_deck 或 migrate_slots。

停写时在运行进程设置 PPT_DISABLE_13_WRITES=1。新建及更新 1.3 使用的写入口拒绝执行，validate.py 仍可读回、定位缺件和检查既有证据。保留全目录、原版工具、清单及外部凭证，禁止把版本改回 1.2。恢复时只对已核对的隔离环境取消停写。历史恢复见 [登记工具和清单](history-v6.md)。
