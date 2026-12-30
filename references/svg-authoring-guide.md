# SVG Authoring Guide (Native DrawingML Compatible)

Load this reference during **Stage 3 (Pilot Slides)** and **Stage 4 (Full Deck Authoring)** to guarantee every `04_slides/slide_NN.svg` converts cleanly into native editable PowerPoint shapes and textboxes without rasterization fallback (`FM-08`).

## 1. Canvas & Safe Margins

- Root `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" width="1280" height="720">` (or `1920x1080` matching `03_spec.json` `canvas`).
- Keep all readable content inside safe margins:
  - Left / right padding: `>= 64px` (on `1280x720`)
  - Top header band: `y = 48..140`
  - Main content band: `y = 160..640`
  - Footer band: `y = 664..696`

## 2. Typography & Windows Font Stack

- Always use the font stack locked in `03_spec.json` `theme.fonts`, preferring Windows-installed CJK/Latin fonts so PowerPoint/WPS rendering matches expectations (`FM-03`):
  - Heading / Body: `Microsoft YaHei, Segoe UI, Arial`
  - Monospace: `Consolas, Cascadia Mono, monospace`
- Keep every new SVG font at or above 12 px. Author slide titles at 28–36 px bold and card headings at 20–24 px bold on a 1280 × 720 canvas. Reflow overflowing text before reducing type.
- Explicit line breaks: SVG does not auto-wrap `<text>`. Keep each `<text>` line short enough to fit its container width with margin, or split lines cleanly into stacked `<text>` / `<tspan>` elements with explicit `y` spacing (`1.35x` to `1.5x` font size).

### Text preflight

Run `validate.py svg 04_slides --spec 03_spec.json --json` with paths relative to
the project. Each error identifies the original slide and SVG object.

- **TEXT_ANCHOR** accepts `start`, `middle` and `end` on the text frame or its ancestors.
  Use `font-family="Calibri"` for the typeface. A native run cannot realign its frame.
- **TEXT_SEGMENT** catches nested baseline jumps. Put each positioned line directly
  under its text frame. Keep each approved sentence in one frame. With the spec,
  the validator also detects a single text card, list item or quote value split
  across sibling frames bearing the same `data-block-id`. Inline emphasis,
  subscripts and direct line breaks belong in that same frame.
- **FM-01** in the warnings list estimates point sizes for declared roles.
  The native run audit still checks the actual exported point sizes.

### Native sizes and projection

Set `data-block-id` to the block in `03_spec.json`. Put `data-text-role` on each
`<text>` or inherit it from a group. A `<tspan>` can override either value.
Give repeated labels distinct `id` values so the exported shape names disambiguate
an axis tick and a page number that both say “7”.

| Role | Minimum in PPTX | SVG size for that minimum on either canvas | Size at 1920 to match the 1280 projection |
| --- | ---: | ---: | ---: |
| `title` | 18 pt | 24 px | 36 px |
| `body`, `axis_label`, `required_qualifier`, footnotes, captions, unmarked or unknown roles | 12 pt | 16 px | 24 px |
| `source` (citation only), `page_number` | 9 pt | 12 px | 18 px |

```xml
<g data-block-id="stage-3" font-size="16">
  <text id="stage-3-action" x="80" y="320" data-text-role="body">首次调用外部工具</text>
  <text id="stage-3-limit" x="80" y="348" data-text-role="required_qualifier">仍须人工授权</text>
  <text id="stage-3-source" x="80" y="380" data-text-role="source" font-size="12">[S01]</text>
</g>
```

Use `source` only for a pure citation. Keep the conditions required by the outline
at body size even when they appear beside a source. The font audit reads declared
roles. Check the wording against the approved claims separately.

`build_pptx.py --json` includes `native_text`. An undersized run blocks publication
with `FM-01`. To inspect an existing package in place, use one of these commands.

