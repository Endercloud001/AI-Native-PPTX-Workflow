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
Read `references/orca-parallel-guide.md` for single-Harness role assignments, isolated review and sequential fallback without Subagents.
The Coordinator alone communicates with the user, writes outline/spec JSON, runs `--update-spec`, builds, renders and records QA.

- **Single-Deck Isolation**: Work strictly inside `decks/<project-slug>/`. NEVER read, inspect, or copy files, images, or SVGs from sibling `decks/<other>/` directories.
- **Gate-Pause Discipline**: At GATE 1 and GATE 2, end your turn immediately and wait for human reply; NEVER create background polling loops or self-waking goals/timers across approval gates, and never claim completion from script exit codes alone without visually inspecting rendered slide PNGs.

Deck directory layout under `decks/<project-slug>/`:
- `00_raw/` (user drop-in for local sources; gitignored except `.gitkeep`) | `01_sources/` (`manifest.json`, `S01_*.md`, ...)
- `02_outline.json` (Gate 1) | `03_spec.json` (Gate 2) | `04_slides/` (`slide_01.svg`, ..., optional `assets/`)
- `05_qa/` (`pages/slide_NN.png`, `contact_sheet.png`, `qa_report.json`) | `06_output/` (`deck.pptx`, `deck_svg_backup.pptx`)

---

## Stage 1 — Source Ingestion & Optional Research

1. The Researcher reads `references/source-research-contract.md`. For local sources, always pass the `00_raw/` directory so PowerShell 5.1 cannot split filenames containing curly quotes. Use `--url` for web sources.
   ```powershell
   .\.venv\Scripts\python.exe scripts\ingest.py "decks\<slug>\00_raw" --deck "decks\<slug>"
   .\.venv\Scripts\python.exe scripts\ingest.py --url <url> --deck decks\<slug>
   ```
2. If researching from a topic alone (or facts are insufficient), gather grounded notes with the active Harness's web capability, and register each note. For concrete/factual topics, even when `00_raw/` already contains a single document, default to supplementing `>= 1` external verification source (`S02`) unless the user explicitly scopes the deck to that file alone:
   ```powershell
   .\.venv\Scripts\python.exe scripts\ingest.py --research-note <note.md> --source-url <url> --deck decks\<slug>
   ```
3. Write `01_sources/KEY_FACTS_ANCHOR.md` for every deck using the research contract. Include 5–10 indispensable quantitative or literature anchors with source locators and a metaphor/terminology table identifying the actual subject and images to avoid.

---

## Stage 2 — Outline & GATE 1 (Mandatory Human Pause)

1. Read `contracts/outline.schema.json` and author `decks/<slug>/02_outline.json` grounded in `01_sources/SNN_*.md`:
   - Map every anchor to a slide with the matching `source_refs`. Preserve units, periods and qualifying language.
   - Every slide has an action title (conclusion, not a generic noun label); non-structural slides cite real `source_refs`; avoid `>= 4` consecutive `high` density slides.
   - Lock `visual_strategy` (`web_photo_count`, `ai_generate_count`, `vector_diagram_count`, `principles`): for concrete/factual topics, default to planning 2–3 real/AI media slides; pure-vector-only decks require explicit user opt-in at GATE 1.
