# 架构规格书：本地 AI Native PPTX 制作工作流

## Problem Statement

用户希望在自己的 Windows 电脑上搭建一套端到端的 AI 制作 PPT 工作流，解决以下痛点：

1. 市面上的在线 AI PPT 工具大多产出不可编辑的扁平图片或锁定平台模板，拿到 PowerPoint 里改字、调图、复用已有模板元素非常困难。
2. 手头同时拥有 Codex、Antigravity、DeepSeek Harness (`dsh`) 以及 Orca 等本地 Agent 工具，但缺乏一套 Harness 无关、跨模型可接力的标准工作流资产。
3. 直接让 LLM 写代码生成 PPT 时，容易出现逻辑跑偏、风格不统一、中文字体换行溢出、卡片重叠等“代码跑通但视觉翻车”的问题。

## Solution

构建一个 Harness 无关的本地 Git 仓库工作流，以 [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master) 的原生 DrawingML 转换与模板元素拆解能力为底座，裁剪非核心附件，并嫁接严格的 JSON 阶段契约、两道人工确认门禁（锁大纲 + 锁标杆样页）以及 Windows 本地真机渲染视觉自检闭环。

所有规则通过渐进式披露的 `SKILL.md` 暴露给 Codex、Antigravity 和 DeepSeek Harness，所有确定性解析、校验、构建与转图动作由本地 Python CLI 执行；需要多 Harness 协力时，依托文件契约与每页独立中间文件在 Orca 的多 `git worktree` 中并行推进。

## User Stories

1. 作为演示文稿作者，我希望只输入一句话主题时，Agent 能自动调研并沉淀带出处编号的本地素材，以便内容有据可查、不凭空杜撰数据。
2. 作为演示文稿作者，我希望把零散的本地 PDF、DOCX、Markdown 或网页链接丢进任务目录，由脚本统一转为结构化 Markdown 素材，以便任意模型都能稳定读取。
3. 作为演示文稿作者，我希望在画页面之前先审阅并锁定一份分页大纲（包含每页行动式标题、核心论点、页型和叙事节奏），避免方向跑偏造成全稿返工。
4. 作为演示文稿作者，我希望把网上下载的或自己收藏的参考 `.pptx` 模板导入本地模板库，让 Agent 拆解并复用其中的配色、背景、装饰元素和版式结构来制作新 PPT。
5. 作为演示文稿作者，我希望在批量生成全稿前先看到 1 到 2 页标杆样页的真实渲染效果并确认风格，以便锁定视觉基调和信息密度。
6. 作为演示文稿作者，我希望所有数据图表、流程图和架构图默认使用矢量代码生成，以便导出到 PowerPoint 后图形清晰、数字和标签可直接编辑。
7. 作为演示文稿作者，我希望封面或概念页能按需调用外部 AI 生图接口，且在未配置 API Key 或接口不可用时自动优雅降级为纯矢量版式，不阻断主流程。
8. 作为演示文稿作者，我希望最终产物是真正的原生可编辑 `.pptx`（文本框、原生形状、组合卡片），而不是整页截图贴图，以便在 PowerPoint 中继续精修或交付他人修改。
9. 作为演示文稿作者，我希望系统在交付前自动调用本机 PowerPoint（或兜底 LibreOffice）将 `.pptx` 渲染为逐页 PNG 并拼出总览图，由多模态 Agent 检查溢出、重叠和对比度缺陷并定向修复。
10. 作为多工具用户，我希望同一套工作流既能用单一主力 Harness（Antigravity 或 Codex）跑完全程，也能切到 DeepSeek Harness 低成本磨大纲，再通过 JSON 文件契约无缝交棒。
11. 作为 Orca 用户，我希望每次制稿任务与每页 SVG 中间态相互隔离，以便在 Orca 中开多个 `git worktree` 让不同 Agent 并行画不同章节而不产生文件写冲突。
12. 作为 Orca 用户，我希望 Python 虚拟环境与本地模板库在多 worktree 间共享，避免每次新建并行任务都重复安装依赖或复制模板。
13. 作为工作流维护者，我希望任何阶段的 JSON 或 SVG 违反契约时，本地校验脚本立刻返回明确错误码和定位信息，而不是把坏数据传给下游。
14. 作为工作流维护者，我希望视觉修稿遵循“先查内容密度，再调版式结构，最后调装饰细节”的顺序，防止 Agent 用缩小字号或删核心信息的方式掩盖布局缺陷。

## Implementation Decisions

### 1. 核心架构原则（来自 pstack）