```powershell
.\.venv\Scripts\python.exe scripts\native_text.py "decks\<slug>" --pilot --json
.\.venv\Scripts\python.exe scripts\native_text.py "decks\<slug>" --slides 1,7 --pptx "decks\<slug>\06_output\preview.pptx" --json
.\.venv\Scripts\python.exe scripts\native_text.py "decks\<slug>" --json
```

Each `runs` entry gives the original slide, block, shape, run index, native
`font_pt` and `bold`. `relative_height` divides the native type size by the
slide width in points. `projected_px_at_1920` scales that ratio to a 1920 px
display. These measure nominal type size. Check actual glyphs on the rendered PNG.
The same 16 px text exports at 12 pt on both canvases, but projects at 24 px
from a 1280-wide slide and 16 px from a 1920-wide slide.

Resolve every `manual_review` entry on the original page. Check missing or
ambiguous objects and inherited sizes that could not be read, even when `errors`
is empty. The diagnostic exits 1 on violations, 2 on input errors and 0 when no
violation was established. A zero exit can still carry mandatory review items.

## 3. DrawingML-Safe Primitives (Zero FM-08 Rasterization)

Use standard vector primitives that map 1:1 to editable PowerPoint shapes:
- `<rect>`, `<circle>`, `<ellipse>`, `<line>`, `<polyline>`, `<polygon>`, `<path>`, `<g>`, `<text>`, `<tspan>`.
- Solid hex fills (`fill="#1D4ED8"`), crisp strokes (`stroke="#CBD5E1" stroke-width="2"`), rounded corners (`rx="12"`), and simple `<linearGradient>` on shape backgrounds when needed.
- **FORBIDDEN** (blocked by `scripts/validate.py svg`):
  - `<script>`, `javascript:` URLs, external `<link>` / `@import` / remote `@font-face`
  - `<filter>` (`feGaussianBlur`, `feDropShadow`), `<foreignObject>`, `<mask>`
  - CSS `filter:` / `backdrop-filter:`
  - Gradient-filled text (`<text fill="url(#...)">`)

## 4. Reusing User Template Elements & Vector Icons

- When `03_spec.json` specifies `theme.source_type == "user_template"`:
  - `scripts/template_onboard.py` writes deduplicated `templates/<name>/elements/el_<hash12>.svg`, `templates/<name>/elements_index.json`, and externalized `templates/<name>/assets/img_<hash12>.<ext>` (referenced via `../assets/...`). Any `< 12px` text found in the source template is recorded in `brand.json`'s `small_font_warnings` without blocking import, while newly authored `04_slides/slide_NN.svg` files still strictly fail `FM-01`.
  - Read `templates/<name>/brand.json`, `templates/<name>/elements_index.json`, and `templates/<name>/catalog.md`; reuse colors and font stacks verbatim from `brand.json`.
  - Search deduplicated unique assets across templates before embedding:
    ```powershell
    .\.venv\Scripts\python.exe scripts\template_onboard.py search [--template <name>] [--kind background|decor] [--color <#RRGGBB>] [--image-hash <hash>] [--limit <N>] [--json]
    ```
  - Extract a prefixed `<g>` fragment (automatically stamped with `data-template-ref`) and copy its referenced images into the deck's `04_slides/assets/` (so the deck stays offline-editable and buildable even after removing the source template):
    ```powershell
    .\.venv\Scripts\python.exe scripts\template_onboard.py extract-element templates\<name>\elements\el_<hash12>.svg --prefix <prefix> [--copy-assets-to decks\<slug>\04_slides\assets [--asset-href-prefix assets] | --embed-images] [--output <path>] [--json]
    ```
  - Refresh stale `missing_font_warnings` in `brand.json` after installing fonts on Windows:
    ```powershell
    .\.venv\Scripts\python.exe scripts\template_onboard.py refresh-brand <name> [--json]
    ```
  - **Full-canvas background textures**: When a slide places a full-canvas background `<image>` with `>= 2` native editable textboxes on top, `scripts/build_pptx.py` classifies it as `background_images` (`is_native_editable = True`). Never delete clean template background textures only to hand-draw hundreds of decorative gridlines!
  - When validating template SVGs directly (which reference sibling `../assets/`), pass `--asset-root templates\<name>` to `scripts\validate.py svg`.
