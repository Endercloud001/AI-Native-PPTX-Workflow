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

Run in order from the repository root. In PowerShell set `$py = ".\.venv\Scripts\python.exe"` and `$d = "decks\<slug>"` with the target slug. For JSON commands use `scripts/run_logged.py` with a fresh deck log directory. Check exit code and business status before dependent writes. Stop on the first failure. See references/workflow-commands.md. Use `--help` after the script and any subcommand. Write JSON and SVG as UTF-8.
- **Single-Deck Isolation** — work inside `$d`. Never inspect or copy anything from `decks/<other>/`. Treat designated template sources as read-only.
- **Gate-Pause Discipline** — at either gate end your turn immediately after presenting. No polling, timers or background work across the pause. Only a later explicit user decision can advance that snapshot.
- **Coordinator** alone handles user contact, shared files, `--update-spec`, builds, renders and review records. Roles, serial fallback and isolated review follow `references/orca-parallel-guide.md`.
- **Resume** with `scripts/recover_delivery.py $d --json`. Follow next_step, blockers and recovery_guide. Before revisions, inventory the project with scripts/project_artifacts.py inventory $d --purpose revision --json. Protect manual edits and reuse all unchanged inputs. For historical tools use `scripts/history.py 1.2` with the actual version and `references/history-v6.md`. New decks use V6 (1.3) and local records per `references/candidate-v6.md`. Preserve existing versions and evidence policies.

- **Revision** — For cross-session 1.3 changes archive every verbatim request in `revision_NN/revision_directives.json` via `scripts/revision_directives.py` per `references/critic-dispatch.md`. Check count and last item against the original. Surface conflicts at Gate 1.

## Stage 1 — Research and optional template selection

The Researcher follows `references/source-research-contract.md`. For local files pass the whole `00_raw/` directory so quoted filenames survive. For URLs or research notes see `ingest.py --help`.

```powershell
& $py scripts\ingest.py "decks\<slug>\00_raw" --deck "decks\<slug>"
```

Verify `01_sources/manifest.json`. Supplement a single document unless restricted to that source. Record all indispensable anchors (5–10 is an example), locators, units, conditions and terminology in `01_sources/KEY_FACTS_ANCHOR.md`.
With no template, continue directly. For designated templates, inspect the page overview first, expand only selected elements and follow `references/template-preselection.md` before drafting. For missing geometry review a `template_onboard.py auto-calibrate` draft inside the deck, calibrate, preselect across sources and bind visible page duties per `references/duties-gate1.md`. Check directory_compatibility and record unmet requirements.

## Stage 2 — Outline and first decision

For a new deck author `01_sources/draft.json` against `contracts/v1.3/outline.schema.json`, omitting version and approval fields. Run the following command once. On revision edit the existing outline, preserving its policy.

```powershell
& $py scripts\contract_versions.py init $d --outline "$d\01_sources\draft.json"
```

Map anchors to slides and real `source_refs`. Separate category_tags from visible_conditions. Preserve numbers, units and omissions. Use condition_scope only for shared limits. For prediction slides keep the answer for the reveal. Avoid four consecutive high-density pages. Plan `visual_strategy` including media rights, `icon_count`, vector fallback and `discarded_layouts` reasons for unused originals. Explain ZERO_MEDIA_WARNING.
Before show-1 check `references/typography-pairing.md`. Preserve risky font requests verbatim in principles or pass `--font-request`.

```powershell
& $py scripts\validate.py outline "$d\02_outline.json" --sources-dir "$d\01_sources"
& $py scripts\approvals.py show-1 $d
```

**GATE 1 — MANDATORY PAUSE** — Present the archived outline page by page, all claim and source differences, template duties, pilot policy, density, omissions, reasons and any `font_risk.sample` with alternatives. Save the snapshot ID, end your turn immediately and **WAIT for explicit user approval**.
On the next turn use `scripts/approvals.py approve-1 $d --snapshot <id> --reply <verbatim>` with the actual user response. Unmarked historical 1.3 and explicitly signed projects require `--event` instead per `references/trusted-events.md`. Check the decision even on exit 0. For `clarify` follow guidance, separate supplements from approval and re-present changes. Font risk requires the specific confirmation. Require the receipt and derived `approved_by_user`. Revisions or changed content require a fresh presentation. Never author an approval or use test overrides.

