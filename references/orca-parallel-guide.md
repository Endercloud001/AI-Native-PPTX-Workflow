# Orca Parallel Worktrees, Antigravity `/swarm` & Cross-Harness Handoff Guide

Load this reference when splitting Stage 4 slide authoring across multiple Orca worktrees, coordinating parallel chapter workers with Antigravity `/swarm`, or handing off between different Coding Harnesses (Codex, Antigravity, DeepSeek Harness).

## 1. Shared Paths (`orca.yaml`)

The repository root `orca.yaml` shares three paths across Orca Git worktrees so parallel workers never reinstall dependencies or copy templates:

```yaml
worktreeSharedPaths:
  - .venv
  - templates
  - .cache
```

## 2. Cross-Harness Handoff (Zero State Drift)

Disk files inside `decks/<slug>/` are the single source of truth. Any Harness can pick up at any stage boundary:

- **Cost-optimized split**:
  1. Run **Stages 1–2** (`ingest.py` -> `02_outline.json` -> `validate.py outline` -> Gate 1 `approved_by_user: true`) in a text-focused Harness such as DeepSeek Harness.
  2. Hand off `decks/<slug>/` to a multimodal Harness (Antigravity or Codex) for **Stages 3–5** (pilot visual lock, full SVG authoring, real-host `render_qa.py` visual inspection, and `validate.py qa`).
- **Single-Harness end-to-end**:
  - Run all 5 stages directly in any multimodal Harness (`skills/ppt-workflow/SKILL.md` is the canonical SSOT; Antigravity auto-discovers `.agents/skills/ppt-workflow/SKILL.md` and `AGENTS.md`).

### 2.1 Heterogeneous Multi-Model Division of Labor (Empirically Validated)

For production decks (`>= 8` slides), pairing models by strength maximizes visual quality while keeping token cost and latency low:

| Stage | Recommended Model Role | Responsibility & Guardrails |
| :--- | :--- | :--- |
| **Stages 1–3** (Research + Media + Spec + Pilot) | Primary high-multimodal / web-capable model (e.g., Gemini Carbon) | Web research grounding (`S02+`), real/AI media curation (`fetch_media.py` / `generate_assets.py`), `02_outline.json`, `03_spec.json`, and pilot SVGs. **Guardrail**: constrain every content slide to `<text> <= 26` to avoid poster-style over-density. |
| **Stage 4** (`/swarm` Chapter Authoring) | Fast coding / SVG model (e.g., DeepSeek) | Parallel authoring of disjoint slide ranges in isolated worktrees/shares. **Coordinator Prep**: pre-extract verified template `<g>` snippets via `template_onboard.py extract-element --copy-assets-to decks\<slug>\04_slides\assets --asset-href-prefix assets` and paste/reference them directly in worker briefs so template reuse (`data-template-ref`) is actually grounded rather than paper-only. |
| **Stage 5** (Independent Visual QA) | Read-only multimodal `@verifier` | Slide-by-slide PNG inspection against `references/failure-modes-checklist.md` (100% slide-by-slide when total slides `<= 12`), recording structured findings via `render_qa.py --record-review` and verifying `validate.py qa`. |

## 3. Parallel Chapter Authoring in Orca Worktrees

Because every slide is an independent file (`decks/<slug>/04_slides/slide_NN.svg`) and all global tokens are frozen in `03_spec.json`:

1. **Coordinator (main worktree)**:
   - Complete Stages 1–3 through Gate 2 (`approved_by_user: true` in `02_outline.json` and `pilot_approved_by_user: true` in `03_spec.json`).
   - Commit `decks/<slug>/02_outline.json`, `03_spec.json`, and approved pilot SVGs so child worktrees branch from a locked spec.
2. **Parallel Chapter Workers (child worktrees)**:
   - Partition remaining slide ranges disjointly (e.g., Worker A owns `slide_03.svg`–`slide_06.svg`, Worker B owns `slide_07.svg`–`slide_10.svg`).
   - Each worker MUST NOT edit `02_outline.json`, `03_spec.json`, or slides outside its assigned range, and MUST validate its own SVGs against the locked spec before finishing:
     ```powershell
     .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides\slide_03.svg --spec decks\<slug>\03_spec.json
     ```
3. **Single-Writer Assembly & Visual QA (main worktree)**:
   - Merge worker branches back into the main worktree (zero file merge conflicts by construction).
   - Run single-writer assembly, real-host rendering, multimodal inspection, structured review write-back, and QA contract validation:
     ```powershell
     .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides --spec decks\<slug>\03_spec.json
     .\.venv\Scripts\python.exe scripts\build_pptx.py decks\<slug> --json
     .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug> --renderer auto --json
     .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug> --record-review --summary "..." --status passed --json
     .\.venv\Scripts\python.exe scripts\validate.py qa decks\<slug> --json
     ```

## 4. Antigravity `/swarm` Parallel Chapter Authoring

