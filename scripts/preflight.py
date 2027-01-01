#!/usr/bin/env python3
"""Zero-false-positive static preflight and lightweight workspace state helpers (outline.md / state.json / revision.md)."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Mapping, Sequence
from urllib.parse import unquote
from xml.etree import ElementTree as ET

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jsonschema

from scripts.build_pptx import BuildError, _select_slides
from scripts.media import probe_video
from scripts.native_slots import parse_svg_slots
from scripts.ppt_master_runtime import REPO_ROOT, validate_svg_project_gradients
from scripts.project_io import atomic, write_text

SPEC_SCHEMA_PATH = REPO_ROOT / "contracts" / "spec.schema.json"
HEX_RE = re.compile(r"^#([0-9A-Fa-f]{6})$")
HEX3_RE = re.compile(r"^#([0-9A-Fa-f]{3})$")
_TRANSLATE_RE = re.compile(r"translate\(\s*([+-]?[\d.]+)(?:[\s,]+([+-]?[\d.]+))?\s*\)")
_COMPLEX_TRANSFORM_RE = re.compile(r"\b(?:rotate|skewX|skewY|matrix)\s*\(", re.I)
_AXIS_TICK_RE = re.compile(
    r"^(?:[+＋−-]?[¥￥$]?\d+(?:[.,]\d+)?[%％万亿kKmMbB天月年日]?|Q[1-4]|FY\d{2,4}|\d{1,2}月|\d{4})$"
)
FORBIDDEN_SVG_TAGS = frozenset({"script", "foreignobject", "filter", "mask"})


@dataclass
class _Layer:
    kind: str  # "solid" | "complex"
    bbox: tuple[float, float, float, float]  # x1, y1, x2, y2
    color: str | None = None  # #RRGGBB for solid
    poly: list[tuple[float, float]] | None = None


def _norm_hex(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip()
    if HEX_RE.match(s):
        return s.upper()
    m3 = HEX3_RE.match(s)
    if m3:
        h = m3.group(1).upper()
        return f"#{h[0]*2}{h[1]*2}{h[2]*2}"
    named = {"white": "#FFFFFF", "black": "#000000"}
    return named.get(s.lower())


def _luminance(hex_color: str) -> float:
    r = int(hex_color[1:3], 16) / 255.0
    g = int(hex_color[3:5], 16) / 255.0
    b = int(hex_color[5:7], 16) / 255.0

    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = _luminance(fg_hex)
    l2 = _luminance(bg_hex)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


_STRICT_PX_RE = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+))(?:px)?\s*$", re.IGNORECASE)


def _num(raw: str | None, default: float = 0.0) -> float:
    if not raw:
        return default
    m = re.match(r"^\s*([+-]?[\d.]+)", raw)
    return float(m.group(1)) if m else default


def _strict_px(raw: str | None) -> float | None:
    """Parse a single plain pixel coordinate/length; return None for %, em, coordinate lists, or invalid text."""
    if raw is None:
        return None
    m = _STRICT_PX_RE.match(raw)
    return float(m.group(1)) if m else None


def _style_prop(node: ET.Element, name: str) -> str | None:
    val = node.get(name)
    if val is not None:
        return val
    style = node.get("style", "")
    for part in style.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            if k.strip().lower() == name.lower():
                return v.strip()
    return None


def _opacity(node: ET.Element, inherited: float = 1.0) -> float:
    op = inherited
    for attr in ("opacity", "fill-opacity"):
        raw = _style_prop(node, attr)
        if raw is not None:
            try:
                op *= float(raw)
            except ValueError:
                pass
    return op


def _parse_translate(transform: str | None) -> tuple[float, float, bool]:
    if not transform:
        return 0.0, 0.0, False
    is_complex = bool(_COMPLEX_TRANSFORM_RE.search(transform))
    tx = ty = 0.0
    for m in _TRANSLATE_RE.finditer(transform):
        tx += float(m.group(1))
        ty += float(m.group(2) or 0.0)
    return tx, ty, is_complex


def _is_convex_polygon(pts: list[tuple[float, float]]) -> bool:
    if len(pts) < 3:
        return False
    sign = 0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        x3, y3 = pts[(i + 2) % n]
        cross = (x2 - x1) * (y3 - y2) - (y2 - y1) * (x3 - x2)
        if abs(cross) < 1e-6:
            continue
        cur = 1 if cross > 0 else -1
        if sign == 0:
            sign = cur
        elif sign != cur:
            return False
    return sign != 0


def _point_in_polygon(px: float, py: float, pts: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        if ((y1 > py) != (y2 > py)) and (px < (x2 - x1) * (py - y1) / ((y2 - y1) or 1e-9) + x1):
            inside = not inside
    return inside


def _intersects(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _enclosed_in(text_box: tuple[float, float, float, float], layer: _Layer) -> bool:
    tx1, ty1, tx2, ty2 = text_box
    bx1, by1, bx2, by2 = layer.bbox
    if layer.poly is not None:
        corners = [(tx1, ty1), (tx2, ty1), (tx2, ty2), (tx1, ty2)]
        return all(_point_in_polygon(cx, cy, layer.poly) for cx, cy in corners)
    return tx1 >= bx1 - 1.0 and ty1 >= by1 - 1.0 and tx2 <= bx2 + 1.0 and ty2 <= by2 + 1.0


def _estimate_text_box(node: ET.Element, ox: float, oy: float) -> tuple[float, float, float, float] | None:
    text = "".join(node.itertext()).strip()
    if not text:
        return None
    fs = _num(_style_prop(node, "font-size"), 18.0)
    x = ox + _num(node.get("x"), 0.0)
    y = oy + _num(node.get("y"), 0.0)
    tspans = [c for c in node if c.tag.split("}")[-1].lower() == "tspan"]
    if tspans:
        line_texts = ["".join(t.itertext()).strip() for t in tspans if "".join(t.itertext()).strip()]
        width = max(
            (sum(fs * (1.0 if ord(ch) > 127 else 0.58) for ch in lt) for lt in line_texts),
            default=0.0,
        )
        total_dy = sum(_strict_px(t.get("dy")) or 0.0 for t in tspans if t.get("dy") is not None)
    else:
        width = sum(fs * (1.0 if ord(ch) > 127 else 0.58) for ch in text)
        total_dy = 0.0
    anchor = (_style_prop(node, "text-anchor") or "start").lower()
    if anchor == "middle":
        x1, x2 = x - width / 2.0, x + width / 2.0
    elif anchor == "end":
        x1, x2 = x - width, x
    else:
        x1, x2 = x, x + width
    y1, y2 = y - fs * 0.85, y + max(0.0, total_dy) + fs * 0.2
    return (x1, y1, x2, y2)


def _tspan_layout_is_uncertain(node: ET.Element, parent_fg: str | None) -> bool:
    """Return True if <text>/<tspan> has non-px coordinates, coordinate lists, or varying child position/style."""
    for attr in ("x", "y"):
        raw = node.get(attr)
        if raw is not None and _strict_px(raw) is None:
            return True
    for attr in ("dx", "dy"):
        raw = node.get(attr)
        if raw is not None:
            val = _strict_px(raw)
            if val is None or abs(val) > 1e-6:
                return True
    parent_fs_raw = _style_prop(node, "font-size")
    if parent_fs_raw is not None and _strict_px(parent_fs_raw) is None:
        return True

    children = list(node)
    if not children:
        return False
    if (node.text or "").strip():
        return True
    base_x = _strict_px(node.get("x"))
    parent_fs = _strict_px(parent_fs_raw) if parent_fs_raw is not None else 18.0
    parent_anchor = (_style_prop(node, "text-anchor") or "start").lower()
    for child in children:
        if child.tag.split("}")[-1].lower() != "tspan" or len(child) > 0 or (child.tail or "").strip():
            return True
        if child.get("y") is not None or child.get("transform") or child.get("visibility") or child.get("display"):
            return True
        if child.get("dx") is not None:
            cdx = _strict_px(child.get("dx"))
            if cdx is None or abs(cdx) > 1e-6:
                return True
        if child.get("dy") is not None:
            cdy = _strict_px(child.get("dy"))
            if cdy is None or cdy < 0:
                return True
        if child.get("x") is not None:
            cx = _strict_px(child.get("x"))
            if cx is None or base_x is None or abs(cx - base_x) > 1e-6:
                return True
        c_fill = _style_prop(child, "fill")
        if c_fill is not None and _norm_hex(c_fill) != parent_fg:
            return True
        if _opacity(child, 1.0) < 0.99:
            return True
        c_fs = _style_prop(child, "font-size")
        if c_fs is not None:
            cfs = _strict_px(c_fs)
            if cfs is None or abs(cfs - parent_fs) > 1e-6:
                return True
        c_anchor = _style_prop(child, "text-anchor")
        if c_anchor is not None and c_anchor.lower() != parent_anchor:
            return True
    return False


def _check_solid_contrast_on_svg(
    root: ET.Element, canvas_w: float, canvas_h: float
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Block ONLY 100%-certain solid-fill low-contrast text (< 3.0). Zero false positives on complex/gradient/photo/diagonal BGs."""
    layers: list[_Layer] = []
    errors: list[dict[str, Any]] = []
    checked_count = 0
    total_text_count = 0

    def walk(node: ET.Element, ox: float, oy: float, inherited_op: float, inherited_complex: bool) -> None:
        nonlocal checked_count, total_text_count
        tag = node.tag.split("}")[-1].lower()
        if tag == "defs" or node.get("visibility") == "hidden" or node.get("display") == "none":
            return
        dx, dy, local_complex = _parse_translate(node.get("transform"))
        cx, cy = ox + dx, oy + dy
        is_complex = inherited_complex or local_complex
        op = _opacity(node, inherited_op)

        if tag == "rect":
            x, y, w, h = cx + _num(node.get("x")), cy + _num(node.get("y")), _num(node.get("width")), _num(node.get("height"))
            fill = _style_prop(node, "fill")
            if w > 0 and h > 0 and fill and fill.lower() != "none":
                hex_c = _norm_hex(fill)
                if hex_c and op >= 0.99 and not is_complex:
                    layers.append(_Layer("solid", (x, y, x + w, y + h), color=hex_c))
                else:
                    layers.append(_Layer("complex", (x, y, x + w, y + h)))
        elif tag == "circle":
            x, y, r = cx + _num(node.get("cx")), cy + _num(node.get("cy")), _num(node.get("r"))
            fill = _style_prop(node, "fill")
            if r > 0 and fill and fill.lower() != "none":
                hex_c = _norm_hex(fill)
                inscribed = r / math.sqrt(2.0)
                if hex_c and op >= 0.99 and not is_complex:
                    # Inscribed square is 100% solid inside the circle; outer ring marked complex only if text falls outside
                    layers.append(_Layer("complex", (x - r, y - r, x + r, y + r)))
                    layers.append(_Layer("solid", (x - inscribed, y - inscribed, x + inscribed, y + inscribed), color=hex_c))
                else:
                    layers.append(_Layer("complex", (x - r, y - r, x + r, y + r)))
        elif tag == "polygon":
            raw_pts = re.findall(r"([+-]?[\d.]+)[\s,]+([+-]?[\d.]+)", node.get("points", ""))
            pts = [(cx + float(px), cy + float(py)) for px, py in raw_pts]
            fill = _style_prop(node, "fill")
            if len(pts) >= 3 and fill and fill.lower() != "none":
                xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                bbox = (min(xs), min(ys), max(xs), max(ys))
                hex_c = _norm_hex(fill)
                if hex_c and op >= 0.99 and not is_complex and _is_convex_polygon(pts):
                    layers.append(_Layer("solid", bbox, color=hex_c, poly=pts))
                else:
                    layers.append(_Layer("complex", bbox))
        elif tag in {"path", "ellipse", "image", "use"}:
            # Conservative: treat images/paths/ellipses as complex background layers so we never false-positive
            fill = _style_prop(node, "fill")
            if tag == "image" or (fill and fill.lower() != "none"):
                x = cx + _num(node.get("x"), 0.0)
                y = cy + _num(node.get("y"), 0.0)
                w = _num(node.get("width"), canvas_w)
                h = _num(node.get("height"), canvas_h)
                layers.append(_Layer("complex", (x, y, x + w, y + h)))
        elif tag == "text":
            fg_hex = _norm_hex(_style_prop(node, "fill"))
            tbox = _estimate_text_box(node, cx, cy)
            if tbox is not None:
                total_text_count += 1
            if fg_hex and tbox and op >= 0.99 and not is_complex and not _tspan_layout_is_uncertain(node, fg_hex):
                # Find the topmost layer that intersects the text bbox
                resolved_bg: str | None = None
                for layer in reversed(layers):
                    if not _intersects(tbox, layer.bbox):
                        continue
                    if layer.kind == "complex":
                        # Complex/gradient/photo/diagonal layer touches the text -> zero false positives!
                        resolved_bg = None
                        break
                    if _enclosed_in(tbox, layer):
                        resolved_bg = layer.color
                        break
                    # Partial overlap with a solid shape edge (e.g. diagonal seam) -> treat as complex
                    resolved_bg = None
                    break
                if resolved_bg is not None:
                    checked_count += 1
                    ratio = contrast_ratio(fg_hex, resolved_bg)
                    if ratio < 3.0:
                        snippet = "".join(node.itertext()).strip()[:32]
                        errors.append(
                            {
                                "code": "LOW_CONTRAST_SOLID_ERROR",
                                "message": f"Text {snippet!r} ({fg_hex}) on solid {resolved_bg} has contrast {ratio:.2f}:1 (< 3.0)",
                                "contrast": round(ratio, 2),
                                "fg": fg_hex,
                                "bg": resolved_bg,
                            }
                        )
        for child in node:
            walk(child, cx, cy, op, is_complex)

    walk(root, 0.0, 0.0, 1.0, False)
    return errors, {"checked": checked_count, "total": total_text_count}


