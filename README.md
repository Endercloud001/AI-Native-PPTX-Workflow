# AI Native PPTX Workflow

一套面向 Windows 本地的、Harness 无关（兼容 Antigravity / Codex / DeepSeek Harness）的端到端 AI 制作原生可编辑 `.pptx` 工作流。

底层基于裁剪封装的 [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)（MIT）原生 DrawingML 转换引擎，结合 JSON Schema 边界契约、两道人工门禁（锁大纲 + 锁标杆样页）、用户 `.pptx` 模板拆解复用、无 Key 零阻塞纯矢量降级，以及真机渲染视觉 QA 闭环。完整新手实操与 Windows 排障请阅读 **[docs/USER_GUIDE.md](docs/USER_GUIDE.md)**。

## 核心特性

- **100% 原生可编辑**：逐页矢量 SVG 转为原生 DrawingML 形状与文本框，可在 PowerPoint / WPS 中直接修改文字、配色与图表。
- **两道硬门禁**：大纲未审批拒绝进入规格阶段，标杆样页未审批拒绝全量组装，避免跑偏返工。
- **离线/零配置可用**：未配置 AI 生图环境变量时自动降级为纯矢量版式（退出码 `0`）；真机出图支持 `PowerPoint COM → WPS COM → LibreOffice` 自动回退。
- **确定性清理**：提供 `scripts/clean.py` 默认 dry-run 预览，显式 `--apply` 仅清理白名单缓存与临时文件，绝不删除原始资料、SVG 源码与成品 `deck.pptx`。

## 快速开始（Windows PowerShell）

```powershell
# 1. 创建 Python 3.10+ 虚拟环境并安装依赖（推荐 uv；未安装 uv 时可用下方标准 venv 备选）
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt

# 备选：使用 Python 标准 venv + pip（无需安装 uv）
# python -m venv .venv
# .\.venv\Scripts\pip.exe install -r requirements.txt

# 2. 运行全量行为与真机验收测试
.\.venv\Scripts\python.exe -m pytest -v
```

## 30 秒上手：3 种场景开场提示词

打开本仓库并启动你的 Coding Agent 后，直接复制以下任一提示词即可开始：

### 场景 1：纯主题一句话生成

```text
请使用 ppt-workflow，围绕「2026 企业级 AI Agent 落地路线图」制作一份 10 页 16:9 中文高管汇报 PPT（项目名 ai-agent-roadmap）。先调研整理来源并产出大纲，停在 Gate 1 等我审批后再继续。
```

### 场景 2：放入 `decks/<slug>/00_raw/` 本地文档生成

先把 PDF / DOCX / Markdown / TXT / HTML 资料放进 `decks/q3-review/00_raw/`（已由 `.gitignore` 忽略原始文件，保留 `.gitkeep`），再发送：

```text
我已把原始资料放进 decks/q3-review/00_raw/，请使用 ppt-workflow 吸收这些文档，面向技术管理层制作一份 12 页 16:9 季度复盘 PPT（项目名 q3-review）。严格按 5 阶段执行，大纲和样页分别停在 Gate 1 / Gate 2 等我确认。
```

> 懒得手动创建 `decks/<slug>/00_raw/` 时，也可直接向 Agent 发送本机文件绝对路径（如 `D:\docs\q3-review.pdf`），由 Agent 直接调用 `scripts/ingest.py` 吸收。

### 场景 3：放入 `templates/_inbox/` 参考 `.pptx` 模板复用生成

先把企业或个人参考 `.pptx` 模板放进 `templates/_inbox/`（已由 `.gitignore` 忽略 `*.pptx`，保留 `.gitkeep`），再发送：

```text
我已把参考模板放进 templates/_inbox/company.pptx，请使用 ppt-workflow 先将其拆解为模板 corp-main，再基于 decks/product-launch/00_raw/ 中的文档制作 8 页产品发布 PPT（项目名 product-launch），严格复用该模板配色与装饰元素，并按 Gate 1 / Gate 2 停顿确认。
```

> 8 页以上大稿在通过 Gate 2 后，可在 Antigravity 中开启 `/swarm` 按章节并行编写 SVG，详见 `references/orca-parallel-guide.md`。

## 两道人工门禁与交付验收：你需要确认什么

