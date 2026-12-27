# Workflow V6 无人值守工程验收

> 本文保留原验收时的版本和发布结论。后续默认路径及其独立验证见 [V6 新稿验收](V6_DEFAULTS.md)。

**工程验收通过。生产仍关闭。** 分支 `workflow-v6`，起点 `2337fa4`，受测实现 `22c4ef2`。未推送、合并、改默认版本、创建迁移登记或写入真实制稿目录。见[逐票索引](V6_ISSUES.md)、[回归分组](v6-evidence/regression.json)、[包与实图摘要](v6-evidence/host.json)和[独立图审原始交接](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/79#issuecomment-8129770991)。

## 自动化判据

| 项目 | 结果及复验位置 |
| --- | --- |
| 全量 | 78 个文件，17 组，收集及 JUnit 去重均为 1290 项。首轮 1289 通过、1 失败，组 6 在 WPS 报 Open.Close。将使用桌面宿主的 0、2、6、7 组互斥后重跑整组 6，52/52，退出 0。合计 1290 通过，0 跳过，所有组末次退出 0。首轮整体退出 1，未计作一次全绿。 |
| 早期修复 | 开发中首套 1035 项发现 JSON_PARSE、画布传参、错版路径诊断和一次 Windows 目录改名占用。修正前三处，全数单独复跑 4/4，历史改名反例保持原样。原件换页、签收重写、全稿派审误取样页回执和放映记录漏传均先失败后修复。 |
| 版本 | 两组真实激活历史通过隔离中断、恢复和回滚。工具 4390cf5 / 39cd373，激活 4521d58 / 760ac83。当前 require_release、require_upgrade 分别关闭于 #37、#46。清单、原契约、登记、上游和模板与起点无差异。1.3 仅显式使用。 |
| 双门 | 22 句 × 两门，44 个语境，指定语料误批 0、明确批准重问 0。隔离 OpenSSH 实签验证和冒名、过早、换门、换项目、换内容、丢指针、并发、冲突及只剩标志的反例均通过。 |
| 独审 | 评分失败后仍能找回第 17、26 页问题。移走 P26 仍阻断，跨页换义、撤审、旧图和未决 P0 分开核对。新图复验、累计历史、换包和严格 QA / 签收 / 恢复同判见组 11–13。 |
| 模板 | 三页和六页均跑真实原生转换，隔离事件下 Outline、Spec、SVG、QA 严格检查 4/4，逐页备注、原生文本、媒体与动作复核。错标题、长文、字体、旧报告、图像替换和选满样页均受阻。三源首稿漏导航 P03–05，3/6 页对及 2/3 职责，拒签。新包复验 6/6 及 3/3，加入红线仍拒签。 |
| 导航和计量 | 入口三镜像逐字节相同，92 行。合成 24、72、120 包和 30 次长稿计划仅验证方法，未运行付费实验。五对热缓存基线见[读取成本](../references/review-cost.md)，无证实收益，保留重复核验。 |

## 真实宿主与独立观察

本机 WPS COM 可用，PowerPoint 未登记，PATH 中未找到 LibreOffice 和 Poppler。WPS 导出了[三页样本](v6-evidence/pilot-sheet.png)、[修订六页样本](v6-evidence/story-sheet.png)及原版截图。样本是隔离的工程夹具。研究锚点、上游身份、自动评分和受控测试帧只验证流程，不构成真人批准或生产签收。默认生产命令复查六页夹具返回 RELEASE_EVIDENCE，退出 1，符合预期。

- [实机编辑后](v6-evidence/pilot-edited.png)第Ⅱ章为“能量的转移”。另三章、标题、编号、两条分隔线、各对象位置和逐页备注未变。
- 独审先看成品再对原版。右下红方块与原版同比例，撤销疑点。双栏负例有两处 POWERPOINT SHOWCASE，修订图均已清除。独审指出数气泡不能直接推断气体体积，已把结论改为“本次观察中，光照组气泡数更多”。重跑后第 1–5 页 PNG 摘要相同，第 6 页更新。未决 P0、P1 均为 0。
- 修订包摘要以 2451f5864610 开头。[首帧 94 ms](v6-evidence/story-first.png)未见答案，141 ms 执行一次 Next，[1204 ms 采样](v6-evidence/story-revealed.png)两行答案均可见。原生时序核对同一点击组。两次采样不判定中间逐帧入场先后。host.json 的 coverage.native 是放映前静态审计，host_timing 保留 unverified，实机帧单列于 playback。

## 复跑与恢复

在本工作树根目录运行。全量分组的命令、退出和 JUnit 位于 `.cache/v6-temp/verification/`。宿主测试使用独立桌面时段，勿与其他 WPS 实例共享。pytest 会清空指定的临时目录，复跑前如要留存现场应使用新目录。

```powershell
$t = [IO.Directory]::CreateDirectory((Join-Path (Get-Location) '.cache/v6-temp/replay')).FullName
$env:TEMP = $env:TMP = $env:TMPDIR = $env:LOCALAPPDATA = $t
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
$py = '.\.venv\Scripts\python.exe'
& $py scripts/verify_v6.py
# 单组复跑示例
& $py scripts/verify_v6.py 6
& $py scripts/history.py 1.1
& $py scripts/history.py 1.2
& $py scripts/trials.py --count 24
$env:V6_TEST_HOST = '1'
& $py -m pytest tests/test_v6_pilot.py -q --basetemp .cache/real3 -o cache_dir=$t/cache3
& $py -m pytest tests/test_v6_coverage.py -k test_six_pages -q --basetemp .cache/host6 -o cache_dir=$t/cache6
& $py tests/v6_host.py wps edit .cache/real3/test_three_pages0
& $py tests/v6_host.py wps play .cache/host6/test_six_pages0
Remove-Item Env:V6_TEST_HOST
# 生产信任根拒绝工程事件，预期退出 1
& $py scripts/validate.py qa .cache/host6/test_six_pages0 --json
```

候选停写用 `PPT_DISABLE_13_WRITES=1`，保留原包、清单、上游原件和签收证据，可继续只读诊断。恢复方法见[候选入口](../references/candidate-v6.md)、[历史恢复](../references/history-v6.md)和[上游信任部署](../references/trusted-events.md)。切回生产仍须独立部署信任根、两次真人决定、实际渲染、独立观察和主控复核。30 页推广另验七维至少 85 分、P1 至多 2 项，需真实多模型和用户成本数据。