- **Foundational Thinking**：先冻结目录契约与两份核心 JSON Schema（`contracts/outline.schema.json`、`contracts/spec.schema.json`），再编写脚本与 `SKILL.md`。
- **Subtract Before You Add**：基于 `hugohe3/ppt-master` 做减法，MVP 阶段移除 `edge-tts` 语音旁白、多平台自动发布等非核心模块，只保留 SVG 转原生 DrawingML 转换器、模板拆解机制与矢量图标资产。
- **Boundary Discipline**：外部输入（用户文档、搜索结果、LLM 生成的 JSON 与 SVG）全部在边界处由确定性 Python CLI 校验；校验通过后下游构建脚本信任内部契约，不再散落重复防御代码。
- **Separate Before Serializing Shared State**：单次任务独占 `decks/<project-slug>/`，每页独占 `04_slides/slide_NN.svg`，仅在组装 `.pptx` 阶段单写者串行合并，天然适配 Orca 多 `git worktree` 并行。
- **Prove It Works**：交付前必须通过真机渲染出图（PowerPoint COM 优先，LibreOffice 兜底）并完成多模态视觉巡检，拒绝以“脚本退出码为 0”作为交付证明。

### 2. 端到端 5 阶段流水线与两道人工门禁

1. **阶段 1（资料吸收与调研）**：`ingest.py` 将本地 PDF/DOCX/MD/TXT/URL 解析为带来源编号（`[S1]`, `[S2]`）的 `01_sources/*.md`。若主题缺少足够事实支撑，优先使用当前 Harness 原生联网能力补充；若当前 Harness 无联网能力，通过可选 Search MCP 槽位（Tavily / Exa / Firecrawl）拉取并落盘到 `01_sources/`。
2. **阶段 2（大纲策划与门禁 1）**：Agent 基于 `01_sources/` 生成 `02_outline.json`，经 `validate.py outline` 校验后，**强制暂停等待用户确认**（门禁 1）。确认内容包含页数、每页行动式标题、论点、资料引用 ID 与信息密度节奏。
3. **阶段 3（风格模板与样页门禁 2）**：确定风格来源（从本地 `templates/` 选用已拆解的用户模板元素，或使用内置设计风格），生成 `03_spec.json` 并经 `validate.py spec` 校验。先渲染 1 到 2 页标杆样页（封面 + 1 页高密度内容页），经 `build_pptx.py` 与 `render_qa.py` 导出真实 PNG，**强制暂停等待用户确认视觉基调**（门禁 2）。
4. **阶段 4（全稿渲染与原生组装）**：锁风格后批量生成剩余全部 `04_slides/slide_NN.svg`（支持在 Orca 中按章节分 worktree 并行生成）。全部页面通过 `validate.py svg` 后，由 `build_pptx.py` 调用原生 DrawingML 转换器单点合成为 `06_output/deck.pptx`（同时保留 `_svg_backup.pptx` 作为参照）。
5. **阶段 5（真机视觉验收与定向修页）**：`render_qa.py` 在 Windows 上优先通过 PowerPoint COM（`pywin32` / PowerShell）导出每页高清 PNG 并拼出 `05_qa/contact_sheet.png`；若本机未安装桌面版 PowerPoint，自动降级至 LibreOffice Headless 转 PDF 再转 PNG。多模态 Agent 对照 `references/failure-modes-checklist.md` 逐页巡检，仅对有缺陷页面定向修 SVG 并重跑组装与转图（最多 2 轮自动修稿，超出则向用户报告具体阻塞页）。

### 3. 目录与文件状态契约

单次任务工作区严格按阶段编号推进，所有状态可被 Git 追踪、跨 Harness 接力：

```text
decks/<project-slug>/
├── 01_sources/
│   ├── manifest.json          # 来源索引（ID、原始路径/URL、提取时间）
│   └── S01_<name>.md          # 带页码或段落标注的纯文本素材
├── 02_outline.json            # 门禁 1 产物（受 contracts/outline.schema.json 约束）
├── 03_spec.json               # 单页版式、模板元素引用、图表与配图槽位契约
├── 04_slides/
│   ├── slide_01.svg           # 每页独立文件，支持 Orca 多 worktree 并行写入
│   └── slide_02.svg
├── 05_qa/
│   ├── pages/slide_01.png     # 真机 PowerPoint / LibreOffice 渲染结果
│   ├── contact_sheet.png      # 拼图总览，适配 Orca Rich Previews 与单次看图巡检
│   └── qa_report.json         # 结构化巡检记录（缺陷分级、页码、修复状态）
└── 06_output/
    ├── deck.pptx              # 主交付物：原生可编辑 DrawingML PPTX
    └── deck_svg_backup.pptx   # 视觉参照备份
```

### 4. 模板导入与元素复用机制（MVP 范围）

