# Design Taste & Anti-AI-Slop Guide

## What Makes a Deck Look Designer-Made
1. **Visual hierarchy first**: Every slide has ONE focal anchor (oversized KPI, clean native chart, bold visual comparison, or full-bleed framed media). Never give every box equal weight.
2. **Break mechanical templates**: Never repeat 3 equal grey rounded cards across consecutive slides. Alternate archetypes: asymmetric dark cover → KPI spotlight + chart → 60/40 editorial split → horizontal milestone timeline → clean native table.
3. **Generous whitespace**: Keep 25–35% breathing room. Cut prose; use action titles (`<= 22` CJK chars) that state the takeaway rather than a topic label.
4. **No redundant prose under charts/tables**: Native `c:chart` and `a:tbl` carry their own numbers. Summarize the *insight*, never copy every data cell into a paragraph underneath.

## Typography & Installed Font Pairing
- Always verify fonts via `ppt_master_runtime.font_is_installed()` or `slide_kit.resolve_preset()`.
- Avoid uniform plain `Microsoft YaHei` across all slots. Separate **heading** (e.g. `Source Han Sans SC` / `Noto Sans SC`), **body** (`Microsoft YaHei UI` / `DengXian`), **data** (`Bahnschrift` / `Segoe UI` / `Georgia`), and **mono** (`Cascadia Mono` / `Consolas`).
- Never use display/ultra-light fonts for body text, data labels, or code.
- Use `slide_kit.optical_center_y()` / `center_in_box()` for badge/card alignment, `wrap_cjk_text()` to prevent overflow and 1-char widows, and `format_hanging_quote()` for Chinese quotes.

## Five Tested Business Presets (`scripts/slide_kit.py`)
| Preset | Primary BG | Dark Surface | Accent Primary / Secondary | Best For |
|---|---|---|---|---|
| `obsidian-teal` | `#F8FAFC` | `#0F172A` | `#0F766E` / `#1D4ED8` | Tech, strategy, executive review |
| `ivory-editorial` | `#FAF8F5` | `#1C1917` | `#B45309` / `#0F766E` | Editorial, research, consulting |
| `deep-navy-amber` | `#F1F5F9` | `#0B1F3A` | `#1E3A8A` / `#D97706` | Finance, enterprise, boardroom |
| `sage-minimal` | `#F4F7F5` | `#14332B` | `#15803D` / `#0284C7` | Sustainability, healthcare, ops |
| `warm-terracotta` | `#FCF9F6` | `#271A16` | `#C2410C` / `#0E7490` | Product storytelling, brand pitch |
