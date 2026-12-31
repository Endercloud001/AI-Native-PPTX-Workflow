# AGENTS.md — AI Native PPTX Workflow (V7.2)

V7.2 runs on Windows as a streamlined, designer-grade native editable PPTX production engine.

## Start Here

Use [skills/ppt-workflow/SKILL.md](skills/ppt-workflow/SKILL.md) for “制作一份 PPT” or any deck request. Ask only for the missing topic if neither topic nor usable material is provided; otherwise begin immediately inside `decks/<slug>/`.

## Architecture (14 Deep Modules + Single Schema + 5 Core References)

- **OS / Shell**: Windows PowerShell 5.1+ with shared venv `.\.venv\Scripts\python.exe` (Python 3.10+).
- **Vendored Native Engine (READ-ONLY)**: `third_party/ppt_master/` (MIT) DrawingML SVG-to-PPTX converter bridged by `scripts/ppt_master_runtime.py`.
- **Single Contract Schema**: `contracts/spec.schema.json` (JSON Schema Draft 2020-12).
- **14 Core Modules in `scripts/`**:
  - `ingest.py` — local docs (PDF/DOCX/MD/TXT/PPTX/HTML), URLs, and local video `ffprobe`/`ffmpeg` poster extraction -> `01_sources/`.
  - `templates.py` — PPTX template onboarding, deduplicated element search/extraction, directory compatibility.
  - `media.py` — video probing/poster/H.264+AAC `.mp4` transcoding, local/web image fetch, optional AI image gen, and 641 bundled icons.
  - `slide_kit.py` — anti-AI-Slop business SVG components, `optical_center_y` / `center_in_box`, CJK wrapping, hanging quotes, 5 palette & installed-font presets.
  - `native_slots.py` — unified native OOXML slot injector (`data-chart-slot` -> `c:chart` + `.xlsx`, `data-table-slot` -> `a:tbl`, `data-video-slot` -> `a:videoFile` + `p14:media` + poster).
  - `opc_preserve.py` — existing PPTX partial revision and lossless preservation with full transitive OPC dependency closure verification.
  - `choreography.py` — declarative beat choreography compiler and safe `<p:timing>` merger for coexisting animations + video media nodes.
  - `build_pptx.py` — single PPTX assembly entrypoint (SVG -> DrawingML + native slots + partial OPC preserve + `eaVert` vertical titles + speaker notes).
  - `qa_render.py` — Windows PowerPoint/WPS COM (`Kwpp.Application`) + WPS `--capture-steps` + LibreOffice/Poppler fallback, 1920×1080 PNG export, contact sheet, and `review.md`.
  - `preflight.py` — zero-false-positive static preflight (blocks only hard errors and 100%-certain solid-fill `< 3.0` contrast; zero manual pixel coordinates) + lightweight `state.json`/`revision.md` helpers.
  - `facts_check.py` — pause-punctuation-safe number & structured label-value pairing verifier across SVG, `c:chart`, and `a:tbl`.
  - `ppt_master_runtime.py`, `project_io.py`, `clean.py`.
- **5 Core Reference Docs (`references/`)**: `design-taste-and-anti-slop.md`, `svg-and-native-slots.md`, `motion-and-playback.md`, `visual-qa-checklist.md`, `windows-and-parallel.md`.

## Hard Guardrails

1. **NEVER modify `third_party/ppt_master/`**. Upstream vendored code is 100% read-only; extend behavior exclusively inside `scripts/`.
2. **Preserve 3-way byte-identical `SKILL.md` (`<= 120` lines, harness-agnostic)**: Keep `skills/ppt-workflow/SKILL.md`, `.agents/skills/ppt-workflow/SKILL.md`, and `.claude/skills/ppt-workflow/SKILL.md` byte-identical in every commit.
3. **Windows PowerShell 5.1 UTF-8 Rule**: NEVER write UTF-8/CJK JSON, Markdown, or SVG via PowerShell `Set-Content` (defaults to ANSI/GBK). Always write via Python `encoding="utf-8"` (no BOM) with `$env:PYTHONDONTWRITEBYTECODE='1'; $env:PYTHONUTF8='1'`.
4. **Two Human Confirmation Pauses & Single-Deck Isolation**:
   - Pause at Gate 1 (`outline.md`) and Gate 2 (`qa/pilot/contact_sheet.png` + pilot PNGs) and wait for natural-language user reply—never run background polling loops or self-waking timers across gates.
   - Work strictly inside `decks/<slug>/`; never read or copy from sibling `decks/<other>/`.
5. **Font Discovery**: Use `scripts/ppt_master_runtime.py::font_is_installed()` — never `import matplotlib` for font discovery.

## Development Checks

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -B -m pytest -v tests/
```

Historical V7.1 code and legacy multi-version contracts remain permanently archived at git tag `v7.1-legacy`.
