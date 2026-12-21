# AI Native PPTX Workflow

一套面向 Windows 本地的、Harness 无关（兼容 Codex / Antigravity / DeepSeek Harness）的端到端 AI 制作原生可编辑 `.pptx` 工作流。

核心能力基于裁剪封装的 [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)（MIT）原生 DrawingML 转换底座，结合严格 JSON Schema 边界契约、两道人工门禁（锁大纲 + 锁标杆样页）、用户 `.pptx` 模板拆解与元素提取复用、可插拔 AI 生图优雅降级以及真机视觉验收闭环。

## 快速开始（Windows PowerShell）

```powershell
# 1. 创建 Python 3.10+ 虚拟环境并安装依赖
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt

# 2. 运行全量行为与真机验收测试
.\.venv\Scripts\python.exe -m pytest -v
```

### Coding Agent 入口发现

- **Antigravity**：打开本仓库即可自动加载根目录 `AGENTS.md`（规则与 CLI 契约）以及 `.agents/skills/ppt-workflow/SKILL.md`（工作区 Skill 入口）；大规模多章节制稿支持通过 `/swarm` 并行分工，详见 `references/orca-parallel-guide.md`。
- **Codex / DeepSeek Harness / 其他 Harness**：直接加载跨 Harness 单一真相源入口 `skills/ppt-workflow/SKILL.md`（并按需渐进式读取 `references/`）。

## 5 阶段 CLI 工具链

| 阶段 | CLI 脚本 | 关键命令与门禁作用 |
| :--- | :--- | :--- |
| 阶段 1：资料吸收 | `scripts/ingest.py` | 将 PDF/DOCX/MD/TXT/HTML/URL 与调研笔记幂等解析为 `01_sources/SNN_*.md` + `manifest.json` |
| 阶段 2–5：边界校验 | `scripts/validate.py` | `outline`（连续高密度页拦截）；`spec --outline [--allow-unapproved]`（Gate 1 强制校验 `approved_by_user == true`）；`svg [--spec]`（校验 `viewBox` 与 `spec.canvas` 一致、本地 `<image>` 路径防逃逸、拦截 `< 12px` 极小字号 FM-01 与防位图退化 FM-08）；`qa [--json]`（校验 `05_qa/qa_report.json` 符合 `contracts/qa_report.schema.json`、PNG 存在性、P0/P1 计数且禁止 `p0_count > 0` 时 `passed`） |
| 阶段 3：模板拆解与元素提取 | `scripts/template_onboard.py` | 默认拆解任意用户 `.pptx` 为 `templates/<name>/`（`brand.json`、`layouts/`、`elements/`、`catalog.md`）；`extract-element <element_svg> --prefix <prefix> [--output <path>] [--json]` 提取可直接嵌入的纯净前缀化 `<g>` 片段 |
| 阶段 3–4：可选生图 | `scripts/generate_assets.py` | 仅从环境变量读取 Key，按内容哈希缓存；无 Key/失败时零阻塞降级为 `vector_only` |
| 阶段 3–4：原生组装 | `scripts/build_pptx.py` | `--pilot` / `--slides` 样页试跑；全量组装强制门禁 Gate 2（`pilot_approved_by_user == true`，`--allow-unapproved` 仅限测试）与每页 SVG `viewBox` 一致性校验，自然页序合并、写入演讲者备注并原子输出 `deck.pptx` |
| 阶段 5：视觉验收与记录 | `scripts/render_qa.py` | `--renderer auto --json`（优先 PowerPoint COM → 自动兼容 WPS COM → LibreOffice 兜底，产出逐页 PNG、`contact_sheet.png` 与 `qa_report.json`）；`--record-review [--issue SLIDE:FM-XX:DESC ...] [--clear-slide N ...] [--summary "..."] [--status passed\|needs_fix\|pending_visual_review] [--json]` 原子写回视觉巡检缺陷与终审状态 |

## 仓库结构

```text
├── AGENTS.md                         # 仓库级 Coding Agent 规则、门禁与 CLI 契约速查
├── .agents/skills/ppt-workflow/      # Antigravity 自动发现工作区 Skill 入口
│   └── SKILL.md
├── skills/ppt-workflow/SKILL.md      # 跨 Harness 单一真相源（SSOT）渐进式披露入口 Skill
├── scripts/                          # 确定性本地 Python CLI 工具链
├── contracts/                        # 权威 JSON Schema（outline / spec / qa_report）
├── references/                       # 按阶段按需加载的操作、并行与巡检细则
├── templates/                        # 矢量图标库与用户拆解模板存放目录
├── decks/                            # 单次制稿任务隔离目录（decks/<slug>/）
├── third_party/ppt_master/           # 裁剪封装的 ppt-master 核心（只读，保留 MIT 许可）
├── docs/adr/                         # 4 份架构决策记录
├── issues/                           # 8 份垂直切片实施工单（01–08）
├── tests/                            # 行为测试、真机渲染与端到端回归测试
├── orca.yaml                         # Orca 多 git worktree 共享路径配置
└── SPEC.md                           # 完整架构规格书
```

## 上游致谢与许可

- 主渲染底座裁剪自 [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)（MIT License，完整许可证与致谢见 `third_party/ppt_master/LICENSE` 与 `third_party/ppt_master/UPSTREAM_NOTICE.md`）。
- 工程纪律参考 [Akxan/ppt-agent-skill](https://github.com/Akxan/ppt-agent-skill)（MIT）与 [stablyai/orca](https://github.com/stablyai/orca)。
