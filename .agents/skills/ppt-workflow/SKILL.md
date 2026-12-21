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

# AI Native PPTX Workflow (Workspace Discovery Entry)

> **Single Source of Truth (SSOT)**: `skills/ppt-workflow/SKILL.md` is the canonical Harness-agnostic workflow definition (validated by `tests/test_e2e_workflow.py::test_skill_md_progressive_disclosure_and_harness_agnostic`). This file exists under `.agents/skills/ppt-workflow/` for automatic workspace skill discovery in Antigravity. Whenever workflow stages, gates, or CLI contracts change, update `skills/ppt-workflow/SKILL.md` first and synchronize this file in the same commit.

## Trigger Boundaries

- **Trigger when**:
  - Creating a new native editable `.pptx` presentation from a topic, local documents, URLs, or a user `.pptx` template.
  - Continuing an in-progress deck under `decks/<slug>/` (outline lock, spec/pilot lock, chapter SVG authoring, native assembly, or Stage 5 visual QA revision).
  - Running parallel chapter SVG authoring across Orca worktrees or Antigravity `/swarm`.
- **Do NOT trigger when**:
  - Only reading, translating, or summarizing an existing `.pptx` without producing/revising a deck through this pipeline.
  - Writing standalone Markdown, Word, PDF reports, or code unrelated to slide deck generation.
  - Modifying this repository's `scripts/`, `contracts/`, or `tests/` (follow `AGENTS.md` directly instead).

## Execution Overview

Use `.\.venv\Scripts\python.exe` from the repository root. Execute all 5 stages strictly in order inside `decks/<slug>/`. Never skip a validation command, human approval gate, or multimodal PNG inspection.

### Stage 1 — Source Ingestion & Optional Research
1. Ingest local files (convention drop-in: `decks/<slug>/00_raw/`) or URLs:
   ```powershell
   .\.venv\Scripts\python.exe scripts\ingest.py <inputs...> --deck decks\<slug>
   .\.venv\Scripts\python.exe scripts\ingest.py --url <url> --deck decks\<slug>
   ```
2. If researching from a topic alone, read `references/source-research-contract.md` and register grounded notes:
   ```powershell
   .\.venv\Scripts\python.exe scripts\ingest.py --research-note <note.md> --source-url <url> --deck decks\<slug>
   ```

