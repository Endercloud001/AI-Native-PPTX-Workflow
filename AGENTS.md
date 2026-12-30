# AGENTS.md — AI Native PPTX Workflow

V7.1 runs on Windows. New decks use the [1.3 data contract](references/candidate-v6.md), called V6 in older tools.

## Start here

Use `skills/ppt-workflow/SKILL.md` for “制作一份 PPT” or any deck request. Ask only for the missing topic if neither topic nor usable material is available. Otherwise begin immediately. The agent chooses a slug, handles template preselection and calibration before drafting, and runs `scripts/contract_versions.py init decks/<slug> --outline decks/<slug>/01_sources/draft.json` once with a new draft. The default is an unapproved 1.3 outline with local evidence. Preserve the version and policy on revisions. Unmarked historical 1.3 and explicitly signed projects require `--event` instead of `--reply` per `references/trusted-events.md`.

Use `references/critic-dispatch.md` for each new isolated viewer, original observations and required second-pass comparisons. Review every rendered page at pilot and final, including frame zero and each click when captured. Deliver only after strict outline, spec, SVG and QA checks plus `recover_delivery.py` reporting `deliver`.

## Tech Stack & Environment

- **OS / Shell**: Windows PowerShell 5.1+
- **Python**: Repository shared virtual environment `.\.venv\Scripts\python.exe` (Python 3.10+, runtime dependencies in `requirements.txt`, tests in `requirements-dev.txt`).
- **Native PPTX Engine**: Trimmed `third_party/ppt_master/` (MIT) DrawingML SVG-to-PPTX converter wrapped by `scripts/ppt_master_runtime.py`.
- **Boundary Contracts**: JSON Schema Draft 2020-12 (new decks use `contracts/v1.3/{outline,spec,qa_report}.schema.json`, existing decks keep their version).
- **Visual QA Host**: Static rendering via PowerPoint COM -> WPS COM (`Kwpp.Application`) -> LibreOffice + Poppler fallback when unavailable. For each batch containing `choreography` use `--renderer wps --capture-steps`.

## Hard Guardrails

1. **NEVER modify `third_party/ppt_master/`**. Upstream vendored code is read-only; extend or adapt behavior exclusively inside `scripts/`.
2. **Never skip human approval gates or visual QA**:
   - **Stage 2 -> Gate 1**: Run `scripts/approvals.py show-1 decks/<slug>`, present `02_outline.json` with all claim and source differences, omissions, template duties, pilot policy and any `font_risk.sample` with alternatives, then stop. Font risks require specific confirmation per [typography](references/typography-pairing.md). After explicit approval, use `approve-1 decks/<slug> --snapshot <id> --reply "<verbatim reply>"` to recheck the archive and set `approved_by_user`. `validate.py spec --outline` rejects unapproved outlines by default.
   - **Stage 3 -> Gate 2**: Build and render pilot slides (`build_pptx.py --pilot` -> `render_qa.py` on `06_output/pilot.pptx`). Complete the Independent Critic pass and internal correction loop before showing the PNGs. Archive with `scripts/approvals.py show-2 decks/<slug>` and display the archived contact sheet, every pilot PNG by original number, any comparisons, deferred duties and playback frames, then stop. Only after an explicit reply, record it via `approve-2 decks/<slug> --snapshot <id> --reply "<reply>"`. Repeat the independent review on the full deck at Stage 5.
   - **Stage 5 -> Visual QA Closure**: Read current paths from `05_qa/qa_report.json` relative to `05_qa`. New 1.3 renders use `05_qa/<render_id>/`. Inspect the contact sheet, every page and available playback against `references/failure-modes-checklist.md` and the packet’s [design checklist](references/design-review-checklist.md). Record findings via `render_qa.py --record-review` and pass `validate.py qa` (`status == "passed"` and `p0_count == 0` required by default; `--allow-pending` is only for intermediate structural checks).
3. **Never bypass gates in production runs**: `--allow-unapproved` is strictly for automated tests/fixtures.
4. **Enforce single-deck isolation**: Work strictly inside the target `decks/<slug>/` directory; NEVER read, inspect, or copy files, images, or SVGs from sibling `decks/<other>/` directories.
5. **Enforce gate-pause discipline**: At Gate 1 and Gate 2, end your turn immediately and wait for explicit human reply. NEVER start background polling loops or self-waking goals/timers (such as `create_goal`) across approval gates.
6. **Preserve Harness-agnostic SSOT & 3-way mirror**: `skills/ppt-workflow/SKILL.md` is the canonical cross-Harness entry skill (`<= 160` lines, no single-Harness tool names). Keep `.agents/skills/ppt-workflow/SKILL.md` (Antigravity) and `.claude/skills/ppt-workflow/SKILL.md` (Claude Code) byte-identical to `skills/ppt-workflow/SKILL.md` in the same commit.
7. **Windows PowerShell 5.1 Encoding Guardrail**: NEVER write UTF-8 / CJK JSON or SVG files using PowerShell 5.1 `Set-Content` without explicit UTF-8 encoding (PowerShell 5.1 defaults to system ANSI/GBK and corrupts Chinese paths and text). Always write JSON/SVG files via Python `encoding="utf-8"` or `[System.IO.File]::WriteAllText($path, $content, [System.Text.UTF8Encoding]::new($false))`.
8. **Local sources** — PowerShell 5.1 can parse Chinese curly quotes (`“”`, `‘’`) in filenames as argument delimiters. Put local inputs in the target deck's `00_raw` and always pass the quoted directory to `ingest.py` as shown in the entry skill. Let Python enumerate the files.
9. **Windows fonts** — Use `scripts/ppt_master_runtime.py::font_is_installed` with the installed names. Never `import matplotlib` for font discovery.
   ```powershell
   .\.venv\Scripts\python.exe -c "from scripts.ppt_master_runtime import font_is_installed, get_installed_windows_fonts; print(font_is_installed('Microsoft YaHei', get_installed_windows_fonts()))"
   ```

