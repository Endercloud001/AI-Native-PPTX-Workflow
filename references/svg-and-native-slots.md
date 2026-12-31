# SVG Authoring, Native Slots & Partial Revision

## SVG Canvas Rules
- Use `1280×720` (`viewBox="0 0 1280 720"`) unless `spec.json` specifies `1920×1080`.
- Forbidden tags: `<script>`, `<foreignObject>`, `<filter>`, `<mask>`. Never use `javascript:`.
- Keep local images in `slides/assets/` (relative `href="assets/..."`) or embed icons via `scripts/media.py icon-embed`.
- Reuse onboarded template elements via `scripts/templates.py search` and `extract-element --prefix <p> --copy-assets-to <dir>`.
- Vertical East-Asian directory titles use `slide_kit.vertical_toc_title()` (`data-writing-mode="vertical-rl"`), compiled to native OOXML `<a:bodyPr vert="eaVert"/>`.

## Unified Native Object Slots (`scripts/native_slots.py`)
Reserve an exact rectangle in the slide SVG, then declare structured data in `spec.json` under `slides[i].native_slots`. During `build_pptx.py`, the placeholder rect is removed and replaced in-place with native editable OOXML without modifying `third_party/ppt_master/`:

1. **Native Editable Chart (`data-chart-slot="id"`)** → `c:chart` + embedded `.xlsx`:
   - `kind`: `column` | `bar` | `line` | `doughnut` | `pie`
   - Fields: `categories`, `series: [{name, values, unit?}]`, optional `colors`, `data_labels`, `legend`, `font_family`, `title`.
2. **Native Editable Table (`data-table-slot="id"`)** → `a:tbl`:
   - Fields: `headers`, `rows`, optional `col_widths`, `header_fill`, `zebra_fill`, `align`, `font_size_pt`.
3. **Native Embedded Local Video (`data-video-slot="id"`)** → `a:videoFile` + `p14:media` + poster PNG:
   - Ingest `00_raw/` first so `ingest.py` probes dimensions/aspect/codecs via `ffprobe` and extracts a non-black poster frame via `ffmpeg`.
   - If non-H.264 or non-`.mp4`, transcode via `scripts/media.py prepare-video <file> --out-dir <dir> --transcode`.
   - Match the SVG slot's width/height to the video's `aspect_ratio` (`<= 5%` deviation) to avoid stretching.
   - Fields: `source`, optional `poster` (auto-extracted if omitted), `play_mode` (`on_click` | `auto`), `loop`, `mute`.

## Partial Revision of Existing PPTX (`scripts/opc_preserve.py`)
- Set top-level `source_pptx: {"path": "00_raw/orig.pptx", "sha256": "..."}` in `spec.json`.
- Mark unchanged slides with `"preserve_original": true, "original_slide_index": N` (no SVG required).
- `build_pptx.py` skips preserved slides during `--pilot`, replaces only revised slides, and verifies byte-for-byte SHA-256 integrity across every preserved slide's full transitive OPC closure (`slide`, `_rels`, `slideLayout`, `slideMaster`, `theme`, `media` including images/audio/video, `charts`+`embeddings`, `diagrams`, `notesSlides`).
