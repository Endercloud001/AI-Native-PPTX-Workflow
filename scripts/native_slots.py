"""Unified native OOXML object slot injector: charts (c:chart), tables (a:tbl), and videos (a:videoFile + p14:media).

Operates strictly via python-pptx after SVG->DrawingML conversion without modifying third_party/ppt_master/.
"""
from __future__ import annotations

from dataclasses import dataclass
import io
import mimetypes
from pathlib import Path
import re
import tempfile
from typing import Any, Mapping, Sequence
from xml.etree import ElementTree as ET

from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Emu, Pt

from scripts.choreography import merge_video_timing
from scripts.media import extract_poster, probe_video

EMU_PER_PX = 9525
_TRANSLATE_RE = re.compile(r"translate\(\s*([+-]?[\d.]+)(?:[\s,]+([+-]?[\d.]+))?\s*\)")

CHART_KIND_MAP: dict[str, XL_CHART_TYPE] = {
    "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
    "bar": XL_CHART_TYPE.BAR_CLUSTERED,
    "line": XL_CHART_TYPE.LINE_MARKERS,
    "doughnut": XL_CHART_TYPE.DOUGHNUT,
    "pie": XL_CHART_TYPE.PIE,
}

ALIGN_MAP: dict[str, PP_ALIGN] = {
    "left": PP_ALIGN.LEFT,
    "center": PP_ALIGN.CENTER,
    "right": PP_ALIGN.RIGHT,
}

DEFAULT_CHART_COLORS = ("#0F766E", "#1D4ED8", "#D97706", "#DC2626", "#7C3AED", "#0891B2")


class NativeSlotError(RuntimeError):
    """Raised when a declared native slot cannot be located or injected."""


@dataclass(frozen=True)
class SlotBox:
    slot_type: str  # chart | table | video
    slot_id: str
    x: float
    y: float
    width: float
    height: float
    svg_id: str | None = None


def _rgb(hex_color: str, fallback: str = "#0F172A") -> RGBColor:
    val = (hex_color or fallback).strip().lstrip("#")
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", val):
        val = fallback.lstrip("#")
    return RGBColor(int(val[0:2], 16), int(val[2:4], 16), int(val[4:6], 16))


def _num(raw: str | None, default: float = 0.0) -> float:
    if not raw:
        return default
    m = re.match(r"^\s*([+-]?[\d.]+)", raw)
    return float(m.group(1)) if m else default


def _parse_translate(transform: str | None) -> tuple[float, float]:
    if not transform:
        return 0.0, 0.0
    tx = ty = 0.0
    for m in _TRANSLATE_RE.finditer(transform):
        tx += float(m.group(1))
        ty += float(m.group(2) or 0.0)
    return tx, ty


def parse_svg_slots(svg_path: str | Path) -> dict[tuple[str, str], SlotBox]:
    """Extract all ``data-chart-slot``, ``data-table-slot``, and ``data-video-slot`` boxes from an SVG."""
    root = ET.parse(svg_path).getroot()
    found: dict[tuple[str, str], SlotBox] = {}

    def walk(node: ET.Element, ox: float, oy: float) -> None:
        dx, dy = _parse_translate(node.get("transform"))
        cx, cy = ox + dx, oy + dy
        tag = node.tag.split("}")[-1].lower()
        if tag == "rect":
            for stype, attr in (
                ("chart", "data-chart-slot"),
                ("table", "data-table-slot"),
                ("video", "data-video-slot"),
            ):
                sid = node.get(attr)
                if sid:
                    w = _num(node.get("width"))
                    h = _num(node.get("height"))
                    if w <= 0 or h <= 0:
                        raise NativeSlotError(f"{svg_path}: slot {attr}={sid!r} must have positive width and height")
                    found[(stype, sid)] = SlotBox(
                        slot_type=stype,
                        slot_id=sid,
                        x=cx + _num(node.get("x")),
                        y=cy + _num(node.get("y")),
                        width=w,
                        height=h,
                        svg_id=node.get("id"),
                    )
        for child in node:
            walk(child, cx, cy)

    walk(root, 0.0, 0.0)
    return found