## Stage 3 — Spec, pilots and second decision

Inherit the outline schema_version in `03_spec.json` using `contracts/v1.3/spec.schema.json` for V6. Use `scripts/review_packet.py $d --select-pilot --json` and follow `next_step` per `references/template-comparison.md`. The Art Director selects 2–3 representative `pilot_slides`, semantic colors and installed fonts. The Coordinator locks `03_spec.json` with canvas, theme, approved text, sources, roles, media, layout decisions and speaker notes. Keep production instructions in optional 1.3 `author_notes` only. Check `theme.fonts` CJK/Latin slots, mono, faux bold and card conflicts. Review `layout_archetype` repetition across pages.
Set `default_transition`, `default_animation`, `animation_stagger`. Per slide choose `group_animations` or 1.3 `choreography` per `references/motion-audit.md`. Bind unique top-level IDs, keep the question in `stage_0_visible`, group image and caption in one beat and reveal answers separately.

```powershell
& $py scripts\validate.py spec "$d\03_spec.json" --outline "$d\02_outline.json" --check-templates
```

- Import before drafting if needed. Only extract assets to 04_slides after Gate 1. For approved template imports from `templates/_inbox/`, follow `references/workflow-commands.md`. Use `template_onboard.py search` with `--image-hash`, then `template_onboard.py extract-element` with `--copy-assets-to` and `--asset-href-prefix` or `--embed-images`. Check `elements_index.json`, `el_<hash12>.svg`, `img_<hash12>`, actual `data-template-ref` placement and old labels. Scope `--asset-root` to the template for original checks. Only maintainers run `template_onboard.py refresh-brand` for font diagnostics using `brand.json`. Check imported `small_font_warnings` separately.
- For 1.3 plan named `image_slots` and visible crops. Use `--role coordinator` on spec updates. Serialize `fetch_media.py` for `local_asset` and `web_photo` per `references/fetch-slots.md`. Follow `references/generate-slots.md` for `generate_assets.py` and `ai_generate`. Check credits, watermarks and fallback. Revalidate after updates.
- Measure approved copy, media and installed fonts per `references/template-measurement.md` for calibrated originals. Use `scripts/layout_decision.py $d --slide 2 --handoff --json` for the chosen original page per `references/layout-decision.md`. Resolve overflow first.
- For diagrams follow `references/diagram-patterns.md`. Use `icon_catalog.py search` then `icon_catalog.py embed`. Check duplicate icons, repeated vectors and shells across the SVG directory. Reserve `data-brand-mark="true"` for brand elements.
- Follow `references/author-ready.md` for assigned pages, enabling design cards for complex types. Author only the pilots using `references/svg-authoring-guide.md`. Validate the SVGs with the spec before each build. Use `--no-motion` only for debugging.
- During V6 revisions, run `scripts/preview.py $d` for changed pilots or add `--slides 4,7-9` for specific authorized pages. For repeated WPS edits add `--renderer wps --session`, send `next` after edits and `quit` before review. Use `--refresh` after host, font or converter updates. Inspect the returned original-numbered PNGs. Always rebuild and render the complete pilot or final set below for review.

If any selected pilot uses `choreography`, replace `--renderer auto` with `--renderer wps --capture-steps` below. Other 1.3 decks may opt in. Keep 1.1–1.2 static.

```powershell
& $py scripts\validate.py svg "$d\04_slides" --spec "$d\03_spec.json"
& $py scripts\build_pptx.py $d --pilot --json
& $py scripts\render_qa.py "$d\06_output\pilot.pptx" --out-dir "$d\05_qa" --renderer auto --json
& $py scripts\validate.py qa $d --for-review --json
```

