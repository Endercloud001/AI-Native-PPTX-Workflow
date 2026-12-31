# Windows Environment & Parallel Authoring

## Windows PowerShell 5.1 Rules
- Always use the shared virtual environment: `$py = ".\.venv\Scripts\python.exe"`.
- Set UTF-8 and suppress `.pyc` before running Python:
  ```powershell
  $env:PYTHONDONTWRITEBYTECODE = '1'
  $env:PYTHONUTF8 = '1'
  ```
- **Never** write UTF-8/Chinese JSON, Markdown, or SVG with PowerShell 5.1 `Set-Content` (defaults to ANSI/GBK). Always write via Python `encoding="utf-8"` (no BOM).
- When ingesting local files with Chinese curly quotes in filenames, always pass the quoted `decks/<slug>/00_raw` directory to `scripts/ingest.py` rather than individual filenames.
- Check installed Windows fonts via `scripts/ppt_master_runtime.py::font_is_installed()` — never `import matplotlib` for font discovery.

## Renderers & Troubleshooting
- `scripts/qa_render.py` auto-selects PowerPoint COM → WPS COM (`Kwpp.Application`) → LibreOffice (`soffice` + `pdftoppm`).
- WPS COM exports cleanly at 1920×1080 in an isolated STA worker process so user sessions are never hijacked.
- Video probing, poster extraction, and H.264/AAC `.mp4` transcoding use `ffprobe` and `ffmpeg` on `PATH`.

## Parallel Slide Authoring Boundaries
- **Single-Deck Isolation**: Work strictly inside `decks/<slug>/`. Never inspect or copy from sibling `decks/<other>/`.
- **Coordinator** exclusively owns: user communication, `outline.md`, `spec.json`, `state.json`, `revision.md`, running `build_pptx.py`, `qa_render.py`, and final delivery.
- **Slide Authors** (optional parallel workers in Stage 4) write only their assigned disjoint `slides/slide_NN.svg` files and never edit `spec.json` or shared files.
- **Visual Reviewer** (fresh read-only pass before Gate 2 and final delivery) reads only rendered PNGs, `contact_sheet.png`, `outline.md`, and `revision.md`, and writes findings to `qa/{pilot,final}/review.md`.