def _remove_placeholder_shape(slide: Any, box: SlotBox) -> bool:
    left = round(box.x * EMU_PER_PX)
    top = round(box.y * EMU_PER_PX)
    width = round(box.width * EMU_PER_PX)
    height = round(box.height * EMU_PER_PX)
    tol = EMU_PER_PX * 3

    target_shape = None
    if box.svg_id:
        for shape in slide.shapes:
            if shape.name == box.svg_id:
                target_shape = shape
                break
    if target_shape is None:
        for shape in slide.shapes:
            if getattr(shape, "has_chart", False) or getattr(shape, "has_table", False):
                continue
            try:
                if (
                    abs(int(shape.left) - left) <= tol
                    and abs(int(shape.top) - top) <= tol
                    and abs(int(shape.width) - width) <= tol
                    and abs(int(shape.height) - height) <= tol
                ):
                    target_shape = shape
                    break
            except Exception:
                continue
    if target_shape is not None:
        sp = target_shape._element
        parent = sp.getparent()
        if parent is not None:
            parent.remove(sp)
            return True
    return False


def _series_header_with_unit(name: str, unit: str) -> str:
    raw = name.strip()
    u = unit.strip()
    if not u:
        return raw
    if f"（{u}）" in raw or f"({u})" in raw:
        return raw
    return f"{raw}（{u}）"


def _title_declares_unit(title: str, unit_str: str) -> bool:
    if not title or not unit_str:
        return False
    if f"（{unit_str}）" in title or f"({unit_str})" in title:
        return True
    return re.search(rf"(?:单位|unit)\s*[：:]\s*{re.escape(unit_str)}(?:\s|[）)]|$)", title, re.IGNORECASE) is not None


