# 原生动效编排与逐击核验

动效提示只用来挑选复看页。答案是否抢在讲解前出现，要在同一场放映里量出画面和声音的时间差。

## 从计划到原生包

1.3 每页可沿用默认动效，或选择 `group_animations` 与 `choreography` 之一。前者按顶层 SVG ID 设置 `order`、触发、时间和后效，同组多动作放入 `effects`。后者覆盖默认动画，适合有读题态、逐答揭晓和原位替换的页面。以下为 `03_spec.json` 中单页的局部字段。

```json
{
  "choreography": {
    "stage_0_visible": ["prompt"],
    "beats": [
      {"beat": 1, "groups": ["photo", "caption"]},
      {"beat": 2, "groups": ["answer-a"], "intent": "reveal_answer"},
      {"beat": 3, "groups": ["answer-b"], "intent": "reveal_answer"}
    ]
  }
}
```

每个对象都要对应唯一的顶层 SVG ID。这里首帧显示题目，第一击同时出现图片和图注，后两击各揭晓一项答案。`beat` 从 1 连续编号，禁止重复入场。每击只用 `groups` 或 `swap_in_place`。例如将第三击改成 `{"beat":3,"swap_in_place":{"out":"answer-a","in":"answer-b"}}`，前一项须已可见，两个对象由作者在 SVG 中对齐。原生包会复核点击、顺序、对象及进退场类别。检查首项静置、图文拆击、同击多答、空首帧和碎击。

## WPS 抓帧

样稿与全稿分别判断。所选页含编排时执行对应的 [WPS 抓帧命令](workflow-commands.md)，其他 1.3 页面可选。按 `05_qa/qa_report.json` 的 `playback.frames` 核对每页第 0 帧至第 K 击和 `allsteps.png`。图片位于本轮 `05_qa/<render_id>/`，以报告的相对路径为准。每次点击都要核对预期组的变化、未来区域是否提前揭晓以及其他区域的意外变化。保留同一批次的静态图和放映图。

放映要求 Windows WPS、Qt5 窗口和 16:9 画布。完全重叠的变化难以独立归因，首帧起始终可见的答案也不会产生差分。独审必须看首帧及每次揭晓，[预测题独立观察](fulfillment.md)仍需另交。下方的声画测时用于排练，和逐击审批取证分别记录。

## 计划与原生包的差异

`validate.py spec --outline` 会把计划阶段的提示标为 `evidence=plan`。没有章节信息时只查单页入场。规格里的 `group_animations` 可以直接数出明确声明的自动入场组数，方向和继承全局动画的其他组要到构建后再查。

启用动效的 `build_pptx.py --json` 会在发布前读取本轮原生包。结果里的 `motion_audit.pages` 并列显示计划和原生值，`motion_audit.warnings` 以原生值为准。例如规格显式声明 4 组，另 1 组继承全局动画，`planned_automatic_entrances` 为 4，`automatic_entrances` 为 5，构建成功并提示复看该页。静态构建和 `--no-motion` 不增加这个字段。

## 单独复查已构建的包

从仓库根目录执行，示例里的 `$project` 指向当前项目。脚本只读，默认查 `06_output/deck.pptx`。所有文件都放在这个项目中，命令行的相对路径从当前工作目录起算。

```powershell
$project = "decks\示例"
.\.venv\Scripts\python.exe scripts\motion_audit.py "$project" --json
.\.venv\Scripts\python.exe scripts\motion_audit.py "$project" --pptx "$project\06_output\pilot.pptx" --json
```

脚本用 `02_outline.json` 的 `section` 和 `page_type` 确定正文区间，从 `03_spec.json` 读取每页计划转场及默认值。输出的 `planned_transition` 是计划，`transition`、`direction` 和 `automatic_entrances` 来自实际放映顺序中的原生 XML。原生 `pull` 对应规格中的 `uncover`。`reveal` 的首选分支和备用 `fade` 合计一次。

有本轮构建记录时，按记录核对包摘要、输入和原页映射。没有对应记录时，`build_id` 为空，默认按全稿原页升序对应。诊断选页包须传与构建时一致的 `--slides 8-10,14`。无记录时脚本只能核对页数和所选原页，无法从文件名还原选页来源。

| 提示 | 复看范围 |
| --- | --- |
| `FREQUENT_TRANSITION_WARNING` | 同章连续五张正文的四个相邻转场类型全变。连续六页五变会列出两个重叠的五页区间。 |
| `DIRECTION_REVERSAL_WARNING` | 相邻正文的原生方向相反，例如第 8 页向左推、第 9 页向右拉。原生转换器省略方向时，`pull`、`cover`、`wipe`、`reveal` 默认向左，`split` 默认向外。 |
| `EXCESSIVE_AUTO_ENTRANCE_WARNING` | 单页至少五组自动入场。每个 `presetClass="entr"` 的 `afterEffect` 或 `withEffect` 计一组，排除交互序列、点击触发和组内的子动作。若原生时间线有两条兼容分支，只取首选分支。 |

