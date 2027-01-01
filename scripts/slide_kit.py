"""Anti-AI-Slop business SVG design kit: optical centering, CJK wrapping, hanging quotes, 9 components, 5 presets."""
from __future__ import annotations

from html import escape
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Iterable, Mapping, Sequence

from PIL import ImageFont

from scripts.ppt_master_runtime import font_is_installed, get_installed_windows_fonts

_WEIGHTS = {
    "thin": 100, "extralight": 200, "ultralight": 200,
    "regular": 400, "normal": 400, "book": 400, "light": 300, "medium": 500,
    "semibold": 600, "demibold": 600, "bold": 700, "extrabold": 800, "black": 900, "heavy": 900,
}
_FONT_REG_SUFFIX_RE = re.compile(r"\s*\((?:TrueType|OpenType|All res|VGA res)[^)]*\)\s*$", re.IGNORECASE)
_WARNED_MISSING_FONTS: set[str] = set()
_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:[._/%+-][A-Za-z0-9]+)*|\r\n|[\r\n]|.")
_NO_LINE_START = set("，。！？、；：）】」』》〉”’…,.?!;:)]}%％‰")
_NO_LINE_END = set("（【「『《〈“‘([{")

PRESETS: dict[str, dict[str, Any]] = {
    "obsidian-teal": {
        "name": "obsidian-teal",
        "palette": {
            "bg_primary": "#F8FAFC",
            "bg_surface": "#FFFFFF",
            "bg_dark": "#0F172A",
            "text_primary": "#0F172A",
            "text_secondary": "#475569",
            "accent_primary": "#0F766E",
            "accent_secondary": "#1D4ED8",
            "border": "#CBD5E1",
        },
        "font_candidates": {
            "heading": ["HarmonyOS Sans SC", "Source Han Sans SC", "Alibaba PuHuiTi", "Microsoft YaHei"],
            "body": ["Microsoft YaHei UI", "HarmonyOS Sans SC", "Microsoft YaHei", "DengXian"],
            "data": ["Bahnschrift", "Segoe UI", "Arial"],
            "mono": ["Cascadia Mono", "Consolas", "Courier New"],
        },
    },
    "ivory-editorial": {
        "name": "ivory-editorial",
        "palette": {
            "bg_primary": "#FAF8F5",
            "bg_surface": "#FFFFFF",
            "bg_dark": "#1C1917",
            "text_primary": "#1C1917",
            "text_secondary": "#57534E",
            "accent_primary": "#B45309",
            "accent_secondary": "#0F766E",
            "border": "#E7E5E4",
        },
        "font_candidates": {
            "heading": ["Source Han Serif SC", "Noto Serif SC", "SimSun", "Microsoft YaHei"],
            "body": ["DengXian", "Microsoft YaHei UI", "Microsoft YaHei"],
            "data": ["Georgia", "Cambria", "Bahnschrift"],
            "mono": ["Consolas", "Courier New"],
        },
    },
    "deep-navy-amber": {
        "name": "deep-navy-amber",
        "palette": {
            "bg_primary": "#F1F5F9",
            "bg_surface": "#FFFFFF",
            "bg_dark": "#0B1F3A",
            "text_primary": "#0B1F3A",
            "text_secondary": "#334155",
            "accent_primary": "#1E3A8A",
            "accent_secondary": "#D97706",
            "border": "#CBD5E1",
        },
        "font_candidates": {
            "heading": ["Alibaba PuHuiTi", "Source Han Sans SC", "Microsoft YaHei"],
            "body": ["Microsoft YaHei UI", "Microsoft YaHei", "DengXian"],
            "data": ["Bahnschrift", "Segoe UI", "Arial"],
            "mono": ["Cascadia Mono", "Consolas"],
        },
    },
    "sage-minimal": {
        "name": "sage-minimal",
        "palette": {
            "bg_primary": "#F4F7F5",
            "bg_surface": "#FFFFFF",
            "bg_dark": "#14332B",
            "text_primary": "#14332B",
            "text_secondary": "#4B635B",
            "accent_primary": "#15803D",
            "accent_secondary": "#0284C7",
            "border": "#D1DDD6",
        },
        "font_candidates": {
            "heading": ["HarmonyOS Sans SC", "DengXian", "Microsoft YaHei"],
            "body": ["DengXian", "Microsoft YaHei UI", "Microsoft YaHei"],
            "data": ["Segoe UI", "Bahnschrift", "Arial"],
            "mono": ["Consolas", "Courier New"],
        },
    },
    "warm-terracotta": {
        "name": "warm-terracotta",
        "palette": {
            "bg_primary": "#FCF9F6",
            "bg_surface": "#FFFFFF",
            "bg_dark": "#271A16",
            "text_primary": "#271A16",
            "text_secondary": "#6B564E",
            "accent_primary": "#C2410C",
            "accent_secondary": "#0E7490",
            "border": "#E7DDD5",
        },
        "font_candidates": {
            "heading": ["Source Han Sans SC", "SimHei", "Microsoft YaHei"],
            "body": ["Microsoft YaHei UI", "Microsoft YaHei", "DengXian"],
            "data": ["Bahnschrift", "Georgia", "Segoe UI"],
            "mono": ["Consolas", "Courier New"],
        },
    },
}