def _inject_chart(slide: Any, box: SlotBox, cfg: Mapping[str, Any], theme: Mapping[str, Any]) -> None:
    kind = str(cfg.get("kind", "column")).lower()
    chart_type = CHART_KIND_MAP.get(kind)
    if chart_type is None:
        raise NativeSlotError(f"Unsupported chart kind {kind!r} for slot {box.slot_id}")

    categories = [str(c) for c in cfg["categories"]]
    series_list = cfg["series"]
    if not categories or not series_list:
        raise NativeSlotError(f"Chart slot {box.slot_id} requires non-empty categories and series")

    units = list(dict.fromkeys(str(s.get("unit") or "").strip() for s in series_list if str(s.get("unit") or "").strip()))
    unit_str = " / ".join(units)

    chart_data = CategoryChartData()
    chart_data.categories = categories
    for s in series_list:
        vals = [float(v) for v in s["values"]]
        if len(vals) != len(categories):
            raise NativeSlotError(
                f"Chart slot {box.slot_id} series {s.get('name')!r} has {len(vals)} values, expected {len(categories)}"
            )
        ser_label = _series_header_with_unit(str(s["name"]), str(s.get("unit") or ""))
        chart_data.add_series(ser_label, tuple(vals))

    left = Emu(round(box.x * EMU_PER_PX))
    top = Emu(round(box.y * EMU_PER_PX))
    width = Emu(round(box.width * EMU_PER_PX))
    height = Emu(round(box.height * EMU_PER_PX))

    graphic_frame = slide.shapes.add_chart(chart_type, left, top, width, height, chart_data)
    graphic_frame.name = f"chart_{box.slot_id}"
    chart = graphic_frame.chart

    palette = theme.get("palette", {})
    fonts = theme.get("fonts", {})
    font_family = str(cfg.get("font_family") or fonts.get("body") or "Microsoft YaHei")
    font_size = float(cfg.get("font_size_pt", 11))
    text_rgb = _rgb(palette.get("text_primary", "#0F172A"))
    muted_rgb = _rgb(palette.get("text_secondary", "#475569"))

    colors = list(cfg.get("colors") or [])
    if not colors:
        for key in ("accent_primary", "accent_secondary"):
            if palette.get(key):
                colors.append(palette[key])
        colors.extend(DEFAULT_CHART_COLORS)

    chart.font.name = font_family
    chart.font.size = Pt(font_size)
    chart.font.color.rgb = text_rgb

    if cfg.get("title"):
        chart.has_title = True
        chart.chart_title.text_frame.text = str(cfg["title"])
        for p in chart.chart_title.text_frame.paragraphs:
            p.font.name = font_family
            p.font.size = Pt(font_size + 3)
            p.font.bold = True
            p.font.color.rgb = text_rgb
    else:
        chart.has_title = False

    show_legend = cfg.get("legend")
    if show_legend is None:
        show_legend = len(series_list) > 1 or kind in {"pie", "doughnut"}
    chart.has_legend = bool(show_legend)
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
        chart.legend.font.name = font_family
        chart.legend.font.size = Pt(max(9.0, font_size - 1))
        chart.legend.font.color.rgb = muted_rgb

    plot = chart.plots[0]
    show_labels = cfg.get("data_labels", True)
    plot.has_data_labels = bool(show_labels)
    if plot.has_data_labels:
        dl = plot.data_labels
        dl.font.name = font_family
        dl.font.size = Pt(max(9.0, font_size - 1))
        dl.font.color.rgb = text_rgb
        if kind in {"pie", "doughnut"}:
            dl.show_percentage = True
            dl.show_value = False

    if kind in {"pie", "doughnut"}:
        for idx, pt in enumerate(plot.series[0].points):
            pt.format.fill.solid()
            pt.format.fill.fore_color.rgb = _rgb(colors[idx % len(colors)])
        # Pie/doughnut legends only display category labels, never series names, so always surface unit in chart title.
        if unit_str:
            base_title = str(cfg.get("title") or "").strip()
            title_text = (
                base_title
                if _title_declares_unit(base_title, unit_str)
                else (f"{base_title}（单位：{unit_str}）" if base_title else f"单位：{unit_str}")
            )
            chart.has_title = True
            chart.chart_title.text_frame.text = title_text
            for p in chart.chart_title.text_frame.paragraphs:
                p.font.name = font_family
                p.font.size = Pt(font_size + (3 if base_title else 0))
                p.font.bold = bool(base_title)
                p.font.color.rgb = text_rgb if base_title else muted_rgb
    else:
        for idx, ser in enumerate(plot.series):
            rgb = _rgb(colors[idx % len(colors)])
            if kind == "line":
                ser.format.line.color.rgb = rgb
                ser.format.line.width = Pt(2.5)
            else:
                ser.format.fill.solid()
                ser.format.fill.fore_color.rgb = rgb
        try:
            chart.category_axis.tick_labels.font.name = font_family
            chart.category_axis.tick_labels.font.size = Pt(max(9.0, font_size - 1))
            chart.category_axis.tick_labels.font.color.rgb = muted_rgb
            chart.value_axis.tick_labels.font.name = font_family
            chart.value_axis.tick_labels.font.size = Pt(max(9.0, font_size - 1))
            chart.value_axis.tick_labels.font.color.rgb = muted_rgb
            chart.value_axis.has_major_gridlines = True
            if unit_str and not chart.has_legend:
                chart.value_axis.has_title = True
                chart.value_axis.axis_title.text_frame.text = f"单位：{unit_str}"
                for p in chart.value_axis.axis_title.text_frame.paragraphs:
                    p.font.name = font_family
                    p.font.size = Pt(max(9.0, font_size - 1))
                    p.font.color.rgb = muted_rgb
        except ValueError:
            pass


