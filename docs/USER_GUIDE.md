# V7.2 使用指南与 Windows 排障

**有主题或资料即可开稿。** 支持三类核心场景：从零多文档整合做 PPT、基于已有 `.pptx` 只改前几页并无损保住其余页、以及直接嵌入用户给定的本地视频文件（`.mp4`/`.mov` 等）。

## 1. 环境准备

在 Windows PowerShell 仓库根目录执行（Python 3.10+）：

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

- **静态渲染**：自动探测 PowerPoint COM → WPS COM (`Kwpp.Application`) → LibreOffice (`soffice` + `pdftoppm`)。
- **视频支持**：将 `ffmpeg` 与 `ffprobe` 加入 Windows `PATH`（WinGet 安装即可），自动探测分辨率/宽高比/编解码、抽取非黑屏封面帧并支持一键转码为通用的 `H.264 (yuv420p) + AAC .mp4`。
- **开发测试**：安装 `requirements-dev.txt` 后运行 `.\.venv\Scripts\python.exe -B -m pytest -v tests/`。

## 2. 干净的工作区结构（`decks/<slug>/`）

```text
decks/<slug>/
├── 00_raw/           # 用户本地文档、参考 PPTX、图片、本地视频
├── 01_sources/       # manifest.json、S01_*.md、facts.md、posters/
├── outline.md        # Gate 1 大纲（人类 10 秒读懂）
├── spec.json         # 单一规格真相源（contracts/spec.schema.json）
├── state.json        # 极简状态（gate1_approved / gate2_approved）
├── revision.md       # 跨会话修改清单（仅返工时创建）
├── slides/           # slide_NN.svg 与本地图片资产
├── qa/{pilot,final}/ # contact_sheet.png、slide_NN.png、review.md
└── output/           # pilot.pptx、deck.pptx
```

## 3. 常用命令速查

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'; $env:PYTHONUTF8 = '1'
$py = ".\.venv\Scripts\python.exe"; $d = "decks\<slug>"

# 1. 吸收本地资料与视频
& $py scripts\ingest.py "$d\00_raw" --deck $d

# 2. 非 H.264 视频一键转码与抽帧（可选）
& $py scripts\media.py prepare-video "$d\00_raw\clip.mov" --out-dir "$d\01_sources\media" --transcode --json

# 3. 模板入库、检索与元素提取（可选）
& $py scripts\templates.py onboard "templates\_inbox\corp.pptx" --name corp
& $py scripts\templates.py search --template corp --json
& $py scripts\templates.py extract-element "templates\corp\elements\el_xxx.svg" --prefix p1 --copy-assets-to "$d\slides\assets"

# 4. 图标检索与嵌入
& $py scripts\media.py icon-search "chart" --limit 6
& $py scripts\media.py icon-embed "templates\icons\chunk-filled\chart-bar.svg" --size 36 --color "#0F766E"

# 5. 静态预检、构建、事实核对与实机渲染
& $py scripts\preflight.py $d
& $py scripts\build_pptx.py $d --pilot --json
& $py scripts\build_pptx.py $d --json
& $py scripts\facts_check.py $d --pptx "$d\output\deck.pptx"
& $py scripts\qa_render.py "$d\output\deck.pptx" --out-dir "$d\qa\final" --renderer auto --json

# 6. 预览清理（默认 dry-run；显式 --apply 才删除 qa/ 与 pilot.pptx）
& $py scripts\clean.py --deck <slug>
```

## 4. Windows 常见排障

1. **中文乱码 / JSON 解析失败**：切勿使用 PowerShell 5.1 `Set-Content` 写 UTF-8 文件；统一使用 Python `encoding="utf-8"`（无 BOM）。
2. **文件名含中文弯引号导致参数拆分**：本地资料统一放入 `00_raw/` 并把整个目录路径传给 `ingest.py`。
3. **WPS COM 卡住或被占用**：`qa_render.py` 会在独立 STA 子进程操作 WPS 并在超时后自动清理自有进程；如遇残留弹窗，关闭 WPS 弹窗后重试即可。
4. **旧版 V7.1 查阅**：完整的 V7.1 历史代码与多版本 Schema 永久归档在 `git tag v7.1-legacy`。