## Running a deck

Work from the repository root. Follow [the five stages](skills/ppt-workflow/SKILL.md) in order. [Workflow commands](references/workflow-commands.md) covers JSON logging, template imports, review and recovery. Use a fresh project-local log directory with `scripts/run_logged.py` for JSON output. Check both the exit code and business decision before the next write.

- **Resume or revise** — Run `scripts/recover_delivery.py <deck> --json`. Follow `next_step`, `blockers` and any `recovery_guide`. Before revisions run `scripts/project_artifacts.py inventory <deck> --purpose revision --json` and protect manual edits. For cross-session 1.3 work [register verbatim requests](references/critic-dispatch.md) in `revision_NN/revision_directives.json`. Check count and last item against the message. Verify each active item against the final `render_id` or obtain an explicit user waiver.
- **Sources and outline** — Follow [source registration](references/source-research-contract.md). For [required claims](references/claim-evidence.md), separate `category_tags` from `visible_conditions`. Share only genuinely common limits via `condition_scope`. Keep all shared conditions together on a page included in each build that needs them. Use the [scenario prompts](references/duties-gate1.md) during outlining only.
- **Templates** — Before Gate 1 review calibration drafts outside the library and inspect [directory compatibility](references/template-preselection.md) with the intended title. After approval extract assets to `04_slides/`, [measure](references/template-measurement.md) and generate [directory titles](references/template-skeleton.md) as editable text. Use [semantic_override](references/layout-decision.md) only for approved adapted body structures.
- **Spec and pages** — Follow [role ownership](references/orca-parallel-guide.md). Only the Coordinator updates shared files, imports media into the spec, builds, renders and records reviews. Keep production directions in `author_notes`. Check [SVG rules](references/svg-authoring-guide.md), [icon reuse](references/diagram-patterns.md) and [animation groups](references/motion-audit.md). Validate the whole SVG directory before assembly.
- **Render and review** — Select the renderer separately for pilots and the full deck. Check [contrast](references/contrast.md) on the current PNGs. Fix `auto_failed` and supply manual decisions only for `pages[].contrast_review`. Run `validate.py qa <deck> --for-review --json` before dispatch. Review earlier slides for spoilers and inspect density and repetition warnings in context. After repairs rebuild, render and request fresh review. Stop delivery after two unsuccessful automatic final repair rounds.
- **Independent evidence** — Send only the current viewer brief, instructions and allowed attachments. Prefer host-extracted replies and disclose unverified transcripts. Optional `overall_visual_friction` supplements per-page findings. Keep review pending if an isolated viewer cannot open the images.
- **Release** — Pilot input or shared dependency changes require fresh pilots and approval. Recheck existing approval after non-pilot reselection. After strict validation, deliver `06_output/deck.pptx` only when `next_step` equals `deliver`. Preserve the project. Never run cleanup automatically. Explicit `clean.py --apply` invalidates QA.

## Development checks

Keep `references/failure-modes-checklist.md` byte-identical for historical verification. Maintain FM-09 through FM-12 in `references/design-review-checklist.md`. The 1.3 extensions are optional. Use [registered historical tools](references/history-v6.md) for older contracts.

```powershell
uv pip install --python .venv\Scripts\python.exe -r requirements-dev.txt
$py = ".\.venv\Scripts\python.exe"
# Child processes in historical checkouts must also avoid generating .pyc files.
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
& $py -B -m pytest -q tests/test_e2e_workflow.py -k test_skill_md
& $py -B -m pytest -q tests/test_v6_navigation.py tests/test_v66_architecture.py tests/test_v6_history.py
# V7.1 regression tests. Expand filenames in PowerShell before invoking Python.
$v71 = (Get-ChildItem -File tests -Filter 'test_v71_*.py').FullName
& $py -B -m pytest -q @v71
# Full suite in disjoint shards
& $py -B scripts/verify_v6.py
```

See the [Windows guide](docs/USER_GUIDE.md) for setup and WPS troubleshooting. The [V7.0 verification record](docs/V70_ACCEPTANCE.md) documents historical replay and separate WPS host tests.
