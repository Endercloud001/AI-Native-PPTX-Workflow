# AGENTS.md — AI Native PPTX Workflow

Repository rules and deterministic CLI contracts for Coding Agents working in this workspace.

## Start here

Use `skills/ppt-workflow/SKILL.md` for “制作一份 PPT” or any deck request. Ask only for the missing topic if neither topic nor usable material is available. Otherwise begin immediately. The agent chooses a slug, handles template preselection and calibration before drafting, and runs `scripts/contract_versions.py init decks/<slug> --outline decks/<slug>/01_sources/draft.json` once with a new draft. It supplies V6 (1.3), local evidence and an unsigned outline. Preserve the version and policy on revisions. Unmarked historical 1.3 and explicitly signed projects require `--event` instead of `--reply` per `references/trusted-events.md`.

Use `references/critic-dispatch.md` for each new isolated viewer, original observations and required second-pass comparisons. Review all V6 pages. Deliver only after strict outline, spec, SVG and QA checks plus `recover_delivery.py` reporting `deliver`.

## Tech Stack & Environment

- **OS / Shell**: Windows PowerShell 5.1+
- **Python**: Repository shared virtual environment `.\.venv\Scripts\python.exe` (Python 3.10+, runtime dependencies in `requirements.txt`, tests in `requirements-dev.txt`).
- **Native PPTX Engine**: Trimmed `third_party/ppt_master/` (MIT) DrawingML SVG-to-PPTX converter wrapped by `scripts/ppt_master_runtime.py`.
- **Boundary Contracts**: JSON Schema Draft 2020-12 (`contracts/outline.schema.json`, `contracts/spec.schema.json`, `contracts/qa_report.schema.json`).
- **Visual QA Host**: Real-host rendering via PowerPoint COM -> WPS COM (`Kwpp.Application`) -> LibreOffice + Poppler fallback (`scripts/render_qa.py`).

## Hard Guardrails

1. **NEVER modify `third_party/ppt_master/`**. Upstream vendored code is read-only; extend or adapt behavior exclusively inside `scripts/`.
2. **Never skip human approval gates or visual QA**:
   - **Stage 2 -> Gate 1**: Run `scripts/approvals.py show-1 decks/<slug>`, present `02_outline.json` with all claim and source differences, then stop. After explicit approval, use `approve-1 decks/<slug> --snapshot <id> --reply "<verbatim reply>"` to recheck the archive and set `approved_by_user`. `validate.py spec --outline` rejects unapproved outlines by default.
   - **Stage 3 -> Gate 2**: Build and render pilot slides (`build_pptx.py --pilot` -> `render_qa.py` on `06_output/pilot.pptx`). Complete the Independent Critic pass and internal correction loop before showing the PNGs. Archive with `scripts/approvals.py show-2 decks/<slug>` and stop after displaying its images. Only after an explicit reply, record it via `approve-2 decks/<slug> --snapshot <id> --reply "<reply>"`. Repeat the independent review on the full deck at Stage 5.
   - **Stage 5 -> Visual QA Closure**: Read current paths from `05_qa/qa_report.json` relative to `05_qa`. New 1.3 renders use `05_qa/<render_id>/`. Inspect the contact sheet, every page and available playback against `references/failure-modes-checklist.md` and the packet's design checklist. Record findings via `render_qa.py --record-review` and pass `validate.py qa` (`status == "passed"` and `p0_count == 0` required by default; `--allow-pending` is only for intermediate structural checks).
3. **Never bypass gates in production runs**: `--allow-unapproved` is strictly for automated tests/fixtures.
4. **Enforce single-deck isolation**: Work strictly inside the target `decks/<slug>/` directory; NEVER read, inspect, or copy files, images, or SVGs from sibling `decks/<other>/` directories.
5. **Enforce gate-pause discipline**: At Gate 1 and Gate 2, end your turn immediately and wait for explicit human reply. NEVER start background polling loops or self-waking goals/timers (such as `create_goal`) across approval gates.
6. **Preserve Harness-agnostic SSOT & 3-way mirror**: `skills/ppt-workflow/SKILL.md` is the canonical cross-Harness entry skill (`<= 160` lines, no single-Harness tool names). Keep `.agents/skills/ppt-workflow/SKILL.md` (Antigravity) and `.claude/skills/ppt-workflow/SKILL.md` (Claude Code) byte-identical to `skills/ppt-workflow/SKILL.md` in the same commit.
7. **Windows PowerShell 5.1 Encoding Guardrail**: NEVER write UTF-8 / CJK JSON or SVG files using PowerShell 5.1 `Set-Content` without explicit UTF-8 encoding (PowerShell 5.1 defaults to system ANSI/GBK and corrupts Chinese paths and text). Always write JSON/SVG files via Python `encoding="utf-8"` or `[System.IO.File]::WriteAllText($path, $content, [System.Text.UTF8Encoding]::new($false))`.
8. **Local sources** — PowerShell 5.1 can parse Chinese curly quotes (`“”`, `‘’`) in filenames as argument delimiters. Put local inputs in the target deck's `00_raw` and always pass the quoted directory to `ingest.py` as shown below. Let Python enumerate the files.
9. **Windows fonts** — Use `scripts/ppt_master_runtime.py::font_is_installed` with the installed names. Never `import matplotlib` for font discovery.
   ```powershell
   .\.venv\Scripts\python.exe -c "from scripts.ppt_master_runtime import font_is_installed, get_installed_windows_fonts; print(font_is_installed('Microsoft YaHei', get_installed_windows_fonts()))"
   ```

