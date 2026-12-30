"""Assess native text and bind uncertain backgrounds to local pixels in the host image."""
from __future__ import annotations

from collections import defaultdict
from functools import lru_cache
import math
import re
from xml.etree import ElementTree as ET

from PIL import Image
from pptx import Presentation
from pptx.oxml.ns import qn


def _minimum(points, bold):
    return 3.0 if points is not None and points >= (14 if bold else 18) else 4.5


def svg_threshold(node, size_px):
    """Preflight only. The package audit reads actual hundredths of a point."""
    while node is not None:
        match = re.search(r"(?:^|;)\s*font-weight\s*:\s*([^;!]+)", node.get("style", ""), re.I)
        weight = match[1] if match else node.get("font-weight")
        if weight:
            break
        node = node.getparent()
    bold = (weight or "").strip().lower() in {"bold", "bolder", "600", "700", "800", "900"}
    return _minimum(round(size_px * 7.5) / 10, bold)


def _ratio(foreground, background):
    def luminance(color):
        def linear(byte):
            value = byte / 255
            return value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4
        return sum(w * linear(c) for w, c in zip((.2126, .7152, .0722), color))

    low, high = sorted((luminance(foreground), luminance(background)))
    return (high + .05) / (low + .05)


def _solid(properties):
    if properties is None:
        return None
    color = properties.find(f"{qn('a:solidFill')}/{qn('a:srgbClr')}")
    if color is None or any(prop.tag != qn("a:alpha") or prop.get("val") != "100000"
                            for prop in color):
        return None
    return list(bytes.fromhex(color.get("val")))


def _box(shape):
    props = shape.find(qn("p:spPr"))
    transform = props.find(qn("a:xfrm")) if props is not None else shape.find(qn("p:xfrm"))
    if transform is None:
        return None
    off, extent = transform.find(qn("a:off")), transform.find(qn("a:ext"))
    if off is None or extent is None:
        return None
    x, y = int(off.get("x")), int(off.get("y"))
    return x, y, x + int(extent.get("cx")), y + int(extent.get("cy"))


def _regions(shape, box, layers, base):
    table = shape.find(f".//{qn('a:tbl')}")
    if table is None or not box:
        yield shape, box, _background(box, layers, base) if box else None
        return
    widths = [int(c.get("w")) for c in table.iter(qn("a:gridCol"))]
    y = box[1]
    for row in table.iter(qn("a:tr")):
        x, height = box[0], int(row.get("h"))
        for cell, width in zip(row.iterchildren(qn("a:tc")), widths, strict=True):
            yield cell, (x, y, x + width, y + height), _solid(cell.find(qn("a:tcPr")))
            x += width
        y += height


def _paint(props, box):
    geom = props.find(qn("a:prstGeom")) if props is not None else None
    kind = geom.get("prst") if geom is not None else None
    if not box or kind not in ("rect", "roundRect"):
        return box, None
    color = _solid(props)
    transform = props.find(qn("a:xfrm"))
    if transform is not None and transform.get("rot", "0") != "0":
        return None, None
    if kind == "roundRect":
        adj = geom.find(f"{qn('a:avLst')}/{qn('a:gd')}[@name='adj']")
        formula = adj.get("fmla", "") if adj is not None else "val 16667"
        if not color or not re.fullmatch(r"val [0-9]+", formula):
            return box, None
        x, y, r, b = box
        inset = math.ceil(min(r-x, b-y)*int(formula[4:])/100000)
        return box, {"inner": (x+inset, y+inset, r-inset, b-inset), "color": color}
    grad = props.find(qn("a:gradFill"))
    if grad is None or grad.find(qn("a:lin")) is None:
        return box, color
    stops = []
    for stop in grad.findall(f"{qn('a:gsLst')}/{qn('a:gs')}"):
        rgb = stop.find(qn("a:srgbClr"))
        if rgb is None or any(c.tag != qn("a:alpha") or c.get("val") != "100000" for c in rgb):
            return box, None
        stops.append(bytes.fromhex(rgb.get("val")))
    return box, tuple(stops) if len(stops) >= 2 else None


