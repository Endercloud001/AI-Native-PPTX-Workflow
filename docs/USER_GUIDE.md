# 新手端到端实操指南与 Windows 排障 FAQ

**已有环境直接说“制作一份 PPT，给新同事讲报销流程”。** 只说“制作一份 PPT”且没附资料时，代理只问主题。新稿自动使用 V6（1.3），代理完成以下命令。你只需看大纲和样页，分别在展示后自然回复，例如“大纲没问题，按这个做吧”和“通过样页”。要求改动就直接说，改完会重新展示。

默认保存原始对话和当次展示依据，不需管理员、密钥或签名服务。本地记录无法证明账号身份。旧签名档案继续验签，见[证据方式](../references/trusted-events.md)。

本指南面向第一次使用 **AI Native PPTX Workflow** 的用户，按真实制稿顺序串讲从投递原始资料、通过两道人工门禁、`/swarm` 并行加速、真机视觉验收到清理临时产物的完整流程，并集中解答 Windows 常见环境问题。

---

## 1. 环境准备与约定目录

### 1.1 初始化虚拟环境（Windows PowerShell）

在仓库根目录执行一次即可，所有 CLI 均通过 `.\.venv\Scripts\python.exe` 运行：

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
# 开发及完整回归
uv pip install --python .venv\Scripts\python.exe -r requirements-dev.txt
.\.venv\Scripts\python.exe -B -m pytest -q -ra tests
# 未安装 uv 时可用标准 venv 备选：
# python -m venv .venv
# .\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -v
```

### 1.2 两个用户投递目录约定

本仓库为本地文件与参考模板预留了固定投递区，均已配置 `.gitignore`（保留 `.gitkeep`，不误提交私有文档或大体积模板）：

| 目录路径 | 用途 | Git 跟踪规则 |
| :--- | :--- | :--- |
| `decks/<slug>/00_raw/` | 放入本次制稿的本地源文档（`.pdf`、`.docx`、`.md`、`.txt`、`.html`） | 忽略目录内容，保留 `.gitkeep` |
| `templates/_inbox/` | 放入希望复用视觉风格或装饰元素的参考 `.pptx` 模板 | 忽略 `*.pptx`，保留 `.gitkeep` |

> `<slug>` 是本次演示文稿的英文/数字短名（例如 `q3-review`、`ai-roadmap`）。每次任务严格隔离在 `decks/<slug>/` 目录内，Agent 严禁读取、检查或跨目录复制其他 `decks/<other>/` 中的文件与图片。

### 1.3 三端 Harness 自动发现配置

本仓库内置三份**字节级完全一致**的 `SKILL.md`（由 `tests/test_e2e_workflow.py` 强制同步校验），打开仓库即可直接激活，无需额外复制配置：

| Coding Agent / Harness | 自动加载入口 | 说明 |
| :--- | :--- | :--- |
| **Antigravity** | `.agents/skills/ppt-workflow/SKILL.md` + `AGENTS.md` | 自动发现工作区 Skill，支持过 Gate 2 后使用 `/swarm` 多章节并行加速 |
| **Claude Code** | `.claude/skills/ppt-workflow/SKILL.md` + `AGENTS.md` | 自动发现项目级 `.claude/skills/`，严格遵守两道人工停顿门禁与单 Deck 隔离 |
| **Codex / DeepSeek Harness** | `skills/ppt-workflow/SKILL.md` + `AGENTS.md` | 跨 Harness 单一真相源（SSOT）；纯文本 Harness 建议完成 Stage 1–2 后交棒多模态 Harness 完成 Stage 3–5 |

---

## 2. 端到端 5 阶段实操步骤

在一个支持子代理的环境里即可完成五个阶段。主控负责两次人工确认，独占大纲、规格、组装和 QA 写权，研究员、美术指导、独立审稿人和分章作者各自交付约定产物。无子代理时按角色顺序执行，仍需在 Stage 2 和 Stage 3 分别等待人工批准。详见 [协作与交接指南](../references/orca-parallel-guide.md)。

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
- **产物检查**：`decks/<slug>/01_sources/` 下会生成 `S01_*.md`、`S02_*.md` 与 `manifest.json`。研究员另写 `01_sources/KEY_FACTS_ANCHOR.md`，逐条标明 5–10 个核心数据或文献出处，列出容易误读的术语。PowerShell 5.1 可能把文件名中的中文弯引号当成参数边界，本地资料统一传 `00_raw` 目录。

有指定模板时，代理在起草前按[原页预选](../references/template-preselection.md)查库，必要时提前执行下文模板导入。代理根据原页生成项目内校准文件，列出每个模板在各页应保留的可见特征。没有指定模板就直接起草。

### Stage 2：生成大纲并过 Gate 1（人工锁结构）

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

**V6 局部返修**。主控运行 `.\.venv\Scripts\python.exe scripts\preview.py "decks\<slug>"`，默认检查样稿。加 `--slides 4,7-9` 可指定原页。门 2 前只允许已登记样页。首次生成选定页，以后只构建和渲染输入改变或 PNG 损坏的页。按返回的 `pages` 打开图片，`rebuilt` 列出本次重做页，`reused` 列出复用页。更新 Office、转换器或同名字体后用 `--refresh`。预览保存在 `06_output/preview/`，`preview.pptx` 只含最近重做的页。正式送审仍需完整构建样稿或终稿、渲染和独审。

**连续用 WPS 改同一组页**时，在可持续输入的终端运行下列命令。首次预览立即输出一行 JSON。改完 SVG 后输入 `next` 并回车，每轮重新核验审批和输入。输入 `quit` 或关闭标准输入即可退出，送审前先退出。只复用本次启动且没有其他文稿的 WPS 实例。空闲 90 秒后释放该实例，下一次需要导出时自动重开。命令仍等候输入，不轮询文件。工具无法保留输入流时用原来的单次命令。

```powershell
.\.venv\Scripts\python.exe scripts\preview.py "decks\<slug>" --renderer wps --session
```

1. **大纲前拆解和检索模板，门 1 后才提取素材到 `04_slides`**
   若已将参考模板放到 `templates/_inbox/<file>.pptx`，先拆解到 `templates/<template-name>/`（自动产出去重后的 `elements/el_<hash12>.svg`、`elements_index.json` 与外链 `assets/img_<hash12>.<ext>`；外部模板 `< 12px` 小字号记入 `brand.json` 的 `small_font_warnings` 不再阻断导入，新制稿件仍严格拦截 `FM-01`）。推荐先用 `search` 检索去重后的唯一素材，再用 `extract-element --copy-assets-to` 迁移依赖图片（或 `--embed-images` 内嵌），确保移走源模板后仍可离线编辑和构建：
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
   - **Track A（`ai_generate` 环境变量直连生图）**：若未通过宿主 MCP 生成、而是配置了生图 API Key，则运行 `generate_assets.py`（未配置 Key 时退出码 `0` 优雅降级为 `vector_only`，纯矢量仅用于数据图表与架构流程图）：
     ```powershell
     .\.venv\Scripts\python.exe scripts\generate_assets.py decks\<slug> --update-spec --role coordinator --json
     ```
3. **可选：配置原生页面切换与分组入场动画（`motion`）**：
   - 在 `03_spec.json` 顶层添加可选 `motion` 对象即可开启原生 PowerPoint 切换与动画（支持按页覆盖）：
     ```json
     "motion": {
       "default_transition": "fade",
       "default_animation": "entrance_fade"
     }
     ```
   - 启用 `motion` 时，逐页 SVG 需将静态背景/页眉/页脚归入顶层 `<g id="bg">` / `<g id="header">` / `<g id="footer">`，并将正文内容按 2–4 个逻辑区块分组为 `<g id="content-1">` / `<g id="card-1">` 等。
   - 调试静态版式或排查重叠时，可向 `build_pptx.py` 传入 `--no-motion` 临时关闭动效注入。
4. **只做标杆样页并真机出图**：  
   Agent 只编写 `pilot_slides`（通常为第 1、2 页）对应的 SVG，先校验再组装并真机渲染 PNG：
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides --spec decks\<slug>\03_spec.json
   .\.venv\Scripts\python.exe scripts\build_pptx.py decks\<slug> --pilot --json
   # 静态排版调试时可加 --no-motion：
   # .\.venv\Scripts\python.exe scripts\build_pptx.py decks\<slug> --pilot --no-motion --json
   .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug>\06_output\pilot.pptx --out-dir decks\<slug>\05_qa --renderer auto --json
   ```
   样稿和终稿均按[本地独审派发](../references/critic-dispatch.md)归档逐页原话。收件时加 `--inspect` 可直接查看本轮逐页结果。检查 `status` 为 `ready` 后，将 `event_id` 填入主控复看的 `observation_id`。用 `--observations` 追溯所有批次。模板项目另按[两轮对照](../references/template-comparison.md)逐项核查。V6 首轮用 `--viewer-brief`，只把 `viewer` 和对应附件交给独立审稿人。主控按 `coordinator.packet_path` 读取完整包，在全稿规格中逐条定位样页之外的锚点，到 Stage 5 再对照终稿 PNG 核验。主控根据审稿单修正并重新渲染，再把样页交给用户。
