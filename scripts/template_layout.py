"""Read template originals, verify calibration and rank layouts by slide structure."""
from __future__ import annotations

from datetime import date
import base64
import hashlib
import json
from math import isfinite
from pathlib import Path
import re
from typing import Sequence
from urllib.parse import unquote

from lxml import etree as ET

from scripts.contract_checks import CANVASES, check_template_refs
from scripts.project_io import digest, file_digest
from scripts.svg_media import ALLOWED_IMAGE_SUFFIXES

SVG = "{http://www.w3.org/2000/svg}"
_SKIP_TEMPLATE_DIRS = {"_inbox", "_index", "icons"}
_RELATIONS = {
    "chronological": "按时间先后排列", "same_dimension": "按同一维度比较",
    "independent": "独立标签", "shared_center": "同一中心的多个方面", "directed": "有方向的操作步骤",
}


def _svg_parser(*, huge_tree: bool = False) -> ET.XMLParser:
    return ET.XMLParser(huge_tree=huge_tree, resolve_entities=False, no_network=True)


def _resolve_local_image_source(svg_path: Path, raw_href: str) -> Path:
    filename = unquote(raw_href.split("#")[0].split("?")[0]).strip()
    if not filename or re.match(r"^[\w+.-]+:|^[/\\]", filename) or Path(filename).is_absolute():
        raise ValueError(f"Unsupported non-local image href: {raw_href!r}")
    src_img = (svg_path.parent / filename).resolve()
    boundary = (
        svg_path.parent.parent.resolve()
        if svg_path.parent.name in {"elements", "layouts"}
        else svg_path.parent.resolve()
    )
    if not src_img.is_relative_to(boundary):
        raise ValueError(f"Image href escapes allowed directory boundary: {raw_href!r}")
    if not src_img.is_file():
        raise FileNotFoundError(f"Referenced local image not found: {raw_href!r} ({src_img})")
    if src_img.suffix.lower() not in ALLOWED_IMAGE_SUFFIXES:
        raise ValueError(f"Unsupported image extension: {src_img.suffix!r}")
    return src_img


def _iter_template_dirs(
    templates_root: Path,
    template_names: Sequence[str] | None = None,
) -> list[Path]:
    root = Path(templates_root).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Templates root not found: {root}")
    allowed = {name.strip() for name in template_names if name and name.strip()} if template_names else None
    result: list[Path] = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if not entry.is_dir():
            continue
        if entry.name.startswith(".") or entry.name in _SKIP_TEMPLATE_DIRS:
            continue
        if not ((entry / "elements_index.json").is_file() or (entry / "brand.json").is_file()):
            continue
        if allowed is not None and entry.name not in allowed:
            continue
        result.append(entry)
    return result


def layout_canvas(canvas: dict) -> tuple[int, int]:
    if not isinstance(canvas, dict):
        raise ValueError("CANVAS: missing canvas")
    size = canvas.get("width_px"), canvas.get("height_px")
    if size not in CANVASES or canvas.get("aspect_ratio", "16:9") != "16:9":
        raise ValueError(f"CANVAS: expected 1280×720 or 1920×1080, got {canvas!r}")
    return size


def layout_templates(templates_root: Path) -> list[str]:
    """Discover registered layouts without parsing unrelated legacy SVG libraries."""
    if not templates_root.is_dir():
        return []
    return [d.name for d in _iter_template_dirs(templates_root)
            if (d / "layout_capacity.json").is_file()]


def _capacity_rect(rect, size, field):
    if not _four_lengths(rect):
        raise ValueError(f"{field}: expected [x, y, width, height]")
    x, y, width, height = rect
    if not width or not height or x + width > size[0] or y + height > size[1]:
        raise ValueError(f"{field}: empty or outside the canvas")
    return rect


def _four_lengths(values):
    return isinstance(values, list) and len(values) == 4 and all(
        type(v) in (int, float) and isfinite(v) and v >= 0 for v in values)


