# Visual QA Checklist (`qa/review.md`)

## Before Visual Review: Fast Automated Checks
1. `scripts/preflight.py <deck_dir>` — blocks only hard structural defects and 100%-certain solid-background low contrast (`< 3.0`). Complex, gradient, diagonal, and photo backgrounds produce zero false positives and never require manual pixel coordinates.
2. `scripts/facts_check.py <deck_dir> --pptx <pptx>` — verifies key numbers, units, and structured label-value pairings across SVG cards, native `c:chart`, and native `a:tbl` (blocks swapped A/B values; pause punctuation normalizes to a space so `12、34、56` never concatenates).

## Fresh Read-Only Visual Review (`qa/{pilot,final}/review.md`)
Render `contact_sheet.png` and every 1920×1080 `slide_NN.png` via `scripts/qa_render.py`, then inspect with a fresh read-only visual reviewer answering exactly three items in `review.md`:

1. **Hard Defects (Must Fix Before Delivery)**
   - Text overlap, clipping, overflow, or truncated labels.
   - Garbled/fallback fonts, broken CJK line breaks, or illegible text contrast on gradients/photos/diagonals.
   - Broken/missing images, stretched video aspect ratio, missing poster frame, or ugly default speaker icon.
   - Wrong numbers, swapped labels, or unrendered native chart/table elements.
2. **First-Impression Anti-AI-Slop Critique**
   - Are consecutive slides visually varied, or stuck in repetitive rounded grey boxes?
   - Is visual hierarchy clear at a 3-second glance? Can redundant text be tightened?
3. **User Requirements & `revision.md` Verification**
   - Check every item in `outline.md` and `revision.md` directly against the rendered PNGs.
   - Coordinator fixes all hard defects and adds a one-line response (`fixed` / `kept because ...`) to each design suggestion.
