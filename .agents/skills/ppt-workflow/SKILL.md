---
name: ppt-workflow
description: >-
  制作一份 PPT、做幻灯片、修改演示文稿。Create, revise or render editable PowerPoint decks on Windows from a topic,
  local documents, URLs, local videos, or an existing PPTX. Use this five-stage workflow
  for deck production in this repository. Skip text extraction, summaries,
  standalone reports and development or testing of the workflow itself.
---

# AI Native Editable PowerPoint · V7.2

“制作一份 PPT”即可启动。仅在主题与材料全缺时问要讲什么；否则立即开干，自动命名 `decks/<slug>/`，正常流程只等两次自然语言确认（大纲定内容、样页定风格）。

## 什么叫好 PPT（反 AI Slop 铁律）

- **成品像专业设计师手制且打开即改**：每页一个清晰视觉焦点，25–35% 呼吸留白，行动导向标题（`<= 22` 字）；拒绝连续多页机械套用“三等分圆角灰框”，拒绝全稿清一色微软雅黑。
- **原生可编辑优先**：图表用 `data-chart-slot` 注入原生 `c:chart`（内嵌 `.xlsx`），表格用 `data-table-slot` 注入原生 `a:tbl`，本地视频用 `data-video-slot` 嵌入原生 `.mp4` + 封面帧；禁止在图表下方用散文复读已展示的数字。
- **既有 PPT 局部改版无损保真**：只重做需要修改的页面，其余原页通过 `source_pptx` + `preserve_original: true` 逐字节无损保留完整 OPC 依赖闭包（含图表/图片/音视频/动画/备注）。

## 运行前提（Windows PowerShell 5.1）

在仓库根目录执行，统一使用共享环境与 UTF-8（绝不用 PowerShell `Set-Content` 写中文 JSON/SVG，统一由 Python `encoding="utf-8"` 写入）：

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'; $env:PYTHONUTF8 = '1'
$py = ".\.venv\Scripts\python.exe"; $d = "decks\<slug>"
```

- **单稿隔离**：只在 `$d` 内工作，严禁读取或复制其他 `decks/<other>/`；`third_party/ppt_master/` 只读不可改。
- **两次停顿**：Gate 1 与 Gate 2 呈交后立即结束本轮等待用户自然语言回复（禁止任何轮询或后台定时唤醒）；无审批正则，确认后在 `state.json` 记 1 行状态即可继续。
- **跨会话与手改稿返工**：将用户修改要求逐条写入 `$d\revision.md`，终稿审图逐项核销；若用户已在 PowerPoint/WPS 手改成品，先将手改稿放入 `$d\00_raw\`，在 `spec.json` 设顶层 `source_pptx` 对象（`{"path": "00_raw/...", "sha256": "..."}`），未改页标 `preserve_original: true` 与 `original_slide_index` 逐字节保真，仅重建需修改页（详见 `references/svg-and-native-slots.md`）。

## Stage 1 — 吸收资料、视频与可选模板

把本地文档（`.pdf`/`.docx`/`.md`/`.txt`/`.pptx`/`.html`）、图片与本地视频（`.mp4`/`.mov`/`.webm`）放入 `$d\00_raw\`，传整个目录路径给 `ingest.py`（避免中文弯引号拆参）：

```powershell
& $py scripts\ingest.py "$d\00_raw" --deck $d
```

核对 `01_sources/manifest.json`（含视频分辨率/宽高比/编解码与自动抽取的非黑屏封面帧）并整理 `01_sources/facts.md`。若视频非 H.264 `.mp4`，运行 `scripts\media.py prepare-video <file> --out-dir "$d\01_sources\media" --transcode`。指定模板时用 `scripts\templates.py onboard` / `search` / `extract-element`。详情见 `references/svg-and-native-slots.md`。

## Stage 2 — 撰写 `outline.md` 并过 Gate 1

在 `$d\outline.md` 开头先用 3 行置顶核心取舍摘要（叙事主线、版式/模板取舍、史料与素材边界），再写出人类 10 秒能看懂的逐页方案：每页标题、核心论点、拟用版式、原生图表/表格/视频规划、以及局部改版中哪些原页保留。

**GATE 1 — 暂停确认**：展示 `outline.md` 后立即停下等待用户自然语言回复。用户确认后在 `$d\state.json` 记录 `{"gate1_approved": true}` 并进入 Stage 3。

## Stage 3 — `spec.json`、2–3 页样页与 Gate 2

按 `contracts/spec.schema.json` 编写 `$d\spec.json`（配色与本机已装字体配对参考 `references/design-taste-and-anti-slop.md` 与 `scripts/slide_kit.py`）；`speaker_notes` 只写讲者可直接念出口的讲稿，严禁夹带内部制作提示。优先使用 `slide_kit.py` 的光学居中 `center_in_box`、中文折行 `wrap_cjk_text`、多行 `<tspan>` 正文、悬挂引号与商务组件撰写 2–3 页样页 `slides/slide_NN.svg`（自动跳过 `preserve_original` 原页）：

```powershell
& $py scripts\preflight.py $d --pilot
$pilot = & $py scripts\build_pptx.py $d --pilot --json | ConvertFrom-Json
$labels = $pilot.slides_built -join ","
& $py scripts\qa_render.py "$d\output\pilot.pptx" --out-dir "$d\qa\pilot" --labels $labels --renderer auto --json
```

含 `choreography` 动效时改用 `--renderer wps --capture-steps`（见 `references/motion-and-playback.md`）。渲染后派 1 次新鲜只读视觉审稿查看 `contact_sheet.png` 与逐页 1920×1080 PNG，按 `references/visual-qa-checklist.md` 写入 `$d\qa\pilot\review.md` 并修复硬伤。

**GATE 2 — 暂停确认**：展示样页 `contact_sheet.png`、逐页 PNG 与审美要点后立即停下等待用户自然语言回复。确认后更新 `state.json` 的 `gate2_approved: true`。

## Stage 4 — 完成剩余页面与整稿组装

串行或按不重叠页码并行补齐其余 `slides/slide_NN.svg`（见 `references/windows-and-parallel.md`），由主控统一执行静态预检、事实核对与组装：

```powershell
& $py scripts\preflight.py $d
& $py scripts\build_pptx.py $d --json
& $py scripts\facts_check.py $d --pptx "$d\output\deck.pptx"
```

## Stage 5 — 全稿实图终审与交付

```powershell
& $py scripts\qa_render.py "$d\output\deck.pptx" --out-dir "$d\qa\final" --renderer auto --json
```

再派 1 次新鲜只读视觉审稿逐页检查 `qa/final/` 实图与 `revision.md` 全部条目，写入 `$d\qa\final\review.md`。修复所有硬伤后重新构建与渲染；确认零硬伤后交付 `$d\output\deck.pptx`（如含视频或保留页动画，如实注明放映态回放需在 PowerPoint/WPS 中实测）。保留工程目录，绝不自动调用 `scripts/clean.py --apply`。