**Pre-Gate Critic Pass** — Bind a fresh read-only Independent Critic via `scripts/review_packet.py $d --author <author> --critic <critic> --coordinator <coordinator> --isolation fresh_read_only --can-view --viewer-brief --json` with actual session IDs after confirming viewing capability. Send only the viewer and classification instructions. Forward viewer.page_facts unchanged. Keep `coordinator.packet_path` for scoring. See `references/critic-dispatch.md` for signed and legacy routes. Prefer --observe-session with --host and --inspect for host_extracted records. Mark transcripts unverified. Label file fallback --observe-file <file> --provenance transcribed --inspect. Check every returned page and require `ready`. Use `--observations` for prior findings. Collect --compare-session or a labeled --compare-file when required. Copy `event_id` to `observation_id` and packet fields per `references/workflow-commands.md`. Follow the five red lines and eight checks in `references/failure-modes-checklist.md`. Inspect real PNGs, check original page numbers and anchor coverage. Without an independent viewer keep review pending.
Both reviewers apply `references/design-review-checklist.md` (FM-09–12) on new packets. Inspect `allsteps.png` when present, including frame zero and each reveal.
The Coordinator checks `static_warnings` and resolves `contact_sheet.png`, every `pages/` PNG and playback from `05_qa/qa_report.json` relative to 05_qa. New 1.3 renders use `05_qa/<render_id>/`. Follow recorded paths for older batches. Record findings with `--record-review` using the current render ID and review file per `references/issue-history.md`. The frozen checklist's legacy writing examples do not apply to registered renders.
Inspect every pilot and map all remaining anchors to the spec. Complete internal review, fix blockers and repeat validation, build, rendering and independent inspection after changes. Only then run `scripts/approvals.py show-2 $d`.

**GATE 2 — MANDATORY PAUSE** — Present the returned archived contact sheet and every pilot PNG with original slide numbers, archived `allsteps` and `steps` when present, required comparisons and every deferred duty/page pair in `pilot_coverage` when present. Save the snapshot ID, end your turn immediately and **WAIT for explicit user approval**.
On the next turn use `scripts/approvals.py approve-2 $d --snapshot <id> --reply <verbatim>` with the same version rules as Gate 1. Require the matching decision and derived `pilot_approved_by_user`. Changed pilot inputs or shared dependencies require fresh pilots and approval. For non-pilot reselection recheck the receipt before reusing it.

## Stage 4 — Author and assemble

Slide Authors work serially or on disjoint remaining pages. Use the approved spec and ready handoffs. Validate each page. The Coordinator reruns the Stage 3 SVG check on the full set and assembles `06_output/deck.pptx`.

```powershell
& $py scripts\build_pptx.py $d --json
```

## Stage 5 — Render, review and sign off

Recheck the full spec. For any `choreography` use `--renderer wps --capture-steps` in place of `--renderer auto` even if the pilots were static.

```powershell
& $py scripts\render_qa.py $d --renderer auto --json
```

**Pre-Gate Critic Pass** — Repeat the Stage 3 procedure with a fresh read-only Independent Critic on this full render. Both reviewers inspect every PNG. Verify visible contributions and actual playback where required per `references/fulfillment.md`. Verify all anchors on screen. Keep unresolved red lines at `needs_fix`. Repair content, then structure, then decoration. After at most two automatic repair rounds with fresh reviews, withhold delivery for any remaining blockers.
For revisions verify each applicable directive against this final render or record an explicit user waiver. Only the Coordinator requests `passed` with `--record-review` on a reviewed final. Repeat strict outline, spec and SVG validation, then run the following checks with `p0_count` zero. `--allow-pending` is for intermediate diagnostics only.

```powershell
& $py scripts\validate.py qa $d --json
& $py scripts\recover_delivery.py $d --json
```

Deliver only the verified current package when recovery reports `deliver`. Give the editable PPTX first, project location next, then evidence gaps and requested materials. Keep the project. Never automatically call scripts/clean.py. Skip nested slugs. Explicit --apply invalidates QA.
