# AI Native PPTX Workflow · V7.0

在 Windows 工作区里说“制作一份 PPT，给新同事讲报销流程，先让大家猜谁审批，再逐项揭晓答案”。代理整理来源、设计页面并生成可编辑的 `.pptx`。通常只需你做两次决定，先确认每页讲什么，再看真实样页和放映效果。

[使用指南与 Windows 排障](docs/USER_GUIDE.md) · [五阶段操作入口](skills/ppt-workflow/SKILL.md) · [V7.0 验收与实机图](docs/V70_ACCEPTANCE.md)

本地可用浏览器打开[交互架构图](docs/show-me-workflow-v7.html)，点击任一阶段查看输入、责任人和失效条件。

## 从哪里开始

已有环境可直接用以下任一方式开稿。只有主题和材料都缺失时，代理才先问主题。

| 手头有什么 | 可以这样说 |
| --- | --- |
| 一个主题 | 给管理层做一份 10 分钟的 AI 助手落地计划，区分试点指标与正式承诺。 |
| 本地资料和模板 | 用 `decks/q3-review/00_raw/` 的资料和 `templates/_inbox/company.pptx` 的版式做季度复盘，图表保留单位和统计范围。 |
| 要修改的工程 | 修改 `decks/q3-review/`。第 4 页先给问题、逐击揭晓两项答案。第 7 页保留我手调的图。交付时逐条说明改在哪里。 |

每份稿件只使用自己的 `decks/<slug>/`。可直接给本地文件路径，代理将资料复制到本稿的 `00_raw/`。Git 忽略制稿项目和投递区的 `.pptx`，跨机器继续时要带走整份项目目录。模板库中的解包文件可能受 Git 跟踪。

## 五阶段与两次确认

| 阶段 | 你能核对什么 | 主要产物 |
| --- | --- | --- |
| 1　资料与模板 | 核心事实、出处、单位、限制条件。指定模板时先预选原页，缺几何信息时生成校准草稿并复核 | `01_sources/manifest.json`、`KEY_FACTS_ANCHOR.md` |
| 2　大纲 · Gate 1 | 逐页结论、来源差异、删减、模板职责及样页策略。高风险字体要求附混排样条和替代方案 | `02_outline.json` 与大纲快照 |
| 3　规格与样页 · Gate 2 | 主控先构建有代表性的样页，完成实机渲染和独审。你看总览、所有样页、适用的模板对照和逐击图 | `03_spec.json`、`06_output/pilot.pptx` 与样页快照 |
| 4　分工制稿 | 样页获批后，作者按不重叠的页码串行或并行制作，主控检查整套 SVG 并统一组装 | `04_slides/`、`06_output/deck.pptx` |
| 5　全稿终审 | 新的独立审稿人和主控分别逐页看图，核查事实、设计、放映和返工要求 | `05_qa/qa_report.json` 与本轮实图 |

两次展示后都暂停，等你明确答复。要改内容就直接指出页码和改法。仅重选非样页时会复核原批准，样页或共享依赖变更会触发重新确认。

## V7.0 会检查什么

- **版式和图形**　支持 12 类版式标记、641 枚可检索的双语图标和 [8 类图示写法](references/diagram-patterns.md)。全稿检查会指出重复组合和雷同页面。重复提示交给审稿人判断，品牌标记可单独标识。
- **字体和备注**　[中西文按用途配套](references/typography-pairing.md)，校验 SVG 和原生包中的展示体误用、伪粗体与卡片字体冲突。制作指令写入 `author_notes`，演讲备注只放讲稿。
- **放映**　[逐击编排](references/motion-audit.md)支持图文同击、原位替换和逐答揭晓。含 `choreography` 的批次必须用 WPS 实拍首帧和每一击。下面的实机样例中，第二击隐藏左侧红块，同时显示右侧蓝块。

![WPS 放映的首帧、两次点击和翻页](docs/v70-evidence/hide.png)

- **返工**　跨会话修改按[原话逐条登记](references/critic-dispatch.md)。主控核对总数与最后一条。已登记的要求缺本轮验证证据且未经你明确豁免时，交付检查会拦截。
- **终审**　按[五条红线与基础检查](references/failure-modes-checklist.md)以及[设计与编排检查](references/design-review-checklist.md)复看。严格校验大纲、规格、SVG 和 QA，确认 `passed`、`p0_count == 0` 且 `recover_delivery.py` 返回 `next_step=deliver` 后才交付当前包。文本框和支持的形状可在 Office 中编辑，照片仍为图片。

## 首次部署

在 Windows PowerShell 的仓库根目录运行。需要 Python 3.10+，下例使用 3.12。

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

没有 uv 时可用 `python -m venv .venv` 和 `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`。静态渲染依次尝试 PowerPoint COM、WPS COM、LibreOffice + Poppler。逐击检查需要 Windows 上可放映的 WPS。独审需要能看图的隔离会话。未配生图密钥时检查矢量降级结果，涉及具体产品或人物的配图仍须核实。

## 工程维护

V7.0 是工作流版本。新项目沿用 [1.3 契约](contracts/v1.3/) 和本地证据策略，部分工具仍称这条路径为 V6。历史项目保留原版本和[证据方式](references/trusted-events.md)。[开发约束](AGENTS.md)规定三个技能入口同步，主控独占共享规格、构建、渲染及签收。

- [常用命令](references/workflow-commands.md)涵盖模板、派审、签收和恢复。读图以报告为准，新 1.3 实图分批存入 `05_qa/<render_id>/`。中断后先看 `next_step` 和 `blockers`，不要按修改时间选包。
- 开发测试使用 `requirements-dev.txt`。分组回归与专项测试见[验收记录](docs/V70_ACCEPTANCE.md)。历史工具核验需要完整 Git 历史。
- `scripts/clean.py --deck q3-review --json` 只预览该项目的清理清单。显式 `--apply` 会直接删除列出的缓存与图证，导致 QA 失效。交付后默认保留工程。

原生 DrawingML 转换引擎裁剪自 [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)，见 [MIT 许可](third_party/ppt_master/LICENSE)和[上游声明](third_party/ppt_master/UPSTREAM_NOTICE.md)。工程实践参考 [Akxan/ppt-agent-skill](https://github.com/Akxan/ppt-agent-skill) 与 [stablyai/orca](https://github.com/stablyai/orca)。
