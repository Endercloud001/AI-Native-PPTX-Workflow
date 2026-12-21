# Upstream Attribution & Trim Notice (`hugohe3/ppt-master`)

- **Upstream Repository**: https://github.com/hugohe3/ppt-master
- **Upstream Version / Commit**: `v7.4.0` (`54e7cf0`)
- **Upstream License**: MIT License (Copyright (c) 2025-2026 Hugo He), preserved verbatim in [`LICENSE`](./LICENSE).
- **Upstream Sponsors**: Preserved in [`SPONSORS.md`](./SPONSORS.md) and [`SPONSORS_CN.md`](./SPONSORS_CN.md).

## What Was Retained

Only the deterministic Python core modules required for:
1. Native SVG → editable DrawingML `.pptx` conversion (`svg_to_pptx/` and its transitive helper modules).
2. Existing `.pptx` template decomposition and SVG conversion (`pptx_to_svg/`, `template_import/`, `pptx_template_import.py`).
3. Vector icon assets (`templates/icons/chunk-filled/` plus icon notices).

## What Was Trimmed (MVP Subtract-Before-Add)

In accordance with `SPEC.md` and `docs/adr/0001-native-pptx-via-ppt-master-baseline.md`, non-core modules were excluded:
- `edge-tts` / `notes_to_audio.py` / `tts_backends/` / `narration_sync.py` / `sound_sync.py` / `templates/sounds/`
- Video export (`powerpoint_video.py`, `video_motion_plan.py`, `video_sound_mix.py`, `video_subtitles.py`)
- Interactive localhost web UIs (`confirm_ui/`, `svg_editor/`)
- Heavy OCR / Geo-map / AI watermark utilities (`image_ocr.py`, `geo_map*.py`, `gemini_watermark_remover.py`)
- Demo projects and non-essential upstream attachments
