# 讲解图示的八种骨架

先写出听众要判断的差异。遮住英文标签，检查观众能否指出分界、变化方向或例外。图标只标识实体，关系由位置、连线和尺度表达。

| 选用场景 | SVG 骨架与摆放 | 遮住标签后应能指出 |
| --- | --- | --- |
| 会话边界容器 | 两个错位的圆角 rect 分别装消息条，跨框连线在边界止步，只有导出的文件图标穿过缺口 | 哪条消息被隔离，什么能带到下一轮 |
| 状态机与反馈闭环 | 三个状态节点排成三角形，成功出口向右，失败的曲线箭头回到检查点 | 失败回到哪一步，哪一步能退出 |
| 泳道与看板 | 水平 line 分出责任人，竖线标状态，单张任务卡用虚线保留旧位置 | 谁接手，哪一列积压 |
| 时间标尺与钟面 | 长轴刻真实日期，事件向下投影，局部钟面用扇区标出截止窗口 | 哪段等待最长，截止点是否越过 |
| 凭据与账单对比单 | 对齐两张票据的项目行，用一根括线连出金额差，缺项处留空槽 | 哪一行多收或漏记 |
| 代码 Diff 卡 | 等宽行对齐，左边栏用减号与加号区分删增，改变的字符下方加短线 | 改动在第几行，替换范围多大 |
| 阶梯里程碑 | 相接的 rect 逐级抬升，每级平台只放一个交付物，未达成级用虚线轮廓 | 当前站在哪一级，下一次交付是什么 |
| 权重天平 | 三角支点托住倾斜横杆，两侧托盘按相同比例堆砝码 | 哪侧占优，移走哪个砝码会改变结果 |

## 从检索到检查

在仓库根目录运行。检索按英文词、中文标签及类别匹配，返回仓库相对路径。嵌入输出可直接放入页面的 SVG 分组，用外层 translate 定位，保留内层 data-icon。

```powershell
.\.venv\Scripts\python.exe -B scripts/icon_catalog.py search "security hook shield" --limit 6 --json
.\.venv\Scripts\python.exe -B scripts/icon_catalog.py embed templates/icons/chunk-filled/shield.svg --color "#FFFFFF" --size 40
.\.venv\Scripts\python.exe -B scripts/validate.py svg decks/<slug>/04_slides --json
```

同页重复图标触发 DUPLICATE_ICON_IN_SLIDE_WARNING。为稳定的页脚波浪或徽标单独包一层 `<g data-brand-mark="true">`，只包品牌元素。未标注的内容图形按路径命令与相对坐标比较，平移和等比缩放仍可匹配。组合跨至少 3 页或共出现至少 6 次时，REUSED_VECTOR_COMBINATION_ERROR 作为非阻断告警列出各文件次数。两个页面各有至少 3 个几何元素且带位置的多重集 Jaccard 大于 0.85 时，IDENTICAL_SLIDE_SHELL_WARNING 给出文件对。单文件调用只能检查页内复用。

1.3 大纲可用 `visual_strategy.icon_count` 记录计划图标数。10 页以上（含 10 页）的 live_talk 没有外图或生成图且计划图标不足 6 个时，在 Gate 1 说明纯矢量方案如何支撑讲解，或列出将采用的不同图标与关键示意图。
