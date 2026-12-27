# 1.3 隔离候选

新项目从大纲写入显式 schema_version 1.3，随后规格、QA、两份多槽清单必须同版。直接运行 validate.py outline / spec / qa。沿用 1.2 的 image_slots、具名槽和 --role coordinator。默认空项目仍是 1.1。候选没有 release.json，不可用于 migrate_deck 或 migrate_slots。

停写时在运行进程设置 PPT_DISABLE_13_WRITES=1。新建及更新候选使用的写入口拒绝执行，validate.py 仍可读回、定位缺件和检查既有证据。保留全目录、原版工具、清单及外部凭证，禁止把版本改回 1.2。恢复时只对已核对的隔离环境取消停写。历史恢复见 [登记工具和清单](history-v6.md)。

运行 `python scripts/contract_versions.py init DECK --outline draft.json` 导入明确标记 1.3 的未签大纲。仅允许尚无工作稿、交付或迁移证据的新项目。
