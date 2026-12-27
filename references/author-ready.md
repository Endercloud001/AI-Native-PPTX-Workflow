# 交接前核对

用 `python scripts/handoff.py DECK --assign task.json --json` 发布作者页段。项目内 task.json 指定 task_id、coordinator 和 roles，每个页段指定 role（样页 art_director、其他页 author）、执行者 id、原页号 pages、相应 writes 与同一计时起点的 interval 整数秒区间。完整例见 tests/test_v6_ready.py。并行作者页段互斥，同人不能重叠计时。只给作者相应 SVG 写入权，共享文件由主控更新。

中断后用 --resume 摘要核对最近一次分派，拒绝缺失或已变的媒体、研究锚点、审批、审阅派发及待修项。发现变化后重新派发，--assign 追加 --before 上次摘要。attempt 累计次数，elapsed 为区间并集，overlap 为重复计时。独立看图与签收须另走审查包，交接不授予签收资格。

## 作者设计卡

遇到复杂页面时主控主动设置，用户无需开关。任务示例为 `"design_cards": true, "complexity": {"1":"hierarchy","2":"prediction"}`。中文数字与条件争夺主次用 hierarchy，多对象比较或符号跨页用 comparison，先问后揭示用 prediction。每类仅首次发一张，普通页继承样页。问句保留悬念，陈述题突出结论。溢出 overflow、换义 legend_changed、裁主体 subject_cropped 交回主控重排，只有批准依据变化才重走相应门。新复杂类型先内部复核。自制正反例只入作者包，独审包不读卡片，留出测题单独保存。
