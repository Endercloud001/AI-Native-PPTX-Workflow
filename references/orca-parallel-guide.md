# One Harness, one Coordinator and four Subagent roles

Run all five stages in one Harness by default. The Coordinator owns the active
`decks/<slug>/` and dispatches bounded tasks to Researcher, Art Director, Independent
Critic and Slide Author Subagents. Use only the target deck, the selected templates and
the repository's workflow files. Never inspect sibling decks.

## Ownership and handoffs

| Role | Inputs | Exclusive writes and return value |
| --- | --- | --- |
| **Coordinator** (main session) | User brief, role outputs and approval replies | Sole user contact and sole writer of `02_outline.json` and `03_spec.json`, including approval flags. Alone runs `build_pptx.py` and `render_qa.py`, including `--record-review`. Owns `05_qa/` and `06_output/`. |
| **Researcher** (Stage 1) | Brief, local `00_raw/`, approved source scope | Runs `ingest.py` and writes `01_sources/KEY_FACTS_ANCHOR.md`. Returns source IDs, 5–10 essential findings, terminology and evidence gaps. |
| **Art Director** (Stage 3) | Approved outline, anchors, template, Coordinator's spec | Stages assets and authors only the 2–3 representative `pilot_slides` SVGs (one for a one-slide deck). Returns semantic colors, font stack, template fragments, media records and pilot validation results. |
| **Independent Critic** (before Gate 2 and at Stage 5) | Only the viewer brief and its authorized attachments | **Read-only**. Reports findings to the Coordinator by message. Never edits files or runs build, render or review write-back. |
| **Slide Authors** (Stage 4) | Locked spec, approved pilots, assets, assigned page ranges | Each writes only its assigned `04_slides/slide_NN.svg` files. Returns changed files and validation output. |

### Stages 1–2 · Ground the outline

For local inputs the Researcher passes the **directory** to avoid PowerShell splitting quoted filenames.
Where in scope, verify primary literature and locate authentic product screenshots.
Follow `references/source-research-contract.md` for URL registration and the anchor sheet.

```powershell
.\.venv\Scripts\python.exe scripts\ingest.py "decks\<slug>\00_raw" --deck "decks\<slug>"
```

The Coordinator preselects any designated templates, maps anchors, initializes the
[new outline](candidate-v6.md), validates it and presents Gate 1.
End the turn and wait for explicit human approval. Only the approval command sets the flag.
At both human gates, finish worker tasks before pausing. No polling or timers.

### Stage 3 · Build the pilot

1. The Art Director proposes semantic color assignments (e.g. red always means risk),
   Windows fonts and representative pages. The Coordinator records these in `theme.palette`,
   `theme.fonts` and `pilot_slides`, includes the planned facts in `blocks[].content` and
   validates the spec against the approved outline.
2. For a template, search and extract actual fragments. Preserve `data-template-ref` and
   return the prefixed markup along with its deck-local asset paths. For screenshots or
   custom illustrations, the Art Director stages the media and returns the JSON report.
   ```powershell
   .\.venv\Scripts\python.exe scripts\template_onboard.py search --template <name> --kind background --json
   .\.venv\Scripts\python.exe scripts\template_onboard.py extract-element "templates\<name>\elements\el_<hash12>.svg" --prefix s03 --copy-assets-to "decks\<slug>\04_slides\assets" --asset-href-prefix assets --json
   .\.venv\Scripts\python.exe scripts\fetch_media.py "decks\<slug>" --slide 3 --slot-id main --local "<image-path>" --credit "<credit>" --json
   ```
3. Serialize asset imports. In V6, stage proposals before publishing them to the
   media manifest. Only the Coordinator may use `--update-spec --role coordinator` with `fetch_media.py`
   or `generate_assets.py`. The Coordinator applies staged paths, attribution and modes
   (`local_asset` for local files by default), checks for stale credits and revalidates
   the spec. Release the assets to authors as read-only.
4. The Art Director authors pilot SVGs per `references/svg-authoring-guide.md` and checks
   each with `validate.py svg`. The Coordinator builds and renders the pilot explicitly.
   Passing the deck directory to the renderer selects the full `deck.pptx`.
   For any `choreography` in the current batch replace `--renderer auto` with
   `--renderer wps --capture-steps`. Recheck this choice on the full deck.
   ```powershell
   .\.venv\Scripts\python.exe scripts\build_pptx.py "decks\<slug>" --pilot --json
   .\.venv\Scripts\python.exe scripts\render_qa.py "decks\<slug>\06_output\pilot.pptx" --out-dir "decks\<slug>\05_qa" --renderer auto --json
   ```

### Pre-Gate Critic Pass · Before Gate 2 and again at Stage 5

Start a fresh, read-only context for **each pass**. Disable history inheritance.
Share no draft discussion, author rationale, prior scores or chat transcript.
For a recheck give the original issue ID, location, observation digest and affected pages.
For 1.3 send only the `viewer` section and the files it identifies, following
[the dispatch contract](critic-dispatch.md). The first pass uses the specification
digest and per-page anchors. The Coordinator checks the full spec separately.
For both pilot and final 1.3 packets, inspect the attached [design checklist](design-review-checklist.md) and any `allsteps` contact sheet alongside all original-numbered pages. Resolve QA report paths relative to `05_qa/` and viewer paths per the dispatch contract. New 1.3 exports live under `05_qa/<render_id>/`.
For 1.1 and 1.2 include `03_spec.json` with the following inputs.

