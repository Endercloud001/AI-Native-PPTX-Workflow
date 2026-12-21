# Orca Parallel Worktrees & Cross-Harness Handoff Guide

Load this reference when splitting Stage 4 slide authoring across multiple Orca worktrees or handing off between different Coding Harnesses (Codex, Antigravity, DeepSeek Harness).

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
  1. Run **Stages 1–2** (`ingest.py` → `02_outline.json` → `validate.py outline` → Gate 1) in a text-focused Harness such as DeepSeek Harness (`dsh`).
  2. Hand off `decks/<slug>/` to a multimodal Harness (Antigravity or Codex) for **Stages 3–5** (pilot visual lock, full SVG authoring, real-host `render_qa.py` visual inspection).
- **Single-Harness end-to-end**:
  - Run all 5 stages directly in any multimodal Harness by loading `skills/ppt-workflow/SKILL.md`.

## 3. Parallel Chapter Authoring in Orca

Because every slide is an independent file (`decks/<slug>/04_slides/slide_NN.svg`) and all global tokens are frozen in `03_spec.json`:

1. **Coordinator (main worktree)**:
   - Complete Stages 1–3 through Gate 2 (`pilot_approved_by_user: true` in `03_spec.json`).
   - Commit `decks/<slug>/02_outline.json`, `03_spec.json`, and approved pilot SVGs so child worktrees branch from a locked spec.
2. **Parallel Chapter Workers (child worktrees)**:
   - Partition remaining slide ranges disjointly (e.g., Worker A owns `slide_03.svg`–`slide_06.svg`, Worker B owns `slide_07.svg`–`slide_10.svg`).
   - Each worker MUST NOT edit `03_spec.json` or slides outside its assigned range, and MUST validate its own SVGs before finishing:
     ```powershell
     .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides\slide_03.svg
     ```
3. **Single-Writer Assembly & Visual QA (main worktree)**:
   - Merge worker branches back into the main worktree (zero file merge conflicts by construction).
   - Run single-writer assembly and real-host visual QA:
     ```powershell
     .\.venv\Scripts\python.exe scripts\validate.py svg decks\<slug>\04_slides
     .\.venv\Scripts\python.exe scripts\build_pptx.py decks\<slug> --json
     .\.venv\Scripts\python.exe scripts\render_qa.py decks\<slug> --renderer auto --json
     ```