- **Gate 1 — 审大纲（`decks/<slug>/02_outline.json`）**
  - 确认总页数与叙事结构是否贴合汇报时长与听众。
  - 确认每页 `action_title` 是明确结论句（而非空泛名词标签），内容页绑定了真实 `source_refs` 且无连续 4 页高密度排布。
  - 明确同意后，Agent 写入 `"approved_by_user": true`，才允许进入阶段 3。
- **Gate 2 — 看样页图（`decks/<slug>/05_qa/pages/` 与 `contact_sheet.png`）**
  - 先检查 1–2 页标杆样页经真机渲染出的 PNG：核对主色/辅色、字体层级、留白边距与企业模板装饰还原度。
  - 明确同意后，Agent 写入 `"pilot_approved_by_user": true`（存入 `03_spec.json`），才允许全量出页与组装。
- **Stage 5 — 真机视觉 QA 与收尾清理**
  - Agent 必须看真实渲染图并执行 `render_qa.py --record-review` + `validate.py qa`（默认要求 `status == "passed"` 且 `p0_count == 0`）才能交付 `decks/<slug>/06_output/deck.pptx`。
  - 交付后可运行 `scripts/clean.py --deck <slug>` 预览待清理的渲染图与临时样页，确认后再加 `--apply` 释放空间。

## Coding Agent 入口发现

- **Antigravity**：打开仓库即自动加载根目录 `AGENTS.md`（硬约束与 CLI 契约）及 `.agents/skills/ppt-workflow/SKILL.md`（工作区 Skill 入口）；大规模多章节制稿支持过 Gate 2 后使用 `/swarm` 并行加速。
- **Codex / 其他多模态 Harness**：加载跨 Harness 单一真相源入口 `skills/ppt-workflow/SKILL.md`，按阶段渐进式读取 `references/`。
- **DeepSeek Harness**：同样以 `skills/ppt-workflow/SKILL.md` 为入口，适合 **Stage 1–2** 资料吸收与磨大纲；进入 **Stage 3–5** 样页确认与真机视觉验收时，需交棒多模态 Harness 或人工直接查看渲染图。

## 5 阶段 CLI 工具链与清理命令

所有命令均在仓库根目录通过 `.\.venv\Scripts\python.exe` 执行：

| 阶段 | CLI 脚本 | 核心命令与门禁行为 |
| :--- | :--- | :--- |
| 1. 资料吸收 | `scripts/ingest.py` | 吸收 `decks/<slug>/00_raw/` 本地文件、URL 或调研笔记，幂等生成 `01_sources/SNN_*.md` + `manifest.json` |
| 2–5. 边界校验 | `scripts/validate.py` | `outline`（来源与连续高密度拦截）；`spec --outline [--check-templates]`（强制 Gate 1 `approved_by_user == true`）；`svg [--spec] [--asset-root <dir>]`（画布 `viewBox`、防路径逃逸、`--asset-root` 校验模板 `../assets/` 外链、新稿严格拦截 `< 12px` 字号 FM-01 与位图退化 FM-08）；`qa [--allow-pending] [--json]`（默认强制 `status == "passed"` 且 `p0_count == 0`，中间态结构核查需显式传 `--allow-pending`） |
| 3. 模板拆解 | `scripts/template_onboard.py` | 拆解 `templates/_inbox/*.pptx` 到 `templates/<name>/`，产出去重后的 `elements/el_<hash12>.svg`、`elements_index.json` 与外链 `assets/img_<hash12>.<ext>`（外部模板 `< 12px` 小字号记入 `brand.json` 的 `small_font_warnings` 不阻断导入）；`search` 支持跨模板唯一素材检索（`--template`/`--kind`/`--color`/`--image-hash`/`--limit`/`--json`）；`extract-element --prefix <prefix> --copy-assets-to decks\<slug>\04_slides\assets`（可选 `--asset-href-prefix`/`--embed-images`）输出前缀化 `<g>` 并迁移图片，移走源模板后仍可离线构建 |
| 3. 可选生图 | `scripts/generate_assets.py` | 仅从环境变量读取 Key 并按内容哈希缓存；无 Key 或请求失败时退出码 `0` 优雅降级为 `vector_only` |
| 3–4. 原生组装 | `scripts/build_pptx.py` | `--pilot` / `--slides` 样页试跑；全量组装强制 Gate 2（`pilot_approved_by_user == true`）与逐页 SVG 校验，原子输出原生可编辑 `06_output/deck.pptx` |
| 5. 视觉验收 | `scripts/render_qa.py` | `--renderer auto --json`（PowerPoint COM → WPS COM → LibreOffice 自动回退，导出逐页 PNG 与 `contact_sheet.png`）；`--record-review` 按 `(code, severity, description)` 幂等去重写回 `05_qa/qa_report.json` |
| 5. 产物清理 | `scripts/clean.py` | `[--deck <slug>] [--include-backups] [--apply] [--json]`：默认 dry-run 仅列出待删白名单缓存/临时产物与字节数，显式传 `--apply` 才删除；绝不触碰 `00_raw/`、`01_sources/`、`02_outline.json`、`03_spec.json`、`04_slides/`、`06_output/deck.pptx` |