For medium-to-large decks (`>= 8` slides) in Antigravity, use `/swarm` after **Gate 2** locks `03_spec.json` to parallelize Stage 4 SVG authoring with an independent verification gate.

### 4.1 Preconditions (Coordinator Only — Never Parallelize Before Gate 2)

Before spawning `/swarm` workers, the **Coordinator** MUST finish Stages 1–3 sequentially on the main worktree:
1. Gate 1 locked: `02_outline.json` has `"approved_by_user": true` and passes `validate.py outline`.
2. Gate 2 locked: `03_spec.json` has `"pilot_approved_by_user": true`, passes `validate.py spec --outline --check-templates`, and pilot PNGs have been explicitly approved by the user.
3. Commit the locked `01_sources/`, `02_outline.json`, `03_spec.json`, and approved pilot SVGs so every worker starts from an identical baseline.

### 4.2 Swarm Roster & Strict Ownership

| Role | Roster Example | Workspace Mode | Owns | Forbidden |
| :--- | :--- | :--- | :--- | :--- |
| **Coordinator** | `coordinator` | Main worktree | Stages 1–3, Gate 1/2 user approval, chapter dispatch, branch merge, single-writer `build_pptx.py`, final delivery | — |
| **Chapter SVG Workers** | `chapter-1`, `chapter-2`, ... | Isolated worktree / `share` | Disjoint slide range (e.g., `slide_03.svg`–`slide_06.svg`), optional `template_onboard.py extract-element` reuse | Editing `02_outline.json`, `03_spec.json`, `06_output/`, `scripts/`, or slides outside assigned range |
| **Independent Verifier** | `verifier` | Read-only (`inherit`) | Static SVG verification (`validate.py svg --spec`), post-merge multimodal visual QA, `render_qa.py --record-review`, `validate.py qa` | Editing any `slide_NN.svg` or code file (reports defects back to the owning chapter worker) |

### 4.3 Execution & Board Handoff Protocol

1. **Dispatch**: Coordinator assigns each chapter worker a disjoint slide range, exact worktree/branch path, `03_spec.json` path, and `references/svg-authoring-guide.md`.
2. **Author & Self-Validate (Chapter Workers in Parallel)**:
   - If reusing user template graphics, embed the Coordinator's pre-extracted `<g>` snippets or extract clean prefixed `<g>` fragments deterministically (stamps `data-template-ref` and copies referenced images):
     ```powershell
     .\.venv\Scripts\python.exe scripts\template_onboard.py extract-element templates\<name>\elements\<file>.svg --prefix s03 --copy-assets-to decks\<slug>\04_slides\assets --asset-href-prefix assets --json
     ```
   - Validate every owned slide SVG against `03_spec.json` (`viewBox` == `spec.canvas`, local `<image>` path confinement, `>= 12px` font size `FM-01`, zero `FM-08` rasterization):
     ```powershell
     .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides\slide_03.svg --spec decks\<slug>\03_spec.json
     ```
   - Commit only owned `slide_NN.svg` files and post `@verifier [done]` with worktree/branch/commit SHA, slide list, and `validate.py svg --spec` output.
3. **Pre-Merge Gate (`@verifier`)**:
   - Verifies file ownership boundaries (zero edits outside assigned slide range) and re-runs `validate.py svg <slide> --spec decks\<slug>\03_spec.json`.
   - Posts `@<chapter-worker> [changes-requested]` on any violation, or `@coordinator [pass]` when clean.
4. **Single-Writer Assembly & Stage 5 Visual QA (Coordinator + `@verifier`)**:
   - Coordinator merges all passed chapter branches into the main worktree and runs single-writer build + real-host rendering:
     ```powershell
     .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides --spec decks\<slug>\03_spec.json
     .\.venv\Scripts\python.exe scripts\build_pptx.py decks\<slug> --json
     .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug> --renderer auto --json
     ```
   - `@verifier` inspects `05_qa/contact_sheet.png` and dense/suspect `05_qa/pages/slide_NN.png` against `references/failure-modes-checklist.md`, then atomically records findings into `05_qa/qa_report.json`:
     ```powershell
     # If defects found (automatically sets status to needs_fix when P0 > 0):
     .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug> --record-review --issue 4:FM-01:"Subtitle overflows card right edge" --summary "Slide 4 needs text trim" --json
     # After targeted fix and clean re-render:
     .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug> --record-review --clear-slide 4 --summary "All slides pass visual QA with zero P0 issues" --status passed --json
     .\.venv\Scripts\python.exe scripts\validate.py qa decks\<slug> --json
     ```
   - If P0 defects are recorded, `@verifier` returns ONLY the failing slide numbers and `FM-XX` codes to the owning chapter worker (fix order: **content density -> layout structure -> decorative polish**, max **2 automated revision rounds**).
   - Delivery completes only when `validate.py qa decks\<slug> --json` exits `0` (`p0_count == 0`, `status == "passed"`).