def _check_layout_geometry(item, size):
    name = item["layout_id"]
    _capacity_rect(item.get("main_visual"), size, f"{name}.main_visual")
    if not isinstance(item.get("reserved"), list):
        raise ValueError(f"{name}.reserved: expected a list of rectangles")
    for rect in item["reserved"]:
        _capacity_rect(rect, size, f"{name}.reserved")
    slots = item.get("slots")
    if not isinstance(slots, list) or not slots:
        raise ValueError(f"{name}.slots: expected nonempty slot list")
    seen = set()
    for i, slot in enumerate(slots):
        field = f"{name}.slots[{i}]"
        sid = slot.get("slot_id") if isinstance(slot, dict) else None
        if not isinstance(sid, str) or not sid.strip() or sid in seen:
            raise ValueError(f"{field}.slot_id: missing or duplicate ID")
        seen.add(sid)
        _, y, w, h = _capacity_rect(slot.get("rect"), size, f"{field}.rect")
        if not _four_lengths(slot.get("padding")):
            raise ValueError(f"{field}.padding: expected [top, right, bottom, left]")
        top, right, bottom, left = slot["padding"]
        if left + right >= w or top + bottom >= h:
            raise ValueError(f"{field}.padding: no usable area")
        baseline = slot.get("baseline")
        if type(baseline) not in (int, float) or not y + top <= baseline <= y + h - bottom:
            raise ValueError(f"{field}.baseline: outside the usable area")
        if item["relation"] == "same_dimension" and baseline != slots[0]["baseline"]:
            raise ValueError(f"{field}.baseline: comparisons must share a baseline")
        if type(slot.get("max_lines")) is not int or slot["max_lines"] < 1:
            raise ValueError(f"{field}.max_lines: expected a positive integer")
        if "date_rect" in slot or "date_baseline" in slot:
            _, y, _, h = _capacity_rect(slot.get("date_rect"), size, f"{field}.date_rect")
            date_y = slot.get("date_baseline")
            if type(date_y) not in (int, float) or not y <= date_y <= y + h:
                raise ValueError(f"{field}.date_baseline: outside date_rect")


def load_layout_catalog(templates_root: Path, template: str) -> dict:
    """Read a manually calibrated layout inventory without rewriting the template."""
    root = templates_root.resolve()
    directory = (root / template).resolve()
    if not template or directory.parent != root or directory.name != template or not directory.is_dir():
        raise ValueError(f"TEMPLATE_DIR: missing or invalid template {template!r}")
    table = (directory / "layout_capacity.json").resolve()
    if table.parent != directory:
        raise ValueError(f"LAYOUT_REF: invalid capacity path for {template}")
    metadata = (directory / "brand.json").resolve()
    if metadata.parent != directory or not metadata.is_file():
        raise ValueError(f"TEMPLATE_METADATA: missing brand.json for {template}")
    brand = json.loads(metadata.read_text(encoding="utf-8-sig"))
    if not isinstance(brand, dict) or brand.get("template_name") != template:
        raise ValueError(f"TEMPLATE_METADATA: brand.json does not identify {template}")
    size = layout_canvas(brand.get("canvas"))
    if not table.exists():
        return {"canvas": brand["canvas"], "layouts": [], "legacy": True}
    catalog = json.loads(table.read_text(encoding="utf-8-sig"))
    if not isinstance(catalog, dict) or not isinstance(catalog.get("layouts"), list):
        raise ValueError(f"{table}: expected a layouts array")
    seen = set()
    for item in catalog["layouts"]:
        fields = ("layout_id", "reading_task", "relation", "template_layout_ref")
        if not isinstance(item, dict) or not all(
                isinstance(item.get(key), str) and item[key].strip() for key in fields):
            raise ValueError(f"LAYOUT_REF: missing layout fields in {table}")
        if item["layout_id"] in seen:
            raise ValueError(f"{table}: duplicate layout_id {item['layout_id']}")
        seen.add(item["layout_id"])
        _check_layout_geometry(item, size)
    refs = {"theme": {"template_dir": template}, "slides": [
        {"template_layout_ref": item["template_layout_ref"]} for item in catalog["layouts"]]}
    errors = check_template_refs(table, refs, root)
    if errors:
        raise ValueError(f"{errors[0].code}: {errors[0].message}")
    if layout_canvas(catalog.get("canvas")) != size:
        raise ValueError(f"CANVAS: {table} does not match brand.json")
    for item in catalog["layouts"]:
        ref = item["template_layout_ref"]
        if not re.fullmatch(r"layouts/[^/\\:]+\.svg", ref):
            raise ValueError(f"LAYOUT_REF: expected layouts/<name>.svg, got {ref!r}")
        try:
            svg = ET.parse(str(directory / ref), _svg_parser(huge_tree=True)).getroot()
            viewbox = tuple(map(float, re.split(r"[\s,]+", svg.get("viewBox", "").strip())))
        except (ET.XMLSyntaxError, ValueError) as exc:
            raise ValueError(f"CANVAS: invalid SVG or viewBox in {ref}") from exc
        if svg.tag not in ("svg", SVG + "svg") or viewbox != (0, 0, *size):
            raise ValueError(f"CANVAS: {ref} viewBox {viewbox} does not match {size}")
    return {"canvas": catalog["canvas"], "layouts": catalog["layouts"]}