### 单次制稿目录与安全清理速查

每次任务独立存放在 `decks/<slug>/`，核心产物按阶段顺序落盘：

- `00_raw/`：用户投放的原始本地源文档（受 `.gitignore` 忽略，保留 `.gitkeep`）
- `01_sources/`：`ingest.py` 生成的编号来源 `SNN_*.md` 与 `manifest.json`
- `02_outline.json` / `03_spec.json`：Gate 1 大纲契约与 Gate 2 视觉规格契约
- `04_slides/`：逐页可编辑矢量源码 `slide_NN.svg`（及可选 `assets/` 配图缓存）
- `05_qa/`：`render_qa.py` 导出的逐页 PNG、`contact_sheet.png` 与 `qa_report.json`
- `06_output/deck.pptx`：最终原生可编辑成品（`scripts/clean.py` 默认 dry-run 预览，显式传 `--apply` 清理临时文件，永不删除上述受保护产物）

```powershell
# 预览将清理的渲染图与临时样页（默认 dry-run，不删除任何文件）
.\.venv\Scripts\python.exe scripts\clean.py --deck <slug> --json
# 确认无误后执行清理（如需同时清理 *_svg_backup.pptx，可附加 --include-backups）
.\.venv\Scripts\python.exe scripts\clean.py --deck <slug> --apply
```

## 仓库结构

```text
├── AGENTS.md                         # 仓库级 Coding Agent 硬约束与 CLI 契约速查
├── README.md                         # 快速上手、3 种开场提示词与工具链总览
├── docs/
│   ├── USER_GUIDE.md                 # 新手端到端实操指南与 Windows 常见排障 FAQ
│   └── adr/                          # 4 份架构决策记录
├── .agents/skills/ppt-workflow/      # Antigravity 自动发现工作区 Skill 入口
│   └── SKILL.md
├── skills/ppt-workflow/SKILL.md      # 跨 Harness 单一真相源（SSOT）入口 Skill
├── scripts/                          # 确定性本地 Python CLI（ingest/validate/template_onboard/generate_assets/build_pptx/render_qa/clean）
├── contracts/                        # 权威 JSON Schema（outline / spec / qa_report）
├── references/                       # 按阶段按需加载的调研、SVG、并行与视觉巡检细则
├── templates/
│   ├── _inbox/                       # 用户参考 .pptx 模板投递区（.gitignore 忽略 *.pptx，保留 .gitkeep）
│   └── icons/                        # 内置矢量图标库（拆解后的用户模板同存于 templates/<name>/）
├── decks/                            # 单次制稿隔离目录（decks/<slug>/00_raw/ 供投放原始资料，忽略内容保留 .gitkeep）
├── third_party/ppt_master/           # 裁剪封装的 ppt-master 核心（只读，MIT 许可）
├── issues/                           # 8 份历史垂直切片实施工单（01–08）
├── tests/                            # 行为测试、真机渲染与端到端回归测试
├── orca.yaml                         # Orca 多 git worktree 共享路径配置
└── SPEC.md                           # 完整架构规格书
```

## 延伸阅读与上游致谢

- **新手实操与 Windows 排障**：[docs/USER_GUIDE.md](docs/USER_GUIDE.md)
- **按阶段操作规范**：`skills/ppt-workflow/SKILL.md`、`references/source-research-contract.md`、`references/svg-authoring-guide.md`、`references/orca-parallel-guide.md`、`references/failure-modes-checklist.md`
- **上游致谢**：主渲染底座裁剪自 [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)（MIT License，见 `third_party/ppt_master/LICENSE` 与 `third_party/ppt_master/UPSTREAM_NOTICE.md`）；工程纪律参考 [Akxan/ppt-agent-skill](https://github.com/Akxan/ppt-agent-skill)（MIT）与 [stablyai/orca](https://github.com/stablyai/orca)。