2. Validate at the boundary:
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py outline decks\<slug>\02_outline.json --sources-dir decks\<slug>\01_sources
   ```
3. Run `scripts/approvals.py show-1 decks/<slug>` after reconciling `required_claims` and `source_decisions` against the anchor sheet per `references/source-research-contract.md`. Retain the snapshot ID.
4. **GATE 1 — MANDATORY PAUSE**. Present the returned outline page by page, including action titles, claims, sources, units, limitations, density, visual strategy and every omission with its reason. End your turn immediately and **WAIT for explicit user approval**.
5. On the next turn, record the exact affirmative reply with `scripts/approvals.py approve-1 decks/<slug> --snapshot <id> --reply "<reply>"`. The command sets `approved_by_user` after rechecking the presentation. For edits, rejection or changed evidence, revise and present again.

---

## Stage 3 — Template, Spec, Dual-Track Media & GATE 2 (Mandatory Human Pause)

1. The Art Director proposes semantic colors, Windows fonts and 2–3 representative pilots. If using a reference `.pptx` template (convention drop-in: `templates/_inbox/`) not yet in `templates/`, onboard it first (produces deduplicated `elements/el_<hash12>.svg`, `elements_index.json`, and externalized `assets/img_<hash12>.<ext>`; external `< 12px` template text is logged in `brand.json` `small_font_warnings` without blocking import, while new slides still strictly fail `FM-01`). Search deduplicated assets, extract offline-portable `<g>` fragments with `--copy-assets-to` (which stamps `data-template-ref`) or `--embed-images`, and refresh stale `brand.json` font warnings when needed:
   ```powershell
   .\.venv\Scripts\python.exe scripts\template_onboard.py <reference.pptx> --name <template-name>
   .\.venv\Scripts\python.exe scripts\template_onboard.py search [--template <template-name>] [--kind background|decor] [--color <#RRGGBB>] [--image-hash <hash>] [--limit <N>] [--json]
   .\.venv\Scripts\python.exe scripts\template_onboard.py extract-element templates\<template-name>\elements\el_<hash12>.svg --prefix <prefix> [--copy-assets-to decks\<slug>\04_slides\assets [--asset-href-prefix assets] | --embed-images] [--output <path>] [--json]
   .\.venv\Scripts\python.exe scripts\template_onboard.py refresh-brand <template-name> [--json]
   ```
   Paper-only `element_refs` declarations are forbidden: actually embed extracted `<g>` fragments (`data-template-ref`) or hash-matched template assets into slide SVGs, and visually inspect reused assets for leftover unrelated template labels. When validating template SVGs that reference `../assets/` directly, pass `--asset-root templates\<template-name>` to `validate.py svg`.
2. Read `contracts/spec.schema.json` and `references/svg-authoring-guide.md`, then have the Coordinator author `decks/<slug>/03_spec.json` (locking `canvas`, `theme`, `pilot_slides`, optional `motion` with `default_transition`, `default_animation`, `animation_stagger`, and per-slide `transition`/`animation`/`group_animations`, plus planned anchor facts in `blocks[].content`, `template_layout_ref`, `element_refs`, `image_slot`, and `speaker_notes`). Validate against Gate 1 + schema + templates (`--allow-unapproved` is test-only):
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py spec decks\<slug>\03_spec.json --outline decks\<slug>\02_outline.json --check-templates
   ```
3. **Dual-Track Media Acquisition**. The Art Director stages assets without `--update-spec`. Serialize imports to protect the media manifest. The Coordinator applies paths, credits and modes, then revalidates the spec.
   - **Track B (`web_photo`) and local files**. Check watermarks. `--local` defaults to `local_asset` when writing the spec, including host-generated images.
     ```powershell
     .\.venv\Scripts\python.exe scripts\fetch_media.py decks\<slug> (--slide N --url <url> | --slide N --local <path> | --from-spec) [--credit "..."] [--mode local_asset|web_photo|ai_generate] [--update-spec] [--json]
     ```
   - **Track A (`ai_generate`)**. The Coordinator runs `generate_assets.py` for unresolved AI slots (falls back to `vector_only` without an API key).
     ```powershell
     .\.venv\Scripts\python.exe scripts\generate_assets.py decks\<slug> --update-spec --json
     ```
4. The Art Director authors ONLY `pilot_slides` SVGs under `04_slides/` (when `motion` is enabled, group static chrome under top-level `<g id="bg|header|footer">` and 2–4 animated content groups `<g id="content-1|card-1">`). The Coordinator validates, builds the pilot (pass `--no-motion` for static layout debugging), and renders PNGs:
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides --spec decks\<slug>\03_spec.json
   .\.venv\Scripts\python.exe scripts\build_pptx.py decks\<slug> --pilot [--no-motion] --json
   if ($LASTEXITCODE -ne 0) { throw "Stop at the failed command" }
   .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug>\06_output\pilot.pptx --out-dir decks\<slug>\05_qa --renderer auto --json
   if ($LASTEXITCODE -ne 0) { throw "Stop at the failed command" }
   .\.venv\Scripts\python.exe scripts\validate.py qa decks\<slug> --for-review --json
   if ($LASTEXITCODE -ne 0) { throw "Pilot evidence is stale" }
   ```
5. **Pre-Gate Critic Pass**. Dispatch a fresh, read-only Independent Critic with only the anchor sheet, spec, `references/failure-modes-checklist.md` and rendered PNGs. Apply all five red lines. Check remaining anchors against the full spec. Complete one internal review and correction round. Revalidate, rebuild, render and obtain fresh review after fixes. Clear red lines before presentation.
6. Bind the current packet and submit the Coordinator review per `references/orca-parallel-guide.md` and `references/issue-history.md`. Run `scripts/approvals.py show-2 decks/<slug>` only after correcting all blockers. Save the returned snapshot ID.
7. **GATE 2 — MANDATORY PAUSE**. Display only the archived pilot contact sheet and pages returned by the command, labelled with original slide numbers. End your turn immediately and **WAIT for explicit user approval**.
8. On a later turn, run `scripts/approvals.py approve-2 decks/<slug> --snapshot <id> --reply "<verbatim reply>"`. The CLI rechecks both gates and sets `pilot_approved_by_user`. Changed pilot inputs require a fresh build, render, independent review and presentation.

---

## Stage 4 — Full Deck SVG Authoring & Single-Writer Assembly

1. Assign Slide Authors disjoint ranges of remaining `decks/<slug>/04_slides/slide_NN.svg` files strictly following `03_spec.json` and `references/svg-authoring-guide.md` (follow projection density bounds and differentiated motion rhythm via `animation_stagger`, `group_animations`, and per-slide `transition`/`animation`; keep top-level `<g id="bg|header|footer">` + 2–4 content groups `<g id="content-1|card-1">` when `motion` is active; read `references/orca-parallel-guide.md` for parallel chapter authoring). Each author validates every assigned SVG with `validate.py svg` and `--spec` before returning it.
2. Validate every slide SVG against `03_spec.json` (`viewBox`, safe local `<image>` paths & magic bytes, bounds/font `>= 12px` FM-01, contrast FM-04, no FM-08 rasterization), then assemble the full native editable `.pptx` (enforces Gate 2 `pilot_approved_by_user == true`; pass `--no-motion` for static layout debugging):
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides --spec decks\<slug>\03_spec.json
   .\.venv\Scripts\python.exe scripts\build_pptx.py decks\<slug> [--no-motion] --json
   if ($LASTEXITCODE -ne 0) { throw "Stop at the failed command" }
   ```

---

## Stage 5 — Real-Host Visual QA & Targeted Revision Loop

1. Render every slide of `06_output/deck.pptx` to 16:9 PNGs and generate `05_qa/contact_sheet.png` + `05_qa/qa_report.json` (auto-populates `static_warnings`):
   ```powershell
   .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug> --renderer auto --json
   if ($LASTEXITCODE -ne 0) { throw "Stop at the failed command" }
   ```
2. **Pre-Gate Critic Pass**. Dispatch a fresh, read-only Independent Critic with the same four inputs and the full-deck PNGs. Check all five red lines again and verify every anchor on screen.
3. The Coordinator follows `references/failure-modes-checklist.md` independently. Inspect `static_warnings` and `05_qa/contact_sheet.png`, then open all flagged, dense, sparse, media, template and anchor pages in `05_qa/pages/`. Inspect every PNG for decks of at most 12 slides.
4. The Coordinator records FM issues and summarizes semantic findings. Set `--status needs_fix` while any red line remains.
   ```powershell
   .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug> --record-review --render-id <id> --review-file decks\<slug>\review.json [--status passed|needs_fix|pending_visual_review] --json
   ```
5. Fix affected slides in order (**content density → layout structure → decorative polish**). Revalidate, rebuild with `--auto-repair`, render, repeat both inspections and record the new review. After **2 automated revision rounds**, report unresolved defects and withhold delivery.
6. Run the final QA gate before delivering `decks/<slug>/06_output/deck.pptx` (enforces `status == "passed"` and `p0_count == 0` by default; pass `--allow-pending` only for intermediate structural checks):
   ```powershell
   .\.venv\Scripts\python.exe scripts\validate.py qa decks\<slug> --json
   ```
7. Optional post-delivery cleanup (default dry-run lists whitelisted caches/temp files; `--apply` deletes them and never touches `00_raw/`, `01_sources/`, `02_outline.json`, `03_spec.json`, `04_slides/`, or `06_output/deck.pptx`):
   ```powershell
   .\.venv\Scripts\python.exe scripts\clean.py --deck <slug> [--include-backups] [--apply] [--json]
   ```

---

## On-Demand References (Progressive Disclosure)

- Stage 1 research drop-in format: `references/source-research-contract.md`
- Stages 3–4 SVG & DrawingML authoring rules: `references/svg-authoring-guide.md`
- Stages 1–5 role assignments, isolated review and optional worktree handoff — `references/orca-parallel-guide.md`
- Gate 2 and Stage 5 review, five red lines, eight failure modes and fix order — `references/failure-modes-checklist.md`
