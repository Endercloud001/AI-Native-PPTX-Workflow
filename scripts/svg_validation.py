"""Static SVG checks and geometry diagnostics independent of approval and review."""
from pathlib import Path, PureWindowsPath
import re
from urllib.parse import unquote
from xml.etree.ElementTree import ParseError

from lxml import etree

from scripts.contract_checks import CANVASES, Issue, _load, is_structural_slide, optional_plan
from scripts.contrast import svg_threshold
from scripts.density import svg_density
from scripts.ppt_master_runtime import validate_svg_project_gradients
from scripts.svg_media import ALLOWED_IMAGE_SUFFIXES, valid_raster_image

TEXT_TAGS = {"text", "tspan", "textpath"}
FONT_SIZE_TAGS = TEXT_TAGS | {"g", "svg"}
MIN_FONT_SIZE = 12.0
_FONT_SIZE_RE = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(px|pt)?\s*$", re.I)


def _local_image(path, href, *, asset_root=None):
    if href.lower().startswith("data:image/"):
        return True
    filename = unquote(href.split("#")[0].split("?")[0]).strip()
    if not filename or re.match(r"^[\w+.-]+:|^[/\\]", filename) or Path(filename).is_absolute():
        return False
    if Path(filename).suffix.lower() not in ALLOWED_IMAGE_SUFFIXES:
        return False
    base_dir = path.parent.resolve()
    boundary = Path(asset_root).resolve() if asset_root is not None else base_dir
    try:
        candidate = (base_dir / filename).resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    if not (candidate.is_relative_to(boundary) and candidate != boundary):
        return False
    suffix = candidate.suffix.lower()
    if not (candidate.is_file() and suffix in ALLOWED_IMAGE_SUFFIXES):
        return False
    if suffix == ".svg":
        return True
    return valid_raster_image(candidate)


def _small_font_size(value):
    cleaned = re.sub(r"\s*!important\s*$", "", value.strip(), flags=re.I)
    match = _FONT_SIZE_RE.fullmatch(cleaned)
    if not match:
        return None
    size = float(match.group(1))
    unit = (match.group(2) or "px").lower()
    if size < MIN_FONT_SIZE:
        return size, unit
    return None


def _style_font_sizes(css):
    cleaned = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for decl in cleaned.split(";"):
        if ":" not in decl:
            continue
        prop, val = decl.split(":", 1)
        if prop.strip().lower() == "font-size":
            yield val.strip()


def _iter_css_small_font_sizes(css, *, inline=False):
    cleaned = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    bodies = [cleaned] if inline else [body for _, body in re.findall(r"([^{}]+)\{([^{}]*)\}", cleaned)]
    for body in bodies:
        for raw_val in _style_font_sizes(body):
            parsed = _small_font_size(raw_val)
            if parsed is not None:
                yield raw_val, parsed[0], parsed[1]


def _css_checks(css, field, report, text=False, selectors=(), *, inline=False, check_font_size=True):
    raw_css = css
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S).lower()
    if "@import" in css:
        report(field, "STYLESHEET", "External CSS imports are forbidden")
    if re.search(r"@font-face\s*\{[^}]*url\(\s*['\"]?(?:https?:)?//", css):
        report(field, "FONT", "Remote font dependency")
    if re.search(r"javascript\s*:", css):
        report(field, "JAVASCRIPT", "JavaScript URL")
    if re.search(r"\b(?:backdrop-)?filter\s*:", css):
        report(field, "FM-08", "CSS filter risks rasterization")
    rules = [("", css)] if (inline or text) else re.findall(r"([^{}]+)\{([^{}]*)\}", css)
    for selector, body in rules:
        if not re.search(r"\b(?:fill|clip-path|mask)\s*:\s*url\(", body):
            continue
        if text or (not inline and any(token in selectors for token in re.findall(r"[.#]?[\w-]+", selector))):
            report(field, "FM-08", "Gradient or clipped text risks rasterization")
            break
    if check_font_size:
        first = next(_iter_css_small_font_sizes(raw_css, inline=inline or text), None)
        if first is not None:
            report(field, "FM-01", f"Font size {first[0]!r} is below minimum 12px/12pt")


"""Deterministic static geometry prechecks (FM-01 bounds, FM-04 contrast, FM-02/FM-01/FM-06 warnings).

Everything here is deliberately conservative: when a transform, unit, paint or
geometry cannot be resolved with certainty the element is skipped, never guessed.
"""
_SKIP_SUBTREES = {"defs", "clippath", "mask", "marker", "symbol", "pattern", "style", "title",
                  "desc", "metadata", "lineargradient", "radialgradient", "filter"}
_PAINTED = {"rect", "circle", "ellipse", "polygon", "polyline", "path", "line", "image", "use"}
_NUM = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?"
_TRANSLATE_RE = re.compile(r"\s*translate\(\s*(" + _NUM + r")(?:\s*[,\s]\s*(" + _NUM + r"))?\s*\)\s*,?")
_HEX_RE = re.compile(r"^#(?:[0-9a-f]{3}|[0-9a-f]{6})$", re.I)
_LENGTH_RE = re.compile(r"^\s*(" + _NUM + r")\s*(px|pt)?\s*$", re.I)