def _safe_ratio(ink, bg, minimum):
    if ink is None or bg is None:
        return None
    if not isinstance(bg, tuple):
        return _ratio(ink, bg)
    # Luminance is monotone per channel. Bound the entire interpolation,
    # including opposite polarities and mixed-channel interior minima.
    lo, hi = ([fn(channel) for channel in zip(*bg)] for fn in (min, max))
    if _ratio(ink, lo) >= minimum and _ratio(ink, hi) >= minimum:
        white = [255]*3
        if not _ratio(hi, white) <= _ratio(ink, white) <= _ratio(lo, white):
            return min(_ratio(ink, lo), _ratio(ink, hi))
    return None


def _background(box, layers, base):
    x, y, right, bottom = box
    for bounds, color in reversed(layers):
        if not bounds:
            return None
        l, t, r, b = bounds
        if r <= x or l >= right or b <= y or t >= bottom:
            continue
        if isinstance(color, dict):
            l, t, r, b = color["inner"]
            color = color["color"]
        return color if l <= x and t <= y and r >= right and b >= bottom else None
    return base


@lru_cache(maxsize=128)
def _font(family, size, bold):
    from scripts.typeset import _face
    return _face({"family": family, "size_px": size, "weight": 700 if bold else 400})


def _glyphs(nodes, box, size):
    """Partition explicit lines by their largest run before estimating glyph positions."""
    lines = []
    previous = None
    for node in nodes:
        if previous is not node.getparent() or (node.getprevious() is not None
                                                and node.getprevious().tag == qn("a:br")):
            lines.append([])
        lines[-1].append(node)
        previous = node.getparent()
    heights = [max(int(n.find(qn("a:rPr")).get("sz", "0")) if n.find(qn("a:rPr")) is not None
                   else 0 for n in line) or 1200 for line in lines]
    left, top, right, bottom = box
    total = sum(heights)
    y = top
    for line, height in zip(lines, heights):
        end = y + (bottom-top)*height/total
        yield from _line_boxes(line, (left, y, right, end), size, len(lines) > 1)
        y = end


def _line_boxes(nodes, box, size, multiline):
    x, y, right, bottom = box
    weights = []
    for node in nodes:
        props = node.find(qn("a:rPr"))
        latin = props.find(qn("a:latin")) if props is not None else None
        font = None
        if latin is not None and props.get("sz"):
            font = _font(latin.get("typeface"), float(props.get("sz")) / 75,
                         props.get("b") in ("1", "true"))
        weights.append([font.getlength(c) if font else 1 for c in node.findtext(qn("a:t"), "")])
    unit = (right - x) / (sum(map(sum, weights)) or 1)
    if multiline:
        # Font advances are in 96 dpi pixels. The slide and shape use EMUs.
        unit = min(unit, 9525)
        align = nodes[0].getparent().find(qn("a:pPr"))
        if align is not None:
            spare = right - x - unit * sum(map(sum, weights))
            x += spare * {"ctr": .5, "r": 1}.get(align.get("algn"), 0)
    for node, advances in zip(nodes, weights):
        boxes = []
        for c, advance in zip(node.findtext(qn("a:t"), ""), advances):
            end = x + advance * unit
            if not c.isspace():
                boxes.append([x / size[0], y / size[1], end / size[0], bottom / size[1]])
            x = end
        yield boxes


