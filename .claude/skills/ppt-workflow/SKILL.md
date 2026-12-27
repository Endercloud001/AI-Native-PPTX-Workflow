---
name: ppt-workflow
description: >-
  Create, revise or render editable PowerPoint decks on Windows from a topic,
  local documents, URLs or a reference PPTX. Use this five-stage workflow
  for deck production in this repository. Skip text extraction, summaries,
  standalone reports and development or testing of the workflow itself.
---

# Native editable PowerPoint

Run in order from the repository root. In PowerShell set `$py = ".\.venv\Scripts\python.exe"` and `$d = "decks\<slug>"` with the target slug. Run each command separately and stop on any error. Use `--help` after the script and any subcommand. Write JSON and SVG as UTF-8.
- **Single-Deck Isolation** — work inside `$d`. Never inspect or copy anything from `decks/<other>/`. Treat designated template sources as read-only.
- **Gate-Pause Discipline** — at either gate end your turn immediately after presenting. No polling, timers or background work across the pause. Only a later explicit user decision can advance that snapshot.
- **Coordinator** alone handles user contact, shared files, `--update-spec`, builds, renders and review records. Roles, serial fallback and isolated review follow `references/orca-parallel-guide.md`.
- **Resume** with `scripts/recover_delivery.py $d --json`. Follow `next_step` and `blockers`. For historical tools use `scripts/history.py 1.2` with the actual version and `references/history-v6.md`. Select 1.3 explicitly per `references/candidate-v6.md`. Preserve the original version and evidence.

## Stage 1 — Research and optional template selection

The Researcher follows `references/source-research-contract.md`. For local files pass the whole `00_raw/` directory so quoted filenames survive. For URLs or research notes see `ingest.py --help`.

```powershell
& $py scripts\ingest.py "decks\<slug>\00_raw" --deck "decks\<slug>"
```

Verify `01_sources/manifest.json`. Supplement a single document unless restricted to that source. Record 5–10 indispensable anchors, locators, units, conditions and terminology in `01_sources/KEY_FACTS_ANCHOR.md`.
With no template, continue to the outline. For a designated template use `references/template-preselection.md` before drafting. Identify the original pages, intended roles, limits and any unmet requirements.

## Stage 2 — Outline and first decision

Write `02_outline.json` against the matching outline schema. Map anchors to slides and real `source_refs`. Keep titles, claims, required visible conditions, units and omissions explicit. For prediction slides keep the answer for the reveal. Avoid four consecutive high-density pages. Plan `visual_strategy` and obtain explicit agreement to vector-only work.

```powershell
& $py scripts\validate.py outline "$d\02_outline.json" --sources-dir "$d\01_sources"
& $py scripts\approvals.py show-1 $d
```

**GATE 1 — MANDATORY PAUSE** — Present the archived outline page by page, all claim and source differences, template duties, density, omissions and reasons. Save the snapshot ID, end your turn immediately and **WAIT for explicit user approval**.
On the next turn use `scripts/approvals.py approve-1 $d --snapshot <id> --event <event>` for 1.3 per `references/trusted-events.md`. For 1.1/1.2 use `--reply` with the exact reply instead. Require the receipt and derived `approved_by_user`. Revisions or changed content require a fresh presentation. Never author an approval or use test overrides.

## Stage 3 — Spec, pilots and second decision

The Art Director selects 2–3 representative `pilot_slides`, semantic colors and installed fonts. The Coordinator locks `03_spec.json` with canvas, theme, approved text, sources, roles, media, layout decisions and speaker notes. For motion set `default_transition`, `default_animation`, `animation_stagger` and per-slide `group_animations`.

```powershell
& $py scripts\validate.py spec "$d\03_spec.json" --outline "$d\02_outline.json" --check-templates
```