def _read(path):
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path.name}")
    return value


def _text(obj, key):
    value = obj.get(key) if isinstance(obj, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key}: expected nonempty text")
    return value


def _template(root, name):
    if (not re.fullmatch(r"[^/\\:]+", name) or name.startswith(".")
            or name != name.strip() or name.endswith(".")):
        raise ValueError(f"TEMPLATE_DIR: invalid template ID {name!r}")
    root = root.resolve()
    directory = (root / name).resolve()
    if directory.parent != root or directory.name != name:
        raise ValueError(f"TEMPLATE_DIR: invalid template ID {name!r}")
    metadata = (directory / "brand.json").resolve()
    if metadata.parent != directory or metadata.name != "brand.json" or not metadata.is_file():
        raise ValueError(f"TEMPLATE_METADATA: brand.json does not identify {name}")
    return directory


def _page(directory, layout_id, ref):
    if not re.fullmatch(r"layouts/[^/\\:]+\.svg", ref):
        raise ValueError(f"LAYOUT_REF: expected layouts/<name>.svg, got {ref!r}")
    file = (directory / ref).resolve()
    if file.parent != directory / "layouts" or file.name != ref.split("/")[1]:
        raise ValueError(f"LAYOUT_REF: page outside template or aliased: {ref}")
    raw = file.read_bytes()
    svg = ET.fromstring(raw, parser=_svg_parser(huge_tree=True))
    if svg.tag not in ("svg", SVG + "svg") or svg.getroottree().docinfo.doctype:
        raise ValueError(f"LAYOUT_REF: invalid SVG in {ref}")
    brand = _read(directory / "brand.json")
    if brand.get("template_name") != directory.name:
        raise ValueError(f"TEMPLATE_METADATA: brand.json does not identify {directory.name}")
    canvas = brand.get("canvas")
    size = layout_canvas(canvas)
    viewbox = tuple(map(float, re.split(r"[\s,]+", svg.get("viewBox", "").strip())))
    if viewbox != (0, 0, *size):
        raise ValueError(f"CANVAS: {ref} viewBox {viewbox} differs from {size}")
    assets = {}
    for image in svg.iter("{*}image"):
        href = image.get("href") or image.get("{http://www.w3.org/1999/xlink}href", "")
        if not href.startswith("data:"):
            asset = _resolve_local_image_source(file, href)
            key = asset.relative_to(directory).as_posix()
            if key not in assets:
                assets[key] = file_digest(asset)
    revision = digest({"svg": hashlib.sha256(raw).hexdigest(), "assets": assets})
    return {"template_id": directory.name, "revision_sha256": revision,
            "layout_id": layout_id, "template_layout_ref": ref}, canvas


def _intersects(a, b):
    return all(a[i] < b[i] + b[i + 2] and b[i] < a[i] + a[i + 2] for i in (0, 1))


def _validate(layout, canvas):
    for key in ("reading_task", "relation", "layout_id", "template_layout_ref"):
        _text(layout, key)
    size = layout_canvas(canvas)
    _check_layout_geometry(layout, size)
    title = layout.get("title_slot")
    # Use the same padding and baseline rules, but never impose a body row's baseline on the title.
    _check_layout_geometry({**layout, "slots": [title]}, size)
    seen, occupied = set(), list(layout["reserved"])
    for slot in [title, *layout["slots"]]:
        sid = slot["slot_id"]
        if sid in seen or any(_intersects(slot["rect"], rect) for rect in occupied):
            raise ValueError(f"CALIBRATION: duplicate or overlapping slot {sid}")
        if "max_term_chars" in slot:
            limit = slot["max_term_chars"]
            if type(limit) is not int or limit < 1:
                raise ValueError(f"CALIBRATION: invalid max_term_chars for {sid}")
        seen.add(sid)
        occupied.append(slot["rect"])


def calibrate(templates_root: Path, template_id: str, layout: dict) -> dict:
    """Bind a maintainer's geometry to an original page. No writes to the library."""
    directory = _template(templates_root, template_id)
    source, canvas = _page(directory, _text(layout, "layout_id"), _text(layout, "template_layout_ref"))
    _validate(layout, canvas)
    return {"source": source, "canvas": canvas, "layout": layout}


