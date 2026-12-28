# AI Native PPTX Workflow

直接说“制作一份 PPT，讲清楚菜园轮值怎么交接”。只有“制作一份 PPT”且没给材料时，代理只问主题。已有可用环境直接开始，无需说版本、建目录或配置签名。你看一次逐页大纲、一次样页实图，按自己的话回复即可。

新稿默认使用 V6（1.3）。代理负责[建稿与版本保护](references/candidate-v6.md)、[本地记录](references/trusted-events.md)、[逐页独审](references/critic-dispatch.md)和最终核验。指定多套模板时，大纲前就会标出每套模板具体用在哪些页。历史项目按原版本和证据方式继续。见[实机结果和回放方法](docs/V6_DEFAULTS.md)。

一套面向 Windows 本地的、Harness 无关（兼容 Antigravity / Claude Code / Codex / DeepSeek Harness）的端到端 AI 制作原生可编辑 `.pptx` 工作流。

底层基于裁剪封装的 [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)（MIT）原生 DrawingML 转换引擎，结合 JSON Schema 边界契约、两道人工门禁（锁大纲 + 锁标杆样页）、用户 `.pptx` 模板拆解复用、无 Key 零阻塞纯矢量降级，以及真机渲染视觉 QA 闭环。完整新手实操与 Windows 排障请阅读 **[docs/USER_GUIDE.md](docs/USER_GUIDE.md)**。

## 核心特性

- **100% 原生可编辑与原生动效**：逐页矢量 SVG 转为原生 DrawingML 形状与文本框，支持 `motion` 原生页面切换与分组入场动画（调试可用 `--no-motion` 关闭）以及 CJK `<a:ea>` 字体绑定。
- **双轨视觉素材与离线降级**：支持 `web_photo` 真实摄影素材（`scripts/fetch_media.py` 规范化与水印风险提示）与 `ai_generate` AI 配图双轨策略；未配置生图 Key 时自动优雅降级为纯矢量（退出码 `0`）。
- **两道硬门禁与静态/真机双 QA**：大纲与标杆样页两道人工停顿门禁；真机出图支持 `PowerPoint COM → WPS COM → LibreOffice` 自动回退，并自动写入 `static_warnings` 辅助视觉巡检。
- **确定性清理**：提供 `scripts/clean.py` 默认 dry-run 预览，显式 `--apply` 仅清理白名单缓存与临时文件，绝不删除原始资料、SVG 源码与成品 `deck.pptx`。

## 首次部署（已有环境跳过）

```powershell
# 1. 创建 Python 3.10+ 虚拟环境并安装依赖（推荐 uv；未安装 uv 时可用下方标准 venv 备选）
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
# 开发及完整回归
uv pip install --python .venv\Scripts\python.exe -r requirements-dev.txt
.\.venv\Scripts\python.exe -B -m pytest -q -ra tests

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
做一份 PPT，向管理层介绍企业 AI 助手落地计划。
```

### 场景 2：放入 `decks/<slug>/00_raw/` 本地文档生成

先把 PDF / DOCX / Markdown / TXT / HTML 资料放进 `decks/q3-review/00_raw/`（已由 `.gitignore` 忽略原始文件，保留 `.gitkeep`），再发送：

```text
用 decks/q3-review/00_raw/ 里的资料给技术负责人做一份季度复盘 PPT。
```

> 也可把本机文件路径交给 Agent。Agent 先将资料复制到目标项目的 `00_raw/`，再将带引号的目录路径传给 `scripts/ingest.py`，由 Python 枚举文件。

### 场景 3：放入 `templates/_inbox/` 参考 `.pptx` 模板复用生成

先把企业或个人参考 `.pptx` 模板放进 `templates/_inbox/`（已由 `.gitignore` 忽略 `*.pptx`，保留 `.gitkeep`），再发送：

```text
用 templates/_inbox/company.pptx 的版式和 decks/product-launch/00_raw/ 中的资料做产品发布 PPT。
```

