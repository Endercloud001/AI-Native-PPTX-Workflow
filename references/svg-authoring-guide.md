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
- Minimum font sizes (on `1280x720` canvas):
  - Slide action title: `28–36px` bold
  - Card / section headings: `20–24px` bold
  - Body text: `>= 16px` (never shrink body below `14px` / 12pt to hide overflow!)
  - Captions / footnotes / axis labels: `>= 13px`
- Explicit line breaks: SVG does not auto-wrap `<text>`. Keep each `<text>` line short enough to fit its container width with margin, or split lines cleanly into stacked `<text>` / `<tspan>` elements with explicit `y` spacing (`1.35x` to `1.5x` font size).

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
  - Extract a prefixed `<g>` fragment and copy its referenced images into the deck's `04_slides/assets/` (so the deck stays offline-editable and buildable even after removing the source template):
    ```powershell
    .\.venv\Scripts\python.exe scripts\template_onboard.py extract-element templates\<name>\elements\el_<hash12>.svg --prefix <prefix> [--copy-assets-to decks\<slug>\04_slides\assets [--asset-href-prefix assets] | --embed-images] [--output <path>] [--json]
    ```
  - When validating template SVGs directly (which reference sibling `../assets/`), pass `--asset-root templates\<name>` to `scripts\validate.py svg`.
- Vector icons are available under `templates/icons/chunk-filled/*.svg` (compact, single-color vector paths that scale cleanly at any size).

## 5. Data Charts, Diagrams & Image Slot Fallback

- Default to pure vector SVG charts (bar, horizontal bar, KPI cards, grouped bars, trend polylines with explicit data labels) and vector architecture/flow diagrams (`<rect>` nodes + `<line>`/`<path>` connectors) so numbers and labels remain editable in PowerPoint.
- For slides with an `image_slot`:
  - If `03_spec.json` has `resolved_asset_path` pointing to an existing local PNG in `04_slides/assets/`, embed it via `<image href="assets/<file>.png" x="..." y="..." width="..." height="..." preserveAspectRatio="xMidYMid slice" />`.
  - If `resolved_asset_path` is absent (`fallback_mode: "vector_only"`), render a balanced pure-vector geometric / icon composition using `theme.palette` — never leave an empty placeholder box.