> Read `01_sources/KEY_FACTS_ANCHOR.md`, the supplied specification evidence,
> `references/failure-modes-checklist.md` and the current rendered PNGs
> (contact sheet and every supplied page). Apply all five red lines.
> Return the reviewed pages, each check's result, anchor-to-page coverage and any
> defects by slide, with visible evidence and a specific fix. Flag unreadable evidence.
> Reply only to the Coordinator. Do not open other files or write anything.

- **Pilot** — PNG positions follow the sorted unique `pilot_slides`. For `[1, 7, 9]`,
  `slide_02.png` represents slide 7. Check the pilot claims on screen. The Coordinator
  verifies all remaining anchors in the spec and completes one internal correction round before
  Gate 2. If issues exist, return them to the owner, revalidate, rebuild and re-render,
  then obtain a fresh review. A clean first pass requires no cosmetic changes.
  Resolve red lines before showing the latest pilot PNGs to the user. End the turn,
  wait for explicit approval, then verify the flag derived from the receipt.
- **Final** — Review the actual full-deck PNGs and require visible coverage of every
  anchor. The Coordinator separately checks `static_warnings` and performs visual QA.
  Only the Coordinator records valid FM issues and summarizes semantic findings via
  `render_qa.py --record-review`. Use `--status needs_fix` while any red line remains.
  Repeat inspection on new renders. After at most two automated repair rounds, report
  unresolved issues instead of marking a defective deck passed. Delivery requires
  `validate.py qa` to pass with `status == "passed"` and `p0_count == 0`. Verify applicable revision directives or explicit waivers and require `recover_delivery.py` to return `deliver`.

#### Bind the independent review to the current export

Use [dispatch](critic-dispatch.md) for the exact local, signed or legacy command.
Repeat `--author` for each creator. Keep the full packet, original template paths
and prior scores outside the first-pass Critic context.
A new packet invalidates the earlier assignment. Use `--isolation same_context`
for a non-independent check. It cannot close review. These records document the
Coordinator's assignment and file integrity. The host must actually isolate the
session and ensure the assigned person or model opened the images.

After viewing the contact sheet, static warnings and each required original page,
save a project-local JSON file with the packet fields unchanged. Add these fields.

- `role` must be `coordinator`. Record `reviewed_at` and `rechecked_at` as
  timezone-aware ISO timestamps. Set `checked_contact_sheet` and `checked_warnings`
  to true only after checking them. List original page numbers in `inspected_pages`.
- For each rendered original page add `pages[]` with `slide_number`, `issues`
  (issue IDs), `anchors` and `red_lines`. Under `red_lines` use `subject`, `color`,
  `axes`, `cards`, `template_and_claims`. Each needs `result` (`clear`, `issue`,
  or `not_applicable`) and specific visual `evidence`. Always inspect the last item.
  For each issue give `location` and `fix`, and append a matching entry to
  `dispositions`. Use empty arrays for no issues.
- Each anchor needs `claim_id`, `block_id`, `location`, `evidence`, and `visible`.
  For claims outside the pilot use `planned_anchors` with `slide_number`, both IDs
  and the exact spec evidence. The final render must cover every anchor on screen.

Submit with `scripts/render_qa.py <deck> --record-review --render-id <id> --review-file <deck>/review.json --json`.
The review file must be inside the project. Never combine a submission with a render.
Open red lines keep the report at `needs_fix`, even when the P0 count is zero.

### Stage 4 · Parallel slide production after both approvals

The Coordinator partitions the remaining pages into disjoint ranges, excluding pilots.
For pilots 1 and 6, assign 2–5 to A and 7–10 to B. Send each author the exact deck
path, range, locked spec, approved pilot SVGs, extracted fragments and authoring guide.
Each inherits the pilot's spacing, colors, fonts and the spec's per-slide motion.
Report missing assets or spec conflicts to the Coordinator. Validate each owned file.

```powershell
.\.venv\Scripts\python.exe scripts\validate.py svg "decks\<slug>\04_slides\slide_03.svg" --spec "decks\<slug>\03_spec.json"
```

The Coordinator checks ownership and full page coverage, validates the complete SVG
directory, then assembles and renders once. Run the final Critic pass above before delivery.

## Harness capability map and fallback

Use the available mechanism in the active installation. Check for isolated contexts,
read-only access and image viewing before assigning the Critic.

| Harness | Role dispatch | Parallel authoring |
| --- | --- | --- |
| Codex | Subagents | One author per disjoint range |
| Antigravity | `invoke_subagent` | `/swarm` after Gate 2 |
| DeepSeek Harness | Subagents | Assign ranges when concurrency is available |
| Claude Code | `Agent` | Separate author tasks with explicit file ownership |

**No Subagents** — Run Researcher, Coordinator, Art Director and author tasks sequentially,
retaining the same files and gates. Open a clean read-only session for each Critic pass
with the viewer brief and permitted attachments. Without isolation, keep the review pending.
Same-context checks cannot close review. If the session cannot view
PNGs, obtain visual review in an image-capable session before proceeding. Never substitute
an exit code for image inspection or either human approval.

## Optional appendix · Orca worktrees and cross-Harness handoff

- Orca's `orca.yaml` shares `.venv`, `templates` and `.cache`. Decks are ignored by Git.
  In separate worktrees, stage a snapshot of the approved target deck's required inputs
  at the same relative path. Return only assigned SVGs and validation output. A branch
  alone will not transfer ignored deck files.
- To switch Harnesses, finish pending writes and transfer the target deck at a stage
  boundary. For example, use a research session through Gate 1 and an image-capable
  session for Stages 3–5. Transfer Coordinator ownership once, verify the approval flags
  and revalidate the inputs. Keep the Critic's packet boundary across the handoff.