def _local(node):
    return etree.QName(node).localname.lower() if isinstance(node.tag, str) else ""


def _style_map(node):
    out = {}
    for decl in re.sub(r"/\*.*?\*/", "", node.get("style", ""), flags=re.S).split(";"):
        if ":" in decl:
            key, val = decl.split(":", 1)
            out[key.strip().lower()] = re.sub(r"\s*!important\s*$", "", val.strip(), flags=re.I)
    return out


def _prop(node, name):
    """Inline style wins over presentation attribute; None when unset."""
    style = _style_map(node)
    if name in style:
        return style[name]
    value = node.get(name)
    return value.strip() if value is not None else None


def _length(value):
    match = _LENGTH_RE.match(value) if isinstance(value, str) else None
    if not match:
        return None
    number = float(match.group(1))
    if (match.group(2) or "").lower() == "pt":
        number *= 96.0 / 72.0
    return number


def _first_number(value):
    if not isinstance(value, str):
        return None
    tokens = [t for t in re.split(r"[\s,]+", value.strip()) if t]
    return _length(tokens[0]) if tokens else None


def _parse_translate(value):
    """Return (tx, ty); None for any transform other than pure translate()."""
    if value is None or not value.strip():
        return (0.0, 0.0)
    pos, tx, ty = 0, 0.0, 0.0
    while pos < len(value):
        match = _TRANSLATE_RE.match(value, pos)
        if not match:
            return None
        tx += float(match.group(1))
        ty += float(match.group(2) or 0)
        pos = match.end()
    return (tx, ty)


def _opacity(node):
    result = 1.0
    for name in ("opacity", "fill-opacity"):
        raw = _prop(node, name)
        if raw is None:
            continue
        try:
            result *= float(raw[:-1]) / 100 if raw.endswith("%") else float(raw)
        except ValueError:
            return None
    return result