5. **Gate 2 人工确认清单**：查看渲染出的 `decks/<slug>/05_qa/pages/slide_01.png`、`slide_02.png` 与 `contact_sheet.png`，重点确认：
   - 主色/辅色、字体阶梯与留白比例是否符合预期；
   - 标题、正文、卡片与页脚的对齐与对比度是否清晰；
   - 若复用企业模板，页眉/装饰元素与品牌色调是否还原准确。
6. 主控按[独审交接](../references/orca-parallel-guide.md)和[处置历史](../references/issue-history.md)提交本轮逐页复看。红线或 P0 未清，先返修、重建并重新独审。运行 `scripts\approvals.py show-2 "decks\<slug>"` 归档已核对的包、实图和记录，展示返回的联系表及原页，立即停下。
7. 你看过样页并明确回复“批准样稿”或“同意”后，主控才运行 `scripts\approvals.py approve-2 "decks\<slug>" --snapshot $snapshot --reply $reply`，参数分别使用展示编号和回复原文。样稿或素材变更、归档缺失均需回到门 2。改变主张先回门 1。

### Stage 4：按页码分工，主控统一组装

- **顺序出页**：直接由当前 Agent 按 `03_spec.json` 依次编写剩余 `decks/<slug>/04_slides/slide_NN.svg`。
- **并行出页**
  Gate 2 通过后，主控将锁定的规格、样页和素材交给分章作者。可用当前环境的子代理，或在 Antigravity 中使用 `/swarm`。
  1. **Coordinator** 将剩余页码划分为互不重叠的章节区间（如 `chapter-1` 负责 `slide_03`–`slide_06`，`chapter-2` 负责 `slide_07`–`slide_10`），各 Worker 在独立 worktree/`share` 中并行编写并自检 `validate.py svg <slide> --spec decks\<slug>\03_spec.json`。
  2. **主控**逐批检查页码边界与 SVG 校验结果，只接收分配范围内的文件。
  3. **单写者组装**：由 Coordinator 统一执行全量校验与 `.pptx` 组装（完整协议见 `references/orca-parallel-guide.md`）：
     ```powershell
     .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides --spec decks\<slug>\03_spec.json
     .\.venv\Scripts\python.exe scripts\build_pptx.py decks\<slug> --json
     ```
  - 最终原生可编辑成品原子写入 `decks/<slug>/06_output/deck.pptx`（所有文字与图形均可在 PowerPoint / WPS 中直接选中编辑）。