def preflight_svg(
    svg_path: str | Path,
    *,
    expected_canvas: tuple[int, int] | None = None,
    slide_spec: Mapping[str, Any] | None = None,
    deck_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Run zero-false-positive static preflight on a single slide SVG."""
    path = Path(svg_path).resolve()
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    if not path.is_file():
        return {"ok": False, "errors": [{"code": "MISSING_SVG", "message": f"SVG not found: {path}"}], "warnings": []}

    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        return {"ok": False, "errors": [{"code": "XML_PARSE_ERROR", "message": str(exc)}], "warnings": []}

    w = _num(root.get("width"))
    h = _num(root.get("height"))
    if expected_canvas and (round(w), round(h)) != expected_canvas:
        errors.append(
            {"code": "CANVAS_MISMATCH", "message": f"SVG canvas {round(w)}x{round(h)} != expected {expected_canvas[0]}x{expected_canvas[1]}"}
        )

    # Check forbidden tags, local images, fragmented textboxes (excluding axis ticks), and media count
    has_visual_media = False
    fragmented_candidates = 0
    for node in root.iter():
        tag = node.tag.split("}")[-1].lower()
        if tag in FORBIDDEN_SVG_TAGS:
            errors.append({"code": "FORBIDDEN_SVG_TAG", "message": f"Forbidden SVG tag <{tag}>"})
        for k, v in node.attrib.items():
            if "javascript:" in v.lower():
                errors.append({"code": "FORBIDDEN_SCRIPT_URI", "message": f"Forbidden javascript: URI in {k}"})
            if tag == "image" and k.split("}")[-1] == "href":
                href = v.strip()
                has_visual_media = True
                if href and not href.startswith(("data:", "http://", "https://", "#")):
                    target = (path.parent / unquote(href)).resolve()
                    if not target.is_file():
                        errors.append({"code": "MISSING_LOCAL_IMAGE", "message": f"Referenced image missing: {href}"})
        if node.get("data-icon") or node.get("data-chart-slot") or node.get("data-table-slot") or node.get("data-video-slot"):
            has_visual_media = True
        if tag == "text":
            txt = "".join(node.itertext()).strip()
            role = (node.get("data-role") or "").lower()
            if txt and role != "axis-tick" and not _AXIS_TICK_RE.match(txt) and len(txt) <= 4:
                fragmented_candidates += 1

    # Vendored gradient geometry check
    for g_err in validate_svg_project_gradients(path):
        errors.append({"code": "GRADIENT_ERROR", "message": g_err})

    # Solid-only low contrast check (< 3.0)
    contrast_errors, contrast_coverage = _check_solid_contrast_on_svg(root, w or 1280.0, h or 720.0)
    errors.extend(contrast_errors)

    # Native slots check (including video aspect ratio > 5% warning)
    native_slots = (slide_spec or {}).get("native_slots") or {}
    if native_slots.get("charts") or native_slots.get("tables") or native_slots.get("videos"):
        has_visual_media = True
    if native_slots.get("videos") and deck_dir is not None:
        svg_slots = parse_svg_slots(path)
        for vid_id, vcfg in native_slots["videos"].items():
            box = svg_slots.get(("video", vid_id))
            if box is None:
                errors.append({"code": "MISSING_VIDEO_SLOT", "message": f"Missing <rect data-video-slot='{vid_id}'>"})
                continue
            vpath = (Path(deck_dir) / str(vcfg["source"])).resolve()
            if not vpath.is_file():
                errors.append({"code": "MISSING_VIDEO_FILE", "message": f"Video file not found: {vcfg['source']}"})
                continue
            meta = probe_video(vpath)
            vid_ar = meta.get("aspect_ratio")
            if vid_ar:
                slot_ar = box.width / box.height
                if abs(slot_ar - vid_ar) / vid_ar > 0.05:
                    warnings.append(
                        {
                            "code": "VIDEO_ASPECT_RATIO_WARNING",
                            "message": (
                                f"Video slot {vid_id!r} aspect {slot_ar:.3f} differs >5% from source video aspect {vid_ar:.3f}"
                            ),
                        }
                    )

    if fragmented_candidates >= 12:
        warnings.append(
            {
                "code": "FRAGMENTED_TEXTBOX_WARNING",
                "message": f"{fragmented_candidates} isolated short non-tick text nodes found; consider grouping into paragraphs",
            }
        )
    if not has_visual_media and (slide_spec or {}).get("layout_pattern") not in {"cover", "section_divider", "closing"}:
        warnings.append(
            {
                "code": "ZERO_MEDIA_WARNING",
                "message": "Slide has no local image, icon, chart, table, or video element",
            }
        )

    return {
        "ok": len(errors) == 0,
        "file": str(path),
        "solid_contrast_coverage": contrast_coverage,
        "errors": errors,
        "warnings": warnings,
    }


def preflight_deck(
    deck_dir: str | Path,
    *,
    slides: str | Sequence[int] | None = None,
    pilot: bool = False,
) -> dict[str, Any]:
    """Validate spec.json schema + run preflight on selected non-preserved slides."""
    deck = Path(deck_dir).expanduser().resolve()
    spec_path = deck / "spec.json" if (deck / "spec.json").is_file() else deck / "03_spec.json"
    if not spec_path.is_file():
        return {"ok": False, "errors": [{"code": "MISSING_SPEC", "message": f"spec.json not found in {deck}"}], "warnings": []}

    spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    schema = json.loads(SPEC_SCHEMA_PATH.read_text(encoding="utf-8"))
    v = jsonschema.Draft202012Validator(schema)
    schema_errors = [
        {"code": "SCHEMA_ERROR", "message": f"{'/'.join(str(p) for p in e.path) or '/'}: {e.message}"}
        for e in sorted(v.iter_errors(spec), key=lambda e: list(e.path))
    ]
    if schema_errors:
        return {"ok": False, "errors": schema_errors, "warnings": []}

    try:
        selected_entries, _ = _select_slides(spec, slides=slides, pilot=pilot)
    except (BuildError, ValueError) as exc:
        return {"ok": False, "errors": [{"code": "SLIDE_SELECTION_ERROR", "message": str(exc)}], "warnings": []}

    slides_dir = deck / "slides" if (deck / "slides").is_dir() else deck / "04_slides"
    canvas = (int(spec["canvas"]["width_px"]), int(spec["canvas"]["height_px"]))
    all_errors: list[dict[str, Any]] = []
    all_warnings: list[dict[str, Any]] = []
    slides_checked: list[int] = []
    total_contrast_checked = 0
    total_text_nodes = 0
    uncovered_slides: list[int] = []

    for entry in selected_entries:
        if entry.get("preserve_original"):
            continue
        snum = int(entry["slide_number"])
        slides_checked.append(snum)
        svg_name = entry.get("output_svg")
        if not svg_name:
            all_errors.append({"slide_number": snum, "code": "MISSING_SVG", "message": "output_svg required for non-preserved slide"})
            continue
        res = preflight_svg(slides_dir / svg_name, expected_canvas=canvas, slide_spec=entry, deck_dir=deck)
        cov = res.get("solid_contrast_coverage") or {}
        c_checked = int(cov.get("checked", 0))
        c_total = int(cov.get("total", 0))
        total_contrast_checked += c_checked
        total_text_nodes += c_total
        if c_total > 0 and c_checked == 0:
            uncovered_slides.append(snum)
        for err in res["errors"]:
            all_errors.append({"slide_number": snum, **err})
        for warn in res["warnings"]:
            all_warnings.append({"slide_number": snum, **warn})

    return {
        "ok": len(all_errors) == 0,
        "slides_checked": slides_checked,
        "solid_contrast_coverage": {
            "checked": total_contrast_checked,
            "total": total_text_nodes,
            "uncovered_slides": uncovered_slides,
        },
        "errors": all_errors,
        "warnings": all_warnings,
    }


# ---------------------------------------------------------------------------
# Lightweight human-in-the-loop state helpers (NO approval regexes, NO sqlite!)
# ---------------------------------------------------------------------------


def update_state(deck_dir: str | Path, **fields: Any) -> dict[str, Any]:
    """Update lightweight state.json (e.g. gate1_approved=True, gate2_approved=True)."""
    deck = Path(deck_dir).expanduser().resolve()
    state_path = deck / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8-sig")) if state_path.is_file() else {}
    state.update(fields)
    atomic(state_path, state)
    return state


def append_revision_directive(deck_dir: str | Path, directive: str) -> Path:
    """Append a verbatim user revision request as a markdown checklist item in revision.md."""
    deck = Path(deck_dir).expanduser().resolve()
    rev_path = deck / "revision.md"
    existing = rev_path.read_text(encoding="utf-8") if rev_path.is_file() else "# Revision Directives\n\n"
    line = f"- [ ] {directive.strip()}\n"
    write_text(rev_path, existing + line)
    return rev_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path, help="Deck directory or single .svg file")
    grp = parser.add_mutually_exclusive_group()
    grp.add_argument("--slides", help="Slide numbers/ranges for deck preflight, e.g. 1,4,7")
    grp.add_argument("--pilot", action="store_true", help="Preflight pilot_slides only")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    target = args.target.expanduser().resolve()
    if target.is_file():
        if args.pilot or args.slides:
            print("ERROR: --pilot and --slides require a deck directory, not a single SVG", file=sys.stderr)
            return 2
        res = preflight_svg(target)
    else:
        res = preflight_deck(target, slides=args.slides, pilot=args.pilot)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        status = "PASS" if res["ok"] else "FAIL"
        cov = res.get("solid_contrast_coverage")
        cov_str = f" solid_contrast_checked={cov['checked']}/{cov['total']}" if cov else ""
        print(f"[{status}] errors={len(res['errors'])} warnings={len(res['warnings'])}{cov_str}")
        if cov and cov.get("uncovered_slides"):
            print(f"  INFO  solid_contrast uncovered slides (inspect in rendered PNGs): {cov['uncovered_slides']}")
        for item in res["errors"]:
            print(f"  ERROR [{item['code']}] {item['message']}", file=sys.stderr)
        for item in res["warnings"]:
            print(f"  WARN  [{item['code']}] {item['message']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