def _hex_rgb(value):
    if not isinstance(value, str) or not _HEX_RE.match(value.strip()):
        return None
    h = value.strip()[1:]
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _luminance(rgb):
    def lin(c):
        c /= 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(fg, bg):
    hi, lo = sorted((_luminance(fg), _luminance(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _is_wide(ch):
    code = ord(ch)
    return (0x2E80 <= code <= 0xA4CF or 0xAC00 <= code <= 0xD7AF or 0xF900 <= code <= 0xFAFF
            or 0xFE30 <= code <= 0xFE6F or 0xFF00 <= code <= 0xFF60 or 0xFFE0 <= code <= 0xFFE6
            or 0x1F300 <= code <= 0x1FAFF)


def _text_width(text, size, *, lower_bound):
    """Estimated advance width. lower_bound=True never over-estimates normal fonts."""
    total = 0.0
    for ch in text:
        if _is_wide(ch):
            total += 1.0
        elif ch.isspace():
            total += 0.25 if lower_bound else 0.28
        elif lower_bound:
            total += 0.42
        else:
            total += 0.58 if (ch.isupper() or ch.isdigit()) else 0.5
    return total * size


def _walk(root):
    """Yield painted/text elements in DOM (paint) order with resolved absolute translate.

    Each item: dict(node, tag, tx, ty, ok, parent, opacity, fill, anchor, size). `ok` is False
    when a non-translate transform is on the element or any ancestor (geometry unknowable).
    """
    items = []

    def visit(node, tx, ty, ok, opacity, inherited, parent):
        tag = _local(node)
        if not tag or tag in _SKIP_SUBTREES:
            return
        shift = _parse_translate(node.get("transform")) if tag != "svg" or node is not root else (0.0, 0.0)
        if shift is None:
            ok = False
        else:
            tx, ty = tx + shift[0], ty + shift[1]
        own = _opacity(node)
        opacity = None if (opacity is None or own is None) else opacity * own
        state = dict(inherited)
        for key, name in (("fill", "fill"), ("anchor", "text-anchor"), ("size", "font-size")):
            value = _prop(node, name)
            if value is not None:
                state[key] = value
        if node is not root and tag == "svg":
            ok = False
        items.append(dict(node=node, tag=tag, tx=tx, ty=ty, ok=ok, parent=parent,
                          opacity=opacity, **state))
        for child in node:
            visit(child, tx, ty, ok, opacity, state, node)

    visit(root, 0.0, 0.0, True, 1.0, {}, None)
    return items


def _canvas_size(root):
    box = [t for t in re.split(r"[\s,]+", root.get("viewBox", "").strip()) if t]
    try:
        x, y, w, h = (float(t) for t in box)
    except ValueError:
        return None
    return (w, h) if (x, y) == (0.0, 0.0) and w > 0 and h > 0 else None


def _child_font_size(child, parent_size):
    raw = _prop(child, "font-size")
    if raw is not None:
        parsed = _length(raw)
        if parsed and parsed > 0:
            return parsed
    return parent_size


def _single_line_width(node, parent_size, *, lower_bound):
    raw_parts = []
    if node.text:
        raw_parts.append((node.text, parent_size))
    for child in node:
        c_size = _child_font_size(child, parent_size) if _local(child) == "tspan" else parent_size
        c_text = "".join(child.itertext())
        if c_text:
            raw_parts.append((c_text, c_size))
        if child.tail:
            raw_parts.append((child.tail, parent_size))
    normalized = []
    prev_space = True
    for text, seg_size in raw_parts:
        collapsed = re.sub(r"\s+", " ", text)
        if prev_space and collapsed.startswith(" "):
            collapsed = collapsed[1:]
        if not collapsed:
            continue
        prev_space = collapsed.endswith(" ")
        normalized.append([collapsed, seg_size])
    while normalized and normalized[-1][0].endswith(" "):
        normalized[-1][0] = normalized[-1][0].rstrip(" ")
        if not normalized[-1][0]:
            normalized.pop()
    if not normalized:
        return None
    return sum(_text_width(text, seg_size, lower_bound=lower_bound) for text, seg_size in normalized)


def _text_info(item, *, lower_bound):
    """Resolve a text item to dict(lines=[(left, right)], y, size, anchor, content) or None."""
    node = item["node"]
    if item["tag"] != "text" or not item["ok"]:
        return None
    raw_size = item.get("size")
    size = 16.0 if raw_size is None else _length(raw_size)
    if not size or size <= 0:
        return None
    tspans = [c for c in node if _local(c) == "tspan"]
    multiline = any(c.get("x") is not None or c.get("dy") is not None for c in tspans)
    x = _first_number(node.get("x"))
    y = _first_number(node.get("y"))
    if x is None and tspans:
        x = _first_number(tspans[0].get("x"))
    if y is None and tspans:
        y = _first_number(tspans[0].get("y"))
    if x is None or y is None:
        return None
    if any(_prop(c, "fill") is not None for c in tspans):
        fill_override = True
    else:
        fill_override = False
    anchor = (item.get("anchor") or "start").strip().lower()
    if anchor not in {"start", "middle", "end"}:
        return None
    lines = []
    if multiline:
        segments = []
        if node.text and node.text.strip():
            segments.append((x, node.text, size))
        for c in tspans:
            cx = _first_number(c.get("x")) if c.get("x") is not None else x
            if cx is None:
                return None
            segments.append((cx, "".join(c.itertext()), _child_font_size(c, size)))
        for sx, content, seg_size in segments:
            content = re.sub(r"\s+", " ", content).strip()
            if not content:
                continue
            width = _text_width(content, seg_size, lower_bound=lower_bound)
            sx += item["tx"]
            if anchor == "start":
                lines.append((sx, sx + width))
            elif anchor == "middle":
                lines.append((sx - width / 2, sx + width / 2))
            else:
                lines.append((sx - width, sx))
    else:
        width = _single_line_width(node, size, lower_bound=lower_bound)
        if width is not None:
            sx = x + item["tx"]
            if anchor == "start":
                lines.append((sx, sx + width))
            elif anchor == "middle":
                lines.append((sx - width / 2, sx + width / 2))
            else:
                lines.append((sx - width, sx))
    if not lines:
        return None
    return dict(lines=lines, x=x + item["tx"], y=y + item["ty"], size=size, anchor=anchor,
                fill_override=fill_override, content=re.sub(r"\s+", " ", "".join(node.itertext())).strip())


def _bounds_issues(items, canvas):
    width, height = canvas
    for item in items:
        info = _text_info(item, lower_bound=True)
        if info is None:
            continue
        left = min(l for l, _ in info["lines"])
        right = max(r for _, r in info["lines"])
        label = info["content"][:40]
        if info["x"] < -10 or info["x"] > width + 10:
            yield item, f"Text {label!r} x={info['x']:g} lies outside the {width:g}x{height:g} canvas"
        elif info["y"] < 0 or info["y"] > height + 10:
            yield item, f"Text {label!r} y={info['y']:g} lies outside the {width:g}x{height:g} canvas"
        elif right > width + 20 or left < -20:
            yield item, (f"Text {label!r} (estimated {left:g}..{right:g}) overflows the "
                         f"{width:g}px canvas edge")


def _rect_box(item, canvas):
    """Absolute (x0, y0, x1, y1, inset); None when geometry cannot be resolved."""
    node = item["node"]
    if not item["ok"]:
        return None
    vals = {}
    for key, default, span in (("x", 0.0, canvas[0]), ("y", 0.0, canvas[1]),
                               ("width", None, canvas[0]), ("height", None, canvas[1])):
        raw = node.get(key)
        if raw is None:
            vals[key] = default
        elif raw.strip().endswith("%"):
            pct = _length(raw.strip()[:-1])
            vals[key] = None if pct is None else pct / 100.0 * span
        else:
            vals[key] = _length(raw)
        if vals[key] is None:
            return None
    inset = max(_length(node.get("rx")) or 0.0, _length(node.get("ry")) or 0.0)
    x0, y0 = vals["x"] + item["tx"], vals["y"] + item["ty"]
    return (x0, y0, x0 + vals["width"], y0 + vals["height"], inset)


def _solid_fill(item):
    """('none',) / ('solid', rgb) / ('unknown',) for a shape's fill."""
    value = item.get("fill")
    if value is None:
        return ("unknown",)  # defaults to black; do not guess
    value = value.strip().lower()
    if value == "none" or value == "transparent":
        return ("none",)
    rgb = _hex_rgb(value)
    return ("solid", rgb) if rgb else ("unknown",)


def _background_at(items, upto, point):
    """Topmost explicit solid colour behind `point`, or None if unidentifiable/unknown."""
    px, py = point
    for item in reversed(items[:upto]):
        tag = item["tag"]
        if tag not in _PAINTED or tag == "line":
            continue
        if tag == "rect":
            box = item["box"]
            fill = item["paint"]
            if fill[0] == "none":
                continue
            if box is None:
                return None
            x0, y0, x1, y1, inset = box
            if not (x0 + inset <= px <= x1 - inset and y0 + inset <= py <= y1 - inset):
                if x0 - 1 <= px <= x1 + 1 and y0 - 1 <= py <= y1 + 1:
                    return None  # inside the rounded-corner zone: uncertain
                continue
            opacity = item["opacity"]
            if fill[0] != "solid" or opacity is None or opacity < 1:
                return None
            return fill[1]
        if tag in {"circle", "ellipse", "image", "polygon", "polyline", "path", "use"}:
            if tag in {"polygon", "polyline", "path"} and item["paint"][0] == "none":
                continue
            box = item["box"]
            if box is not None and not (box[0] - 1 <= px <= box[2] + 1 and box[1] - 1 <= py <= box[3] + 1):
                continue
            return None  # shape covers point or extent unknown: refuse to guess
    return None


def _contrast_issues(items, canvas, has_css_fill):
    if has_css_fill:
        return
    _measure_shapes(items, canvas)
    for index, item in enumerate(items):
        if item["tag"] != "text":
            continue
        fg = _hex_rgb(item.get("fill"))
        info = _text_info(item, lower_bound=True)
        if fg is None or info is None or info["fill_override"] or not info["content"]:
            continue
        if item["opacity"] is None or item["opacity"] < 1:
            continue
        left = min(l for l, _ in info["lines"])
        right = max(r for _, r in info["lines"])
        py = info["y"] - 0.35 * info["size"]
        backgrounds = {_background_at(items, index, (px, py))
                       for px in ((left + right) / 2, left + 1, right - 1)}
        if len(backgrounds) != 1 or None in backgrounds:
            continue
        bg = next(iter(backgrounds))
        ratio = _contrast(fg, bg)
        minimum = svg_threshold(item["node"], info["size"])
        if ratio < minimum:
            yield item, (f"Text {info['content'][:40]!r} fill {item['fill'].strip()} on solid "
                         f"#{bg[0]:02X}{bg[1]:02X}{bg[2]:02X} has contrast {ratio:.2f}:1 (< {minimum:g}:1)")


def _css_has_fill(root):
    return any(_local(n) == "style" and "fill" in "".join(n.itertext()).lower()
               for n in root.iter(etree.Element))


def _static_block_issues(tree, root, *, slide_spec=None, allow_small_fonts=False):
    from scripts.svg_text import conversion_issues

    items = _walk(root)
    found = list(conversion_issues(root, items, slide_spec))
    canvas = _canvas_size(root)
    if canvas is None or allow_small_fonts:
        return found
    for item, message in _bounds_issues(items, canvas):
        found.append((item["node"], "FM-01", message))
    for item, message in _contrast_issues(items, canvas, _css_has_fill(root)):
        found.append((item["node"], "FM-04", message))
    return found


def _bbox_overlap(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def _path_box(item):
    d = item["node"].get("d", "")
    if not item["ok"] or re.search(r"[^MLCSQTZ0-9eE.,+\-\s]", d):
        return None
    nums = [float(n) for n in re.findall(_NUM, d)]
    if len(nums) < 4 or len(nums) % 2:
        return None
    xs, ys = nums[0::2], nums[1::2]
    return (min(xs) + item["tx"], min(ys) + item["ty"], max(xs) + item["tx"], max(ys) + item["ty"])


def _measure_shapes(items, canvas):
    """Each item belongs to this single SVG traversal and this canvas only."""
    for item in items:
        if item["tag"] in _PAINTED:
            item["paint"] = _solid_fill(item)
            item["box"] = _shape_box(item, canvas)


def _shape_box(item, canvas):
    """Absolute shape bounds. Rectangles carry the rounded corner inset as well."""
    tag, node = item["tag"], item["node"]
    if not item["ok"]:
        return None
    if tag == "line":
        sw = _length(_prop(node, "stroke-width") or "")
        stroke = _prop(node, "stroke")
        if not sw or sw < 2 or not stroke or stroke.strip().lower() in {"none", "transparent"}:
            return None
        coords = [_length(node.get(k) or "0") for k in ("x1", "y1", "x2", "y2")]
        if None in coords:
            return None
        x1, y1, x2, y2 = coords
        h = sw / 2
        return (min(x1, x2) + item["tx"] - h, min(y1, y2) + item["ty"] - h,
                max(x1, x2) + item["tx"] + h, max(y1, y2) + item["ty"] + h)
    if tag in {"rect", "image"}:
        return _rect_box(item, canvas)
    if tag in {"circle", "ellipse"}:
        cx, cy = _length(node.get("cx") or "0"), _length(node.get("cy") or "0")
        rx = _length(node.get("r") or node.get("rx") or "")
        ry = _length(node.get("r") or node.get("ry") or "")
        if None in (cx, cy, rx, ry):
            return None
        return (cx - rx + item["tx"], cy - ry + item["ty"], cx + rx + item["tx"], cy + ry + item["ty"])
    if tag == "polygon":
        nums = [float(n) for n in re.findall(_NUM, node.get("points", ""))]
        if len(nums) < 6 or len(nums) % 2:
            return None
        xs, ys = nums[0::2], nums[1::2]
        return (min(xs) + item["tx"], min(ys) + item["ty"], max(xs) + item["tx"], max(ys) + item["ty"])
    if tag == "path":
        return _path_box(item)
    return None


def _warning(path, page, item_node, tree, code, message):
    try:
        rel = re.sub(r"\{[^}]*\}", "", tree.getelementpath(item_node))
    except (ValueError, KeyError):
        rel = ""
    return {"slide_number": page, "file": str(path), "code": code, "message": message,
            "path": "/svg" if not rel or rel == "." else "/svg/" + rel}


FM05_MIN_CHARS = 40
FM05_EXEMPT_BLOCK_KINDS = {"quote", "svg_chart", "svg_diagram"}
_BASIC_SHAPES = {"line", "rect", "path", "circle", "polygon"}


def _match_slide_spec(spec_data, file_path, page):
    if not isinstance(spec_data, dict):
        return None
    slides = spec_data.get("slides")
    if not isinstance(slides, list):
        return None
    for entry in slides:
        if not isinstance(entry, dict):
            continue
        if entry.get("output_svg") == file_path.name:
            return entry
        num = entry.get("slide_number")
        if page is not None and not isinstance(num, bool) and num == page:
            return entry
    return None


def _is_fm05_content_slide(slide_spec):
    if not isinstance(slide_spec, dict):
        return False
    if not any(k in slide_spec for k in ("layout_pattern", "page_type", "blocks")):
        return False
    if is_structural_slide(slide_spec):
        return False
    blocks = slide_spec.get("blocks")
    if isinstance(blocks, list):
        for block in blocks:
            if isinstance(block, dict) and str(block.get("kind") or "").strip().lower() in FM05_EXEMPT_BLOCK_KINDS:
                return False
    return True


def _font_findings(tree, page):
    from scripts.font_pairing import Run, check_runs
    from scripts.ppt_master_runtime import _split_font_stack

    def walk(node, family="", weight="400", role="body", card="", text=False, explicit=""):
        if not isinstance(node.tag, str) or _local(node) in {"defs", "metadata", "style"}:
            return
        family = _prop(node, "font-family") or family
        weight = _prop(node, "font-weight") or weight
        role = node.get("data-text-role", role).lower().replace("-", "_")
        if _local(node) == "g":
            explicit = node.get("data-card-id") or explicit
            card = explicit or node.get("id") or tree.getpath(node)
        text = text or _local(node) == "text"

        def segment(value, location):
            if text and value and value.strip() and family:
                bold = weight.lower() in {"bold", "bolder"} or (_length(weight) or 0) >= 600
                names = _split_font_stack(family)
                if names:
                    yield Run(location, names[0], value, bold, role, card)

        yield from segment(node.text, tree.getpath(node))
        for child in node:
            yield from walk(child, family, weight, role, card, text, explicit)
            yield from segment(child.tail, tree.getpath(child) + "/tail")

    return check_runs(walk(tree.getroot()), page)


def _static_warnings_for_file(file_path, *, slide_spec=None, template_dir=""):
    from scripts.svg_text import readability_hints

    match = re.fullmatch(r"slide_(\d+)", file_path.stem, re.I)
    page = int(match[1]) if match else None
    try:
        parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)
        with file_path.open("rb") as stream:
            tree = etree.parse(stream, parser)
    except etree.XMLSyntaxError:
        return []
    root = tree.getroot()
    canvas = _canvas_size(root) if root.tag in ("svg", "{http://www.w3.org/2000/svg}svg") else None
    if canvas is None:
        return []
    items = _walk(root)
    warnings = [_warning(file_path, page, node, tree, "FM-01", message)
                for node, message in readability_hints(items, _length)]
    warnings.extend(_warning(file_path, page, root, tree, i.code, str(i))
                    for i in _font_findings(tree, page) if i.code.endswith("_WARNING"))
    texts = [(i, it) for i, it in enumerate(items) if it["tag"] == "text"]
    if template_dir:
        for _, item in texts:
            if template_dir in "".join(item["node"].itertext()):
                warnings.append(_warning(
                    file_path, page, item["node"], tree, "TEMPLATE_NAME_LEAK_WARNING",
                    f"Slide text contains the template directory name {template_dir!r}."))
    # FM-02 and FM-01 use the same geometry but have different paint rules.
    _measure_shapes(items, canvas)
    covers = [(i, it) for i, it in enumerate(items)
              if it["tag"] in {"rect", "circle", "ellipse", "polygon", "path", "line"}
              and it["box"] and it["opacity"] is not None and it["opacity"] >= 0.3
              and (it["tag"] == "line" or it["paint"][0] != "none")]
    cards = [(i, it) for i, it in enumerate(items)
             if it["tag"] == "rect" and it["box"] and (it["paint"][0] != "none" or it["node"].get("stroke"))]
    for i, item in texts:
        info = _text_info(item, lower_bound=True)
        if info is None or item["opacity"] is None:
            continue
        for j, later in covers:
            if j <= i:
                continue
            box = later["box"]
            threshold = 0.10 if later["tag"] == "line" else 0.25
            hit = False
            for left, right in info["lines"]:
                line_y = info["y"]
                t_box = (left, line_y - 0.75 * info["size"], right, line_y + 0.05 * info["size"])
                area = (t_box[2] - t_box[0]) * (t_box[3] - t_box[1])
                if area > 0 and _bbox_overlap(box, t_box) / area >= threshold:
                    hit = True
                    break
            if hit:
                warnings.append(_warning(
                    file_path, page, later["node"], tree, "FM-02",
                    f"Possible occlusion: <{later['tag']}> drawn after text {info['content'][:40]!r} "
                    "overlaps its estimated bounds"))
                break
    # FM-01: text sticking out of its enclosing card.
    for i, item in texts:
        info = _text_info(item, lower_bound=False)
        if info is None:
            continue
        right = max(r for _, r in info["lines"])
        left = min(l for l, _ in info["lines"])
        ref_x = {"start": left, "middle": info["x"], "end": right}[info["anchor"]]
        best = None
        for j, earlier in cards:
            if j >= i:
                break
            if earlier["parent"] is not item["parent"]:
                continue
            box = earlier["box"]
            w, h = box[2] - box[0], box[3] - box[1]
            if w < 60 or h < 24 or (w >= canvas[0] * 0.95 and h >= canvas[1] * 0.95):
                continue
            if box[0] <= ref_x <= box[2] and box[1] <= info["y"] <= box[3]:
                if best is None or w * h < best[2] * best[3]:
                    best = (box[0], box[1], w, h, box[2])
        if best and (right > best[4] + 12 or left < best[0] - 12):
            over = max(right - best[4], best[0] - left)
            warnings.append(_warning(
                file_path, page, item["node"], tree, "FM-01",
                f"Possible card overflow: text {info['content'][:40]!r} extends ~{over:.0f}px "
                "past its enclosing card"))
    # FM-05: underfilled content slide (when spec identifies a non-exempt content slide).
    if _is_fm05_content_slide(slide_spec):
        visible_chars = sum(
            len(re.sub(r"\s+", "", "".join(it["node"].itertext())))
            for _, it in texts
            if it["opacity"] is None or it["opacity"] > 0
        )
        image_count = sum(1 for it in items if it["tag"] == "image")
        if visible_chars < FM05_MIN_CHARS and image_count == 0:
            warnings.append(_warning(
                file_path, page, root, tree, "FM-05",
                f"Underfilled content slide: only {visible_chars} visible text characters "
                f"(< {FM05_MIN_CHARS}) and no <image>; enrich content or add a visual"))
    # FM-06: density / vector overload.
    line_count = sum(1 for it in items if it["tag"] == "line")
    path_count = sum(1 for it in items if it["tag"] == "path")
    basic_shape_count = sum(1 for it in items if it["tag"] in _BASIC_SHAPES)
    for message in svg_density(root)["warnings"]:
        warnings.append(_warning(file_path, page, root, tree, "FM-06", message))
    vector_reasons = []
    if line_count > 40:
        vector_reasons.append(f"{line_count} <line> elements (> 40)")
    if path_count > 60:
        vector_reasons.append(f"{path_count} <path> elements (> 60)")
    if basic_shape_count > 75:
        vector_reasons.append(f"{basic_shape_count} basic shapes (> 75)")
    if vector_reasons:
        warnings.append(_warning(
            file_path, page, root, tree, "FM-06",
            f"Vector overload: {', '.join(vector_reasons)}; prefer a real chart or background asset"))
    return warnings


def svg_files(path):
    path = Path(path)
    if path.is_dir():
        return sorted(p for p in path.iterdir() if p.suffix.lower() == ".svg" and p.is_file())
    if path.suffix.lower() == ".svg" and path.is_file():
        return [path]
    raise FileNotFoundError(f"Expected an SVG file or directory at {path}")


def static_warnings(files, spec):
    spec_data = optional_plan(spec)
    theme = (spec_data or {}).get("theme")
    template_dir = ""
    if isinstance(theme, dict) and theme.get("source_type") == "user_template":
        template_dir = PureWindowsPath(str(theme.get("template_dir") or "").strip()).name
    warnings = []
    for file_path in files:
        match = re.fullmatch(r"slide_(\d+)", file_path.stem, re.I)
        page = int(match[1]) if match else None
        slide_spec = _match_slide_spec(spec_data, file_path, page)
        warnings.extend(_static_warnings_for_file(
            file_path, slide_spec=slide_spec, template_dir=template_dir))
    return warnings


def _svg_file(path, *, expected_canvas=None, asset_root=None, allow_small_fonts=False, spec_data=None):
    match = re.fullmatch(r"slide_(\d+)", path.stem, re.I)
    page = int(match[1]) if match else None
    slide_spec = _match_slide_spec(spec_data, path, page)
    if page is None and slide_spec:
        page = slide_spec.get("slide_number")
    errors = []

    def report(field, code, message):
        errors.append(Issue(path, field, code, message, page))

    try:
        parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)
        with path.open("rb") as stream:
            tree = etree.parse(stream, parser)
    except etree.XMLSyntaxError as exc:
        report("/", "XML_PARSE", str(exc))
        return errors
    root = tree.getroot()
    if root.tag not in ("svg", "{http://www.w3.org/2000/svg}svg"):
        report("/", "SVG_ROOT", "Expected <svg>")
        return errors
    if not allow_small_fonts and not tree.docinfo.doctype:
        for issue in _font_findings(tree, page):
            if issue.code.endswith("_ERROR"):
                report(issue.location, issue.code, str(issue))
    if tree.docinfo.doctype:
        report("/", "DOCTYPE", "SVG must not depend on DTDs")
    elif next(root.iter("{*}linearGradient", "{*}radialGradient"), None) is not None:
        try:
            for message in validate_svg_project_gradients(path):
                report("/svg", "GRADIENT", message)
        except (ParseError, LookupError, ValueError) as exc:
            report("/", "XML_PARSE", str(exc))
    if tree.xpath('//processing-instruction("xml-stylesheet")'):
        report("/", "STYLESHEET", "External XML stylesheets are forbidden")
    raw_viewbox = root.get("viewBox", "").strip()
    box = re.split(r"\s*,\s*|\s+", raw_viewbox)
    if expected_canvas is not None:
        w, h = expected_canvas
        if box != ["0", "0", str(w), str(h)]:
            report("/svg/@viewBox", "VIEWBOX",
                   f"Expected 0 0 {w} {h} to match spec canvas, got {raw_viewbox!r}")
    elif box not in (["0", "0", str(w), str(h)] for w, h in CANVASES):
        report("/svg/@viewBox", "VIEWBOX", "Expected 0 0 1280 720 or 0 0 1920 1080")
    for node, code, message in _static_block_issues(
            tree, root, slide_spec=slide_spec, allow_small_fonts=allow_small_fonts):
        relative = re.sub(r"\{[^}]*\}", "", tree.getelementpath(node))
        report("/svg" if node is root else "/svg/" + relative, code, message)
    ids = {node.get("id") for node in root.iter(etree.Element) if node.get("id")}
    selectors = set(TEXT_TAGS)
    for node in root.iter(etree.Element):
        if etree.QName(node).localname.lower() in TEXT_TAGS:
            selectors.update("." + name.lower() for name in node.get("class", "").split())
            if node.get("id"):
                selectors.add("#" + node.get("id").lower())
    for node in root.iter(etree.Element):
        tag = etree.QName(node).localname.lower()
        relative = re.sub(r"\{[^}]*\}", "", tree.getelementpath(node))
        field = "/svg" if node is root else "/svg/" + relative
        if (tag == "image" and "id" in node.attrib and node.getparent() is not root
                and node.getparent().tag == "{http://www.w3.org/2000/svg}svg"):
            report(field + "/@id", "CROP_IMAGE_ID",
                   "Move the inner image id to data-pptx-shape-name on the enclosing crop svg")
        if tag == "script":
            report(field, "SCRIPT", "Scripts are forbidden")
        if tag == "link":
            report(field, "STYLESHEET", "Linked stylesheets are forbidden")
        if tag in {"filter", "fegaussianblur", "fedropshadow", "foreignobject", "mask"}:
            report(field, "FM-08", f"<{etree.QName(node).localname}> risks rasterization")
        if tag == "style":
            css = "".join(node.itertext())
            _css_checks(css, field, report, selectors=selectors,
                        check_font_size=not allow_small_fonts)
        is_text = tag in TEXT_TAGS
        for key, value in node.attrib.items():
            attr = etree.QName(key).localname
            location = field + "/@" + attr
            value = value.strip()
            if attr == "style":
                _css_checks(value, location, report, is_text, inline=True,
                            check_font_size=(not allow_small_fonts) and (tag in FONT_SIZE_TAGS))
            elif tag in FONT_SIZE_TAGS and attr == "font-size":
                if not allow_small_fonts and _small_font_size(value) is not None:
                    report(location, "FM-01", f"Font size {value!r} is below minimum 12px/12pt")
            elif "javascript:" in re.sub(r"\s+", "", value.lower()):
                report(location, "JAVASCRIPT", "JavaScript URL")
            elif tag == "image" and attr == "href":
                valid = value[1:] in ids if value.startswith("#") else _local_image(
                    path, value, asset_root=asset_root)
                if not valid:
                    report(location, "IMAGE", "Expected embedded image or existing local file")
            elif attr in {"filter", "backdrop-filter"} or (
                is_text and attr in {"fill", "clip-path", "mask"} and value.lower().startswith("url(")
            ):
                report(location, "FM-08", f"{attr} risks rasterization")
    return errors


def _collect_svg_small_fonts(file_path):
    warnings = []
    try:
        parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)
        with file_path.open("rb") as stream:
            tree = etree.parse(stream, parser)
    except etree.XMLSyntaxError:
        return warnings
    root = tree.getroot()
    if root.tag not in ("svg", "{http://www.w3.org/2000/svg}svg"):
        return warnings

    def add_warning(location, raw_val, size_float, unit):
        warnings.append({
            "file": str(file_path),
            "path": location,
            "font_size": raw_val,
            "size_px": size_float,
            "unit": unit,
            "message": f"Font size {raw_val!r} is below minimum 12px/12pt",
        })

    for node in root.iter(etree.Element):
        tag = etree.QName(node).localname.lower()
        relative = re.sub(r"\{[^}]*\}", "", tree.getelementpath(node))
        field = "/svg" if node is root else "/svg/" + relative
        if tag == "style":
            css = "".join(node.itertext())
            for raw_val, size_float, unit in _iter_css_small_font_sizes(css, inline=False):
                add_warning(field, raw_val, size_float, unit)
        if tag not in FONT_SIZE_TAGS:
            continue
        for key, value in node.attrib.items():
            attr = etree.QName(key).localname
            location = field + "/@" + attr
            raw_val = value.strip()
            if attr == "style":
                for css_val, size_float, unit in _iter_css_small_font_sizes(raw_val, inline=True):
                    add_warning(location, css_val, size_float, unit)
            elif attr == "font-size":
                parsed = _small_font_size(raw_val)
                if parsed is not None:
                    add_warning(location, raw_val, parsed[0], parsed[1])
    return warnings


def collect_small_font_warnings(path) -> list[dict]:
    files = svg_files(path)
    warnings = []
    for file_path in files:
        warnings.extend(_collect_svg_small_fonts(file_path))
    return warnings


def _normalize_canvas(canvas):
    if isinstance(canvas, dict):
        w, h = canvas.get("width_px"), canvas.get("height_px")
    elif isinstance(canvas, (tuple, list)) and len(canvas) == 2:
        w, h = canvas
    else:
        raise ValueError(f"Invalid canvas: {canvas!r}")
    if (not isinstance(w, int) or isinstance(w, bool)
            or not isinstance(h, int) or isinstance(h, bool) or w <= 0 or h <= 0):
        raise ValueError(f"Invalid canvas dimensions: {canvas!r}")
    return (w, h)


def _resolve_svg_inputs(spec, canvas, errors):
    expected = _normalize_canvas(canvas) if canvas is not None else None
    spec_data = spec
    if spec is not None:
        if isinstance(spec, dict):
            spec_canvas = _normalize_canvas(spec["canvas"])
        else:
            spec_path = Path(spec)
            spec_errors = []
            spec_data = _load(spec_path, spec_errors, "spec")
            errors.extend(spec_errors)
            if spec_errors:
                return None, None
            raw = spec_data["canvas"]
            spec_canvas = (raw["width_px"], raw["height_px"])
            if spec_canvas not in CANVASES:
                errors.append(Issue(spec_path, "$.canvas", "CANVAS", "Expected 1280x720 or 1920x1080"))
                return None, None
        if expected is not None and expected != spec_canvas:
            raise ValueError(f"Conflicting canvas {expected} and spec canvas {spec_canvas}")
        expected = spec_canvas
    return expected, spec_data


def validate_svg(path, *, spec=None, canvas=None, asset_root=None, allow_small_fonts=False):
    files = svg_files(path)
    if not files:
        raise FileNotFoundError(f"No SVG files in {Path(path)}")
    errors = []
    expected_canvas, spec_data = _resolve_svg_inputs(spec, canvas, errors)
    if errors:
        return errors
    if spec_data and spec_data.get("schema_version") == "1.3":
        from scripts.font_pairing import theme_issues
        for issue in theme_issues(spec_data["theme"]["fonts"]):
            if issue.code.endswith("_ERROR"):
                errors.append(Issue(Path(path), "$.theme.fonts." + issue.location, issue.code, str(issue)))
    resolved_asset_root = Path(asset_root).resolve() if asset_root is not None else None
    for file in files:
        errors.extend(_svg_file(
            file,
            spec_data=spec_data,
            expected_canvas=expected_canvas,
            asset_root=resolved_asset_root,
            allow_small_fonts=allow_small_fonts,
        ))
    return errors