- Search the 641 bilingual `chunk-filled` icons with `scripts/icon_catalog.py search`, then use `embed` to preserve semantic identity. See [diagram patterns](diagram-patterns.md) for eight visual structures, brand exclusions and directory-wide reuse checks.

### Background and footer layers

1. **Every template background `<image>` needs an opaque base.** Start `<g id="bg">`
   with a full-canvas `<rect>` at `(0,0)` in the theme's dark or primary color.
   Keep the group and base fully opaque so transparent RGBA edges cannot show gray in WPS.
   Place the extracted background fragment above that base.
2. **On dark backgrounds or complex illustrations**, overlay the bottom **12%** of the
   canvas with a semi-transparent vertical fade. Set `y = 0.88 × height` and
   `height = 0.12 × height`. Paint the fade above the image and below the footer text.
   Use a rectangle filled with `linearGradient`. SVG `<mask>` fails FM-08.

Example for 1280 × 720 with a light footer. Substitute the actual asset or extracted
group and keep its `data-template-ref`. Verify footer contrast on the rendered PNG.

```xml
<defs>
  <linearGradient id="footer-fade" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#101828" stop-opacity="0"/>
    <stop offset="1" stop-color="#101828" stop-opacity="0.85"/>
  </linearGradient>
</defs>
<g id="bg">
  <rect x="0" y="0" width="1280" height="720" fill="#101828"/>
  <image href="assets/img_0123456789ab.png" x="0" y="0" width="1280" height="720"/>
  <rect x="0" y="633.6" width="1280" height="86.4" fill="url(#footer-fade)"/>
</g>
<g id="footer">
  <text x="64" y="688" font-size="16" fill="#FFFFFF">[S01]</text>
</g>
```

## 5. Data Charts, Diagrams & Image Slot Fallback

- Default to pure vector SVG charts (bar, horizontal bar, KPI cards, grouped bars, trend polylines with explicit data labels) and vector architecture/flow diagrams (`<rect>` nodes + `<line>`/`<path>` connectors) so numbers and labels remain editable in PowerPoint.
- For slides with an `image_slot`:
  - If `03_spec.json` has `resolved_asset_path` pointing to an existing local PNG in `04_slides/assets/`, embed it via `<image href="assets/<file>.png" x="..." y="..." width="..." height="..." preserveAspectRatio="xMidYMid slice" />`.
  - If `resolved_asset_path` is absent (`fallback_mode: "vector_only"`), render a balanced pure-vector geometric / icon composition using `theme.palette` — never leave an empty placeholder box.

## 6. Semantic `<g>` Grouping for Native Motion & Vector Boundary Discipline

When `03_spec.json` enables `motion` (or per-slide `transition` / `animation`), `scripts/build_pptx.py` passes through to the vendored `ppt_master` native animation engine (`third_party/ppt_master/scripts/svg_to_pptx/animation_config.py`). Structure every slide's top-level SVG elements as semantic `<g id="...">` groups:

- **Static chrome layers** (excluded from automatic entrance animations by `is_chrome_id()`):
  - `<g id="bg">`: full-canvas background fill, accent bars, or template backdrop
  - `<g id="header">`: top running bar, section kicker, or chrome header
  - `<g id="footer">`: bottom page number, confidentiality note, or source line
  - (Other recognized static chrome tokens include `background`, `decor` / `decoration`, `chrome`, `watermark`, `pagenum` / `slidenum`, `logo`, `nav`, and decorative `rule` dividers.)
