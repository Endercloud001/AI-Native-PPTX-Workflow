---
name: ppt-workflow
description: >-
  Build native editable PowerPoint (.pptx) decks on Windows from a topic, local
  source files (.pdf/.docx/.md/.txt/.html), web URLs, or a reference .pptx
  template via a 5-stage deterministic CLI workflow with two human approval
  gates and real-host visual QA. Use when the user asks to create, design,
  revise, or render a slide deck in this repository. Do NOT trigger for
  plain-text summarization, reading/extracting text from an existing .pptx,
  writing Word/Markdown reports, or developing/testing this repository's Python
  scripts.
---

# AI Native PPTX Workflow

Execute all 5 stages strictly in order using `.\.venv\Scripts\python.exe` from the repository root.

- **Single-Deck Isolation**: Work strictly inside `decks/<project-slug>/`. NEVER read, inspect, or copy files, images, or SVGs from sibling `decks/<other>/` directories.
- **Gate-Pause Discipline**: At GATE 1 and GATE 2, end your turn immediately and wait for human reply; NEVER create background polling loops or self-waking goals/timers across approval gates, and never claim completion from script exit codes alone without visually inspecting rendered slide PNGs.

Deck directory layout under `decks/<project-slug>/`:
- `00_raw/` (user drop-in for local sources; gitignored except `.gitkeep`) | `01_sources/` (`manifest.json`, `S01_*.md`, ...)
- `02_outline.json` (Gate 1) | `03_spec.json` (Gate 2) | `04_slides/` (`slide_01.svg`, ..., optional `assets/`)
- `05_qa/` (`pages/slide_NN.png`, `contact_sheet.png`, `qa_report.json`) | `06_output/` (`deck.pptx`, `deck_svg_backup.pptx`)

---

## Stage 1 — Source Ingestion & Optional Research

1. Convert user-supplied local files (convention drop-in: `decks/<slug>/00_raw/`, `.pdf`/`.docx`/`.md`/`.txt`/`.html`) or URLs into numbered UTF-8 sources:
   ```powershell
   .\.venv\Scripts\python.exe scripts\ingest.py <inputs...> --deck decks\<slug>
   .\.venv\Scripts\python.exe scripts\ingest.py --url <url> --deck decks\<slug>
   ```
2. If researching from a topic alone (or facts are insufficient), read `references/source-research-contract.md`, gather grounded notes with the active Harness's web capability, and register each note. For concrete/factual topics, even when `00_raw/` already contains a single document, default to supplementing `>= 1` external verification source (`S02`) unless the user explicitly scopes the deck to that file alone:
   ```powershell
   .\.venv\Scripts\python.exe scripts\ingest.py --research-note <note.md> --source-url <url> --deck decks\<slug>
   ```

---

## Stage 2 — Outline & GATE 1 (Mandatory Human Pause)

1. Read `contracts/outline.schema.json` and author `decks/<slug>/02_outline.json` grounded in `01_sources/SNN_*.md`:
   - Every slide has an action title (conclusion, not a generic noun label); non-structural slides cite real `source_refs`; avoid `>= 4` consecutive `high` density slides.
   - Lock `visual_strategy` (`web_photo_count`, `ai_generate_count`, `vector_diagram_count`, `principles`): for concrete/factual topics, default to planning 2–3 real/AI media slides; pure-vector-only decks require explicit user opt-in at GATE 1.