- 复用 `hugohe3/ppt-master` 的 `/create-template` 拆解范式，将用户放入的参考 `.pptx` 拆解至 `templates/<template-name>/`，包含 `brand.json`（配色、字体栈、Logo 资产）、`layouts/`（结构化 SVG 版式与可复用装饰组件）以及 `catalog.md`（供 Agent 检索的版式菜单）。
- `03_spec.json` 的每页通过 `template_ref` 与 `element_refs` 显式声明复用哪些模板元素，保证跨页风格一致且可追溯。

### 5. 可插拔 AI 生图槽位

- 封面或概念页在 `03_spec.json` 中可声明 `image_slot`（含比例、主题描述与 `fallback_mode: "vector_only"`）。
- `generate_assets.py` 检查本地环境变量中的生图 Provider Key（按需启用）；若未配置 Key 或调用失败，记录降级日志并由 SVG 生成阶段改用纯矢量几何/图标版式填充，绝不阻塞交付。

### 6. Harness 编排与 Orca 集成

- 根目录放置标准化 `skills/ppt-workflow/SKILL.md`，采用渐进式披露：入口文件只保留 5 阶段总控流程与 CLI 调用契约，细则按阶段按需读取 `references/`，控制上下文膨胀。
- 跨 Harness 协作以磁盘上的 `02_outline.json` / `03_spec.json` / `04_slides/` 为唯一真相源：
  - 日常单人运行：由具备多模态看图能力的主力 Harness（Antigravity 或 Codex）端到端执行。
  - 降本接力：可将阶段 1 和阶段 2 交给 DeepSeek Harness (`dsh`) 产出 `02_outline.json`，再由主力 Harness 接手阶段 3 至 5。
  - 并行加速：在 Orca 中通过 `orca.yaml` 将 `.venv` 和 `templates/` 设为 Worktree Shared Paths，主控 Agent 通过 `orca worktree create` 按章节分发 `04_slides/slide_NN.svg` 生成任务，完成后合并分支并单点执行 `build_pptx.py` 与 `render_qa.py`。

## Testing Decisions

### 好的测试标准

遵循 `Test Behavior, Not Implementation`：只断言外部可观察契约（CLI 退出码、JSON Schema 校验结果、生成 `.pptx` 的真实 OOXML 结构与可编辑对象数、导出 PNG 的分辨率与非空性），不测试脚本内部私有函数调用顺序。

### 最高测试接缝（Test Seams）

1. **边界校验接缝（`validate.py`）**：用合法与故意破坏的 fixture（缺出处编号、超字数、非法页型、缺失 `viewBox` 的 SVG）跑 `validate.py`，断言错误码与精准报错字段。
2. **模板拆解接缝（`template_onboard`）**：输入 1 份最小真实 `.pptx` 样板，断言产出 `brand.json`、`catalog.md` 与合法 SVG 片段。
3. **构建与真机渲染接缝（`build_pptx.py` + `render_qa.py`）**：输入 2 页最小合规 SVG fixture，断言产出的 `.pptx` 可被 `python-pptx` 无错读取、包含原生文本框与形状对象（而非单张整页位图），且 `render_qa.py` 在当前 Windows 环境下产出 1920x1080（或 16:9 等比）的非空 PNG 与 `contact_sheet.png`。
4. **优雅降级接缝（`generate_assets.py` + `render_qa.py`）**：在无生图 API Key 时断言生图脚本返回零阻塞降级状态；在模拟无 PowerPoint COM 时断言 `render_qa.py` 自动回退 LibreOffice 路径并记录所选引擎。

## Out of Scope

以下能力明确不纳入 MVP，避免过早复杂化：

- **严格字节级 OOXML 母版占位符填空旁路**（如 `tristan-mcinnis/pptx-from-layouts-skill` 的 `slide_layouts` 占位符直填模式）：留作 Phase 2 独立插件，后续挂入同一 `SKILL.md` 路由即可。
- **HTML-native 浏览器全屏放映与动效引擎**（如 `frontend-slides` 路线）：保持独立，不与 Native PPTX 管线耦合。
- **语音旁白生成（`edge-tts`）与视频导出**：从 `ppt-master` 底座中裁剪。
- **自建本地 PowerPoint MCP Server**：明确采用 CLI-first + `SKILL.md`，不维护常驻 MCP 绘图服务。
- **多模型直连 API 编排器**：不另写 BYOK 调度后台，全部复用现有 Codex / Antigravity / DeepSeek Harness 订阅与 Orca。

## Further Notes

- Windows 环境执行 PowerPoint COM 自动化时，需确保后台无卡死的 `POWERPNT.EXE` 残留进程，脚本需使用 `try/finally` 显式关闭演示文稿句柄并在无其他打开窗口时退出实例。
- 字体一致性是 Windows 与 LibreOffice 渲染差异的首要来源：模板与内置风格默认声明 Windows 常见中英文字体栈（如 `Microsoft YaHei`、`Segoe UI`、`Arial`），并在 `brand.json` 中记录本机缺失字体警告。