- For approved template imports from `templates/_inbox/`, follow `references/workflow-commands.md`. Use `template_onboard.py search` with `--image-hash`, then `template_onboard.py extract-element` with `--copy-assets-to` and `--asset-href-prefix` or `--embed-images`. Check `elements_index.json`, `el_<hash12>.svg`, `img_<hash12>`, actual `data-template-ref` placement and old labels. Scope `--asset-root` to the template for original checks. Only maintainers run `template_onboard.py refresh-brand` for font diagnostics using `brand.json`. Check imported `small_font_warnings` separately.
- Serialize `fetch_media.py` for `local_asset` and `web_photo` per `references/fetch-slots.md`. Follow `references/generate-slots.md` for `generate_assets.py` and `ai_generate`. Check credits, watermarks and fallback. Revalidate after updates.
- Measure the approved text and fonts. Use `scripts/layout_decision.py $d --slide 2 --handoff --json` for the chosen original page per `references/layout-decision.md`. Resolve overflow first.
- Author only the pilots using `references/svg-authoring-guide.md`. Validate the SVGs with the spec before each build. Use `--no-motion` only for debugging.

```powershell
& $py scripts\validate.py svg "$d\04_slides" --spec "$d\03_spec.json"
& $py scripts\build_pptx.py $d --pilot --json
& $py scripts\render_qa.py "$d\06_output\pilot.pptx" --out-dir "$d\05_qa" --renderer auto --json
& $py scripts\validate.py qa $d --for-review --json
```

**Pre-Gate Critic Pass** — Bind a fresh read-only Independent Critic via `scripts/review_packet.py $d --author <author> --critic <critic> --coordinator <coordinator> --isolation fresh_read_only --json` per `references/workflow-commands.md`. Follow the five red lines and eight checks in `references/failure-modes-checklist.md`. Inspect real PNGs, check original page numbers and anchor coverage. Without an independent viewer keep review pending.
The Coordinator separately checks `05_qa/qa_report.json`, `static_warnings`, `contact_sheet.png` and the required `pages/` PNGs. Record findings with `--record-review` using the current render ID and review file per `references/issue-history.md`. The frozen checklist's legacy writing examples do not apply to registered renders.
Inspect every pilot and map all remaining anchors to the spec. Complete internal review, fix blockers and repeat validation, build, rendering and independent inspection after changes. Only then run `scripts/approvals.py show-2 $d`.

**GATE 2 — MANDATORY PAUSE** — Present the returned archived contact sheet and every pilot PNG with original slide numbers and any required comparisons. Save the snapshot ID, end your turn immediately and **WAIT for explicit user approval**.
On the next turn use `scripts/approvals.py approve-2 $d --snapshot <id> --event <event>` with the same version rules as Gate 1. Require the matching decision and derived `pilot_approved_by_user`. Changes to pilot inputs or shared styling require fresh pilots and another decision.

## Stage 4 — Author and assemble

Slide Authors work serially or on disjoint remaining pages. Use the approved spec and ready handoffs. Validate each page. The Coordinator reruns the Stage 3 SVG check on the full set and assembles `06_output/deck.pptx`.

```powershell
& $py scripts\build_pptx.py $d --json
```

## Stage 5 — Render, review and sign off

```powershell
& $py scripts\render_qa.py $d --renderer auto --json
```

**Pre-Gate Critic Pass** — Repeat the Stage 3 procedure with a fresh read-only Independent Critic on this full render. Inspect every PNG for up to 12 pages, otherwise every flagged, dense, sparse, media, template and anchor page. Verify all anchors on screen. Keep unresolved red lines at `needs_fix`. Repair content, then structure, then decoration. After at most two automatic repair rounds with fresh reviews, withhold delivery for any remaining blockers.
Only the Coordinator requests `passed` with `--record-review` on a reviewed final. Run the following checks with `p0_count` zero. `--allow-pending` is for intermediate diagnostics only.

```powershell
& $py scripts\validate.py qa $d --json
& $py scripts\recover_delivery.py $d --json
```

Deliver only the verified current package when recovery reports `deliver`. After delivery preview `scripts/clean.py --deck "<slug>"` before any `--apply`.

1.3 试点看 [签名事件](references/trusted-events.md)、[作者分派与可选设计卡](references/author-ready.md) 和 [独审派发](references/critic-dispatch.md)。