### Stage 5：真机视觉 QA 闭环与临时产物清理

1. **全量真机渲染**：
   ```powershell
   .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug> --renderer auto --json
   ```
   输出逐页 16:9 PNG（`05_qa/pages/slide_NN.png`）、总览拼图（`05_qa/contact_sheet.png`）与初始报告（`05_qa/qa_report.json`，初始状态为 `pending_visual_review`，并自动填入 `static_warnings` 静态预警列表）。
   报告中的路径从报告所在目录解析，例如 `pages/slide_01.png` 和 `../06_output/deck.pptx`。归档时移动整个 deck。旧报告若仍指向原目录，即使旧副本存在也会报 `MISSING_FILE`，应在新位置重渲染并重新审阅。自定义 `--out-dir` 的允许范围通常是输出目录本身，名为 `05_qa` 时扩至其父目录。范围外的 PPTX 会在输出目录保存 `qa_input_<hash>.pptx` 副本，内容改变后旧副本仍保留。
2. **独立终审与定点返工**
   - 先检查 `05_qa/qa_report.json` 中的 `static_warnings`（如 `TEMPLATE_NAME_LEAK_WARNING`），再结合 `05_qa/contact_sheet.png` 对每一页被标记的或高密度的 `05_qa/pages/slide_NN.png` 进行逐页多模态放大核验。
   - 再由新的只读审稿人核对全稿配图、语义色、图表单位和量级、卡片文案、模板名及核心锚点覆盖。主控记录问题和复查结果。
   - 对照 `references/failure-modes-checklist.md` 的 8 类失败模式（`FM-01`–`FM-08`），发现问题时必须遵守修复铁律：**先删减内容密度 → 再调版式结构 → 最后微调装饰**，严禁把字号缩到 `12px`/`12pt` 以下掩盖溢出；仅修改缺陷页 SVG 后重跑校验、组装与渲染（最多 2 轮自动返工）。