def audit_contrast(pptx_path, pages, native_text):
    """Audit the native package in presentation order with original page numbers."""
    prs = Presentation(str(pptx_path))
    by_page = defaultdict(dict)
    for item in native_text["runs"]:
        by_page[item["slide_number"]][item["shape_id"], item["run_index"]] = item
    errors, checks, manual = [], [], []
    for (number, svg), slide in zip(pages, prs.slides, strict=True):
        source = ET.parse(svg).getroot()
        css = any(re.search(r"(?:fill|opacity|color)\s*:", "".join(style.itertext()), re.I)
                  for style in source.iterfind(".//{*}style"))
        css |= any("var(" in attr for element in source.iter()
                   for attr in (element.get("style", ""), element.get("fill", "")))
        bg = slide.element.find(f".//{qn('p:bgPr')}")
        base = _solid(bg) if bg is not None else [255, 255, 255]
        layers = []
        occurrences = defaultdict(int)
        for shape in slide.element.iter(qn("p:sp"), qn("p:graphicFrame"), qn("p:pic"), qn("p:cxnSp")):
            shape_id = int(shape.find(f"*/{qn('p:cNvPr')}").get("id"))
            box = _box(shape)
            props = shape.find(qn("p:spPr"))
            if props is None or props.find(qn("a:noFill")) is None:
                layers.append(_paint(props, box))
            index = 0
            for region, bounds, background in _regions(shape, box, layers, base):
                nodes = list(region.iter(qn("a:r"), qn("a:fld")))
                glyphs = None
                for offset, node in enumerate(nodes):
                    index += 1
                    item = by_page[number].get((shape_id, index))
                    if not item:
                        continue
                    foreground = _solid(node.find(qn("a:rPr")))
                    minimum = _minimum(item["font_pt"], item["bold"])
                    block = item["block_id"]
                    occurrences[block] += 1
                    ratio = _safe_ratio(foreground, background, minimum)
                    if css or ratio is None or item["font_pt"] is None:
                        if bounds and glyphs is None:
                            glyphs = list(_glyphs(nodes, bounds, (prs.slide_width, prs.slide_height)))
                        manual.append({**item, "minimum": minimum, "foreground": foreground,
                                       "classification": "sampling_uncertain",
                                       "advice": "Check local strokes. For texture use a translucent linearGradient scrim.",
                                       "glyphs": glyphs[offset] if glyphs else [],
                                       "reason": "unresolved_style" if css else "local_background",
                                       "issue_id": f"contrast-{number}-{block}-{occurrences[block]}"})
                        continue
                    checks.append({**item, "minimum": minimum, "ratio": ratio})
                    if ratio < minimum:
                        errors.append(f"[FM-04] real_low_contrast slide {number} block {block} "
                                      f"{item['text']!r}: {ratio:.2f}:1 < {minimum:g}:1")
    return {"checks": checks, "errors": errors, "manual_review": manual}


def render_targets(build, page):
    """Project each text run's glyph cells onto this host PNG, excluding whitespace."""
    targets = []
    for item in build.get("contrast_review", []) if build else ():
        if item["slide_number"] != page["slide_number"]:
            continue
        width, height = page["width"], page["height"]
        boxes = [[max(0, math.floor(l * width)), max(0, math.floor(t * height)),
                  min(width, math.ceil(r * width)), min(height, math.ceil(b * height))]
                 for l, t, r, b in item["glyphs"]]
        target = {k: v for k, v in item.items() if k != "glyphs"}
        targets.append({**target, "png_sha256": page["png_sha256"], "glyph_boxes": boxes})
    return targets


_DIRECTIONS = ((1, 0), (-1, 0), (0, 1), (0, -1))


def _patches(pixels, bounds, x, y):
    """Stable 2x2 patches two pixels beyond a stroke, inside the supplied bounds."""
    left, top, right, bottom = bounds
    for dx, dy in _DIRECTIONS:
        u, v = x + 2*dx, y + 2*dy
        if not (left <= u < right and top <= v < bottom
                and left <= u + dx + dy < right and top <= v + dx + dy < bottom):
            continue
        bg = pixels[u, v]
        if all(math.dist(bg, pixels[u+a, v+b]) <= 8
               for a, b in ((dx, dy), (dy, dx), (dx+dy, dx+dy))):
            yield (dx, dy), (u, v), bg


def _weak_edge(image, bounds, ink, minimum):
    """Preserve the historical manual review thresholds and in-cell search."""
    left, top, right, bottom = bounds
    pixels = image.load()
    for y in range(top, bottom):
        for x in range(left, right):
            if math.dist(pixels[x, y], ink) <= 10:
                for _, point, bg in _patches(pixels, bounds, x, y):
                    if math.dist(ink, bg) >= 18 and _ratio(ink, bg) < minimum:
                        return point
    return None