> 8 页以上大稿在通过 Gate 2 后，可在 Antigravity 中开启 `/swarm` 按章节并行编写 SVG，详见 `references/orca-parallel-guide.md`。

## 两道人工门禁与交付验收：你需要确认什么

- **Gate 1 — 审大纲（`decks/<slug>/02_outline.json`）**
  - 确认总页数与叙事结构是否贴合汇报时长与听众。
  - 确认每页 `action_title` 是明确结论句（而非空泛名词标签），内容页绑定了真实 `source_refs` 且无连续 4 页高密度排布。
  - Agent 用 `approvals.py show-1` 展示并归档大纲及来源差异，停下等待回复。明确同意后，用 `approve-1` 绑定快照编号和回复原文。
- **Gate 2 — 看样页图（`decks/<slug>/05_qa/pages/` 与 `contact_sheet.png`）**
  - 样稿经真机渲染、独审和主控复看后，Agent 用 `approvals.py show-2` 归档并展示全部样页实图，停下等待回复。
  - 核对字体层级、留白、关键条件与模板还原度。明确同意后，Agent 用 `approve-2` 绑定快照编号和回复原文，再组装全稿。
- **Stage 5 — 真机视觉 QA 与收尾清理**
  - Agent 必须同时核查 `05_qa/qa_report.json` 中的 `static_warnings` 与真实渲染图，执行 `render_qa.py --record-review` + `validate.py qa`（默认要求 `status == "passed"` 且 `p0_count == 0`），且恢复检查返回 `deliver` 才能交付 `decks/<slug>/06_output/deck.pptx`。
  - `scripts/clean.py --deck <slug>` 可预览待清理的渲染图与临时样页。执行 `--apply` 会直接删除清单中的文件。清除 `05_qa/` 后，再次交付前须重新渲染、独审和签收。

## Coding Agent 入口发现

三个 Skill 入口文件保持**字节级完全一致**（由 `tests/test_e2e_workflow.py` 自动校验）：

- **Antigravity**：自动加载根目录 `AGENTS.md` 及 `.agents/skills/ppt-workflow/SKILL.md`；大规模多章节制稿支持过 Gate 2 后使用 `/swarm` 并行加速。
- **Claude Code**：自动发现 `.claude/skills/ppt-workflow/SKILL.md`，同样遵循 `AGENTS.md` 硬约束与两道人工停顿门禁。
- **Codex / DeepSeek Harness**：加载跨 Harness 单一真相源 `skills/ppt-workflow/SKILL.md`，按阶段渐进式读取 `references/`（纯文本 Harness 适合 Stage 1–2，进入 Stage 3–5 时交棒多模态 Harness 或人工看图）。

## 5 阶段 CLI 工具链与清理命令

所有命令均在仓库根目录通过 `.\.venv\Scripts\python.exe` 执行：