- **Content groups in reading order (2–4 top-level groups per slide)**:
  - Use unique, descriptive IDs such as `<g id="content-1">`, `<g id="card-1">`, `<g id="card-2">`, `<g id="chart-1">`, `<g id="diagram-1">`.
  - Order top-level content groups top-to-bottom, left-to-right so `after-previous` / `on-click` entrance animations play naturally in reading order.
  - Never duplicate top-level `<g id="...">` values on the same slide.
- **Strict vector boundary & projection density discipline**:
  - **NEVER hand-draw portraits, landscapes, or complex illustrations with raw SVG `<path>` primitives** — use real photography (`acquisition_mode: "web_photo"` via `scripts/fetch_media.py`) or AI image generation (`scripts/generate_assets.py`). Reserve SVG vectors for geometric cards, icons, charts, and diagrams.
  - **Always place `<text>` elements at the END of their parent `<g>`** (after background `<rect>`, `<line>`, or decorative shapes) so text is never occluded by fills (`FM-02`).
  - **Keep card inner padding `>= 16px`** on all sides to prevent border-text collisions (`FM-02` / `FM-05`).
  - **Healthy content-slide projection density band**:
    - Aim for 12–26 positioned text lines. More than 28 triggers `FM-06` whether those lines use separate `<text>` elements or positioned `<tspan>` children.
    - In `live_talk`, check the build report for more than 28 nonempty native text objects, at least 550 non-whitespace characters or at least 25 runs below 12 pt. All three together trigger a combined review. A six-row table with a shared header can stay when readers can follow each row. Size, contrast and layout checks still apply.
    - Decorative vectors: `<= 45` per slide (`> 40` bare `<line>` elements or `> 75` basic shapes triggers a non-blocking `FM-06` static warning).
    - Whitespace budget: `25%–45%` open breathing room.
    - Visible characters: `>= 40` visible characters on regular content slides (otherwise triggers a non-blocking `FM-05` underfill warning).

## 7. Differentiated Motion Pairing & Verified Enums

Avoid uniform fade-on-every-slide decks: `validate.py spec` emits `MONOTONOUS_MOTION_WARNING` on `>= 6`-slide decks with zero motion variety. Pair per-slide `transition`, `animation`, `animation_stagger`, and optional `group_animations` by page role:

| Page Role | Recommended `transition` | Recommended `animation` | Rhythm / Notes |
| :--- | :--- | :--- | :--- |
| Cover / Section divider | `push` or `reveal` | `entrance_fly` | Strong chapter boundary cue |
| Data / Timeline / Comparison | `wipe` or `fade` | `entrance_wipe` | Set `animation_stagger: 0.15` (and optional per-slide `group_animations` for staggered cards/bars) |
| Quote / Key insight | `fade` | `entrance_fade` | Calm, editorial reveal |
| Continuous transformation | `morph` | `none` or `entrance_fade` | **Prerequisite**: adjacent slides MUST share identical `!!key` group IDs (e.g. `<g id="!!hero">`) so PowerPoint Morph matches objects |

**Base enums** (`contracts/spec.schema.json`). For 1.3 group effects, exits, emphasis or choreography use `contracts/v1.3/spec.schema.json` and [motion audit](motion-audit.md).
- `default_transition` / `slides[].transition`: `none`, `fade`, `push`, `wipe`, `cover`, `reveal`, `uncover`, `split`, `morph`
- `default_animation` / `slides[].animation` / `group_animations.<id>.effect`: `none`, `auto`, `entrance_appear`, `entrance_fade`, `entrance_fly`, `entrance_wipe`, `entrance_zoom`, `entrance_split`, `entrance_peek`



## V6.9 execution

Use a single visible text run for coincident key points and evidence. Keep comparison labels when they distinguish branches. Before dispatch inspect the contact sheet and every full-size image for clipped final characters, arrow collisions and redundant captions. Recheck unchanged pages on every round.

徽章数字或色带标题可用 scripts.typeset.optical_center_y(text, box_top, box_height, style) 计算 SVG 基线。它按实际字体墨迹上下界居中，缺字库时回退到中心下方 0.35 倍字号。