def _validate_target(image, target, finding, row, decisions):
    key = target["issue_id"]
    if finding.get("text") != target["text"] or finding.get("png_sha256") != target["png_sha256"]:
        raise ValueError(f"{key}: contrast text or PNG changed")
    for field in ("risk", "recheck"):
        if not isinstance(finding.get(field), str) or not finding[field].strip():
            raise ValueError(f"{key}: missing contrast {field}")
    samples, boxes = finding.get("samples"), target["glyph_boxes"]
    if not isinstance(samples, list) or not boxes or len(samples) != len(boxes):
        raise ValueError(f"{key}: supply local contrast samples for every nonblank glyph")
    ratios = []
    for i, (sample, (x, y, right, bottom)) in enumerate(zip(samples, boxes)):
        for field in ("fg", "bg"):
            point = sample.get(field) if isinstance(sample, dict) else None
            if (not isinstance(point, list) or len(point) != 2 or any(type(v) is not int for v in point)
                    or not x <= point[0] < right or not y <= point[1] < bottom):
                raise ValueError(f"{key}: contrast {field} outside glyph {i+1}")
        a, b = sample["fg"], sample["bg"]
        if not 0 < math.dist(a, b) <= 3:
            raise ValueError(f"{key}: contrast pixels must be adjacent at glyph {i+1}")
        fg, bg = image.getpixel(tuple(a)), image.getpixel(tuple(b))
        if target["foreground"] and math.dist(fg, target["foreground"]) > 24:
            raise ValueError(f"{key}: contrast sample misses the foreground of glyph {i+1}")
        if finding.get("result") == "pass":
            edge = _weak_edge(image, boxes[i], target["foreground"] or fg, target["minimum"])
            if edge:
                raise ValueError(f"{key}: [FM-04] real_low_contrast at glyph {i+1} near {edge}, inspect this edge")
        ratios.append(_ratio(fg, bg))
    failed = min(ratios) < target["minimum"]
    if finding.get("result") != ("fail" if failed else "pass"):
        label = "[FM-04] real_low_contrast " if failed else ""
        raise ValueError(f"{key}: {label}contrast decision disagrees with {min(ratios):.2f}:1")
    action = decisions.get(key)
    if failed and (key not in row.get("issues", []) or not action):
        raise ValueError(f"{key}: contrast failure requires FM-04 P0")
    if action:
        if (action.get("slide_number") != target["slide_number"] or action.get("code") != "FM-04"
                or action.get("severity", "P0") != "P0"
                or action.get("action") not in ({"open", "escalate"} if failed else {"resolve"})):
            raise ValueError(f"{key}: invalid FM-04 P0 contrast disposition")


def validate_contrast_review(deck, report, review):
    """Verify local samples after check_render has authenticated the report."""
    from scripts.project_io import file_digest

    rows = {row["slide_number"]: row for row in review.get("pages", [])}
    decisions = {item["issue_id"]: item for item in review.get("dispositions", [])}
    for page in report["pages"]:
        number = page["slide_number"]
        targets = page.get("contrast_review", [])
        row = rows.get(number, {})
        supplied = row.get("contrast", [])
        if not targets and not supplied:
            continue
        if (review.get("render_id") != report["render_id"] or not isinstance(supplied, list)
                or any(not isinstance(item, dict) for item in supplied)
                or len(targets) != len(supplied)
                or {t["issue_id"] for t in targets} != {f.get("issue_id") for f in supplied}):
            raise ValueError(f"slide {number}: missing or stale local contrast decisions")
        path = deck / "05_qa" / page["png_path"]
        if file_digest(path) != page["png_sha256"]:
            raise ValueError(f"slide {number}: contrast PNG changed")
        findings = {f["issue_id"]: f for f in supplied}
        with Image.open(path) as source:
            image = source.convert("RGB")
            for target in targets:
                _validate_target(image, target, findings[target["issue_id"]], row, decisions)