def verify_calibration(templates_root: Path, calibration: dict) -> dict:
    """Reopen the original and referenced media before handing geometry downstream."""
    current = calibrate(templates_root, _text(calibration.get("source"), "template_id"),
                        calibration.get("layout"))
    if current != calibration:
        raise ValueError("STALE_CALIBRATION: recalibrate the current original page")
    return current


def _reject(code, reason, blocks):
    return {"code": code, "reason": reason,
            "conflict_blocks": [block["block_id"] for block in blocks]}


def _date_conflicts(blocks):
    previous = date.min
    for block in blocks:
        value = block["content"].get("date", "")
        try:
            current = date.fromisoformat(value + "-01-01" if len(value) == 4 else value)
        except ValueError:
            yield block
            continue
        if current < previous:
            yield block
        previous = current


def _match(slide, layout):
    blocks, slots = slide["blocks"], layout["slots"]
    if slide["reading_task"] != layout["reading_task"]:
        return _reject("READING_TASK", f"该版式用于 {layout['reading_task']}，"
                       f"当前任务为 {slide['reading_task']}。", blocks)
    if slide["relation"] != layout["relation"]:
        expected = _RELATIONS.get(layout["relation"], layout["relation"])
        actual = _RELATIONS.get(slide["relation"], slide["relation"])
        return _reject("RELATION", f"需要{expected}，材料的关系为{actual}。", blocks)
    if len(blocks) > len(slots):
        return _reject("SLOT_OVERFLOW", f"{len(blocks)} 项只有 {len(slots)} 个槽位，"
                       "改表或重新分组。", blocks[len(slots):])
    if len(blocks) < len(slots):
        return _reject("SLOT_UNFILLED", f"固定版式有 {len(slots)} 个槽位，"
                       f"当前只有 {len(blocks)} 项。", [])
    if layout["relation"] == "chronological":
        conflicts = list(_date_conflicts(blocks))
        if conflicts:
            return _reject("DATE_ORDER", "单轴上每个事件都须有日期，并按时间先后排列。", conflicts)
    if layout["relation"] in {"same_dimension", "shared_center"}:
        key = "dimension" if layout["relation"] == "same_dimension" else "center"
        shared = blocks[0]["content"].get(key)
        conflicts = [b for b in blocks if not shared or b["content"].get(key) != shared]
        if conflicts:
            reason = "并列各项须标明相同的比较维度。" if key == "dimension" else "各分支须标明同一中心。"
            return _reject(key.upper(), reason, conflicts)
    overflow = {}
    for slot, block in zip(slots, blocks):
        extra = len(block["content"]["text"].splitlines()) - slot["max_lines"]
        if extra > 0:
            overflow[block["block_id"]] = extra
    if overflow:
        return {"code": "LINE_OVERFLOW", "reason": "正文显式换行超出槽位，换用可容纳说明的版式。",
                "conflict_blocks": list(overflow), "overflow_lines": sum(overflow.values())}
    return {"reason": f"{_RELATIONS.get(layout['relation'], layout['relation'])}，"
                      f"{len(slots)} 个槽位恰好填满，仍须实测文字。",
            "assignments": {slot["slot_id"]: block["block_id"] for slot, block in zip(slots, blocks)}}


def rank_layouts(slide: dict, catalog: dict, canvas: dict) -> list[dict]:
    """Return structural matches and rejection reasons without selecting a winner."""
    if layout_canvas(catalog["canvas"]) != layout_canvas(canvas):
        raise ValueError("CANVAS: slide and layout catalog use different canvases")
    rows = []
    for layout in catalog["layouts"]:
        row = {key: layout[key] for key in ("layout_id", "template_layout_ref")}
        row.update(_match(slide, layout))
        if "assignments" in row and "typography" in slide:
            from scripts.typeset import measure_layout
            row.update(measure_layout(layout, slide))
        rows.append(row)
    return rows


_EXT_TO_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".bmp": "image/bmp",
    ".tiff": "image/tiff",
}


def _embedded_href(path, href):
    image = _resolve_local_image_source(path, href)
    mime = _EXT_TO_MIME[image.suffix.lower()]
    return f"data:{mime};base64," + base64.b64encode(image.read_bytes()).decode("ascii")