换章、章节页、封面、目录、结束页和跳过原页都会打断跨页比较。单页入场数逐页独立核对。`warnings` 中的 `pages` 都是原页。这三类提示与规格检查中的动效单调提示独立，出现提示仍返回 0。输入损坏、与已登记的包不符或测时记录无效会返回非零并列出 `errors`。

## 再对照实机放映

1. 使用上一步的原生包在放映模式下排练。保留原始录音和画面，记录宿主版本、场次、计时起点、采样间隔和可回看的文件位置。单独写下观察者对换向、抢答或卡顿的判断。
2. 用同一个时钟定位答案首次可读的画面和讲者开始说明该答案的声音。逐项记录原页、答案文字、对应讲解语句及两个非负整数毫秒值。翻页点击、动画设计时长、静态缩图和模拟播放都不能充当实测。
3. 建立 UTF-8 文件 `05_qa/playback.json`，只含下表字段。将采样细节或原始记录索引写在 `method` 中。没有实测时省略 `--playback`，输出为 `not_supplied`。

| 层级 | 字段 | 填写内容 |
| --- | --- | --- |
| 文件 | `kind`、`host` | 固定 `host_playback`。宿主填 `WPS`、`PowerPoint` 或 `LibreOffice`。 |
| 文件 | `pptx_sha256`、`method` | 本次放映文件的 SHA-256 小写十六进制值，以及测量方法和时钟基准。 |
| 文件 | `observations` | 至少一条测时对象组成的数组。同一页多个答案分别记录。 |
| 每条测时 | `slide_number`、`answer`、`explanation` | 原页正整数及两段非空文字。 |
| 每条测时 | `answer_ms`、`explanation_ms` | 画面首次可见时刻与对应讲解开始时刻，单位均为毫秒。 |

```powershell
.\.venv\Scripts\python.exe scripts\motion_audit.py "$project" --playback "$project\05_qa\playback.json" --json
```

`delta_ms = answer_ms - explanation_ms`。负数表示提前，`early` 为真。零表示按当前采样精度两者同时出现。结果标明 `reported_not_verified`，脚本只复算录入的数据，无法确认现场是否真实发生。命令不会写入审批、审查、签收或发布记录。


## 2026-12-28 实机放映记录

本次排练在 Windows 上用 WPS 12.0 窗口放映六页原生练习包。第 1–5 页连续换四次转场，第 2→3 页向右转向左，第 3→4 页再向右。第 4 页的揭示与兼容分支计一次。第 6 页进入新章节。第 2 页的五组自动入场最终揭示九箱各七件的答案。

**画面观察与测量**。以调用放映窗口的下一页动作前为单调时钟零点，同时采集该窗口及 Windows 音频输出设备的播放位置。用 Microsoft Huihui 合成讲解“六十三。九箱样品，每箱七件，合计六十三件。”音频为 22,050 Hz 单声道，测量起点包括 4 秒引导静音，跟踪的是音频设备报告的位置。没有录制真人声音，也没有测量扬声器至听众的声学延迟。

| 观察 | 原第 2 页的实测结果 |
| --- | --- |
| 第 78 帧 | 2,701–2,712 ms，答案区域为空 |
| 第 79 帧 | 2,731–2,744 ms，首次看到淡色的 63 |
| 第 89 帧 | 3,056–3,068 ms，深绿色 63 清晰可辨 |
| 讲解开始 | 第 91,584 个样本在 4,167–4,171 ms 两次设备读数之间到达 |
| 判定 | 按首个可见帧与起声读数的采集结束时间算，答案早 1,427 ms。即便取深色字出现的时刻，也早约 1.1 秒 |

这是一次受控排练，时差只适用于该包和本段音轨。播放证据随本地实验目录 T19 保留，含 rehearsal.pptx、narration.wav、measurements3.json、capture3/answer-078.png 至 answer-089.png、playback.json 及 audit.json。第 1、2 轮为窗口与取样范围校准，最终使用完整覆盖两位数字的第 3 轮。CLI 只读入观测记录，不代替现场采集。

- 原生包 SHA-256 为 `58c6f6ee031f0180b4c3caf5dac4cbce38df1a5d5707d1d06e01baecce97cb66`。
- 原始采样记录 SHA-256 为 `6880d0189a39b1af8117812dd61d33be73238d867110821ae4f5965970dc971a`。