def resolve_preset(name: str = "obsidian-teal", *, installed_fonts: Iterable[str] | None = None) -> dict[str, Any]:
    """Return palette and host-verified font slots for a named Chinese business preset."""
    if name not in PRESETS:
        raise ValueError(f"Unknown preset {name!r}; choose from {sorted(PRESETS)}")
    preset = PRESETS[name]
    installed = set(installed_fonts) if installed_fonts is not None else get_installed_windows_fonts()
    fonts: dict[str, str] = {}
    for slot, cands in preset["font_candidates"].items():
        chosen = next((f for f in cands if font_is_installed(f, installed)), cands[-1])
        fonts[slot] = chosen
    return {"name": preset["name"], "palette": dict(preset["palette"]), "fonts": fonts}


def _find_font_entries(family: str) -> list[tuple[Path, list[str]]]:
    if os.name != "nt":
        return []
    import winreg

    wanted = " ".join(family.split()).casefold()
    if not wanted:
        return []
    ranked: list[tuple[int, Path, list[str]]] = []
    for hive, folder in (
        (winreg.HKEY_CURRENT_USER, Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/Fonts"),
        (winreg.HKEY_LOCAL_MACHINE, Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"),
    ):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as key:
                for i in range(winreg.QueryInfoKey(key)[1]):
                    label, filename, _ = winreg.EnumValue(key, i)
                    if not isinstance(filename, str):
                        continue
                    clean_label = _FONT_REG_SUFFIX_RE.sub("", label)
                    parts = [" ".join(part.split()) for part in clean_label.split(" & ") if part.strip()]
                    if not font_is_installed(family, parts):
                        continue
                    p = Path(filename) if Path(filename).is_absolute() else folder / filename
                    if not p.is_file():
                        continue
                    rank = 0 if any(part.casefold() == wanted for part in parts) else 1
                    ranked.append((rank, p, parts))
        except OSError:
            continue
    ranked.sort(key=lambda item: item[0])
    seen: set[Path] = set()
    out: list[tuple[Path, list[str]]] = []
    for _, p, parts in ranked:
        if p not in seen:
            seen.add(p)
            out.append((p, parts))
    return out


def load_pil_font(family: str, size_px: float, weight: int = 400) -> ImageFont.FreeTypeFont | None:
    """Resolve an installed TrueType/OpenType face matching family (English or localized registry name) and weight."""
    size = max(6, round(float(size_px)))
    entries = _find_font_entries(family)
    best: ImageFont.FreeTypeFont | None = None
    best_diff = 9999

    def consider(font: ImageFont.FreeTypeFont) -> bool:
        nonlocal best, best_diff
        _, variant = font.getname()
        w = _WEIGHTS.get(variant.casefold().replace(" ", ""), 400)
        diff = abs(w - weight)
        if diff < best_diff:
            best = font
            best_diff = diff
        return diff == 0

    for path, parts in entries:
        faces: list[tuple[int, ImageFont.FreeTypeFont]] = []
        for idx in range(4):
            try:
                faces.append((idx, ImageFont.truetype(str(path), size, index=idx)))
            except OSError:
                break
        if not faces:
            continue
        name_matched = [font for _, font in faces if font_is_installed(family, [font.getname()[0]])]
        if name_matched:
            for font in name_matched:
                if consider(font):
                    return font
            continue
        # Localized registry hit (e.g. Chinese registry name whose TTF/OTF name table returns English family)
        if len(faces) == 1:
            if consider(faces[0][1]):
                return faces[0][1]
        else:
            part_idx = next((i for i, p in enumerate(parts) if font_is_installed(family, [p])), 0)
            chosen = faces[part_idx][1] if part_idx < len(faces) else faces[0][1]
            if consider(chosen):
                return chosen

    if best is None and family and family not in _WARNED_MISSING_FONTS:
        _WARNED_MISSING_FONTS.add(family)
        print(f"[slide_kit] PIL font {family!r} not found; falling back to glyph estimate", file=sys.stderr)
    return best


def optical_center_y(
    text: str,
    box_top: float,
    box_height: float,
    *,
    family: str = "Microsoft YaHei",
    size_px: float = 24.0,
    weight: int = 400,
) -> float:
    """Return the exact SVG baseline y that optically centers rendered glyph ink in [box_top, box_top + box_height]."""
    center = box_top + box_height / 2.0
    font = load_pil_font(family, size_px, weight)
    if font is None or not text.strip():
        return round(center + size_px * 0.35, 2)
    _, top, _, bottom = font.getbbox(text, anchor="ls")
    return round(center - (top + bottom) / 2.0, 2)


def measure_text_width(text: str, *, family: str = "Microsoft YaHei", size_px: float = 18.0, weight: int = 400) -> float:
    font = load_pil_font(family, size_px, weight)
    if font is not None:
        return float(font.getlength(text))
    return sum(size_px * (1.0 if ord(ch) > 127 else 0.56) for ch in text)


def wrap_cjk_text(
    text: str,
    max_width_px: float,
    *,
    family: str = "Microsoft YaHei",
    size_px: float = 18.0,
    weight: int = 400,
) -> list[str]:
    """Wrap CJK/Latin text using measured glyph advance width, preventing punctuation starts and 1-char widows."""
    font = load_pil_font(family, size_px, weight)

    def width(s: str) -> float:
        return float(font.getlength(s)) if font is not None else sum(size_px * (1.0 if ord(c) > 127 else 0.56) for c in s)

    tokens: list[str] = []
    for tok in _WORD_RE.findall(text):
        if tokens and tok in _NO_LINE_START and not tokens[-1].endswith("\n"):
            tokens[-1] += tok
        elif tokens and tokens[-1] in _NO_LINE_END:
            tokens[-1] += tok
        else:
            tokens.append(tok)

    lines: list[str] = []
    cur = ""
    for tok in tokens:
        if tok in ("\n", "\r", "\r\n"):
            lines.append(cur.rstrip())
            cur = ""
            continue
        if cur and width(cur + tok) > max_width_px:
            lines.append(cur.rstrip())
            cur = tok.lstrip()
        else:
            cur += tok
    if cur or not lines:
        lines.append(cur.rstrip())

    # Prevent single-character CJK orphan on last line when penultimate line has spare room
    if len(lines) >= 2 and len(lines[-1].strip()) == 1 and len(lines[-2]) >= 4:
        moved = lines[-2][-1]
        if moved not in _NO_LINE_END and width(moved + lines[-1]) <= max_width_px:
            lines[-2] = lines[-2][:-1]
            lines[-1] = moved + lines[-1]
    return lines


def center_in_box(
    text: str,
    box: tuple[float, float, float, float],
    *,
    family: str = "Microsoft YaHei",
    size_px: float = 24.0,
    weight: int = 400,
    fill: str = "#0F172A",
    align: str = "center",
    pad_x: float = 12.0,
    element_id: str | None = None,
) -> str:
    """Emit an SVG <text> optically centered vertically inside ``box=(x, y, w, h)``."""
    x, y, w, h = box
    baseline = optical_center_y(text, y, h, family=family, size_px=size_px, weight=weight)
    if align == "center":
        tx, anchor = x + w / 2.0, "middle"
    elif align == "right":
        tx, anchor = x + w - pad_x, "end"
    else:
        tx, anchor = x + pad_x, "start"
    id_attr = f' id="{escape(element_id, quote=True)}"' if element_id else ""
    fw = f' font-weight="{weight}"' if weight != 400 else ""
    return (
        f'<text{id_attr} x="{tx:.1f}" y="{baseline:.2f}" text-anchor="{anchor}" '
        f'font-family="{escape(family, quote=True)}" font-size="{size_px:g}"{fw} fill="{fill}">'
        f"{escape(text)}</text>"
    )


def multiline_text(
    lines: Sequence[str],
    *,
    x: float,
    y: float,
    line_height_px: float,
    family: str = "Microsoft YaHei",
    size_px: float = 18.0,
    fill: str = "#0F172A",
    weight: int = 400,
    align: str = "left",
    element_id: str | None = None,
    indent: str = "",
) -> str:
    """Emit a single reflowable SVG <text> using positional <tspan> lines for text_flow='reflow'."""
    if not lines:
        return ""
    id_attr = f' id="{escape(element_id, quote=True)}"' if element_id else ""
    fw = f' font-weight="{weight}"' if weight != 400 else ""
    anchor = ' text-anchor="middle"' if align == "center" else (' text-anchor="end"' if align == "right" else "")
    head = (
        f'{indent}<text{id_attr} x="{x:.1f}" y="{y:.1f}"{anchor} '
        f'font-family="{escape(family, quote=True)}" font-size="{size_px:g}"{fw} fill="{fill}">'
    )
    if len(lines) == 1:
        return f"{head}{escape(lines[0])}</text>"
    spans = [f'<tspan x="{x:.1f}">{escape(lines[0])}</tspan>']
    for line in lines[1:]:
        spans.append(f'<tspan x="{x:.1f}" dy="{line_height_px:g}">{escape(line)}</tspan>')
    return f"{head}{''.join(spans)}</text>"


def format_hanging_quote(
    quote: str,
    *,
    x: float,
    y: float,
    max_width_px: float,
    family: str = "Microsoft YaHei",
    size_px: float = 20.0,
    line_height_px: float | None = None,
    fill: str = "#0F172A",
    quote_color: str = "#0F766E",
) -> str:
    """Render a Chinese quote with optical hanging opening quotation mark so body edges align cleanly."""
    clean = quote.strip().lstrip("“\"").rstrip("”\"").strip()
    lh = line_height_px or round(size_px * 1.5, 1)
    lines = wrap_cjk_text(f"{clean}”", max_width_px, family=family, size_px=size_px)
    hang_x = x - size_px * 0.55
    parts = [
        '<g class="hanging-quote">',
        f'  <text x="{hang_x:.1f}" y="{y:.1f}" font-family="{escape(family, quote=True)}" '
        f'font-size="{size_px:g}" font-weight="700" fill="{quote_color}">“</text>',
        multiline_text(lines, x=x, y=y, line_height_px=lh, family=family, size_px=size_px, fill=fill, indent="  "),
        "</g>",
    ]
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# 9 Anti-AI-Slop Business SVG Components
# ---------------------------------------------------------------------------


def asymmetric_cover(
    title: str,
    subtitle: str,
    *,
    kicker: str = "",
    meta: str = "",
    preset: Mapping[str, Any],
) -> str:
    """Component 1: Asymmetric dark/editorial cover breaking centered boilerplate slides."""
    pal = preset["palette"]
    fonts = preset["fonts"]
    bg_dark = pal.get("bg_dark", "#0F172A")
    accent = pal["accent_primary"]
    accent2 = pal.get("accent_secondary", "#1D4ED8")
    title_lines = wrap_cjk_text(title, 760, family=fonts["heading"], size_px=48, weight=700)[:3]
    parts = [
        f'<rect width="1280" height="720" fill="{bg_dark}"/>',
        f'<polygon points="920,0 1280,0 1280,720 820,720" fill="{accent}"/>',
        f'<polygon points="960,0 1280,0 1280,720 880,720" fill="{accent2}" opacity="0.28"/>',
        f'<rect x="72" y="140" width="8" height="220" rx="4" fill="{accent}"/>',
    ]
    if kicker:
        parts.append(
            f'<text x="104" y="168" font-family="{escape(fonts["data"], quote=True)}" '
            f'font-size="16" font-weight="700" letter-spacing="2" fill="#94A3B8">{escape(kicker.upper())}</text>'
        )
    if title_lines:
        parts.append(
            multiline_text(title_lines, x=104, y=232, line_height_px=64, family=fonts["heading"], size_px=48, weight=700, fill="#FFFFFF")
        )
    sub_y = 248 + len(title_lines) * 64
    sub_lines = wrap_cjk_text(subtitle, 720, family=fonts["body"], size_px=22)[:2]
    if sub_lines:
        parts.append(
            multiline_text(sub_lines, x=104, y=sub_y, line_height_px=34, family=fonts["body"], size_px=22, fill="#CBD5E1")
        )
    if meta:
        parts.append('<line x1="104" y1="610" x2="760" y2="610" stroke="#334155" stroke-width="1"/>')
        parts.append(
            f'<text x="104" y="648" font-family="{escape(fonts["body"], quote=True)}" '
            f'font-size="16" fill="#94A3B8">{escape(meta)}</text>'
        )
    return "\n".join(parts)


def diagonal_header(section_tag: str, title: str, *, preset: Mapping[str, Any], subtitle: str = "") -> str:
    """Component 2: Slanted chapter badge + strong action title + crisp hairline rule."""
    pal = preset["palette"]
    fonts = preset["fonts"]
    parts = [
        f'<polygon points="72,36 226,36 212,68 72,68" fill="{pal["accent_primary"]}"/>',
        center_in_box(section_tag, (72, 36, 140, 32), family=fonts["data"], size_px=14, weight=700, fill="#FFFFFF"),
        f'<text x="72" y="114" font-family="{escape(fonts["heading"], quote=True)}" '
        f'font-size="32" font-weight="700" fill="{pal["text_primary"]}">{escape(title)}</text>',
    ]
    if subtitle:
        parts.append(
            f'<text x="72" y="144" font-family="{escape(fonts["body"], quote=True)}" '
            f'font-size="16" fill="{pal["text_secondary"]}">{escape(subtitle)}</text>'
        )
    rule_y = 158 if subtitle else 132
    parts.append(f'<line x1="72" y1="{rule_y}" x2="1208" y2="{rule_y}" stroke="{pal.get("border", "#CBD5E1")}" stroke-width="1.5"/>')
    return "\n".join(parts)


def kpi_spotlight(
    value: str,
    label: str,
    *,
    delta: str = "",
    box: tuple[float, float, float, float],
    preset: Mapping[str, Any],
    dark: bool = False,
) -> str:
    """Component 3: High-impact oversized KPI spotlight card with optical vertical centering."""
    x, y, w, h = box
    pal = preset["palette"]
    fonts = preset["fonts"]
    bg = pal.get("bg_dark", "#0F172A") if dark else pal["bg_surface"]
    fg = "#FFFFFF" if dark else pal["text_primary"]
    sub = "#CBD5E1" if dark else pal["text_secondary"]
    accent = pal["accent_primary"]
    parts = [
        f'<g class="kpi-spotlight">',
        f'  <rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{bg}" stroke="{pal.get("border", "#CBD5E1")}" stroke-width="{0 if dark else 1}"/>',
        f'  <rect x="{x}" y="{y}" width="6" height="{h}" rx="3" fill="{accent}"/>',
        "  " + center_in_box(value, (x + 20, y + 18, w - 40, h * 0.52), family=fonts["data"], size_px=48, weight=700, fill=fg, align="left"),
        "  " + center_in_box(label, (x + 20, y + h * 0.62, w - 40, h * 0.28), family=fonts["body"], size_px=17, fill=sub, align="left"),
    ]
    if delta:
        parts.append(
            f'  <rect x="{x + w - 116}" y="{y + 18}" width="96" height="28" rx="14" fill="{accent}"/>'
        )
        parts.append(
            "  " + center_in_box(delta, (x + w - 116, y + 18, 96, 28), family=fonts["data"], size_px=13, weight=700, fill="#FFFFFF")
        )
    parts.append("</g>")
    return "\n".join(parts)


def dual_compare(
    left_title: str,
    left_items: Sequence[str],
    right_title: str,
    right_items: Sequence[str],
    *,
    y: float = 176,
    height: float = 430,
    preset: Mapping[str, Any],
) -> str:
    """Component 4: Crisp two-column contrast layout breaking repetitive grey 3-card grids."""
    pal = preset["palette"]
    fonts = preset["fonts"]
    col_w = 550
    cols = [
        (72, left_title, left_items, pal["text_secondary"], "#F1F5F9"),
        (658, right_title, right_items, pal["accent_primary"], pal["bg_surface"]),
    ]
    parts = ['<g class="dual-compare">']
    for cx, title, items, bar_color, bg in cols:
        parts.append(f'  <rect x="{cx}" y="{y}" width="{col_w}" height="{height}" rx="10" fill="{bg}" stroke="{pal.get("border", "#CBD5E1")}" stroke-width="1"/>')
        parts.append(f'  <rect x="{cx}" y="{y}" width="{col_w}" height="6" rx="3" fill="{bar_color}"/>')
        parts.append(
            f'  <text x="{cx + 28}" y="{y + 52}" font-family="{escape(fonts["heading"], quote=True)}" '
            f'font-size="22" font-weight="700" fill="{pal["text_primary"]}">{escape(title)}</text>'
        )
        cur_y = y + 96
        for item in items:
            wrapped = wrap_cjk_text(item, col_w - 72, family=fonts["body"], size_px=17)
            parts.append(f'  <circle cx="{cx + 34}" cy="{cur_y - 6}" r="4" fill="{bar_color}"/>')
            parts.append(
                multiline_text(
                    wrapped,
                    x=cx + 50,
                    y=cur_y,
                    line_height_px=26,
                    family=fonts["body"],
                    size_px=17,
                    fill=pal["text_primary"],
                    indent="  ",
                )
            )
            cur_y += len(wrapped) * 26 + 18
    parts.append("</g>")
    return "\n".join(parts)


def stage_timeline(stages: Sequence[tuple[str, str]], *, y: float = 210, preset: Mapping[str, Any]) -> str:
    """Component 5: Horizontal milestone timeline with numbered badges and wrapped descriptions."""
    pal = preset["palette"]
    fonts = preset["fonts"]
    n = max(1, len(stages))
    total_w = 1136.0
    gap = 24.0
    card_w = (total_w - gap * (n - 1)) / n
    track_y = y + 26
    parts = [
        '<g class="stage-timeline">',
        f'  <line x1="96" y1="{track_y}" x2="1184" y2="{track_y}" stroke="{pal["accent_primary"]}" stroke-width="3"/>',
    ]
    for i, (title, desc) in enumerate(stages):
        cx = 72.0 + i * (card_w + gap)
        parts.append(f'  <circle cx="{cx + 26:.1f}" cy="{track_y}" r="22" fill="{pal["accent_primary"]}"/>')
        parts.append(
            "  " + center_in_box(f"{i + 1:02d}", (cx + 4, track_y - 22, 44, 44), family=fonts["data"], size_px=16, weight=700, fill="#FFFFFF")
        )
        parts.append(
            f'  <rect x="{cx:.1f}" y="{y + 68}" width="{card_w:.1f}" height="240" rx="8" '
            f'fill="{pal["bg_surface"]}" stroke="{pal.get("border", "#CBD5E1")}" stroke-width="1"/>'
        )
        parts.append(
            f'  <text x="{cx + 18:.1f}" y="{y + 108}" font-family="{escape(fonts["heading"], quote=True)}" '
            f'font-size="19" font-weight="700" fill="{pal["text_primary"]}">{escape(title)}</text>'
        )
        desc_lines = wrap_cjk_text(desc, card_w - 36, family=fonts["body"], size_px=15)[:5]
        if desc_lines:
            parts.append(
                multiline_text(
                    desc_lines,
                    x=cx + 18,
                    y=y + 144,
                    line_height_px=25,
                    family=fonts["body"],
                    size_px=15,
                    fill=pal["text_secondary"],
                    indent="  ",
                )
            )
    parts.append("</g>")
    return "\n".join(parts)


def media_caption_frame(
    x: float,
    y: float,
    width: float,
    height: float,
    caption: str,
    *,
    image_href: str | None = None,
    video_slot_id: str | None = None,
    preset: Mapping[str, Any],
) -> str:
    """Component 6: Media container with a dark caption safe-band for guaranteed readability."""
    fonts = preset["fonts"]
    band_h = 44.0
    media_h = height - band_h
    parts = ['<g class="media-caption-frame">']
    if video_slot_id:
        parts.append(
            f'  <rect data-video-slot="{escape(video_slot_id, quote=True)}" x="{x}" y="{y}" '
            f'width="{width}" height="{media_h:.1f}" fill="#1E293B"/>'
        )
    elif image_href:
        parts.append(
            f'  <image href="{escape(image_href, quote=True)}" x="{x}" y="{y}" '
            f'width="{width}" height="{media_h:.1f}" preserveAspectRatio="xMidYMid slice"/>'
        )
    else:
        parts.append(f'  <rect x="{x}" y="{y}" width="{width}" height="{media_h:.1f}" fill="#1E293B"/>')
    parts.append(f'  <rect x="{x}" y="{y + media_h:.1f}" width="{width}" height="{band_h:.1f}" fill="#0F172A"/>')
    parts.append(
        "  " + center_in_box(caption, (x, y + media_h, width, band_h), family=fonts["body"], size_px=15, fill="#F8FAFC", align="left", pad_x=16)
    )
    parts.append("</g>")
    return "\n".join(parts)


def bottom_takeaway_bar(text: str, *, page_label: str = "", preset: Mapping[str, Any]) -> str:
    """Component 7: Bottom conclusion strip with optional page number."""
    pal = preset["palette"]
    fonts = preset["fonts"]
    parts = [
        '<g class="takeaway-bar">',
        f'  <rect x="72" y="638" width="1136" height="50" rx="6" fill="{pal.get("bg_dark", "#0F172A")}"/>',
        f'  <rect x="72" y="638" width="6" height="50" rx="3" fill="{pal["accent_primary"]}"/>',
        "  " + center_in_box(text, (88, 638, 1020, 50), family=fonts["body"], size_px=16, weight=700, fill="#FFFFFF", align="left"),
    ]
    if page_label:
        parts.append(
            "  " + center_in_box(page_label, (1110, 638, 90, 50), family=fonts["data"], size_px=14, fill="#94A3B8", align="right")
        )
    parts.append("</g>")
    return "\n".join(parts)


def native_slot_rect(
    slot_type: str,
    slot_id: str,
    x: float,
    y: float,
    width: float,
    height: float,
    *,
    fill: str = "#E2E8F0",
) -> str:
    """Component 8: Emit a native chart/table/video placeholder rect for native_slots.py."""
    if slot_type not in {"chart", "table", "video"}:
        raise ValueError(f"Unsupported slot_type: {slot_type!r}")
    return (
        f'<rect id="slot_{escape(slot_id, quote=True)}" data-{slot_type}-slot="{escape(slot_id, quote=True)}" '
        f'x="{x:g}" y="{y:g}" width="{width:g}" height="{height:g}" fill="{fill}"/>'
    )


def vertical_toc_title(
    text: str,
    slot_rect: tuple[float, float, float, float],
    *,
    padding: tuple[float, float, float, float] = (8, 8, 8, 8),
    family: str = "Microsoft YaHei",
    size_px: float = 40.0,
    fill: str = "#0F172A",
    element_id: str = "toc-title",
) -> str:
    """Component 9: Vertical East-Asian directory title compiled to native OOXML vert='eaVert'."""
    x, y, w, h = slot_rect
    return (
        f'<text id="{escape(element_id, quote=True)}" data-writing-mode="vertical-rl" '
        f'data-slot-rect="{escape(json.dumps(list(slot_rect)), quote=True)}" '
        f'data-padding="{escape(json.dumps(list(padding)), quote=True)}" '
        f'x="{x + w / 2:.1f}" y="{y + h / 2:.1f}" text-anchor="middle" '
        f'font-family="{escape(family, quote=True)}" font-size="{size_px:g}" font-weight="700" fill="{fill}">'
        f"{escape(text)}</text>"
    )


class SlideCanvas:
    """Lightweight builder for authoring clean 1280x720 slide SVGs with slide_kit components."""

    def __init__(self, preset_name: str = "obsidian-teal", *, width: int = 1280, height: int = 720, fill_bg: bool = True) -> None:
        self.preset = resolve_preset(preset_name)
        self.width = width
        self.height = height
        self.elements: list[str] = []
        if fill_bg:
            self.elements.append(f'<rect width="{width}" height="{height}" fill="{self.preset["palette"]["bg_primary"]}"/>')

    def add(self, svg_fragment: str) -> "SlideCanvas":
        self.elements.append(svg_fragment)
        return self

    def render(self) -> str:
        body = "\n".join(self.elements)
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width}" height="{self.height}" '
            f'viewBox="0 0 {self.width} {self.height}">\n{body}\n</svg>\n'
        )
