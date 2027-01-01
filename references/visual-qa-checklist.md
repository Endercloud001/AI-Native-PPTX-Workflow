# Visual QA Checklist (`qa/review.md`)

## Before Visual Review: Fast Automated Checks
1. `scripts/preflight.py <deck_dir> [--pilot | --slides ...]` — blocks only hard structural defects and 100%-certain solid-background low contrast (`< 3.0`), and reports solid-contrast coverage counts plus uncovered slides for visual inspection. Complex, gradient, diagonal, and photo backgrounds produce zero false positives and never require manual pixel coordinates.
2. `scripts/facts_check.py <deck_dir> --pptx <pptx>` — strictly audits the built PPTX artifact (slide count, text boxes, native `a:tbl`, `c:chart` by field, embedded `.xlsx`, and declared units; blocks swapped A/B values and missing files; pause punctuation normalizes to a space so `12、34、56` never concatenates).

## Fresh Read-Only Visual Review (`qa/{pilot,final}/review.md`)
Render `contact_sheet.png` and every 1920×1080 `slide_NN.png` via `scripts/qa_render.py` (pass `--labels` for pilot decks so sheet tags match real slide numbers), then inspect with a fresh read-only visual reviewer answering exactly three items in `review.md`:

1. **Hard Defects (Must Fix Before Delivery)**
   - Text overlap, clipping, overflow, or truncated labels.
   - Garbled/fallback fonts, broken CJK line breaks, illegible text contrast on gradients/photos/diagonals, or background textures/bars cutting through body text (底图纹理/横条穿字干扰正文阅读).
   - Broken/missing images, stretched video aspect ratio, missing poster frame, or ugly default speaker icon.
   - Wrong numbers, swapped labels, or unrendered native chart/table elements.
2. **First-Impression Anti-AI-Slop Critique**
   - **3-second primary focus (3 秒主信息)**: At a 3-second glance, does the eye land on the core event/message rather than a secondary time, index, or number?
   - **Standalone coherence without speaker notes (脱稿连贯)**: Covering `speaker_notes`, does the on-screen story stay coherent across consecutive slides without missing critical links?
   - Are consecutive slides visually varied, or stuck in repetitive headers/rounded grey boxes? Can redundant text be tightened?
3. **User Requirements & `revision.md` Verification**
   - Check every item in `outline.md` and `revision.md` directly against the rendered PNGs.
   - Coordinator fixes all hard defects and adds a one-line response (`fixed` / `kept because ...`) to each design suggestion.
