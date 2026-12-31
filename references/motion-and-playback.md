# Motion Choreography & Video Playback

## Declarative Choreography (`scripts/choreography.py`)
Keep transitions subtle (`fade`, `0.4s`). Use declarative `choreography` on slides that benefit from progressive reveal (comparisons, step-by-step architecture, prediction reveals):

```json
"choreography": {
  "stage_0_visible": ["hdr", "question_prompt"],
  "max_clicks": 4,
  "beats": [
    {"beat": 1, "groups": ["step_1"], "effect": "entrance_fade"},
    {"beat": 2, "swap_in_place": {"out": "step_1", "in": "step_2"}, "effect": "entrance_wipe"}
  ]
}
```

- Every target name must be a unique top-level `<g id="...">` in the slide SVG.
- Keep captions inside the same `<g>` as their visual so they appear in one beat.
- Keep click count concise (`<= 4–5` clicks per slide); never split individual bullets into micro-clicks.

## Video + Animation `<p:timing>` Merging
- When a slide combines `choreography` (or `group_animations`) with a `data-video-slot`, `choreography.merge_video_timing()` merges `<p:video><p:cMediaNode>` into the slide's single `<p:timing>` tree and renumbers every `<p:cTn id>` uniquely.
- `play_mode: "on_click"` binds click-to-play on the video shape; `"auto"` triggers at slide entry (`delay="0"`).
- `loop: true` writes `repeatCount="indefinite"`; `mute: true` sets `vol="0" mute="1"`.

## Playback Verification
- Static 1920×1080 PNG export checks poster frame layout, margins, and zero overlap.
- For animated decks on Windows with WPS, run `scripts/qa_render.py <pptx> --renderer wps --capture-steps` to capture frame 0 and every click (`allsteps.png`).
- Actual audio/video playback and preserved-slide runtime animations require opening the delivered `.pptx` in PowerPoint or WPS slideshow mode; always disclose this honestly in delivery notes.
