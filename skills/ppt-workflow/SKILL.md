---
name: ppt-workflow
description: >-
  End-to-end Harness-agnostic local workflow for building native editable
  PowerPoint (.pptx) decks on Windows from a topic, local source files, or
  user templates. Enforces deterministic CLI validation, two human approval
  gates (outline lock + pilot slide visual lock), and real-host visual QA.
---

# AI Native PPTX Workflow

Execute all 5 stages strictly in order. Never skip a boundary check or human approval gate, and never claim completion from script exit codes alone without visually inspecting rendered slide PNGs.

All CLI commands below use the repository's shared Python environment:
- Windows PowerShell: `.\.venv\Scripts\python.exe`

Every deck lives in its own isolated directory `decks/<project-slug>/`:
- `00_raw/` (optional user drop-in directory for local source files; gitignored except `.gitkeep`)
- `01_sources/` (`manifest.json`, `S01_*.md`, ...)
- `02_outline.json` (Gate 1 artifact)
- `03_spec.json` (Gate 2 artifact)
- `04_slides/` (`slide_01.svg`, ..., optional `assets/`)
- `05_qa/` (`pages/slide_NN.png`, `contact_sheet.png`, `qa_report.json`)
- `06_output/` (`deck.pptx`, `deck_svg_backup.pptx`)

---

## Stage 1 — Source Ingestion & Optional Research

1. Convert any user-supplied local files (convention drop-in: `decks/<slug>/00_raw/`, supporting `.pdf`, `.docx`, `.md`, `.txt`, `.html`) or URLs into numbered UTF-8 sources:
   ```powershell
   .\.venv\Scripts\python.exe scripts\ingest.py <inputs...> --deck decks\<slug>
   # Optional web URL:
   .\.venv\Scripts\python.exe scripts\ingest.py --url <url> --deck decks\<slug>
   ```
2. If the user provides only a topic (or facts are insufficient), read `references/source-research-contract.md` and gather grounded notes using whatever web capability the active Harness provides, then register each note deterministically:
   ```powershell
   .\.venv\Scripts\python.exe scripts\ingest.py --research-note <note.md> --source-url <url> --deck decks\<slug>
   ```

---

## Stage 2 — Outline & Gate 1 (Mandatory Human Pause)

1. Read `contracts/outline.schema.json` and author `decks/<slug>/02_outline.json` grounded in `01_sources/SNN_*.md`:
   - Every slide has an action title (conclusion, not a generic noun label).
   - Non-structural content slides cite real `source_refs` (`S01`, `S02`, ...).
   - Avoid 4 or more consecutive `high` density slides.
