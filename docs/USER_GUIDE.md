# V7.1 使用指南与 Windows 排障

**有主题或资料就能开稿。** 例如“做一份 PPT，给新同事讲报销流程。先展示一张发票，点击后再揭晓两笔不合规费用，每次只揭晓一笔。”只说“制作一份 PPT”且没有材料时，代理只问主题。

正常制作期间，你先看逐页大纲，再看真实样页。批准和补充要求分开发送。“大纲通过，但删掉第 4 页”会触发澄清或修订。两次确认都绑定当时展示的版本。终稿需要重新渲染和逐页独审。

| 要做什么 | 从哪里开始 |
| --- | --- |
| 第一次使用 | 按下方环境说明准备 Windows、渲染软件和能看图的独立会话 |
| 新建演示文稿 | 直接给主题、材料和可选模板，代理执行第 2 节的五阶段流程 |
| 继续或改稿 | 指明原项目目录和修改意见，先读第 2 节的恢复与返工说明 |
| 查交付物 | 打开 `06_output/deck.pptx`，按 `05_qa/qa_report.json` 找本轮图证 |
| 查看实例 | [V7.0 实机逐击对照](V70_ACCEPTANCE.md)及[交互架构图](show-me-workflow-v7.html) |

V7.1 是工作流版本，新稿沿用 [1.3 数据契约](../references/candidate-v6.md)。命令或旧文档中的 V6 指这条契约路径。新稿默认在本地保存回复和展示依据，无法据此验证账号身份。未标记的历史 1.3 和签名项目要用[可信事件](../references/trusted-events.md)代替本地回复。改稿沿用原版本与证据策略，无需重新初始化。

**想让代理保留设计空间，可以直接说出你在意的效果。** 例如“沿用模板左侧竖排目录，标题要能整段修改。保留照片的明暗层次，别用大色块盖住主体。第 8 页先让听众猜，前面几页的页脚也别给出答案。”代理会在大纲阶段检查标题和版式是否可行，在样页阶段用实图核对字形、背景与揭晓顺序。

## 1. 环境准备与约定目录

### 1.1 首次安装

已有环境可跳过。在 Windows PowerShell 中进入仓库根目录，使用 Python 3.10 或以上版本。以下示例用 3.12。

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
# 没有 uv 时，改用下面两行
# python -m venv .venv
# .\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

