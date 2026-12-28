---
name: ppt-workflow
description: >-
  制作一份 PPT、做幻灯片、修改演示文稿。Create, revise or render editable PowerPoint decks on Windows from a topic,
  local documents, URLs or a reference PPTX. Use this five-stage workflow
  for deck production in this repository. Skip text extraction, summaries,
  standalone reports and development or testing of the workflow itself.
---

# Native editable PowerPoint

“制作一份 PPT”即可启动。缺主题和材料时只问要讲什么。有主题就直接开始，自动取项目名、选择合理的受众和篇幅，在大纲展示假设。不要让用户选版本、准备命令、校准文件或签名。正常只等两次反馈。

Run in order from the repository root. In PowerShell set `$py = ".\.venv\Scripts\python.exe"` and `$d = "decks\<slug>"` with the target slug. Save raw output, exit code and business status separately before dependent writes. Stop on the first failure. See references/workflow-commands.md. Use `--help` after the script and any subcommand. Write JSON and SVG as UTF-8.
- **Single-Deck Isolation** — work inside `$d`. Never inspect or copy anything from `decks/<other>/`. Treat designated template sources as read-only.
- **Gate-Pause Discipline** — at either gate end your turn immediately after presenting. No polling, timers or background work across the pause. Only a later explicit user decision can advance that snapshot.
- **Coordinator** alone handles user contact, shared files, `--update-spec`, builds, renders and review records. Roles, serial fallback and isolated review follow `references/orca-parallel-guide.md`.
- **Resume** with `scripts/recover_delivery.py $d --json`. Follow next_step, blockers and recovery_guide. Before revisions, inventory the project with scripts/project_artifacts.py inventory $d --purpose revision --json. Protect manual edits and reuse all unchanged inputs. For historical tools use `scripts/history.py 1.2` with the actual version and `references/history-v6.md`. New decks use V6 (1.3) and local records per `references/candidate-v6.md`. Preserve existing versions and evidence policies.

## Stage 1 — Research and optional template selection

The Researcher follows `references/source-research-contract.md`. For local files pass the whole `00_raw/` directory so quoted filenames survive. For URLs or research notes see `ingest.py --help`.

```powershell
& $py scripts\ingest.py "decks\<slug>\00_raw" --deck "decks\<slug>"
```

Verify `01_sources/manifest.json`. Supplement a single document unless restricted to that source. Record all indispensable anchors (5–10 is an example), locators, units, conditions and terminology in `01_sources/KEY_FACTS_ANCHOR.md`.
With no template, continue directly. For designated templates, inspect the page overview first, expand only selected elements and follow `references/template-preselection.md` before drafting. Prepare missing geometry yourself in the deck, calibrate, preselect across sources and bind visible page duties per `references/duties-gate1.md`. Record any unmet requirements.

## Stage 2 — Outline and first decision

For a new deck author `01_sources/draft.json` against `contracts/v1.3/outline.schema.json`, omitting version and approval fields. Run the following command once. On revision edit the existing outline, preserving its policy.

```powershell
& $py scripts\contract_versions.py init $d --outline "$d\01_sources\draft.json"
```

Map anchors to slides and real `source_refs`. Keep titles, claims, required visible conditions, units and omissions explicit. For prediction slides keep the answer for the reveal. Avoid four consecutive high-density pages. Plan `visual_strategy` including main visuals, media rights and any vector fallback in Gate 1.

```powershell
& $py scripts\validate.py outline "$d\02_outline.json" --sources-dir "$d\01_sources"
& $py scripts\approvals.py show-1 $d
```

**GATE 1 — MANDATORY PAUSE** — Present the archived outline page by page, all claim and source differences, template duties, pilot policy, density, omissions and reasons. Save the snapshot ID, end your turn immediately and **WAIT for explicit user approval**.
On the next turn use `scripts/approvals.py approve-1 $d --snapshot <id> --reply <verbatim>` with the actual user response. Only signed projects use `--event` instead per `references/trusted-events.md`. Check the decision even on exit 0. Never turn a question or change request into consent. Require the receipt and derived `approved_by_user`. Revisions or changed content require a fresh presentation. Never author an approval or use test overrides.

## Stage 3 — Spec, pilots and second decision

Inherit the outline schema_version in `03_spec.json` using `contracts/v1.3/spec.schema.json` for V6. Use `scripts/review_packet.py $d --select-pilot --json` and follow `next_step` per `references/template-comparison.md`. The Art Director selects 2–3 representative `pilot_slides`, semantic colors and installed fonts. The Coordinator locks `03_spec.json` with canvas, theme, approved text, sources, roles, media, layout decisions and speaker notes. For motion set `default_transition`, `default_animation`, `animation_stagger` and per-slide `group_animations`.

```powershell
& $py scripts\validate.py spec "$d\03_spec.json" --outline "$d\02_outline.json" --check-templates
```