def _components(points):
    """Four-connected regions. Isolated noise cannot pool into a stroke."""
    while points:
        stack = [points.pop()]
        component = set(stack)
        while stack:
            x, y = stack.pop()
            for point in ((x-1, y), (x+1, y), (x, y-1), (x, y+1)):
                if point in points:
                    points.remove(point)
                    stack.append(point)
                    component.add(point)
        yield component


def _ink_masks(pixels, ink, region):
    """Return the tolerant mask and, if ambiguous, its exact-colour subset.

    Only a one-pixel fringe can be attributed to antialiasing. Farther
    near-colours may be a background or a connected weaker stroke. Check
    both interpretations for failures, never certify either as safe.
    """
    x0, y0, x1, y1 = region
    candidates = {(x, y) for y in range(y0, y1) for x in range(x0, x1)
                  if math.dist(pixels[x, y], ink) <= 24}
    strokes = [s for s in _components(candidates) if len(s) >= 3]
    color = tuple(ink)
    exact = {p for stroke in strokes for p in stroke if pixels[p] == color}
    adjacent = (-1, 0, 1)
    ambiguous = any(not any((x+dx, y+dy) in exact for dx in adjacent for dy in adjacent)
                    for stroke in strokes for x, y in stroke if (x, y) not in exact)
    # A field wide enough to contain both sampling probes can only
    # serve as background. Its outer perimeter proves nothing about ink.
    def field(points):
        return any(all((x+dx, y+dy) in points for dx in range(-4, 5) for dy in range(-4, 5))
                   for x, y in points)

    if any(field(stroke) for stroke in strokes):
        return [], [] if field(exact) else [s for s in _components(exact) if len(s) >= 3]
    if ambiguous:
        return strokes, [s for s in _components(exact) if len(s) >= 3]
    return strokes, None


def _on_separate_strip(pixels, stroke, region, left, right, width):
    """An independent band must end on the same paper on both sides."""
    xs, ys = zip(*stroke)
    x0, x1 = min(xs), max(xs)
    if not (x1 < left or x0 >= right):
        return False
    top, bottom = min(ys)-1, max(ys)+1
    band = pixels[x0, top]
    # Account for the guard pixel beyond each side of the search area.
    while x0 > 0 and x0 >= region[0]-1 and pixels[x0-1, top] == band:
        x0 -= 1
    while x1 < width-1 and x1 <= region[2] and pixels[x1+1, top] == band:
        x1 += 1
    if (x0 <= 0 or x1 >= width-1 or x0 < region[0]-1 or x1 > region[2]
            or not (x1 < left or x0 >= right)):
        return False
    for y in range(top, bottom+1):
        paper = pixels[x0-1, y]
        if math.dist(paper, band) <= 8 or math.dist(paper, pixels[x1+1, y]) > 8:
            return False
        if any((x, y) not in stroke and pixels[x, y] != band for x in range(x0, x1+1)):
            return False
    return True


def _background_patch(pixels, size, core, direction, point):
    # A flat 2x2 fragment can be entirely inside an antialiased stroke.
    # Confirm support across and beyond that fragment, away from the ink.
    x, y = point
    dx, dy = direction
    for along in range(3):
        for across in (-1, 0, 1):
            u, v = x+along*dx+across*dy, y+along*dy+across*dx
            if (not 0 <= u < size[0] or not 0 <= v < size[1] or (u, v) in core
                    or math.dist(pixels[u, v], pixels[point]) > 8):
                return False
    return True