- 静态样页和终稿需要 PowerPoint、WPS 演示或 LibreOffice + Poppler。逐击放映取证需要 WPS，详见第 3 节 Q1。
- 纯文本环境可以做资料和大纲。样页和终稿都需要能逐张看图的独立会话。无法组织独审时项目保持待审。
- 开发回归另装 `requirements-dev.txt`，V7.1 专项与全量命令见[开发检查](../AGENTS.md#development-checks)。制稿无需先跑测试。

### 1.2 两个用户投递目录约定

本仓库为本地文件与参考模板预留了固定投递区，均已配置 `.gitignore`（投递区以外的模板拆解结果仍需单独核对）：

| 目录路径 | 用途 | Git 跟踪规则 |
| :--- | :--- | :--- |
| `decks/<slug>/00_raw/` | 放入本次制稿的本地源文档（`.pdf`、`.docx`、`.md`、`.txt`、`.html`） | 忽略整个项目，迁移时带走完整目录 |
| `templates/_inbox/` | 放入希望复用视觉风格或装饰元素的参考 `.pptx` 模板 | 忽略 `*.pptx`，保留 `.gitkeep` |

> `<slug>` 是本次演示文稿的项目名（例如 `q3-review`、`ai-roadmap`）。每次任务严格隔离在 `decks/<slug>/` 目录内，Agent 严禁读取、检查或跨目录复制其他 `decks/<other>/` 中的文件与图片。

### 1.3 三端 Harness 自动发现配置

本仓库内置三份**字节级完全一致**的 `SKILL.md`（由 `tests/test_e2e_workflow.py` 强制同步校验），打开仓库即可直接激活，无需额外复制配置：

| Coding Agent / Harness | 自动加载入口 | 说明 |
| :--- | :--- | :--- |
| **Antigravity** | `.agents/skills/ppt-workflow/SKILL.md` + `AGENTS.md` | 自动发现工作区 Skill，支持过 Gate 2 后使用 `/swarm` 多章节并行加速 |
| **Claude Code** | `.claude/skills/ppt-workflow/SKILL.md` + `AGENTS.md` | 自动发现项目级 `.claude/skills/`，严格遵守两道人工停顿门禁与单 Deck 隔离 |
| **Codex / DeepSeek Harness** | `skills/ppt-workflow/SKILL.md` + `AGENTS.md` | 跨 Harness 单一真相源（SSOT）；纯文本 Harness 建议完成 Stage 1–2 后交棒多模态 Harness 完成 Stage 3–5 |

---

## 2. 端到端 5 阶段实操步骤

主控负责用户沟通、大纲、共享规格、组装、渲染和签收。研究员、美术指导、分章作者可依次或并行执行各自任务。独审每轮使用新的只读上下文。见[角色与交接](../references/orca-parallel-guide.md)。

下文命令供核对操作用，由代理在仓库根目录按需执行。示例中的 `$py` 和 `$d` 在下一段定义，执行前将 `q3-review` 换为实际项目名。替换 `<slug>` 为当前项目名。解析 JSON 时用 [run_logged.py](../references/workflow-commands.md) 留存原始输出、错误流和退出码，每次使用新的日志目录。遇到失败先停止后续写入。

### 继续制作与跨会话返工

恢复时先运行第一条业务命令。修改旧稿时再盘点现有文件，保护手工调整，复用未变的素材与页面。

```powershell
$py = ".\.venv\Scripts\python.exe"
$d = "decks\q3-review"
& $py scripts\run_logged.py "$d\06_output\logs\$([guid]::NewGuid())" recover_delivery $d --json
& $py scripts\project_artifacts.py inventory $d --purpose revision --json
```

看 `next_step`、`blockers` 和可用的 `recovery_guide`。查询退出码为 0 时仍可能需要返工。盘点报告若列出 `evidence_gaps`，先处理缺失证据，再开始改稿。

| 返回值 | 下一步 |
| --- | --- |
| `gate1` / `gate2` | 查版本、大纲或样页的批准记录，修复失效的依赖后重新展示需要确认的内容 |
| `build` / `render` | 修复阻断并重新构建，或为当前有效包重新出图 |
| `review` | 按指引补独审原话、模板对照、评分或返工证据 |
| `deliver` | 仅交付本次核验的正式包 |

跨会话修改 1.3 项目时，主控将用户原话按顺序写入 `revision_NN/revision_directives.json`，对照消息人工核对总数和最后一条。例如第 9 条是“减少十字布局”，验收时要指出当前终稿哪些页换了版式。首录漏项无法靠摘要发现。以后的核验会拦截台账被改写、证据过期或遗漏。逐条写入当前 `render_id` 和具体观察，或由用户明确豁免指定条目。详见[登记和豁免](../references/critic-dispatch.md)。

### Stage 1：准备与吸收资料

- **有本地文件**：先创建 `decks/<slug>/00_raw/` 并放入资料，Agent 会调用 `ingest.py` 将其幂等转换为编号 UTF-8 Markdown：
  ```powershell
  .\.venv\Scripts\python.exe scripts\ingest.py "decks\<slug>\00_raw" --deck "decks\<slug>"
  ```
- **有网页链接**：
  ```powershell
  .\.venv\Scripts\python.exe scripts\ingest.py --url https://example.com/article --deck decks\<slug>
  ```
- **纯主题调研**：Agent 按 `references/source-research-contract.md` 整理带出处的调研笔记后，再登记进来源清单：
  ```powershell
  .\.venv\Scripts\python.exe scripts\ingest.py --research-note note.md --source-url https://example.com/source --deck decks\<slug>
  ```
- **产物检查**：`decks/<slug>/01_sources/` 下会生成 `S01_*.md`、`S02_*.md` 与 `manifest.json`。研究员另写 `01_sources/KEY_FACTS_ANCHOR.md`，列全不可省略的事实、出处、单位和适用条件，列出容易误读的术语。PowerShell 5.1 可能把文件名中的中文弯引号当成参数边界，本地资料统一传 `00_raw` 目录。

有指定模板时，代理在起草前按[原页预选](../references/template-preselection.md)查库，必要时提前执行下文模板导入。缺少几何数据时，代理在项目内生成校准草稿并对照原图复核，列出每个模板在各页应保留的可见特征。没有指定模板就直接起草。

目录预选时，带上拟用的 `action_title` 和 `title_size_px`，查看 `directory_compatibility` 中的槽数、标题容量、`compatible` 和原因。竖排标题只支持纯汉字，例如“学习路线”。“AI 学习路线”要保留英文时改用横排。容量不足时，先调整候选版式或在大纲里提出短标题，避免批准后再拆字凑版。

### Stage 2：生成大纲并过 Gate 1（人工锁结构）

先按[演示场景](../references/duties-gate1.md)试讲一遍。培训用一次操作串起输入、判断和结果，管理评审先给待决事项和结论，技术分享用反例说明适用边界。

**大纲确认时分清哪些字要上屏。** 比如“合规”只是研究分类，可放入 `category_tags`。“仍须人工授权”会改变观众的判断，要放入 `visible_conditions`。默认在原页展示，确实通用的限制才可按章或全稿集中展示一次。请核对放在哪一页，以及听众在看到结论时能否理解适用范围。主张、数字、单位与时间范围仍在原页。旧稿未填 `visible_conditions` 时继续核对 `limitations`，详见[主张与可见证据](../references/claim-evidence.md)。

1. Agent 在 `01_sources/draft.json` 写新稿，省略版本和批准字段。仅新建时执行第一行，改稿直接更新原大纲并保留策略。
   ```powershell
   .\.venv\Scripts\python.exe scripts\contract_versions.py init decks\<slug> --outline decks\<slug>\01_sources\draft.json
   .\.venv\Scripts\python.exe scripts\validate.py outline decks\<slug>\02_outline.json --sources-dir decks\<slug>\01_sources
   ```
   - 脚本会自动拦截编号不连续、非结构页缺少真实 `source_refs`，以及连续 `>= 4` 页 `high` 密度排布。
2. 主控按 [来源核对规则](../references/source-research-contract.md) 登记每页的 `required_claims`，为原文数表中未采用的条目在 `source_decisions` 说明理由。运行以下命令，保存结果中的 `snapshot`，逐页展示原文依据、必留数字、单位、时间范围和限制，列出全部差异及取舍，然后立即停下。
   ```powershell
   .\.venv\Scripts\python.exe -X utf8 scripts\approvals.py show-1 "decks\<slug>"
   ```
   同时说明各模板将用于哪些页、未选版式的原因、样页策略及配图计划。遇到高风险字体要求，提供 `font_risk.sample` 混排样条和替代方案。普通同意不能确认字体风险，见[专门确认规则](../references/typography-pairing.md)。

   确认时逐项核对
   - **总页数与叙事主线**是否符合汇报时长与听众预期；
   - **每页 `action_title`** 是否为直接表达结论的完整句，而非“背景介绍”“方案概述”这类空泛名词；
   - **来源覆盖与密度节奏**是否合理（高密度数据页与低密度缓冲页交替）。
3. 下一轮收到明确批准，主控将原话和展示编号分别放入 `$reply`、`$snapshot`。若要求修改，先改稿再展示。主控不得代填同意。命令重新核对大纲、来源和锚点，成功后才写入批准记录及 `approved_by_user`。
   ```powershell
   .\.venv\Scripts\python.exe -X utf8 scripts\approvals.py approve-1 "decks\<slug>" --snapshot $snapshot --reply $reply
   ```
   检查回执的 decision。只有 approve 且批准标志生效才能继续，含条件、反问或修改意见的原话也会留档。

### Stage 3：模板拆解、规格锁定与过 Gate 2（人工锁视觉）

门 1 通过后，按大纲逐页保留行动式标题和每条 `key_points` 原文。每条要点在 `blocks[].content` 中占一个完整值，在 SVG 中用一个 `text` 承载，可用 `tspan` 换行。修改标题、主张或页序须重新展示大纲。

`--pilot` 默认写入 `06_output/pilot.pptx`，`--slides 1-3` 默认写入 `06_output/preview.pptx`，即使三页全选也只能预览。自定义输出放在本项目 `06_output` 内，避开正式包、备份和 `review` 目录。按构建返回的 `build_id` 在 `06_output/review/builds` 查原页、用途、输入及成品摘要。失败或中断后先排查该次记录，禁止用旧文件继续交付。

**1.3 局部返修**。主控运行 `.\.venv\Scripts\python.exe scripts\preview.py "decks\<slug>"`，默认检查样稿。加 `--slides 4,7-9` 可指定原页。门 2 前只允许已登记样页。首次生成选定页，以后只构建和渲染输入改变或 PNG 损坏的页。按返回的 `pages` 打开图片，`rebuilt` 列出本次重做页，`reused` 列出复用页。更新 Office、转换器或同名字体后用 `--refresh`。预览保存在 `06_output/preview/`，`preview.pptx` 只含最近重做的页。正式送审仍需完整构建样稿或终稿、渲染和独审。

**连续用 WPS 改同一组页**时，在可持续输入的终端运行下列命令。首次预览立即输出一行 JSON。改完 SVG 后输入 `next` 并回车，每轮重新核验审批和输入。输入 `quit` 或关闭标准输入即可退出，送审前先退出。只复用本次启动且没有其他文稿的 WPS 实例。空闲 90 秒后释放该实例，下一次需要导出时自动重开。命令仍等候输入，不轮询文件。工具无法保留输入流时用原来的单次命令。

```powershell
.\.venv\Scripts\python.exe scripts\preview.py "decks\<slug>" --renderer wps --session
```

1. **大纲前拆解和检索模板，门 1 后才提取素材到 `04_slides`**
   获准导入新模板时，若已将参考模板放到 `templates/_inbox/<file>.pptx`，先拆解到 `templates/<template-name>/`（自动产出去重后的 `elements/el_<hash12>.svg`、`elements_index.json` 与外链 `assets/img_<hash12>.<ext>`；外部模板 `< 12px` 小字号记入 `brand.json` 的 `small_font_warnings` 不再阻断导入，新制稿件仍严格拦截 `FM-01`）。推荐先用 `search` 检索去重后的唯一素材，再用 `extract-element --copy-assets-to` 迁移依赖图片（或 `--embed-images` 内嵌），确保移走源模板后仍可离线编辑和构建：
   ```powershell
   .\.venv\Scripts\python.exe scripts\template_onboard.py templates\_inbox\company.pptx --name corp-main
   .\.venv\Scripts\python.exe scripts\template_onboard.py search --template corp-main --kind decor --limit 10 --json
   .\.venv\Scripts\python.exe scripts\template_onboard.py extract-element templates\corp-main\elements\el_<hash12>.svg --prefix s01 --copy-assets-to decks\<slug>\04_slides\assets --output decks\<slug>\s01-fragment.svg --json
   ```
   - 旧模板内嵌的 Base64 图片会随 `--copy-assets-to` 解包去重。指定 `--output` 后，JSON 只列文件路径、`markup_bytes`、`copied_assets` 等元数据。需要从 stdout 取得 `markup` 时省略 `--output`。
   - `search` 还支持 `--color <#RRGGBB>` 与 `--image-hash <hash>`；`extract-element` 默认将重写前缀设为 `assets`（可通过 `--asset-href-prefix` 覆盖，或改用 `--embed-images`）。
   - 若需手动校验引用 `../assets/` 的模板 SVG，为 `validate.py svg` 传入 `--asset-root templates\<template-name>`：
     ```powershell
     .\.venv\Scripts\python.exe scripts\validate.py svg templates\corp-main\elements --asset-root templates\corp-main
     ```
2. **锁定 `03_spec.json` 并执行双轨视觉素材采集**：
   - 目录先按[实际字体试排](../references/template-measurement.md)，再生成[目录骨架](../references/template-skeleton.md)。竖排标题在 PPTX 中应能一次选中、整段修改。徽章数字与横排标题可按[字形实际墨迹](../references/svg-authoring-guide.md)居中，出图后复查上下留白。
   - 正文的四个步骤如果构成循环，可在 Gate 1 说明改编理由并取得批准，再用 [`semantic_override`](../references/layout-decision.md) 将四格重排为环形。保留原页引用、必需特征、主题色、字体与安全边距。封面、目录、章节页和结尾不走此路径。
   - 中西文可按展示、标题、正文分槽，命令用等宽字。主控核对字体安装、伪粗体和卡片内混用。`author_notes` 放制作指令，`speaker_notes` 仅放讲稿。
   - 可用 `layout_archetype` 标明 12 类版式之一。对照整稿检查连续双栏、重复十字与三圆。按[图示写法](../references/diagram-patterns.md)检索和嵌入图标，整目录校验才能发现跨页雷同。品牌元素可标记 `data-brand-mark="true"`。
   - 先通过 Gate 1 与模板引用校验（使用 `hero_photo` / `split_media` / `editorial_feature` 版式时会自动校验已声明 `image_slots`）：
     ```powershell
     .\.venv\Scripts\python.exe scripts\validate.py spec decks\<slug>\03_spec.json --outline decks\<slug>\02_outline.json --check-templates
     ```
   - **Track B（`web_photo` 网络照片 / `local_asset` 本地素材）**：纪实、人物、产品实拍等真实场景统一使用 `scripts/fetch_media.py` 下载或接入本地图片；宿主图像生成 MCP 产出的本地图片也用 `--local` 纳入同一内容寻址目录 `04_slides/assets/media_<hash12>.<ext>`：
     ```powershell
     # 1) 单页拉取在线照片并原子回写 03_spec.json（自动检查 Pillow 魔数与水印风险域名）
     .\.venv\Scripts\python.exe scripts\fetch_media.py decks\<slug> --slide 1 --slot-id hero --url https://upload.wikimedia.org/... --credit "Wikimedia Commons" --update-spec --role coordinator --json

     # 2) 接入本机已有照片或宿主生图 MCP 产出的图片
     .\.venv\Scripts\python.exe scripts\fetch_media.py decks\<slug> --slide 3 --slot-id hero --local D:\images\hero.png --credit "Generated via host MCP" --update-spec --role coordinator --json

     # 3) 按 03_spec.json 批量拉取所有 acquisition_mode == "web_photo" 且含 source_url 的槽位
     .\.venv\Scripts\python.exe scripts\fetch_media.py decks\<slug> --from-spec --update-spec --role coordinator --json
     ```
   - 只有主控执行 `--update-spec`。`--local` 默认写入 `local_asset`，`generate_assets.py` 跳过该槽位。可用 `--mode local_asset`、`--mode web_photo` 或 `--mode ai_generate` 显式指定采集方式。
   - **Track A（`ai_generate` 环境变量直连生图）**：若未通过宿主 MCP 生成、而是配置了生图 API Key，则运行 `generate_assets.py`（未配置 Key 时退出码 `0` 并报告 `vector_only`。核查受影响的槽位和画面是否仍满足原始要求）：
     ```powershell
     .\.venv\Scripts\python.exe scripts\generate_assets.py decks\<slug> --update-spec --role coordinator --json
     ```
3. **安排动画和读题态**。大纲里的预测题先展示题目。逐页在 `group_animations` 和 `choreography` 中二选一，或者沿用默认动画。前者控制组的触发、延时与后效，后者明确首帧和每次点击。把图片和说明放在同一击，两个答案分两击揭晓。见[可复制的编排示例](../references/motion-audit.md)。`--no-motion` 仅作静态调试。

   **回看前页。** `validate.py spec` 最多回看同章前五页。出现 `CROSS_SLIDE_SPOILER_WARNING` 时，按 `quiz_slide`、`spoiler_slide` 和 `matched_phrase` 对照题目与可疑原句。题干重复可以保留，提前写出的答案应移到揭晓处。跨章提示、图中线索和换一种说法的答案仍需看图判断。
4. **构建和渲染样页**。主控用 `review_packet.py $d --select-pilot --json` 核对样页选择。艺术指导只制作选定的代表页，通常 2–3 张。先核验 SVG，再构建样稿。下面以静态导出为例，本批任一页含 `choreography` 时把 `--renderer auto` 替换为 `--renderer wps --capture-steps`。

   ```powershell
   & $py scripts\validate.py svg "$d\04_slides" --spec "$d\03_spec.json"
   & $py scripts\build_pptx.py $d --pilot --json
   & $py scripts\render_qa.py "$d\06_output\pilot.pptx" --out-dir "$d\05_qa" --renderer auto --json
   & $py scripts\validate.py qa $d --for-review --json
   ```

5. **先独审再展示**。按[派发协议](../references/critic-dispatch.md)用 `--viewer-brief` 生成看图包。独审只收到 `viewer`、分类说明和授权附件，主控保留完整包。原样传递 `page_facts`，逐页查收观察，确认 `ready` 后将 `event_id` 写入 `observation_id`。需要模板二读时，先封存首读原话，再由同一独审[对照原页](../references/template-comparison.md)。主控另看全套实图，在规格内定位样页以外的事实。修复后重新构建、出图、独审并按[当轮记录](../references/workflow-commands.md)写评。

   样页和终稿都按第 3 节 Q5 处理对比度。独审可在 `overall_visual_friction` 写一两处最影响第一眼阅读的问题，例如“深色横条截断了主图”。这项可留空，不计入问题数，逐页观察仍须完整。优先从宿主提取原答，采用转录时向用户标明“主控转录，未经宿主核验”。
6. **Gate 2**。内部阻断清零后，主控运行 `approvals.py show-2`，依原页码展示归档的总览图、每张样页、适用的对照图、逐击图和延期验证的模板职责，立即暂停。查看字体与留白、品牌特征和揭晓顺序。若样页选了第 1、7、9 页，第二张图对应原第 7 页。
7. 收到明确批准后，主控用 `approve-2` 绑定快照与用户原话或可信事件，核对 `pilot_approved_by_user`。改变主张先回 Gate 1。样页或共享依赖变更要重新验证和批准，仅重选非样页先复核现有回执。

### Stage 4：按页码分工，主控统一组装

- **顺序出页**：直接由当前 Agent 按 `03_spec.json` 依次编写剩余 `decks/<slug>/04_slides/slide_NN.svg`。
- **并行出页**
  Gate 2 通过后，主控将锁定的规格、样页和素材交给分章作者。可用当前环境的子代理，或在 Antigravity 中使用 `/swarm`。
  1. **Coordinator** 将剩余页码划分为互不重叠的章节区间（如 `chapter-1` 负责 `slide_03`–`slide_06`，`chapter-2` 负责 `slide_07`–`slide_10`），各作者只写获分配的页面并自检 `validate.py svg <slide> --spec decks\<slug>\03_spec.json`。
  2. **主控**逐批检查页码边界与 SVG 校验结果，只接收分配范围内的文件。
  3. **单写者组装**：由 Coordinator 统一执行全量校验与 `.pptx` 组装（完整协议见 `references/orca-parallel-guide.md`）：
     ```powershell
     .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides --spec decks\<slug>\03_spec.json
     .\.venv\Scripts\python.exe scripts\build_pptx.py decks\<slug> --json
     ```
  - 最终原生可编辑成品原子写入 `decks/<slug>/06_output/deck.pptx`。文字与支持的形状保留原生对象，照片仍是图片，正式包还须通过终审。

### Stage 5：真机视觉 QA 闭环与临时产物清理

1. **全量真机渲染**。重新核对完整规格。即使样稿是静态的，全稿也要重新判断是否含 `choreography`。含编排时将下方 `--renderer auto` 改为 `--renderer wps --capture-steps`。

   ```powershell
   & $py scripts\render_qa.py $d --renderer auto --json
   & $py scripts\validate.py qa $d --for-review --json
   ```

   按 `05_qa/qa_report.json` 中的相对路径从 `05_qa/` 读取本轮文件。新 1.3 导出使用 `05_qa/<render_id>/`，旧项目按报告定位。不要根据文件时间或固定子目录猜本轮图片。
2. **独立终审与定点返工**。重新派发全稿给新的隔离审稿人。主控另查 `static_warnings`，两人都要看联系表、每张原尺寸 PNG 和可用的 `allsteps.png`，核实首帧、每击和全部事实锚点。
   - [基础清单](../references/failure-modes-checklist.md)覆盖五条红线和 FM-01～08。[设计清单](../references/design-review-checklist.md)的 FM-09～12 检查图形复用、动画节拍、版式层次和字体可读性。重复告警需要结合实图判断，P0 必须修复后复审。
   - 整套 SVG 齐备后重跑规格校验，结合构建报告的 `density[].warnings` 和实图决定是否合并碎字、放大正文或改变布局。第 3 节 Q4 列出了四类提示的触发条件。
   - 先调内容密度，再改结构，最后处理装饰。保留关键事实与限制条件。预测题仍需[独立播放观察](../references/fulfillment.md)，逐帧差分无法识别从首帧起一直不动的答案。

3. 主控按[逐页复看规则](../references/orca-parallel-guide.md)核对本轮 PNG 和告警，将五条红线、锚点落点与[问题处置](../references/issue-history.md)写入项目内的 `review.json`。将本轮 `qa_report.json` 的 `render_id` 赋给 `$renderId`，主控复看后用下面的命令签收终稿。省略 `--status passed` 只登记审查。
   ```powershell
   .\.venv\Scripts\python.exe scripts\render_qa.py "decks\<slug>" --record-review --render-id $renderId --review-file "decks\<slug>\review.json" --status passed --json
   if ($LASTEXITCODE -ne 0) { throw "Review rejected" }
   ```
   未解决的红线或 P0 会保留 `needs_fix`。每次自动返修用 `build_pptx.py "decks\<slug>" --auto-repair`，重新出图、独审和复看。两轮后仍未解决，按原页列出阻断项并停下。
4. **终审 QA 门禁校验**：
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py qa decks\<slug> --json
   ```
   - `validate.py qa` **默认强制要求 `status == "passed"` 且 `p0_count == 0`**；若仍停留在 `pending_visual_review` 或 `needs_fix`，命令会返回非 0 退出码。
   - 仅当你在巡检过程中想校验中间态 `qa_report.json` 的 Schema、PNG 存在性与计数一致性时，才显式传入 `--allow-pending`：
     ```powershell
     .\.venv\Scripts\python.exe scripts\validate.py qa decks\<slug> --allow-pending --json
     ```
5. **清理与恢复**。交付前重跑大纲、规格、SVG 和 QA 严格校验，确认 `recover_delivery.py` 返回 `deliver`。清理会让本轮签收失效，预览中的 `invalidated_renders` 列出将标记失效的记录。两门批准、样稿归档、问题历史和正式包均保留。用 `scripts/recover_delivery.py "decks/<slug>" --json` 查最早需要恢复的步骤。仅缺图证可直接重渲染，随后重新独审、复看和显式签收。未解决的红线与同包 P0 仍须先修稿重建。
   默认交付后保留完整项目。用户明确要求清理时，先预览本项目清单。`--apply` 会直接删除文件，不经过回收站。嵌套项目跳过清理，禁止省略 `--deck` 扩大范围：
   ```powershell
   # 1. 默认 dry-run：仅列出将清理的白名单路径与预计释放字节数，绝不删除任何文件
   .\.venv\Scripts\python.exe scripts\clean.py --deck q3-review --json

   # 明确要求删除时才执行下一行。若需包含旧 SVG 备份包，先带 --include-backups 重新预览。
   # .\.venv\Scripts\python.exe scripts\clean.py --deck q3-review --apply
   ```
   - **硬保护承诺**：无论传入何种参数，`scripts/clean.py` **绝不删除** `00_raw/`、`01_sources/`、`02_outline.json`、`03_spec.json`、`04_slides/` 与 `06_output/deck.pptx`（以及 `.venv/`、`.git/`、`templates/`、`scripts/`、`contracts/`、`third_party/`）。

---

## 3. Windows 常见排障 FAQ

### Q1：本机没有安装 Microsoft PowerPoint，只有 WPS 或 LibreOffice 怎么办？

静态导出使用 `--renderer auto`。只在宿主不可用时尝试下一项，运行中导出失败要先排查。

1. **PowerPoint COM**（`PowerPoint.Application`，报告中记为 `powerpoint_com`）：优先使用，字体与排版最贴近原生呈现；
2. **WPS COM**（`Kwpp.Application`，报告中记为 `wps_com`）：未装 PowerPoint 时尝试本机 WPS 演示；
3. **LibreOffice + Poppler**（报告中记为 `libreoffice_fallback`）：前两者均不可用时回退，需要本机 `PATH` 中同时存在 `soffice` 与 `pdftoppm`。

- 需要手动指定渲染后端时，可传入 `--renderer powerpoint`、`--renderer wps` 或 `--renderer libreoffice`。
- 使用非 PowerPoint 后端时，`05_qa/qa_report.json` 会写入提示性字段 `fallback_warning`（例如 `"Rendered by wps_com. Recheck fonts and line breaks in PowerPoint."`）。这不是报错，而是提醒你留意中文字体行宽差异。
- 若 3 级后端全部不可用，会提示 `RendererUnavailable`：请安装 Microsoft Office / WPS Office（`requirements.txt` 已含 `pywin32`），或将 LibreOffice (`soffice`) 与 Poppler (`pdftoppm`) 加入系统 `PATH`。

**逐击放映单独处理。** 1.3 编排页需要 WPS 桌面放映，当前取证路径按 16:9 和 Qt5 窗口设计。长稿通常省略 `--timeout`，逐击导出会在默认 120 秒上按各页首帧和点击次数追加等待预算。显式传值会覆盖自动预算。抓帧会短暂观察左下角工具栏是否稳定，保存完整画面。

若出现异常变化，先查对应帧与前一帧，区分工具栏、动画未结束和内容提前出现。排除干扰后重新放映取证，保留左下角参与校验。错误中的 `Open`、`Export`、`Run`、`Next` 或 `Capture` 指向首次失败的操作，另列的 `cleanup` 是清理阶段错误。记录页码、击次及可用的 HRESULT、scode。静态导出无法验证揭晓时序。

### Q2：中文字体缺失、换行错位或触发 `FM-01` / `FM-03` 告警怎么处理？

- **字体缺失与回退（FM-03）**：先确认 Windows 已安装对应字体，在 `03_spec.json` 的 `theme.fonts` 中按角色选取单个实际字体名。以下为可选示例：
  - 标题与正文：中文可用 `Microsoft YaHei`，拉丁字母可用 `Segoe UI`
  - 代码与等宽数字：`Consolas` 或 `Cascadia Mono`
  - 不要在 SVG 中引用未安装的第三方字体或远程 `@font-face` / `<link>`（既易导致跨机回退折行，也会被 `validate.py svg` 拦截）。
- **极小字号拦截（FM-01）**：`validate.py svg` 会静态检查 `<text>`、`<tspan>`、`<style>` 规则以及 `<g>`/`<svg>` 继承的 `font-size`，任何低于 `12px` 的字号在新稿校验中都会直接报错（仅在外部参考模板导入阶段改为记录到 `brand.json` 的 `small_font_warnings` 不阻断导入）。遇到文字溢出时，应删减文案或调大卡片高度，而不是缩小字号。
- **滤镜与位图退化拦截（FM-08）**：不要在 SVG 中使用 `<filter>`（阴影/模糊）、`<foreignObject>`、`<mask>`、CSS `filter:`/`backdrop-filter:` 或渐变文字 `<text fill="url(#...)">`，保持纯 DrawingML 原生矢量写法。

### Q3：没有 AI 生图 API Key 会阻塞流程吗？如何配置生图环境变量？

**不会阻塞**。`scripts/generate_assets.py` 默认面向零配置离线可用：未设置 Key、网络超时或接口返回非 2xx 时，命令依然退出 `0`，在报告中返回 `status: "degraded_to_vector_only"` 与 `fallback_mode: "vector_only"`，降级只涉及待生成的槽位，已入库的 `local_asset` 保持原样。

如需启用 AI 配图，请**仅在当前 PowerShell 会话环境变量中配置**（严禁写入 `03_spec.json`、代码或提交到 Git）：

| 场景 | 真实环境变量名（与 `scripts/generate_assets.py` 严格一致） | 说明 |
| :--- | :--- | :--- |
| 通用控制（最高优先级） | `PPT_IMAGE_PROVIDER`、`PPT_IMAGE_API_KEY`、`PPT_IMAGE_BASE_URL`、`PPT_IMAGE_MODEL` | `PPT_IMAGE_PROVIDER` 支持 `auto` / `openai` / `gemini` / `custom` |
| OpenAI 兼容 | `OPENAI_API_KEY`（可选 `OPENAI_BASE_URL`、`OPENAI_IMAGE_MODEL`） | 默认 Base URL `https://api.openai.com/v1`，默认模型 `gpt-image-1` |
| Gemini | `GEMINI_API_KEY`（或 `GOOGLE_API_KEY`，可选 `GEMINI_BASE_URL`、`GEMINI_IMAGE_MODEL`） | 默认模型 `gemini-2.5-flash-image-preview` |
| 自定义 OpenAI 兼容端点 | `PPT_IMAGE_PROVIDER=custom` + `CUSTOM_IMAGE_API_KEY` + `CUSTOM_IMAGE_BASE_URL`（可选 `CUSTOM_IMAGE_MODEL`） | `custom` 模式必须同时提供 Key 与 Base URL（也可用 `PPT_IMAGE_API_KEY` / `PPT_IMAGE_BASE_URL` 覆盖） |

PowerShell 临时配置示例（仅当前终端窗口生效）：

```powershell
# 示例 A：使用 OpenAI 生图
$env:PPT_IMAGE_PROVIDER = "openai"
$env:OPENAI_API_KEY = "<your-key>"
.\.venv\Scripts\python.exe scripts\generate_assets.py decks\<slug> --update-spec --role coordinator --json

# 示例 B：使用 Gemini 生图
$env:PPT_IMAGE_PROVIDER = "gemini"
$env:GEMINI_API_KEY = "<your-key>"
.\.venv\Scripts\python.exe scripts\generate_assets.py decks\<slug> --update-spec --role coordinator --json
```

生成的图片会按内容哈希缓存到 `decks/<slug>/04_slides/assets/img_<hash12>.png`，`assets_manifest.json` 仅记录脱敏元数据，不包含任何密钥。

### Q4：常见边界校验报错速查

| 报错现象 | 原因 | 解决方法 |
| :--- | :--- | :--- |
| `validate.py spec --outline` 拒绝通过 | `02_outline.json` 中 `"approved_by_user"` 不为 `true` | 用 `show-1` 重新展示，再按回复运行 `approve-1`。单改布尔值没有批准效力 |
| `build_pptx.py` 提示缺少门 2 批准 | 样稿未经批准，或当前样稿与批准快照不一致 | 构建样稿，真机渲染、独审和复看后用 `show-2` 展示实图并暂停。收到明确批准后，用 `approve-2` 登记快照编号和回复原文 |
| `validate.py qa` 退出非 0 | `qa_report.json` 仍为 `pending_visual_review` 或 `needs_fix`，或仍有 `p0_count > 0` | 看图验收并通过 `render_qa.py --record-review --status passed` 闭环；中间态校验请显式加 `--allow-pending` |
| 正文页触发 `SHORT_SPEAKER_NOTES_WARNING` | 备注缺失或不足 25 个有效字符 | 补充讲解所需的数字口径或上下文 |
| `validate.py svg` 拦截径向渐变 | 焦点越界、半径非正或色标少于两个 | 按转换器返回的诊断修改 `<radialGradient>`，再跑 SVG 校验 |
| `validate.py svg --spec` 拦截 | SVG `viewBox` 与 `03_spec.json` `canvas` 不一致、`<image>` 路径越界、字号 `< 12px` 或含禁用滤镜 | 按报错路径与错误码修正对应 `04_slides/slide_NN.svg` 后重检；若是在单独校验引用 `../assets/` 的模板 SVG，需补充 `--asset-root templates\<name>` |

以下四项是设计提示，本身不阻断交付。比如编号“01”到“06”可能触发碎片提示，六个编号本来就需要独立编辑时可以保留。

| 来源与提示 | 复看重点 |
| --- | --- |
| 规格 `CONSECUTIVE_LAYOUT_WARNING` | 连续三张正文页的 `layout_pattern` 和网格相同。检查讲解关系是否真的相同。 |
| 规格 `DUPLICATE_VECTOR_GROUP_WARNING` | 多页复用了相同的复杂矢量组。核对它在不同页是否表达同一含义。 |
| 构建 `FRAGMENTED_TEXTBOX_WARNING` | 单页至少 6 个独立文本框各只有 1～2 个非空白字符。检查是否把本应整体编辑的词句拆散了。 |
| 构建 `SMALL_BODY_SHARE_WARNING` | `live_talk` 中，纳入统计的正文文字片段里超过 35% 小于 18 pt。按投影距离复看，尤其是图注。 |

### Q5：图上有文字，对比度还需要逐字取样吗？

只为本轮 `05_qa/qa_report.json` 中 `pages[].contrast_review` 列出的项目提交人工取样。构建时待查的文字，渲染后可能已经有自动结论。

| 本轮报告 | 应做的事 |
| --- | --- |
| `auto_contrast_checks` 中的 `auto_verified` | 无需重复填坐标，仍看原图检查遮挡和阅读效果。 |
| `auto_contrast_checks` 中的 `auto_failed` | FM-04 阻断。按原页和最弱取样点定位，优先移动文字、调整字色或背景，再重新构建和渲染。 |
| `contrast_review` 中的条目 | 按[局部取样示例](../references/contrast.md)逐字核对笔画和紧邻底色，在当轮审查文件的 `pages[].contrast` 中逐项登记。 |

例如白字只有一个笔画落在亮山脊上，先尝试把标题移到深色天空。整张照片的平均亮度无法说明这个笔画是否可读。

## 4. 实验记录样表 · 中断交接

交接前先停写。主控在目标项目根目录准备 `before.json`，恢复时另存 `after.json`。下例是三页合成项目的填表样例，模型名和耗时均为示意值。人员 ID 要与当轮独审包一致，换模型只改 `model`。

```json
{
  "task_id": "trial-17",
  "active_seconds": 70,
  "waiting_seconds": 40,
  "revision_budget": {"limit": 3, "used": 1},
  "roles": [
    {"role": "coordinator", "id": "Owner", "model": "fixture-1", "pages": [], "writes": []},
    {"role": "researcher", "id": "Research", "model": "fixture-1", "pages": [], "counterexample": "01_sources/counterexample.png", "writes": ["01_sources/KEY_FACTS_ANCHOR.md", "01_sources/counterexample.png"]},
    {"role": "art_director", "id": "Designer", "model": "fixture-1", "pages": [1, 2], "writes": []},
    {"role": "author", "id": "Writer", "model": "fixture-1", "pages": [3], "writes": ["04_slides/slide_03.svg"]},
    {"role": "critic", "id": "Critic", "model": "fixture-1", "pages": [], "writes": []}
  ]
}
```

研究者须交非空的必留项文档，并在 `counterexample` 指向可解码的反例图。首次登记时两份文件均须列入研究者的 `writes`。多人制作样页时，每人填一条 `art_director`，原页不能重复。例如主控返修样页 2，就把上例的 `[1, 2]` 拆成 `Designer` 领 `[1]`、`Owner` 领 `[2]`，独审包列出全部实际制页者。门 2 有效后，作者才可互斥领取其余原页。主控独占大纲、规格、构建、渲染和签收。独审不能兼任研究者、制页者或主控，另开只读隔离会话，只给[派发协议](../references/critic-dispatch.md)指定的看图包、分类说明与附件。交接记录留在主控侧。

```powershell
$deck = "decks\<slug>"
$result = .\.venv\Scripts\python.exe scripts\handoff.py $deck --record before.json --json
if ($LASTEXITCODE -ne 0) { throw ($result -join "`n") }
$before = $result | ConvertFrom-Json
$before.id
# 恢复时从上次记录取回 64 位 ID，填好 after.json 后运行
.\.venv\Scripts\python.exe scripts\handoff.py $deck --record after.json --before $before.id --json
if ($LASTEXITCODE -ne 0) { throw "交接复核失败，请按上方错误修正登记。" }
```

| 核对项 | 中断前 | 恢复后 |
| --- | --- | --- |
| 提交与入口技能 | `snapshot.commit` 和 `skills` 三份 SHA-256 | 核对提交及技能差异，镜像失配即停止 |
| 原页、角色和模型版本 | 样页 1、2，作者领原页 3 | 换模型后复核 `owners`，重复领页或自审即停止 |
| 素材与写入 | `files` 中的原件、反例图、清单及 SVG 摘要 | 对照 `changes.files`，各角色在 `writes` 中列新增、修改的相对路径，另用 `deletes` 列出上次有、本次已删的文件 |
| 人工修订预算、累计活跃与等待 | 已用 1/3 轮，70 秒、40 秒 | 例示为 1/3 轮，70 秒、70 秒。自动返修轮次另查 `evidence.repairs` |
| 两门、构建、图证与历史结论 | 保存 `id` 和 `evidence` | 查 `recovery.valid`、`next_step`、`redo` 和 `blockers`。丢失原页 3 的 PNG 后要重渲染、独审与签收 |

同一 `task_id` 仅首次登记可省略 `--before`。每次成功后保存返回的 `id`，下次使用本任务最新的 ID。活跃秒数、等待秒数和已用修订轮次均为累计值。脚本逐条核验 `.handoff/<id>.json`，并在 `.handoff/heads/` 按任务另存最新 ID。旧档没有索引时仍按 `previous` 追溯。记录断裂、分叉或与索引冲突时停止，先从备份还原交接记录。

人员、模型、工时和写入者由主控登记，脚本核对文件字节和授权范围，不能识别实际操作键盘的人。当前独审包在待审时也要核对 `creators`。换人领页不会改掉现有 SVG 的作者。开发副本从 1.1 迁至 1.2 后，先清空作者领页和写入列表，按同一任务 ID 核对迁移前后清单，从门 1 重启。自动添加图片槽位标记后，原作者仍不能独审该页。旧报告留作追溯，交接命令无签收权限。

**人工观察单列。** 另记实机、原页、审查者、画面证据及退回意见。用鲸鱼照片解释“养鱼”软件的反例，须由独立审查者看图判断，并指出哪张产品界面能证明功能。自动化测试不计入这项实测。

### T20 真机反例记录

2026 年 12 月 27 日，研究者 `trialresearch` 提供“设置投喂计划”和“查看投喂记录”两项事实，以及 [NOAA Fisheries 的座头鲸照片](https://www.fisheries.noaa.gov/species/humpback-whale)。美术负责人 `t20art` 将照片放在原页 1 右侧。主控用 WPS COM 渲染 1920 × 1080 的诊断页，批次为 `c05e04c580ac4f21aacac7db0e4b3e7a`。

独审 `featurecritic` 只收到事实锚点、规格、检查表和实图。两项文字都可读，但图中只有跃出海面的鲸，无法核实软件功能。独审退回原页 1，要求展示能看清投喂计划和投喂记录两个入口的产品界面。主控复看联系表和原图后维持退回结论。此例只测错误画面能否被识别，未取得交付签收。
