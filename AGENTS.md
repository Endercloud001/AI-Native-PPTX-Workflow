# AGENTS.md — AI Native PPTX Workflow

Repository rules and deterministic CLI contracts for Coding Agents working in this workspace.

## Tech Stack & Environment

- **OS / Shell**: Windows PowerShell 5.1+
- **Python**: Repository shared virtual environment `.\.venv\Scripts\python.exe` (Python 3.10+, dependencies in `requirements.txt`).
- **Native PPTX Engine**: Trimmed `third_party/ppt_master/` (MIT) DrawingML SVG-to-PPTX converter wrapped by `scripts/ppt_master_runtime.py`.
- **Boundary Contracts**: JSON Schema Draft 2020-12 (`contracts/outline.schema.json`, `contracts/spec.schema.json`, `contracts/qa_report.schema.json`).
- **Visual QA Host**: Real-host rendering via PowerPoint COM -> WPS COM (`Kwpp.Application`) -> LibreOffice + Poppler fallback (`scripts/render_qa.py`).

## Hard Guardrails

1. **NEVER modify `third_party/ppt_master/`**. Upstream vendored code is read-only; extend or adapt behavior exclusively inside `scripts/`.
2. **Never skip human approval gates or visual QA**:
   - **Stage 2 -> Gate 1**: Present `decks/<slug>/02_outline.json` and wait for explicit user approval (`"approved_by_user": true`). `validate.py spec --outline` rejects unapproved outlines by default.
   - **Stage 3 -> Gate 2**: Build and render pilot slides (`build_pptx.py --pilot` -> `render_qa.py`), show rendered PNGs, and wait for explicit user approval (`"pilot_approved_by_user": true` in `03_spec.json`). Full `build_pptx.py` rejects unapproved specs by default.
   - **Stage 5 -> Visual QA Closure**: Never claim completion from script exit codes alone. Render real PNGs, inspect `05_qa/contact_sheet.png` (and dense `05_qa/pages/slide_NN.png`) against `references/failure-modes-checklist.md`, record findings via `render_qa.py --record-review`, and pass `validate.py qa` (`status == "passed"` and `p0_count == 0` required by default; `--allow-pending` is only for intermediate structural checks).
3. **Never bypass gates in production runs**: `--allow-unapproved` is strictly for automated tests/fixtures.
4. **Preserve Harness-agnostic SSOT**: `skills/ppt-workflow/SKILL.md` is the canonical cross-Harness entry skill (`<= 160` lines, no single-Harness tool names). Mirror workspace-discovery updates in `.agents/skills/ppt-workflow/SKILL.md`.

## Deterministic CLI Reference

Run all commands from the repository root with `.\.venv\Scripts\python.exe`:

| Stage | Command | Contract / Gate Behavior |
| :--- | :--- | :--- |
| 1. Ingest | `scripts\ingest.py <inputs...> --deck decks\<slug>`<br>`scripts\ingest.py --url <url> --deck decks\<slug>`<br>`scripts\ingest.py --research-note <note.md> --source-url <url> --deck decks\<slug>` | Ingests local files (convention drop-in: `decks/<slug>/00_raw/`), URLs, or notes into numbered UTF-8 `01_sources/SNN_*.md` + `manifest.json`. |
| 2. Outline | `scripts\validate.py outline decks\<slug>\02_outline.json --sources-dir decks\<slug>\01_sources` | Validates schema, `source_refs`, and blocks `>= 4` consecutive `high` density slides. |
| 3. Template | `scripts\template_onboard.py <reference.pptx> --name <template-name>`<br>`scripts\template_onboard.py search [--template <name>] [--kind background\|decor] [--color <#RRGGBB>] [--image-hash <hash>] [--limit <N>] [--json]`<br>`scripts\template_onboard.py extract-element <element_svg> --prefix <prefix> [--copy-assets-to decks\<slug>\04_slides\assets [--asset-href-prefix <prefix>] \| --embed-images] [--output <path>] [--json]` | Onboards `.pptx` (convention drop-in: `templates/_inbox/`) into `templates/<name>/` with deduplicated `elements/el_<hash12>.svg`, `elements_index.json`, and externalized `assets/img_<hash12>.<ext>` (external `< 12px` template text is logged in `brand.json`'s `small_font_warnings` without blocking import); `search` queries unique deduplicated assets across templates; `extract-element` outputs a clean prefixed `<g>` snippet and migrates referenced images (`--copy-assets-to` or `--embed-images`) for offline portability. |
| 3. Spec (Gate 1) | `scripts\validate.py spec decks\<slug>\03_spec.json --outline decks\<slug>\02_outline.json [--check-templates] [--allow-unapproved]` | Enforces `approved_by_user == true` in `02_outline.json` (unless `--allow-unapproved`), schema, outline alignment, and template refs. |
| 3. Assets | `scripts\generate_assets.py decks\<slug> --update-spec --json` | Resolves slide-level `image_slot`; degrades gracefully to `vector_only` (exit 0) when unconfigured. |
| 3–4. SVG Gate | `scripts\validate.py svg <svg_or_dir> [--spec decks\<slug>\03_spec.json] [--asset-root <dir>]` | Checks `viewBox` matches `spec.canvas`, blocks `<image href>` path escape (`--asset-root` allows template SVGs to reference sibling `../assets/` inside the template root), strictly rejects `< 12px` font size on new slides (`FM-01`, including `<style>` & inherited `<g>`/`<svg>`), and blocks rasterization primitives (`FM-08`). |
| 3–4. Build (Gate 2) | `scripts\build_pptx.py decks\<slug> [--pilot \| --slides <range>] [--allow-unapproved] [--json]` | `--pilot` / `--slides` builds subset; full build enforces `pilot_approved_by_user == true` and per-slide `viewBox` == `spec.canvas`. |
| 5. Visual QA | `scripts\render_qa.py decks\<slug> --renderer auto --json`<br>`scripts\render_qa.py decks\<slug> --record-review [--issue SLIDE:FM-XX:DESC ...] [--clear-slide N ...] [--summary "..."] [--status passed\|needs_fix\|pending_visual_review] [--json]`<br>`scripts\validate.py qa decks\<slug> [--allow-pending] [--json]` | Renders 16:9 PNGs + `contact_sheet.png`; `--record-review` atomically writes & deduplicates issues by `(code, severity, description)` into `05_qa/qa_report.json`; `validate.py qa` enforces `status == "passed"` and `p0_count == 0` by default (`--allow-pending` allows intermediate `pending_visual_review`/`needs_fix` structural checks). |
| 5. Cleanup | `scripts\clean.py [--deck <slug>] [--include-backups] [--apply] [--json]` | Default dry-run lists whitelisted cache/temp files (`05_qa/`, `pilot*.pptx`, global caches, optional `*_svg_backup.pptx`) and bytes; `--apply` deletes them and never touches `00_raw/`, `01_sources/`, `02_outline.json`, `03_spec.json`, `04_slides/`, or `06_output/deck.pptx`. |

## Verification Commands

- **Full test suite**:
  ```powershell
  .\.venv\Scripts\python.exe -m pytest -v
  ```
- **Entry skill contract check**:
  ```powershell
  .\.venv\Scripts\python.exe -m pytest tests/test_e2e_workflow.py -k test_skill_md -v
  ```

## Context Pointers (Read On Demand)

- **Newcomer guide & Windows FAQ**: `docs/USER_GUIDE.md`
- **Deck authoring workflow (SSOT)**: `skills/ppt-workflow/SKILL.md` (workspace copy: `.agents/skills/ppt-workflow/SKILL.md`)
- **Stage 1 research drop-in format**: `references/source-research-contract.md`
- **Stages 3–4 SVG & DrawingML rules**: `references/svg-authoring-guide.md`
- **Stage 4 Orca worktrees, `/swarm` chapter parallelism & cross-Harness handoff**: `references/orca-parallel-guide.md`
- **Stage 5 visual QA 8 failure modes & fix order**: `references/failure-modes-checklist.md`