def _weak_surround(pixels, size, core, ink, minimum):
    """Veto a pass on weak edges not represented by a stable 3x3 sample.

    A crisp stroke changes directly into the local substrate. On a
    smoothed contour an isolated transition may instead be antialias
    coverage. Look beyond that fringe for weak texture in every direction.
    """
    color = tuple(ink)
    exact = {p for p in core if pixels[p] == color}
    levels = {}

    def weak(x, y):
        if (x, y) in exact:
            return False
        bg = pixels[x, y]
        if bg not in levels:
            levels[bg] = _ratio(ink, bg) < minimum
        return levels[bg]

    w, h = size
    for dx, dy in _DIRECTIONS:
        edges = crisp = 0
        suspect = False
        fringe = set()
        hairline = set()
        for x, y in exact:
            a, b = x+dx, y+dy
            if (a, b) in exact:
                continue
            if not (0 <= a+2*dx < w and 0 <= b+2*dy < h):
                return True
            edges += 1
            if weak(a, b):
                suspect = True
                if (x-dx, y-dy) in exact:
                    fringe.add((a, b))
                else:
                    # With only one opaque pixel across, a long dark
                    # fringe and a narrow background can look identical.
                    # The opposite side supplies no proof of attribution.
                    hairline.add((a, b))
                # A matching colour that continues beyond the ink cannot
                # be explained by antialiasing, even on a hairline.
                for offset in (-2, 2):
                    i, j = a+offset*dy, b+offset*dx
                    if (0 <= i < w and 0 <= j < h and pixels[i, j] == pixels[a, b]
                            and all((i+u, j+v) not in exact for u in (-1, 0, 1) for v in (-1, 0, 1))):
                        return True
            elif pixels[a, b] == pixels[a+dx, b+dy] == pixels[a+2*dx, b+2*dy]:
                crisp += 1
            for distance in (2, 3):
                u, v = x+distance*dx, y+distance*dy
                if (u, v) in exact:
                    break
                if not weak(u, v):
                    continue
                suspect = True
                if not (0 < u < w-1 and 0 < v < h-1):
                    return True
                patch = [(i, j) for i in range(u-1, u+2) for j in range(v-1, v+2)]
                if (all(math.dist(pixels[p], ink) > 24 for p in patch)
                        and sum(weak(*p) for p in patch) >= 4):
                    return True
        if suspect and crisp*2 > edges:
            return True
        # Trace the weak fringe along this face in both directions.
        # Its normal may move by up to one pixel per pixel of travel
        # on a diagonal. Other faces cannot certify a sustained band.
        for contour, span in ((fringe, 2), (hairline, 4)):
            for a, b in contour:
                if all(any((a+dy*t+dx*i, b+dx*t+dy*i) in contour
                           for t in (sign*span, sign*(span+1)) for i in range(-abs(t), abs(t)+1))
                       for sign in (-1, 1)):
                    return True
    return False


def _measure(image, target, pad_x, pad_y, margin):
    boxes, ink = target["glyph_boxes"], target["foreground"]
    result = dict(target, status="manual_review")
    if not ink or not boxes or target.get("reason") == "unresolved_style":
        return result
    pixels = image.load()
    width, height = image.size
    left, top, right, bottom = zip(*boxes)
    if any(not (0 <= l < r <= width and 0 <= t < b <= height) for l, t, r, b in boxes):
        return result
    region = (max(0, min(left)-pad_x), max(0, min(top)-pad_y),
              min(width, max(right)+pad_x), min(height, max(bottom)+pad_y))
    strokes, exact = _ink_masks(pixels, ink, region)
    if exact is None:
        return _sample_mask(image, target, region, strokes, pad_x, pad_y, margin)
    for mask in (exact, strokes):
        sample = _sample_mask(image, target, region, mask, pad_x, pad_y, margin)
        if sample["status"] == "auto_failed":
            return sample
    return result