- Import before drafting if needed. Only extract assets to 04_slides after Gate 1. For approved template imports from `templates/_inbox/`, follow `references/workflow-commands.md`. Use `template_onboard.py search` with `--image-hash`, then `template_onboard.py extract-element` with `--copy-assets-to` and `--asset-href-prefix` or `--embed-images`. Check `elements_index.json`, `el_<hash12>.svg`, `img_<hash12>`, actual `data-template-ref` placement and old labels. Scope `--asset-root` to the template for original checks. Only maintainers run `template_onboard.py refresh-brand` for font diagnostics using `brand.json`. Check imported `small_font_warnings` separately.
- For 1.3 plan named `image_slots` and visible crops. Use `--role coordinator` on spec updates. Serialize `fetch_media.py` for `local_asset` and `web_photo` per `references/fetch-slots.md`. Follow `references/generate-slots.md` for `generate_assets.py` and `ai_generate`. Check credits, watermarks and fallback. Revalidate after updates.
- Measure approved copy, media and installed fonts per `references/template-measurement.md` for calibrated originals. Use `scripts/layout_decision.py $d --slide 2 --handoff --json` for the chosen original page per `references/layout-decision.md`. Resolve overflow first.
- Follow `references/author-ready.md` for assigned pages, enabling design cards for complex types. Author only the pilots using `references/svg-authoring-guide.md`. Validate the SVGs with the spec before each build. Use `--no-motion` only for debugging.
- During V6 revisions, run `scripts/preview.py $d` for changed pilots or add `--slides 4,7-9` for specific authorized pages. For repeated WPS edits add `--renderer wps --session`, send `next` after edits and `quit` before review. Use `--refresh` after host, font or converter updates. Inspect the returned original-numbered PNGs. Always rebuild and render the complete pilot or final set below for review.

```powershell
& $py scripts\validate.py svg "$d\04_slides" --spec "$d\03_spec.json"
& $py scripts\build_pptx.py $d --pilot --json
& $py scripts\render_qa.py "$d\06_output\pilot.pptx" --out-dir "$d\05_qa" --renderer auto --json
& $py scripts\validate.py qa $d --for-review --json
```

**Pre-Gate Critic Pass** — Bind a fresh read-only Independent Critic via `scripts/review_packet.py $d --author <author> --critic <critic> --coordinator <coordinator> --isolation fresh_read_only --can-view --viewer-brief --json` with actual session IDs after confirming viewing capability. Send only the viewer and classification instructions. Forward viewer.page_facts unchanged. Keep `coordinator.packet_path` for scoring. See `references/critic-dispatch.md` for signed and legacy routes. Prefer --observe-session with --host and --inspect for local records. Label file fallback --observe-file <file> --provenance transcribed --inspect. Check every returned page and require `ready`. Use `--observations` for prior findings. Collect --compare-session or a labeled --compare-file when required. Copy `event_id` to `observation_id` and packet fields per `references/workflow-commands.md`. Follow the five red lines and eight checks in `references/failure-modes-checklist.md`. Inspect real PNGs, check original page numbers and anchor coverage. Without an independent viewer keep review pending.
The Coordinator separately checks `05_qa/qa_report.json`, `static_warnings`, `contact_sheet.png` and the required `pages/` PNGs. Record findings with `--record-review` using the current render ID and review file per `references/issue-history.md`. The frozen checklist's legacy writing examples do not apply to registered renders.
Inspect every pilot and map all remaining anchors to the spec. Complete internal review, fix blockers and repeat validation, build, rendering and independent inspection after changes. Only then run `scripts/approvals.py show-2 $d`.

**GATE 2 — MANDATORY PAUSE** — Present the returned archived contact sheet and every pilot PNG with original slide numbers, required comparisons and every deferred duty/page pair in `pilot_coverage` when present. Save the snapshot ID, end your turn immediately and **WAIT for explicit user approval**.
On the next turn use `scripts/approvals.py approve-2 $d --snapshot <id> --reply <verbatim>` with the same version rules as Gate 1. Require the matching decision and derived `pilot_approved_by_user`. Changes to pilot inputs or shared styling require fresh pilots and another decision.

## Stage 4 — Author and assemble

Slide Authors work serially or on disjoint remaining pages. Use the approved spec and ready handoffs. Validate each page. The Coordinator reruns the Stage 3 SVG check on the full set and assembles `06_output/deck.pptx`.

```powershell
& $py scripts\build_pptx.py $d --json
```

## Stage 5 — Render, review and sign off

```powershell
& $py scripts\render_qa.py $d --renderer auto --json
```

**Pre-Gate Critic Pass** — Repeat the Stage 3 procedure with a fresh read-only Independent Critic on this full render. Both reviewers inspect every PNG. Verify visible contributions and actual playback where required per `references/fulfillment.md`. Verify all anchors on screen. Keep unresolved red lines at `needs_fix`. Repair content, then structure, then decoration. After at most two automatic repair rounds with fresh reviews, withhold delivery for any remaining blockers.
Only the Coordinator requests `passed` with `--record-review` on a reviewed final. Repeat strict outline, spec and SVG validation, then run the following checks with `p0_count` zero. `--allow-pending` is for intermediate diagnostics only.

```powershell
& $py scripts\validate.py qa $d --json
& $py scripts\recover_delivery.py $d --json
```

Deliver only the verified current package when recovery reports `deliver`. Give the editable PPTX first, project location next, then evidence gaps and requested materials. Keep the project. Never automatically call scripts/clean.py. Skip nested slugs. Explicit --apply invalidates QA.