3. 主控按[逐页复看规则](../references/orca-parallel-guide.md)核对本轮 PNG 和告警，将五条红线、锚点落点与[问题处置](../references/issue-history.md)写入项目内的 `review.json`。主控复看后用下面的命令签收终稿。省略 `--status passed` 只登记审查。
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
   确认 `decks/<slug>/06_output/deck.pptx` 交付无误后，可用 `scripts/clean.py` 安全清理渲染图、样页与缓存：
   ```powershell
   # 1. 默认 dry-run：仅列出将清理的白名单路径与预计释放字节数，绝不删除任何文件
   .\.venv\Scripts\python.exe scripts\clean.py --deck <slug> --json

   # 2. 确认清单无误后，显式加 --apply 执行删除（可选加 --include-backups 一并清理 *_svg_backup.pptx）
   .\.venv\Scripts\python.exe scripts\clean.py --deck <slug> --apply
   .\.venv\Scripts\python.exe scripts\clean.py --deck <slug> --include-backups --apply
   ```
   - **硬保护承诺**：无论传入何种参数，`scripts/clean.py` **绝不删除** `00_raw/`、`01_sources/`、`02_outline.json`、`03_spec.json`、`04_slides/` 与 `06_output/deck.pptx`（以及 `.venv/`、`.git/`、`templates/`、`scripts/`、`contracts/`、`third_party/`）。

---

## 3. Windows 常见排障 FAQ

### Q1：本机没有安装 Microsoft PowerPoint，只有 WPS 或 LibreOffice 怎么办？

`scripts/render_qa.py --renderer auto` 内置了 3 级自动回退链，无需改代码：

1. **PowerPoint COM**（`PowerPoint.Application`，报告中记为 `powerpoint_com`）：优先使用，字体与排版最贴近原生呈现；
2. **WPS COM**（`Kwpp.Application`，报告中记为 `wps_com`）：未装 PowerPoint 时自动无缝切换至本地 WPS 演示；
3. **LibreOffice + Poppler**（报告中记为 `libreoffice_fallback`）：前两者均不可用时回退，需要本机 `PATH` 中同时存在 `soffice` 与 `pdftoppm`。

- 需要手动指定渲染后端时，可传入 `--renderer powerpoint`、`--renderer wps` 或 `--renderer libreoffice`。
- 使用非 PowerPoint 后端时，`05_qa/qa_report.json` 会写入提示性字段 `fallback_warning`（例如 `"Rendered by wps_com. Recheck fonts and line breaks in PowerPoint."`）。这不是报错，而是提醒你留意中文字体行宽差异。
- 若 3 级后端全部不可用，会提示 `RendererUnavailable`：请安装 Microsoft Office / WPS Office（`requirements.txt` 已含 `pywin32`），或将 LibreOffice (`soffice`) 与 Poppler (`pdftoppm`) 加入系统 `PATH`。

### Q2：中文字体缺失、换行错位或触发 `FM-01` / `FM-03` 告警怎么处理？

- **字体缺失与回退（FM-03）**：Windows 下统一使用系统预装字体栈并在 `03_spec.json` 的 `theme.fonts` 中锁死：
  - 标题与正文：`Microsoft YaHei, Segoe UI, Arial`
  - 代码与等宽数字：`Consolas, Cascadia Mono, monospace`
  - 不要在 SVG 中引用未安装的第三方字体或远程 `@font-face` / `<link>`（既易导致跨机回退折行，也会被 `validate.py svg` 拦截）。
- **极小字号拦截（FM-01）**：`validate.py svg` 会静态检查 `<text>`、`<tspan>`、`<style>` 规则以及 `<g>`/`<svg>` 继承的 `font-size`，任何低于 `12px`/`12pt` 的字号在新稿校验中都会直接报错（仅在外部参考模板导入阶段改为记录到 `brand.json` 的 `small_font_warnings` 不阻断导入）。遇到文字溢出时，应删减文案或调大卡片高度，而不是缩小字号。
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

研究者须交非空的必留项文档，并在 `counterexample` 指向可解码的反例图。首次登记时两份文件均须列入研究者的 `writes`。多人制作样页时，每人填一条 `art_director`，原页不能重复。例如主控返修样页 2，就把上例的 `[1, 2]` 拆成 `Designer` 领 `[1]`、`Owner` 领 `[2]`，独审包列出全部实际制页者。门 2 有效后，作者才可互斥领取其余原页。主控独占大纲、规格、构建、渲染和签收。独审不能兼任研究者、制页者或主控，另开只读隔离会话，只给[职责指南](../references/orca-parallel-guide.md)规定的四类附件。交接记录留在主控侧。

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