def standalone_svg(path):
    """Load a standalone original for skeletons and comparisons without rewriting IDs."""
    root = ET.parse(str(path), _svg_parser()).getroot()
    for node in root.iter(SVG + "image"):
        key = "href" if node.get("href") else "{http://www.w3.org/1999/xlink}href"
        href = node.get(key, "")
        if not href.startswith("data:"):
            node.set(key, _embedded_href(path, href))
    return root



CROSS = {"toc-horizontal": (0, 360, 1280, 360), "toc-vertical": (640, 0, 640, 720)}


def _separators(original):
    for node in original.iter(SVG + "line", SVG + "path"):
        if any(n.get("transform") for n in [node, *node.iterancestors()]):
            continue
        if node.tag == SVG + "line":
            yield tuple(float(node.get(key, "0")) for key in ("x1", "y1", "x2", "y2"))
        else:
            # Imported templates can store the two axial segments in one path.
            for x, y, axis, end in re.findall(
                    r"M\s*(-?[\d.]+)[ ,]+(-?[\d.]+)\s*([VH])\s*(-?[\d.]+)", node.get("d", "")):
                yield tuple(map(float, (x, y, x if axis == "V" else end, y if axis == "H" else end)))


def cross_evidence(original, reserved):
    lines = list(_separators(original))
    for name, expected in CROSS.items():
        axis = 0 if name == "toc-horizontal" else 1
        center = expected[1 - axis]
        line = any(line[1 - axis] == line[3 - axis] == center
                   and min(line[axis::2]) <= 0 and max(line[axis::2]) >= expected[axis + 2]
                   for line in lines)
        band = any(r[1-axis] <= center <= r[1-axis] + r[3-axis]
                   and r[axis] == 0 and r[axis + 2] == expected[axis + 2] for r in reserved)
        yield name, line, band


def require_cross(original, reserved):
    for name, line, band in cross_evidence(original, reserved):
        if not line:
            raise ValueError(f"{name}: no matching original separator; use a reviewed adaptation")
        if not band:
            raise ValueError(f"{name}: missing calibrated exclusion band")


def vertical_slot(layout):
    x, _, w, h = layout["title_slot"]["rect"]
    # V7.0 also allowed tall horizontal title slots. Only the calibrated
    # vertical kind opts into a different measurement and writing mode.
    return (layout.get("skeleton_kind") == "vertical_columns" and h > w
            and x+w <= min(slot["rect"][0] for slot in layout["slots"]))


def title_capacity(slot, size, vertical):
    _, _, width, height = slot["rect"]
    top, right, bottom, left = slot["padding"]
    w, h = width-left-right, height-top-bottom
    if vertical:
        return int(w/(size*1.5)), int(h/(size*1.15))
    return 1, int(w/size) if h >= size else 0


def vertical_title_problem(text, columns, rows):
    if not isinstance(text, str) or not re.fullmatch(r"[㐀-鿿]+", text):
        return "竖排标题仅支持汉字，需调整标题或改用横排。"
    if len(text) > rows * columns:
        return "竖排标题超出容量，需调整槽位或字号。"
    return None


def directory_kind(original, calibration):
    """Classify a checked original. A damaged cross cannot opt out by changing its label."""
    geo = calibration["layout"]
    slots = [s["rect"] for s in geo["slots"]]
    declared = geo.get("skeleton_kind")
    width, height = layout_canvas(calibration["canvas"])
    quadrants = [(x > 640, y > 360) for x, y, *_ in slots] == [
        (False, False), (True, False), (False, True), (True, True)]
    bands = list(cross_evidence(original, geo["reserved"]))
    if (width, height) == (1280, 720) and (any(line for _, line, _ in bands)
            or all(band for _, _, band in bands) or declared == "cross_quadrant"):
        require_cross(original, geo["reserved"])
        if not quadrants:
            raise ValueError("Expected four reading zones in row order on a 1280×720 canvas")
        inferred = "cross_quadrant"
    elif len(slots) > 1 and max(x for x, *_ in slots) < min(x+w for x, _, w, _ in slots):
        if any(a[1]+a[3] > b[1] for a, b in zip(slots, slots[1:])):
            raise ValueError("TOC: strip slots must be in top-to-bottom order")
        inferred = "vertical_columns" if vertical_slot(geo) else "list_strip"
    else:
        inferred = "custom" if declared == "custom" else "generic"
    if declared is not None and declared != inferred:
        raise ValueError(f"TOC: declared {declared!r} conflicts with original geometry {inferred}")
    return inferred