| 阶段 | CLI 脚本 | 核心命令与门禁行为 |
| :--- | :--- | :--- |
| 1. 资料吸收 | `scripts/ingest.py` | 吸收 `decks/<slug>/00_raw/` 本地文件、URL 或调研笔记，幂等生成 `01_sources/SNN_*.md` + `manifest.json` |
| 2–5. 边界校验 | `scripts/validate.py` | `outline`（来源覆盖、`SINGLE_SOURCE_WARNING` 与连续高密度拦截）；`spec --outline [--check-templates]`（强制 Gate 1 `approved_by_user == true` 及图文版式 `image_slots` 校验）；`svg [--spec] [--asset-root <dir>]`（画布 `viewBox`、图片魔数与防路径逃逸、边界与 `< 12px` 字号 FM-01、对比度 FM-04 与位图退化 FM-08）；`qa [--allow-pending] [--json]`（默认强制 `status == "passed"` 且 `p0_count == 0`） |
| 1、3. 模板拆解与复用 | `scripts/template_onboard.py` | 大纲前按需导入、校准并预选各库原页。门 1 后用 `search` 跨模板检索，再用 `extract-element --prefix <prefix> --copy-assets-to decks\<slug>\04_slides\assets` 或 `--embed-images` 迁移图片。 |
| 3. 真实摄影/本地图 | `scripts/fetch_media.py` | `[--slide N --url URL \| --slide N --local PATH \| --from-spec] [--credit "..."] [--slot-id ID] [--update-spec --role coordinator] [--json]`：拉取或接入本地/MCP 生成图片，Pillow 校验归一化至 `04_slides/assets/media_<hash12>.<ext>`，提示高风险水印域名并原子回写 `03_spec.json` |
| 3. AI 生图 | `scripts/generate_assets.py` | 解析 `ai_generate` 配图槽位并按内容哈希缓存；无 Key 或请求失败时退出码 `0` 优雅降级为 `vector_only` |
| 3–4. 原生组装 | `scripts/build_pptx.py` | `[--pilot \| --slides <range>] [--no-motion] [--json]`：全量组装强制 Gate 2（`pilot_approved_by_user == true`），支持 `motion` 原生切换/分组动画（`--no-motion` 便于静态排版调试）与 CJK `<a:ea>` 字体绑定 |
| 5. 视觉验收 | `scripts/render_qa.py` | `--renderer auto --json`（PowerPoint COM → WPS COM → LibreOffice 自动回退，导出逐页 PNG、`contact_sheet.png` 并自动写入 `static_warnings`）；`--record-review` 幂等去重写回 `05_qa/qa_report.json` |
| 5. 产物清理 | `scripts/clean.py` | `[--deck <slug>] [--include-backups] [--apply] [--json]`（支持含空格/中文目录名）：默认 dry-run 预览，显式 `--apply` 仅删白名单缓存，绝不触碰受保护产物 |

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
├── .agents/skills/ppt-workflow/      # Antigravity 自动发现工作区 Skill 入口（与 SSOT 字节一致）
│   └── SKILL.md
├── .claude/skills/ppt-workflow/      # Claude Code 自动发现工作区 Skill 入口（与 SSOT 字节一致）
│   └── SKILL.md
├── skills/ppt-workflow/SKILL.md      # 跨 Harness 单一真相源（SSOT）入口 Skill
├── scripts/                          # 确定性本地 Python CLI（ingest/validate/template_onboard/fetch_media/generate_assets/build_pptx/render_qa/clean）
├── contracts/                        # 权威 JSON Schema（outline / spec / qa_report）
├── references/                       # 按阶段按需加载的调研、SVG、并行与视觉巡检细则
├── templates/
│   ├── _inbox/                       # 用户参考 .pptx 模板投递区（.gitignore 忽略 *.pptx，保留 .gitkeep）
│   └── icons/                        # 内置矢量图标库（拆解后的用户模板同存于 templates/<name>/）
├── decks/                            # 单次制稿隔离目录（decks/<slug>/00_raw/ 供投放原始资料，忽略内容保留 .gitkeep）
├── third_party/ppt_master/           # 裁剪封装的 ppt-master 核心（只读，MIT 许可）
├── tests/                            # 行为测试、真机渲染与端到端回归测试
└── orca.yaml                         # Orca 多 git worktree 共享路径配置
```

## 延伸阅读与上游致谢

- [Workflow V5 规格与验收记录](https://github.com/Endercloud001/AI-Native-PPTX-Workflow/issues/15)

- **新手实操与 Windows 排障**：[docs/USER_GUIDE.md](docs/USER_GUIDE.md)
- **按阶段操作规范**：`skills/ppt-workflow/SKILL.md`、`references/source-research-contract.md`、`references/svg-authoring-guide.md`、`references/orca-parallel-guide.md`、`references/failure-modes-checklist.md`
- **上游致谢**：主渲染底座裁剪自 [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)（MIT License，见 `third_party/ppt_master/LICENSE` 与 `third_party/ppt_master/UPSTREAM_NOTICE.md`）；工程纪律参考 [Akxan/ppt-agent-skill](https://github.com/Akxan/ppt-agent-skill)（MIT）与 [stablyai/orca](https://github.com/stablyai/orca)。