### Stage 2 — Outline & GATE 1 (Mandatory Human Pause)
1. Author `decks/<slug>/02_outline.json` per `contracts/outline.schema.json` (action titles, grounded `source_refs`, `< 4` consecutive `high` density slides) and validate:
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py outline decks\<slug>\02_outline.json --sources-dir decks\<slug>\01_sources
   ```
2. **GATE 1**: Present the slide-by-slide outline to the user and **WAIT for explicit user approval**. Once approved, set `"approved_by_user": true` in `02_outline.json`.

### Stage 3 — Template, Spec, Pilot Slides & GATE 2 (Mandatory Human Pause)
1. If using a user `.pptx` template (convention drop-in: `templates/_inbox/`) not yet in `templates/`, onboard it first (produces deduplicated `elements/el_<hash12>.svg`, `elements_index.json`, and externalized `assets/img_<hash12>.<ext>`; external `< 12px` template text is logged in `brand.json` `small_font_warnings` without blocking import, while new slides still strictly fail `FM-01`). Search deduplicated assets and extract offline-portable `<g>` fragments with `--copy-assets-to` (or `--embed-images`) so the deck remains buildable after removing the source template:
   ```powershell
   .\.venv\Scripts\python.exe scripts\template_onboard.py <reference.pptx> --name <template-name>
   .\.venv\Scripts\python.exe scripts\template_onboard.py search [--template <template-name>] [--kind background|decor] [--color <#RRGGBB>] [--image-hash <hash>] [--limit <N>] [--json]
   .\.venv\Scripts\python.exe scripts\template_onboard.py extract-element templates\<template-name>\elements\el_<hash12>.svg --prefix <prefix> [--copy-assets-to decks\<slug>\04_slides\assets [--asset-href-prefix assets] | --embed-images] [--output <path>] [--json]
   ```
   When validating template SVGs that reference `../assets/` directly, pass `--asset-root templates\<template-name>` to `validate.py svg`.
2. Author `decks/<slug>/03_spec.json` per `contracts/spec.schema.json` and `references/svg-authoring-guide.md`, validate against Gate 1 + schema + templates, and resolve optional `image_slot`:
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py spec decks\<slug>\03_spec.json --outline decks\<slug>\02_outline.json --check-templates
   .\.venv\Scripts\python.exe scripts\generate_assets.py decks\<slug> --update-spec --json
   ```
3. Author ONLY `pilot_slides` SVGs under `04_slides/`, validate with `--spec`, build pilot `.pptx`, and render PNGs:
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides --spec decks\<slug>\03_spec.json
   .\.venv\Scripts\python.exe scripts\build_pptx.py decks\<slug> --pilot --json
   .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug>\06_output\pilot.pptx --out-dir decks\<slug>\05_qa --renderer auto --json
   ```
4. **GATE 2**: Show `05_qa/pages/` and `05_qa/contact_sheet.png` to the user and **WAIT for explicit user approval**. Once approved, set `"pilot_approved_by_user": true` in `03_spec.json`.

### Stage 4 — Full Deck SVG Authoring & Single-Writer Assembly
1. Author remaining `04_slides/slide_NN.svg` files strictly matching `03_spec.json` and `references/svg-authoring-guide.md`. For parallel chapter authoring via `/swarm` or Orca worktrees, read `references/orca-parallel-guide.md`.
2. Validate every slide SVG against `03_spec.json` (`viewBox`, local `<image>` bounds, `>= 12px` text `FM-01`, no rasterization `FM-08`) and run single-writer full assembly (enforces Gate 2 `pilot_approved_by_user == true`):
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides --spec decks\<slug>\03_spec.json
   .\.venv\Scripts\python.exe scripts\build_pptx.py decks\<slug> --json
   ```

### Stage 5 — Real-Host Visual QA & Targeted Revision Loop
1. Render full deck PNGs + `contact_sheet.png` + initial `05_qa/qa_report.json`:
   ```powershell
   .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug> --renderer auto --json
   ```
2. Read `references/failure-modes-checklist.md` and visually inspect `05_qa/contact_sheet.png` and dense/suspect `05_qa/pages/slide_NN.png`.
3. Record findings atomically via `--record-review` (idempotently deduplicates per-slide issues by `(code, severity, description)`):
   ```powershell
   .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug> --record-review [--issue SLIDE:FM-XX:DESC ...] [--clear-slide N ...] [--summary "..."] [--status passed|needs_fix|pending_visual_review] --json
   ```
4. Fix defects strictly in order (**1. Content density -> 2. Layout structure -> 3. Decorative polish**; never shrink text below 12px/12pt). Edit only defective `slide_NN.svg`, re-run `validate.py svg --spec` -> `build_pptx.py` -> `render_qa.py` -> `--record-review` (max **2 automated rounds**).
5. Run the final QA gate (`contracts/qa_report.schema.json`, PNG existence, `p0_count == 0`, and `status == "passed"` enforced by default; pass `--allow-pending` only for intermediate structural checks) before delivering `decks/<slug>/06_output/deck.pptx`:
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py qa decks\<slug> --json
   ```
6. Optional post-delivery cleanup (default dry-run only lists whitelisted cache/temp artifacts; pass `--apply` to delete; never deletes `00_raw/`, `01_sources/`, `02_outline.json`, `03_spec.json`, `04_slides/`, or `06_output/deck.pptx`):
   ```powershell
   .\.venv\Scripts\python.exe scripts\clean.py --deck <slug> [--include-backups] [--apply] [--json]
   ```

## On-Demand References

- Stage 1 research contract: `references/source-research-contract.md`
- Stages 3–4 SVG & DrawingML guide: `references/svg-authoring-guide.md`
- Stage 4 Orca worktrees, `/swarm` parallelism & cross-Harness handoff: `references/orca-parallel-guide.md`
- Stage 5 visual QA 8 failure modes & fix order: `references/failure-modes-checklist.md`