2. Validate at the boundary:
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py outline decks\<slug>\02_outline.json --sources-dir decks\<slug>\01_sources
   ```
3. **GATE 1 — MANDATORY PAUSE**: Present the slide-by-slide outline (page count, action titles, key points, density rhythm, `visual_strategy`, and source coverage) to the user, end your turn immediately, and **WAIT for explicit user approval** before Stage 3. Once approved, set `"approved_by_user": true` in `02_outline.json`.

---

## Stage 3 — Template, Spec, Dual-Track Media & GATE 2 (Mandatory Human Pause)

1. If using a reference `.pptx` template (convention drop-in: `templates/_inbox/`) not yet in `templates/`, onboard it first (produces deduplicated `elements/el_<hash12>.svg`, `elements_index.json`, and externalized `assets/img_<hash12>.<ext>`; external `< 12px` template text is logged in `brand.json` `small_font_warnings` without blocking import, while new slides still strictly fail `FM-01`). Search deduplicated assets, extract offline-portable `<g>` fragments with `--copy-assets-to` (which stamps `data-template-ref`) or `--embed-images`, and refresh stale `brand.json` font warnings when needed:
   ```powershell
   .\.venv\Scripts\python.exe scripts\template_onboard.py <reference.pptx> --name <template-name>
   .\.venv\Scripts\python.exe scripts\template_onboard.py search [--template <template-name>] [--kind background|decor] [--color <#RRGGBB>] [--image-hash <hash>] [--limit <N>] [--json]
   .\.venv\Scripts\python.exe scripts\template_onboard.py extract-element templates\<template-name>\elements\el_<hash12>.svg --prefix <prefix> [--copy-assets-to decks\<slug>\04_slides\assets [--asset-href-prefix assets] | --embed-images] [--output <path>] [--json]
   .\.venv\Scripts\python.exe scripts\template_onboard.py refresh-brand <template-name> [--json]
   ```
   Paper-only `element_refs` declarations are forbidden: actually embed extracted `<g>` fragments (`data-template-ref`) or hash-matched template assets into slide SVGs, and visually inspect reused assets for leftover unrelated template labels. When validating template SVGs that reference `../assets/` directly, pass `--asset-root templates\<template-name>` to `validate.py svg`.
2. Read `contracts/spec.schema.json` and `references/svg-authoring-guide.md`, then author `decks/<slug>/03_spec.json` (locking `canvas`, `theme`, `pilot_slides`, optional `motion` with `default_transition`, `default_animation`, `animation_stagger`, and per-slide `transition`/`animation`/`group_animations`, plus `blocks`, `template_layout_ref`, `element_refs`, `image_slot`, and `speaker_notes`). Validate against Gate 1 + schema + templates (`--allow-unapproved` is test-only):
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py spec decks\<slug>\03_spec.json --outline decks\<slug>\02_outline.json --check-templates
   ```
3. **Dual-Track Media Acquisition** (pure vector only for charts/diagrams):
   - **Track B (`web_photo`)**: For documentary/real photography, fetch and normalize images via `scripts\fetch_media.py` with `--update-spec` and watermark QA:
     ```powershell
     .\.venv\Scripts\python.exe scripts\fetch_media.py decks\<slug> [--slide N --url <url> | --slide N --local <path> | --from-spec] [--credit "..."] [--update-spec] [--json]
     ```
   - **Track A (`ai_generate`)**: Ingest images generated by the host image-generation tool via `fetch_media.py --slide N --local <path> --update-spec`, or run `generate_assets.py` (gracefully degrades to `vector_only` with exit 0 if no API key is configured):
     ```powershell
     .\.venv\Scripts\python.exe scripts\generate_assets.py decks\<slug> --update-spec --json
     ```
4. Author ONLY `pilot_slides` SVGs under `04_slides/` (when `motion` is enabled, group static chrome under top-level `<g id="bg|header|footer">` and 2–4 animated content groups `<g id="content-1|card-1">`), validate, build pilot (pass `--no-motion` for static layout debugging), and render PNGs:
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides --spec decks\<slug>\03_spec.json
   .\.venv\Scripts\python.exe scripts\build_pptx.py decks\<slug> --pilot [--no-motion] --json
   .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug>\06_output\pilot.pptx --out-dir decks\<slug>\05_qa --renderer auto --json
   ```
5. **GATE 2 — MANDATORY PAUSE**: Show `05_qa/pages/` and `05_qa/contact_sheet.png` to the user, end your turn immediately, and **WAIT for explicit user approval** before Stage 4. Once approved, set `"pilot_approved_by_user": true` in `03_spec.json`.

---

## Stage 4 — Full Deck SVG Authoring & Single-Writer Assembly

1. Author all remaining `decks/<slug>/04_slides/slide_NN.svg` files strictly following `03_spec.json` and `references/svg-authoring-guide.md` (follow projection density bounds and differentiated motion rhythm via `animation_stagger`, `group_animations`, and per-slide `transition`/`animation`; keep top-level `<g id="bg|header|footer">` + 2–4 content groups `<g id="content-1|card-1">` when `motion` is active; read `references/orca-parallel-guide.md` for parallel chapter authoring).
2. Validate every slide SVG against `03_spec.json` (`viewBox`, safe local `<image>` paths & magic bytes, bounds/font `>= 12px` FM-01, contrast FM-04, no FM-08 rasterization), then assemble the full native editable `.pptx` (enforces Gate 2 `pilot_approved_by_user == true`; pass `--no-motion` for static layout debugging):
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides --spec decks\<slug>\03_spec.json
   .\.venv\Scripts\python.exe scripts\build_pptx.py decks\<slug> [--no-motion] --json
   ```

---

## Stage 5 — Real-Host Visual QA & Targeted Revision Loop

1. Render every slide of `06_output/deck.pptx` to 16:9 PNGs and generate `05_qa/contact_sheet.png` + `05_qa/qa_report.json` (auto-populates `static_warnings`):
   ```powershell
   .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug> --renderer auto --json
   ```
2. Read `references/failure-modes-checklist.md`. Inspect `05_qa/qa_report.json`'s `static_warnings` alongside `05_qa/contact_sheet.png`, and visually verify every flagged or dense `05_qa/pages/slide_NN.png` with multimodal vision.
3. Record structured visual review findings atomically into `05_qa/qa_report.json` (deduplicates per-slide issues by `(code, severity, description)`):
   ```powershell
   .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug> --record-review [--issue SLIDE:FM-XX:DESC ...] [--clear-slide N ...] [--summary "..."] [--status passed|needs_fix|pending_visual_review] --json
   ```
4. Fix defects strictly in order (**1. Content density -> 2. Layout structure -> 3. Decorative polish**; never shrink text below 12px/12pt). Edit ONLY defective `04_slides/slide_NN.svg`, re-run `validate.py svg --spec` -> `build_pptx.py` -> `render_qa.py` -> `--record-review`, and re-inspect (max **2 automated revision rounds**).
5. Run the final QA gate before delivering `decks/<slug>/06_output/deck.pptx` (enforces `status == "passed"` and `p0_count == 0` by default; pass `--allow-pending` only for intermediate structural checks):
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py qa decks\<slug> --json
   ```
6. Optional post-delivery cleanup (default dry-run lists whitelisted caches/temp files; `--apply` deletes them and never touches `00_raw/`, `01_sources/`, `02_outline.json`, `03_spec.json`, `04_slides/`, or `06_output/deck.pptx`):
   ```powershell
   .\.venv\Scripts\python.exe scripts\clean.py --deck <slug> [--include-backups] [--apply] [--json]
   ```

---

## On-Demand References (Progressive Disclosure)

- Stage 1 research drop-in format: `references/source-research-contract.md`
- Stages 3–4 SVG & DrawingML authoring rules: `references/svg-authoring-guide.md`
- Stage 4 Orca worktrees, `/swarm` chapter authoring & cross-Harness handoff: `references/orca-parallel-guide.md`
- Stage 5 visual QA 8 failure modes & fix order: `references/failure-modes-checklist.md`
