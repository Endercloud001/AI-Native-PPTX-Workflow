# AI Native PPTX Workflow · V7.2

在 Windows 工作区里说“制作一份 PPT，把这几份报告做成高管汇报，图表要能直接改数据，第 4 页嵌入我的产品演示视频”。代理吸收资料、用专业组件排版并生成原生可编辑的 `.pptx`。全程只需两次自然语言确认：先看 `outline.md` 定内容，再看样页 1920×1080 实图定风格。

[使用指南与 Windows 排障](docs/USER_GUIDE.md) · [五阶段操作入口](skills/ppt-workflow/SKILL.md) · [开发约束与测试](AGENTS.md)

## V7.2 核心升级：从重治理回归极简专业制稿引擎

| 维度 | V7.1 现状 | V7.2 改进 |
| --- | --- | --- |
| 架构体量 | 92 个脚本（27,045 行）、20 份 Schema、41 份规则文档 | **14 个深模块 + 1 份 `contracts/spec.schema.json` + 5 份精简参考文档**（完整 V7.1 归档于 `git tag v7.1-legacy`） |
| 既有 PPT 局部改版 | 手写合并脚本与占位 SVG | **`scripts/opc_preserve.py`**：`source_pptx` + `preserve_original: true` 逐字节无损保留原页及全部传递 OPC 依赖闭包（含图表/图片/音视频/动画/备注） |
| 原生图表、表格与视频 | 散碎矢量框，无视频支持 | **`scripts/native_slots.py`**：SVG 占位槽位原地替换为原生 `c:chart`（内嵌 `.xlsx`）、`a:tbl` 表格、以及 `a:videoFile` + `p14:media` 本地 `.mp4`（含 `ffmpeg` 封面帧抽取、H.264/AAC 转码与 `<p:timing>` 安全合并） |
| 确认与核验摩擦 | 中文审批正则、Orca SQLite 爬虫、手工填对比度像素坐标 | 废除审批正则与手工坐标；`preflight.py` 仅拦截 100% 确定纯色低对比（`< 3.0`），复杂底零误杀；`facts_check.py` 标点转空格防拼数并校验标签-数值成对防互换 |
| 反 AI Slop 商务质感 | 手拼坐标，易出现平淡灰框与对齐瑕疵 | **`scripts/slide_kit.py`**：光学字形墨迹居中（误差 `<= 1.5px`）、中文防孤字折行、悬挂引号、9 个高质感商务组件与 5 套已装中英文字体配色预设 |

## 五阶段极简工作流

1. **Stage 1（资料与视频）**：将本地文档、图片、`.mp4`/`.mov` 视频放入 `decks/<slug>/00_raw/`，运行 `scripts/ingest.py` 生成 `01_sources/manifest.json`、Markdown 文本、自动抽取的视频封面帧与 `facts.md`。
2. **Stage 2（大纲 · Gate 1）**：编写易读的 `outline.md`，停下等用户自然语言确认后在 `state.json` 记 1 行状态。
3. **Stage 3（规格与样页 · Gate 2）**：编写 `spec.json` 与 2–3 页样页 SVG → `preflight.py` → `build_pptx.py --pilot` → `qa_render.py` 出 1920×1080 PNG 与 `contact_sheet.png` → 新鲜只读视觉审稿写 `qa/pilot/review.md` → 呈交样页等用户确认。
4. **Stage 4（成稿组装）**：补全剩余页 SVG，运行 `preflight.py`、`build_pptx.py` 与 `facts_check.py` 生成 `output/deck.pptx`。
5. **Stage 5（实图终审与交付）**：`qa_render.py` 导出全稿实图，新鲜只读视觉审稿核对 `qa/final/review.md` 与 `revision.md`，零硬伤后交付 `output/deck.pptx`。

## 首次部署（Windows PowerShell）

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
# 仅开发测试需要：
uv pip install --python .venv\Scripts\python.exe -r requirements-dev.txt
```

静态渲染依次尝试 PowerPoint COM、WPS COM（`Kwpp.Application`）与 LibreOffice + Poppler。视频探测、封面帧抽取与转码依赖 `PATH` 中的 `ffmpeg` / `ffprobe`。

原生 DrawingML 转换引擎裁剪自 [hugohe3/ppt-master](third_party/ppt_master/UPSTREAM_NOTICE.md)（MIT 许可，只读不可改）。
