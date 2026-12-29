# V7.0 用户验收评审包

**工程验证通过，等待用户判定。** 终态 18 组共 1,678 项通过，0 失败，0 错误。5 项默认跳过的用例均在专项中通过。真实用户的 Gate 1、Gate 2 和 A/B 制稿对照尚未执行。当前没有推送、PR 或 main 合并。

| 核对项 | 本地记录 |
|---|---|
| 分支与基线 | `feature/workflow-v7.0`，基线 `3b00bf0` |
| 验收版本 | 受测提交 `58c39d7`，代码集成 `d22be9c`。后续仅补发现记录和验收证据。最终合并 SHA 见 [#94](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/94) 的阶段评论 |
| 改动规模 | 含本包新增 40 个文件、修改 56 个文件。新增与修改的测试模块各 10 个，按文件与函数名计新增 91 个测试函数、替换旧断言 1 个，净增 90 个 |
| 兼容与隔离 | 保留 1.3 可选扩展，覆盖 1.0–1.3 历史读取。三份入口各 109 行，字节一致。冻结清单和 vendor 无差异 |
| 证据 | [分片计数、跳过用例和文件摘要](v70-evidence/results.json) · [回放方法](V7-00.md) · [实机与模拟注错命令](V7-09A.md) |

## 先看放映结果

[六页静态联系表](v70-evidence/static-six.png) 展示合成夹具。下图是 WPS 实际放映同一页的第 0、1、2 击和第二页首帧。第一击出现红块，第二击红块消失、蓝块出现。另两组对照为[保留红块](v70-evidence/reveal.png)和[红块变灰](v70-evidence/dim.png)。

![WPS 的跨击隐藏与翻页](v70-evidence/hide.png)

- 终态批次 `9fa480` 的 18 份 JUnit 合计 1,683 项。第 14 组的 3 项桌面测试和第 17 组的 2 项历史测试另跑。只读矩阵 99 项通过，另跳过 3 项桌面测试。专项与分片有重叠，不相加。
- WPS 三页、六页静态测试 2 项通过，两套样稿与终稿共 14 张静态页、4 张联系表。逐击 3 项同轮首次通过，含保持旧图片打开时再次渲染。对比上轮成功批次，18 张静态图片和 4 组各 5 张放映图片共 38/38 摘要一致。
- 合成反例中，第二击在第三击目标区提前露出 16×36 像素或相邻边界的单个像素均被拒绝。四边各一个抗锯齿像素在合法隐藏和变暗时共 8 例均放行。反例使用手绘像素，合法后效经过真实 WPS 放映。
- 原始分片和实机日志位于本机 `C:/p95b/`。审批事件、独审答复和预测题时序使用隔离夹具。实测原稿、用户原话、会话库和本机原始日志均未放入本包。

## T1/T2 回放与切片索引

两轮各 18 页。回放前后，排除 Office 锁文件的 2,323 个文件及包含锁文件的 2,324 个文件分别保持相同摘要。以下页码描述历史样本中检出的缺陷，原稿未重写。各票已在本地集成，GitHub 票据留待验收后的发布流程关闭。

| 切片 | 合入或证据 | 可复核结果 |
|---|---|---|
| [V7-00](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/85) | [1411273](V7-00.md) | T1/T2 原生点击 17/38，脱敏合成输入与真实回放分开 |
| [V7-01](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/86) | [3d0f0a6](../references/typography-pairing.md) | T1 伪粗 0。T2 的 SVG 与 PPTX 各命中 72/72，mono 展示体阻断，P14/16 为整页三族冲突。P14 第三族在卡外标题 |
| [V7-02](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/87) | [2f099ba](V7-02.md) | T1 首项静置在 P3/4/7/9/11/12/13，图文分离在 P5/17，P14 一击四答。T2 P14 空首帧，P7/9 碎击 |
| [V7-03](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/88) | [7f615bf](../references/diagram-patterns.md) | 641 枚双语图标。两轮各 14 枚星，P5/17、P14/16 同壳。T1 四页共 8 组链，T2 无链告警 |
| [V7-04](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/89) | [c698312](V7-04.md) | T2 双栏 5/13，P12–13 相邻，P14/16 十字，P5/17 三圆。未用的 03/04/06/11 均通过校准复验 |
| [V7-05](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/90) | [383c1b1](../references/design-review-checklist.md) | 九条原话在临时夹具导入。末条缺失、被改写、待验证或证据过期均拒交。独审新增 FM-09 至 FM-12 |
| [V7-06](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/91) | [de752b8](V7-06.md) | T2 存档 56 帧及 38 次变化通过验证。T1 只读包内事件。逐击归档绑定当轮渲染 |
| [V7-07](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/92) | [4aeebd8](V7-07.md) | 重选 P18 保留批准，P2 撤销。T2 三张章节页中轴偏差 0.5 px。原 T2 四页泄漏制作备注，新合成稿零泄漏 |
| [V7-08](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/93) | [fad1b3f](V7-08.md) | 三份入口同步。独审后的回归与修复见下方两轴记录 |
| [V7-09](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/94) | [12f9c22](V7-09-discovery.md) | 一轮扫描，选中 1 项，保留 2 项后续研究 |
| [V7-09A](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/95) | [d22be9c](V7-09A.md) | Open、Export、Run 的同一双码错误从 0/3 可定位到 3/3。清理异常不再覆盖首次失败 |

## Standards

**未决阻断 0。** 首轮发现交付检查途中新增返工可能绕过门禁。`46b181d` 增加轮次、台账和回执的前后快照，允许同摘要中断恢复，并保留发布与签收两次逐击摘要复核。后续复审确认现有生产调用直接传递后效数据。#95 的 PrintWindow 固定标识由 `58c39d7` 恢复，普通同文异常只报类型。[首轮与后续记录](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/93)

## Spec

**未决阻断 0。** `46b181d` 修复跨击后效误拒和嵌套卡片识别，`45ae218` 修复组内空隙泄露和同文标题降级，`aeaa3e3` 统一半开区间并修复四边误拒、贴边漏检。#95 先由 `55fd368` 处理真实 COM 异常，再由 `58c39d7` 补齐发现实验中的原始 RuntimeError 四元组。两种输入保留外层和内层码，未解析自由文本。[增量评审记录](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/95)

## 自主发现与验收边界

- [扫描记录](V7-09-discovery.md)涵盖架构、外部范式与环境复盘。参数化图示需按结构分批验证，见 [#96](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/96)。语义推荐缺独立标注集，见 [#97](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/97)。两项均未进入本轮代码。
- WPS 曾出现放映工具栏入镜，触发像素拒绝。早期 COM 异常的根因仍未知。此次提升的是错误定位能力，不能据此判断故障率下降。区域差分无法分辨同一像素重叠效果或从首帧就存在且始终不变的内容。
- 旧稿 T2 的 13 页统计中 11 页可自动识别。layout_11 已验证转换与内孔像素，未做宿主截图等价比较。T1/T2 尚有 20/17 项对比度需要采样。返工首录完整性和观察真实性仍需人工核对。Orca 来源适配使用合成只读库，盲审隔离状态仍为 unknown。
- **用户待判定的是工程版本能否进入发布流程。** 真实 A/B 验收需使用同一任务分别制作对照稿，保留真人大纲批准、样页批准、逐页独审及返工台账，核对第九条要求、首帧读题态与命令可读性。当前没有这组真人验收证据。
