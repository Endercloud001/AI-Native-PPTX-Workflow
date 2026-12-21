# AI Native PPTX Workflow

一套面向 Windows 本地的、Harness 无关（兼容 Codex / Antigravity / DeepSeek Harness）的端到端 AI 制作原生可编辑 `.pptx` 工作流。

核心能力基于裁剪封装的 [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)（MIT）原生 DrawingML 转换底座，结合严格 JSON Schema 边界契约、两道人工门禁（锁大纲 + 锁标杆样页）、用户 `.pptx` 模板拆解复用、可插拔 AI 生图优雅降级以及真机视觉验收闭环。

## 快速开始（Windows PowerShell）

```powershell
# 1. 创建 Python 3.10+ 虚拟环境并安装依赖
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt

# 2. 运行全量行为与真机验收测试
.\.venv\Scripts\python.exe -m pytest -v
```

## 5 阶段 CLI 工具链

| 阶段 | CLI 脚本 | 作用 |
| :--- | :--- | :--- |
| 阶段 1：资料吸收 | `scripts/ingest.py` | 将 PDF/DOCX/MD/TXT/HTML/URL 与调研笔记幂等解析为 `01_sources/SNN_*.md` + `manifest.json` |
| 阶段 2–4：边界校验 | `scripts/validate.py` | `outline` / `spec` / `svg` 硬门禁校验（Draft 2020-12 Schema + 业务规则 + FM-08 防位图退化） |
| 阶段 3：模板拆解 | `scripts/template_onboard.py` | 将任意用户 `.pptx` 拆解为 `templates/<name>/`（`brand.json`、`layouts/`、`elements/`、`catalog.md`） |
| 阶段 3–4：可选生图 | `scripts/generate_assets.py` | 仅从环境变量读取 Key，按内容哈希缓存；无 Key/失败时零阻塞降级为 `vector_only` |
| 阶段 3–4：原生组装 | `scripts/build_pptx.py` | 支持 `--pilot`/`--slides` 样页试跑与全稿自然页序合并、演讲者备注写入与原子输出 `deck.pptx` |
| 阶段 5：视觉验收 | `scripts/render_qa.py` | 优先 PowerPoint COM → 自动兼容 WPS COM (`Kwpp.Application`) → LibreOffice 兜底，产出逐页 PNG、`contact_sheet.png` 与 `qa_report.json` |

## 仓库结构

```text
├── skills/ppt-workflow/SKILL.md      # 跨 Harness 渐进式披露入口 Skill
├── scripts/                          # 确定性本地 Python CLI 工具链
├── contracts/                        # 权威 JSON Schema（outline / spec）
├── references/                       # 按阶段按需加载的操作与巡检细则
├── templates/                        # 矢量图标库与用户拆解模板存放目录
├── decks/                            # 单次制稿任务隔离目录（decks/<slug>/）
├── third_party/ppt_master/           # 裁剪封装的 ppt-master 核心（保留 MIT 许可）
├── docs/adr/                         # 4 份架构决策记录
├── issues/                           # 8 份垂直切片实施工单（01–08）
├── tests/                            # 行为测试、真机渲染与端到端回归测试
├── orca.yaml                         # Orca 多 git worktree 共享路径配置
└── SPEC.md                           # 完整架构规格书
```

## 上游致谢与许可

- 主渲染底座裁剪自 [hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)（MIT License，完整许可证与致谢见 `third_party/ppt_master/LICENSE` 与 `third_party/ppt_master/UPSTREAM_NOTICE.md`）。
- 工程纪律参考 [Akxan/ppt-agent-skill](https://github.com/Akxan/ppt-agent-skill)（MIT）与 [stablyai/orca](https://github.com/stablyai/orca)。