2. Validate at the boundary:
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py outline decks\<slug>\02_outline.json --sources-dir decks\<slug>\01_sources
   ```
3. **GATE 1 — MANDATORY PAUSE**: Present the slide-by-slide outline (page count, action titles, key points, density rhythm, and source coverage) to the user and **WAIT for explicit user approval** before moving to Stage 3. Once approved, set `"approved_by_user": true` in `02_outline.json` (enforced by `validate.py spec --outline`).

---

## Stage 3 — Style/Template Selection, Spec & Gate 2 (Mandatory Human Pause)

1. If the user supplied a reference `.pptx` template (convention drop-in: `templates/_inbox/`) not yet in `templates/`, onboard it first (produces deduplicated `elements/el_<hash12>.svg`, `elements_index.json`, and externalized `assets/img_<hash12>.<ext>`; external `< 12px` template text is logged in `brand.json` `small_font_warnings` without blocking import, while new slides still strictly fail `FM-01`). Search deduplicated assets via `search` and extract offline-portable `<g>` fragments with `--copy-assets-to` (or `--embed-images`) so the deck stays buildable after removing the source template:
   ```powershell
   .\.venv\Scripts\python.exe scripts\template_onboard.py <reference.pptx> --name <template-name>
   .\.venv\Scripts\python.exe scripts\template_onboard.py search [--template <template-name>] [--kind background|decor] [--color <#RRGGBB>] [--image-hash <hash>] [--limit <N>] [--json]
   .\.venv\Scripts\python.exe scripts\template_onboard.py extract-element templates\<template-name>\elements\el_<hash12>.svg --prefix <prefix> [--copy-assets-to decks\<slug>\04_slides\assets [--asset-href-prefix assets] | --embed-images] [--output <path>] [--json]
   ```
   When validating template SVGs that reference `../assets/` directly, pass `--asset-root templates\<template-name>` to `validate.py svg`.
2. Read `contracts/spec.schema.json` and `references/svg-authoring-guide.md`, then author `decks/<slug>/03_spec.json` (locking global `canvas`, `theme.palette`, `theme.fonts`, `pilot_slides` such as `[1, 2]`, and per-slide `blocks`, `template_layout_ref`, `element_refs`, optional `image_slot`, and `speaker_notes`).
3. Validate `03_spec.json` against schema, Gate 1 (`approved_by_user == true` in `02_outline.json`), and template references (`--allow-unapproved` is test-only):
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py spec decks\<slug>\03_spec.json --outline decks\<slug>\02_outline.json --check-templates
   ```
4. Resolve any optional `image_slot` entries (gracefully degrades to `vector_only` with exit 0 if no API key is configured):
   ```powershell
   .\.venv\Scripts\python.exe scripts\generate_assets.py decks\<slug> --update-spec --json
   ```
5. Author ONLY the pilot slide SVGs (`04_slides/slide_01.svg`, etc.), validate them against `03_spec.json`, assemble a pilot `.pptx`, and render real PNGs:
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides --spec decks\<slug>\03_spec.json
   .\.venv\Scripts\python.exe scripts\build_pptx.py decks\<slug> --pilot --json
   .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug>\06_output\pilot.pptx --out-dir decks\<slug>\05_qa --renderer auto --json
   ```
6. **GATE 2 — MANDATORY PAUSE**: Show the rendered pilot slide PNGs (`05_qa/pages/` and `05_qa/contact_sheet.png`) to the user and **WAIT for explicit user approval** of visual tone, typography, and density before generating the remaining slides. Once approved, set `"pilot_approved_by_user": true` in `03_spec.json` (enforced by full `build_pptx.py`).

---

## Stage 4 — Full Deck SVG Authoring & Single-Writer Assembly

1. Author all remaining `decks/<slug>/04_slides/slide_NN.svg` files strictly following `03_spec.json` and `references/svg-authoring-guide.md`.
   - For multi-chapter parallel authoring across Orca worktrees, `/swarm` chapter workers + independent verifier, or cross-Harness handoff, read `references/orca-parallel-guide.md`.
2. Validate every slide SVG against `03_spec.json` (`viewBox` == `canvas`, safe local `<image>` paths, font size `>= 12px` FM-01, no FM-08 rasterization), then assemble the full native editable `.pptx` (enforces Gate 2 `pilot_approved_by_user == true`; `--allow-unapproved` is test-only):
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides --spec decks\<slug>\03_spec.json
   .\.venv\Scripts\python.exe scripts\build_pptx.py decks\<slug> --json
   ```

---

## Stage 5 — Real-Host Visual QA & Targeted Revision Loop

1. Render every slide of `06_output/deck.pptx` to 16:9 PNGs and generate `05_qa/contact_sheet.png` + `05_qa/qa_report.json`:
   ```powershell
   .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug> --renderer auto --json
   ```
2. Read `references/failure-modes-checklist.md` and inspect `05_qa/contact_sheet.png` (and individual `05_qa/pages/slide_NN.png` for dense or suspect slides) with multimodal vision.
3. Record structured visual review findings atomically into `05_qa/qa_report.json` (deduplicates per-slide issues idempotently by `(code, severity, description)`):
   ```powershell
   .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug> --record-review [--issue SLIDE:FM-XX:DESC ...] [--clear-slide N ...] [--summary "..."] [--status passed|needs_fix|pending_visual_review] --json
   ```
4. For any detected defect, follow the mandatory fix order (**1. Content density -> 2. Layout structure -> 3. Decorative polish** — never shrink text below 12px/12pt to hide overflow). Edit ONLY the defective `04_slides/slide_NN.svg` file(s), re-run `validate.py svg --spec` -> `build_pptx.py` -> `render_qa.py` -> `--record-review`, and re-inspect (maximum **2 automated revision rounds**; if P0 defects remain, report the exact blocked slide numbers to the user).
5. Run the final QA gate before delivering `decks/<slug>/06_output/deck.pptx` (enforces `contracts/qa_report.schema.json`, PNG existence, `p0_count == 0`, and `status == "passed"` by default; pass `--allow-pending` only for intermediate structural checks):
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py qa decks\<slug> --json
   ```
6. Optional post-delivery cleanup (default dry-run only lists whitelisted cache/temp artifacts; pass `--apply` to delete; never deletes `00_raw/`, `01_sources/`, `02_outline.json`, `03_spec.json`, `04_slides/`, or `06_output/deck.pptx`):
   ```powershell
   .\.venv\Scripts\python.exe scripts\clean.py --deck <slug> [--include-backups] [--apply] [--json]
   ```

---

## On-Demand References (Progressive Disclosure)

Load only when entering the corresponding stage:
- Stage 1 research drop-in format: `references/source-research-contract.md`
- Stages 3–4 SVG & DrawingML authoring rules: `references/svg-authoring-guide.md`
- Stage 4 Orca worktree parallelism, `/swarm` chapter authoring & cross-Harness handoff: `references/orca-parallel-guide.md`
- Stage 5 visual QA 8 failure modes & fix order: `references/failure-modes-checklist.md`