## Deterministic CLI Reference

Run all commands from the repository root with `.\.venv\Scripts\python.exe`:

| Stage | Command | Contract / Gate Behavior |
| :--- | :--- | :--- |
| 1. Ingest | `scripts\ingest.py "decks\<slug>\00_raw" --deck "decks\<slug>"`<br>`scripts\ingest.py --url <url> --deck decks\<slug>`<br>`scripts\ingest.py --research-note <note.md> --source-url <url> --deck decks\<slug>` | Ingests files, URLs, or notes into numbered UTF-8 `01_sources/SNN_*.md` + `manifest.json`. The Researcher then writes `01_sources/KEY_FACTS_ANCHOR.md`. |
| 2. Outline | `scripts\validate.py outline decks\<slug>\02_outline.json --sources-dir decks\<slug>\01_sources` | Validates schema and `source_refs`. Blocks `>= 4` consecutive `high` density slides. A single source triggers `SINGLE_SOURCE_WARNING` for decks with ≥6 slides or no raw inputs. At ≥6 slides, zero planned web/AI images triggers `ZERO_MEDIA_WARNING`. |
| 3. Template | `scripts\template_onboard.py <reference.pptx> --name <template-name>`<br>`scripts\template_onboard.py search [--template <name>] [--kind background\|decor] [--color <#RRGGBB>] [--image-hash <hash>] [--limit <N>] [--json]`<br>`scripts\template_onboard.py extract-element <element_svg> --prefix <prefix> [--copy-assets-to decks\<slug>\04_slides\assets [--asset-href-prefix <prefix>] \| --embed-images] [--output <path>] [--json]`<br>`scripts\template_onboard.py refresh-brand <template-name> [--templates-root <dir>] [--json]` | Onboards `.pptx` (convention drop-in: `templates/_inbox/`) into `templates/<name>/` with deduplicated `elements/el_<hash12>.svg`, `elements_index.json`, and externalized `assets/img_<hash12>.<ext>` (external `< 12px` template text is logged in `brand.json`'s `small_font_warnings` without blocking import); `search` queries unique deduplicated assets across templates; `extract-element` outputs a clean prefixed `<g>` snippet (stamped with `data-template-ref`) and migrates referenced images (`--copy-assets-to` or `--embed-images`) for offline portability; `refresh-brand` recomputes `missing_font_warnings` in an onboarded template's `brand.json`. |
| 3. Spec (Gate 1) | `scripts\validate.py spec decks\<slug>\03_spec.json --outline decks\<slug>\02_outline.json [--check-templates] [--allow-unapproved]` | Enforces `approved_by_user == true` in `02_outline.json` (unless `--allow-unapproved`), schema, outline alignment, media-layout requirement (`hero_photo`/`split_media`/`editorial_feature` requires named `image_slots` in V6), and template refs. `collect_spec_warnings` emits non-blocking `MONOTONOUS_MOTION_WARNING` (`>= 6` slides with zero motion variety) and `SHORT_SPEAKER_NOTES_WARNING` (missing or short notes on content slides). |
| 3. Media (Track B / Local) | `scripts\fetch_media.py <deck_dir> (--slide N --url URL \| --slide N --local PATH \| --from-spec) [--credit "..."] [--mode local_asset\|web_photo\|ai_generate] [--slot-id ID] [--update-spec --role coordinator] [--json]` | Normalizes files under `04_slides/assets/` and writes the media manifest. Only the Coordinator uses `--update-spec`. Local imports default to `local_asset`, URLs to `web_photo`. Use `--mode` to override the mode written to the spec. |
| 3. Assets (Track A) | `scripts\generate_assets.py decks\<slug> --update-spec --role coordinator --json` | Resolves `ai_generate` `image_slots` entries via configured API key; degrades gracefully to `vector_only` (exit 0) when unconfigured. |
| 3–4. SVG Gate | `scripts\validate.py svg <svg_or_dir> [--spec decks\<slug>\03_spec.json] [--asset-root <dir>]` | Checks `viewBox` matches `spec.canvas`, verifies `<image>` local path safety and Pillow magic bytes (`--asset-root` allows template SVGs to reference sibling `../assets/`), enforces bounds and a minimum `12px` font size on new slides (`FM-01`, including `<style>` & inherited `<g>`/`<svg>`), checks text/background contrast (`FM-04`), blocks invalid gradients and rasterization primitives (`FM-08`), and emits non-blocking `FM-05` / `FM-06` / `UNUSED_TEMPLATE_REF_WARNING` / `TEMPLATE_NAME_LEAK_WARNING` static warnings. |
| 3–4. Build (Gate 2) | `scripts\build_pptx.py decks\<slug> [--pilot \| --slides <range>] [--no-motion] [--allow-unapproved] [--json]` | `--pilot` / `--slides` builds subset; full build enforces `pilot_approved_by_user == true` and per-slide `viewBox` == `spec.canvas`. Supports native `motion` passthrough (`animation_stagger`, per-slide `transition`/`animation`, and `group_animations`; disable with `--no-motion` for static layout debugging), CJK `<a:ea>` font binding, `background_images` native-editability accounting (full-canvas backdrop with `>= 2` native textboxes stays `is_native_editable = True`), and animation package validation. |
| 3. Pilot QA | `scripts\render_qa.py "decks\<slug>\06_output\pilot.pptx" --out-dir "decks\<slug>\05_qa" --renderer auto --json` | Inspect every pilot PNG. For a direct PPTX input, check SVG warnings separately via `validate.py svg`. |
| 5. Visual QA | `scripts\render_qa.py decks\<slug> --renderer auto --json`<br>`scripts\render_qa.py decks\<slug> --record-review --render-id <id> --review-file decks\<slug>\review.json [--status passed\|needs_fix\|pending_visual_review] [--json]`<br>`scripts\validate.py qa decks\<slug> [--allow-pending] [--json]` | Renders 16:9 PNGs + `contact_sheet.png` and auto-populates `static_warnings` in `05_qa/qa_report.json`; `--record-review` binds independent review and issue dispositions to the current render and original slide numbers; `validate.py qa` enforces `status == "passed"` and `p0_count == 0` by default (`--allow-pending` allows intermediate `pending_visual_review`/`needs_fix` structural checks). |
| 5. Cleanup | `scripts\clean.py [--deck <slug>] [--include-backups] [--apply] [--json]` | Default dry-run lists whitelisted cache/temp files (`05_qa/`, `pilot*.pptx`, global caches, optional `*_svg_backup.pptx`) and bytes (`--deck` supports spaces & Unicode dir names); `--apply` deletes them and never touches `00_raw/`, `01_sources/`, `02_outline.json`, `03_spec.json`, `04_slides/`, or `06_output/deck.pptx`. |

## Verification Commands

- **Full test suite**:
  ```powershell
  uv pip install --python .venv\Scripts\python.exe -r requirements-dev.txt
  .\.venv\Scripts\python.exe -m pytest -v
  ```
- **Entry skill contract check**:
  ```powershell
  .\.venv\Scripts\python.exe -m pytest tests/test_e2e_workflow.py -k test_skill_md -v
  ```

## Context Pointers (Read On Demand)

- **Newcomer guide & Windows FAQ**: `docs/USER_GUIDE.md`
- **Deck authoring workflow (SSOT)**: `skills/ppt-workflow/SKILL.md` (byte-identical mirrors: `.agents/skills/ppt-workflow/SKILL.md` and `.claude/skills/ppt-workflow/SKILL.md`)
- **Stage 1 research drop-in format**: `references/source-research-contract.md`
- **Stages 3–4 SVG & DrawingML rules**: `references/svg-authoring-guide.md`
- **Stages 1–5 role ownership, isolated review, sequential fallback and optional worktrees** — `references/orca-parallel-guide.md`
- **Gate 2 and Stage 5 critic checks, 8 visual failure modes and fix order** — `references/failure-modes-checklist.md`
