# 旧稿恢复

运行 `python scripts/history.py 1.1` 或 `python scripts/history.py 1.2` 取得原工具、激活提交、清单摘要和入口。1.0 只读，先用 migrate_deck.py 预览。旧批准仍由原 approved_reply 语法复检。1.1、1.2 的原清单 Git blob 均为 f6e6383c9d0dd269124676babaefbb3347d710ce，保留 references/failure-modes-checklist.md，每份报告继续核对实际字节（含换行）。

仅在隔离副本保留完整历史。1.1 工具 4390cf5 需要激活点 4521d58，1.2 工具 39cd373 需要 760ac83。先核验原清单与登记，恢复对应激活版本的工具和原清单，禁止修改登记。运行对应入口加项目副本路径和 --recover，回滚用 --rollback 批次 --tool-version 上一版完整修订。原始输入和已签收输出单独只读保存。缺历史先恢复完整 Git 对象，工具不同回到相应激活点，清单不同恢复原字节，不能由新工具代写。

`python -m pytest tests/test_v6_history.py` 只在临时目录用原 Git 对象创建隔离历史，注入替换中断，调用真实守卫、恢复和回滚。当前检出两条迁移写入保持关闭。