def _set_cell_border(cell: Any, color_hex: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    val = color_hex.lstrip("#").upper()
    for tag in ("a:lnL", "a:lnR", "a:lnT"):
        ln = OxmlElement(tag)
        ln.append(OxmlElement("a:noFill"))
        tc_pr.append(ln)
    ln_b = OxmlElement("a:lnB")
    ln_b.set("w", "9525")
    solid = OxmlElement("a:solidFill")
    srgb = OxmlElement("a:srgbClr")
    srgb.set("val", val)
    solid.append(srgb)
    ln_b.append(solid)
    tc_pr.append(ln_b)


def _inject_table(slide: Any, box: SlotBox, cfg: Mapping[str, Any], theme: Mapping[str, Any]) -> None:
    headers = [str(h) for h in cfg["headers"]]
    rows = [[str(c) for c in r] for r in cfg["rows"]]
    ncols = len(headers)
    nrows = 1 + len(rows)
    if ncols == 0:
        raise NativeSlotError(f"Table slot {box.slot_id} requires non-empty headers")

    left = Emu(round(box.x * EMU_PER_PX))
    top = Emu(round(box.y * EMU_PER_PX))
    width = Emu(round(box.width * EMU_PER_PX))
    height = Emu(round(box.height * EMU_PER_PX))

    shape = slide.shapes.add_table(nrows, ncols, left, top, width, height)
    shape.name = f"table_{box.slot_id}"
    table = shape.table

    col_weights = cfg.get("col_widths")
    if isinstance(col_weights, Sequence) and len(col_weights) == ncols:
        total_w = sum(float(w) for w in col_weights)
        for idx, w in enumerate(col_weights):
            table.columns[idx].width = Emu(round(int(width) * float(w) / total_w))
    else:
        col_w = int(width) // ncols
        for idx in range(ncols):
            table.columns[idx].width = Emu(col_w)

    palette = theme.get("palette", {})
    fonts = theme.get("fonts", {})
    font_family = str(cfg.get("font_family") or fonts.get("body") or "Microsoft YaHei")
    font_size = float(cfg.get("font_size_pt", 13))
    header_fill = _rgb(cfg.get("header_fill") or palette.get("accent_primary", "#0F766E"))
    header_text = _rgb(cfg.get("header_text") or "#FFFFFF")
    row_fill = _rgb(cfg.get("row_fill") or palette.get("bg_surface", "#FFFFFF"))
    zebra_fill = _rgb(cfg.get("zebra_fill") or "#F1F5F9")
    text_rgb = _rgb(cfg.get("text_color") or palette.get("text_primary", "#0F172A"))
    border_hex = str(cfg.get("border_color") or "#CBD5E1")

    align_cfg = cfg.get("align", "left")
    if isinstance(align_cfg, str):
        col_aligns = [ALIGN_MAP.get(align_cfg.lower(), PP_ALIGN.LEFT)] * ncols
    else:
        col_aligns = [
            ALIGN_MAP.get(str(align_cfg[i]).lower(), PP_ALIGN.LEFT) if i < len(align_cfg) else PP_ALIGN.LEFT
            for i in range(ncols)
        ]

    all_rows = [headers, *rows]
    for r_idx, row_vals in enumerate(all_rows):
        is_header = r_idx == 0
        bg_rgb = header_fill if is_header else (zebra_fill if r_idx % 2 == 0 else row_fill)
        fg_rgb = header_text if is_header else text_rgb
        for c_idx in range(ncols):
            cell = table.cell(r_idx, c_idx)
            cell.text = row_vals[c_idx] if c_idx < len(row_vals) else ""
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = Emu(76200)
            cell.margin_right = Emu(76200)
            cell.margin_top = Emu(45720)
            cell.margin_bottom = Emu(45720)
            cell.fill.solid()
            cell.fill.fore_color.rgb = bg_rgb
            _set_cell_border(cell, border_hex)
            for para in cell.text_frame.paragraphs:
                para.alignment = col_aligns[c_idx]
                para.font.name = font_family
                para.font.size = Pt(font_size if not is_header else font_size + 0.5)
                para.font.bold = is_header
                para.font.color.rgb = fg_rgb


def _fallback_poster_png(width_px: int, height_px: int, title: str, theme: Mapping[str, Any]) -> bytes:
    palette = theme.get("palette", {})
    bg = palette.get("accent_primary", "#0F172A")
    img = Image.new("RGB", (max(320, width_px), max(180, height_px)), bg)
    draw = ImageDraw.Draw(img)
    cx, cy = img.width // 2, img.height // 2
    r = min(img.width, img.height) // 7
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline="#FFFFFF", width=4)
    draw.polygon([(cx - r // 3, cy - r // 2), (cx - r // 3, cy + r // 2), (cx + r // 2, cy)], fill="#FFFFFF")
    draw.text((24, img.height - 36), title[:48], fill="#E2E8F0")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _inject_video(
    slide: Any,
    box: SlotBox,
    cfg: Mapping[str, Any],
    *,
    deck_dir: Path,
    theme: Mapping[str, Any],
) -> None:
    video_path = (deck_dir / str(cfg["source"])).resolve()
    if not video_path.is_file():
        raise NativeSlotError(f"Video file not found for slot {box.slot_id}: {video_path}")

    poster_path: Path | None = None
    temp_poster: Path | None = None
    if cfg.get("poster"):
        cand = (deck_dir / str(cfg["poster"])).resolve()
        if cand.is_file():
            poster_path = cand

    try:
        if poster_path is None:
            fd_path = Path(tempfile.mkdtemp(prefix="poster_")) / f"{box.slot_id}.png"
            meta = probe_video(video_path)
            extracted = extract_poster(video_path, fd_path, duration_sec=meta.get("duration_sec"))
            if extracted and extracted.is_file():
                poster_path = extracted
                temp_poster = extracted
            else:
                fd_path.write_bytes(_fallback_poster_png(round(box.width), round(box.height), video_path.name, theme))
                poster_path = fd_path
                temp_poster = fd_path

        mime_type = mimetypes.guess_type(str(video_path))[0] or "video/mp4"
        left = Emu(round(box.x * EMU_PER_PX))
        top = Emu(round(box.y * EMU_PER_PX))
        width = Emu(round(box.width * EMU_PER_PX))
        height = Emu(round(box.height * EMU_PER_PX))

        movie = slide.shapes.add_movie(
            str(video_path),
            left,
            top,
            width,
            height,
            poster_frame_image=str(poster_path),
            mime_type=mime_type,
        )
        movie.name = f"video_{box.slot_id}"
        merge_video_timing(
            slide.element,
            movie.shape_id,
            play_mode=str(cfg.get("play_mode", "on_click")),
            loop=bool(cfg.get("loop", False)),
            mute=bool(cfg.get("mute", False)),
        )
    finally:
        if temp_poster is not None:
            temp_poster.unlink(missing_ok=True)
            try:
                temp_poster.parent.rmdir()
            except OSError:
                pass


def inject_native_slots(
    pptx_path: str | Path,
    plans: Sequence[Any],
    *,
    deck_dir: str | Path,
    theme: Mapping[str, Any],
) -> dict[str, int]:
    """Replace SVG placeholder rects with native editable charts, tables, and embedded videos."""
    path = Path(pptx_path).resolve()
    deck = Path(deck_dir).resolve()
    prs = Presentation(str(path))
    if len(prs.slides) != len(plans):
        raise NativeSlotError(f"Slide count mismatch: PPTX has {len(prs.slides)}, plans has {len(plans)}")

    counts = {"charts": 0, "tables": 0, "videos": 0}
    changed = False

    for plan, slide in zip(plans, prs.slides):
        slots_cfg = plan.native_slots
        if not slots_cfg or not plan.svg_path or not plan.svg_path.is_file():
            continue
        svg_boxes = parse_svg_slots(plan.svg_path)

        for cid, cfg in (slots_cfg.get("charts") or {}).items():
            box = svg_boxes.get(("chart", cid))
            if box is None:
                raise NativeSlotError(f"Slide {plan.slide_number}: missing <rect data-chart-slot='{cid}'> in {plan.svg_path.name}")
            _remove_placeholder_shape(slide, box)
            _inject_chart(slide, box, cfg, theme)
            counts["charts"] += 1
            changed = True

        for tid, cfg in (slots_cfg.get("tables") or {}).items():
            box = svg_boxes.get(("table", tid))
            if box is None:
                raise NativeSlotError(f"Slide {plan.slide_number}: missing <rect data-table-slot='{tid}'> in {plan.svg_path.name}")
            _remove_placeholder_shape(slide, box)
            _inject_table(slide, box, cfg, theme)
            counts["tables"] += 1
            changed = True

        for vid, cfg in (slots_cfg.get("videos") or {}).items():
            box = svg_boxes.get(("video", vid))
            if box is None:
                raise NativeSlotError(f"Slide {plan.slide_number}: missing <rect data-video-slot='{vid}'> in {plan.svg_path.name}")
            _remove_placeholder_shape(slide, box)
            _inject_video(slide, box, cfg, deck_dir=deck, theme=theme)
            counts["videos"] += 1
            changed = True

    if changed:
        prs.save(str(path))
    return counts