def _sample_mask(image, target, region, components, pad_x, pad_y, margin):
    result = dict(target, status="manual_review")
    boxes, ink = target["glyph_boxes"], target["foreground"]
    pixels = image.load()
    width, height = image.size
    x0, y0, x1, y1 = region
    left = min(box[0] for box in boxes)
    right = max(box[2] for box in boxes)
    strokes = []
    for stroke in components:
        if any(y in (y0, y1-1) for _, y in stroke):
            return result
        # A stroke on the last searchable column can still be a real
        # glyph. Inspect one pixel beyond it before deciding ownership.
        for edge, outside in ((x0, x0-1), (x1-1, x1)):
            edge_rows = [y for x, y in stroke if x == edge]
            if not edge_rows:
                continue
            if not 0 <= outside < width or any(math.dist(pixels[outside, y], ink) <= 24 for y in edge_rows):
                return result
        if not _on_separate_strip(pixels, stroke, region, left, right, width):
            strokes.append(stroke)
    if not strokes:
        return result
    core = set().union(*strokes)
    # A connected speck can have opposed edges in both axes. At least
    # one stroke must span a meaningful part of each nominal glyph.
    spans = {}
    for stroke in strokes:
        xs, ys = zip(*stroke)
        span = max(max(xs)-min(xs), max(ys)-min(ys)) + 1
        spans.update(dict.fromkeys(stroke, span))
    columns = defaultdict(list)
    for x, y in core:
        edges = {}
        for direction, point, bg in _patches(pixels, (0, 0, width, height), x, y):
            if bg != pixels[x, y] and _background_patch(pixels, image.size, core, direction, point):
                edges[direction] = (_ratio(pixels[x, y], bg), (x, y), point)
        if edges:
            columns[x].append((y, edges))

    # Account for every stroke, including detached marks in the drift
    # allowance. A nearest partial registration can omit the weakest ink.
    evidence = {(x, y) for x in columns for y, _ in columns[x]}
    if any(stroke.isdisjoint(evidence) for stroke in strokes):
        return result
    # A line spanning cells, a panel edge or a clipped stroke is ambiguous.
    for shift in sorted(range(-pad_x, pad_x+1), key=abs):
        samples = []
        covered = set()
        for l, t, r, b in boxes:
            minimum_span = max(5, min(r-l, b-t)/3)
            l, r = l+shift, r+shift
            t, b = max(y0, t-pad_y), min(y1, b+pad_y)
            if any((x, y) in core and (x+1, y) in core
                   for x in (l-1, r-1) for y in range(t, b)):
                break
            points = [(x, y, edges) for x in range(l, r)
                      for y, edges in columns.get(x, ()) if t <= y < b]
            directions = {d for _, _, edges in points for d in edges}
            if (len(points) < 3 or not any(spans[x, y] >= minimum_span for x, y, _ in points)
                    or len({x for x, _, _ in points}) < 2
                    or len({y for _, y, _ in points}) < 2
                    or not any((-dx, -dy) in directions for dx, dy in directions)):
                break
            covered.update((x, y) for x, y, _ in points)
            samples.extend(sample for _, _, edges in points for sample in edges.values())
        else:
            if covered != evidence:
                continue
            worst, fg, bg = min(samples)
            result.update(measured_min_ratio=worst, fg=list(fg), bg=list(bg), offset_x=shift)
            if worst < target["minimum"]:
                result.update(status="auto_failed")
            elif worst >= target["minimum"] + margin and not _weak_surround(
                    pixels, image.size, core, ink, target["minimum"]):
                result.update(status="auto_verified")
            break
    return result


def auto_verify_contrast(image_path, targets, *, pad_x=6, pad_y=2, margin=0.5):
    with Image.open(image_path) as source:
        image = source.convert("RGB")
        return [_measure(image, t, pad_x, pad_y, margin) for t in targets]


def classify_page(path, targets):
    results = auto_verify_contrast(path, targets) if targets else []
    return dict(auto_contrast_checks=[r for r in results if r["status"] != "manual_review"],
                contrast_review=[t for t, r in zip(targets, results) if r["status"] == "manual_review"])


def verify_auto_page(path, page, targets):
    expected = classify_page(path, targets)
    if any(page.get(k) != v for k, v in expected.items()):
        raise ValueError("Changed automatic contrast evidence")
    for row in expected["auto_contrast_checks"]:
        if row["status"] == "auto_failed":
            raise ValueError(f"[FM-04] real_low_contrast {row['issue_id']} "
                             f"{row['measured_min_ratio']:.2f} at {row['fg']}, {row['bg']}")
