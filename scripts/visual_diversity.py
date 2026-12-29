"""Advisory SVG reuse checks. No slide naming convention is required."""
from collections import Counter, defaultdict
from itertools import combinations
from math import hypot, isfinite
import re
from xml.etree import ElementTree as ET

from scripts.ppt_master_runtime import ensure_ppt_master_on_path


def _transform(value, parent):
    """Accumulate axis-aligned SVG placements, skipping unsupported transforms."""
    sx, sy, tx, ty = parent
    while value.strip():
        match = re.match(r"[\s,]*(translate|scale)\s*\(([^)]+)\)", value)
        if not match:
            return None
        args = list(map(float, match[2].replace(",", " ").split()))
        if len(args) not in (1, 2):
            return None
        if match[1] == "translate":
            tx += sx * args[0]
            ty += sy * (args[1] if len(args) == 2 else 0)
        else:
            sx *= args[0]
            sy *= args[-1]
        value = value[match.end():]
    return sx, sy, tx, ty


def _geometry(node, icons, groups, parent=(1, 1, 0, 0)):
    tag = node.tag.split("}")[-1]
    if (node.get("data-brand-mark") == "true" or tag in {"defs", "clipPath", "mask"}
            or re.fullmatch(r"(bg|background|header|footer)([-_].*)?", node.get("id", ""), re.I)):
        return []
    if icon := node.get("data-icon"):
        icons[icon] += 1
    try:
        transform = _transform(node.get("transform", ""), parent)
        if not transform:
            return []
        shape = _shape(node)
    except (ValueError, OverflowError):
        return []
    if shape and len(shape[1]) >= 2:
        kind, coords = shape
        placed = tuple(v * transform[i % 2] +
                       (0 if i >= 2 and kind in {"circle", "rect", "ellipse"} else transform[2 + i % 2])
                       for i, v in enumerate(coords))
        return [(kind, placed)] if all(map(isfinite, placed)) else []
    shapes = [s for child in node for s in _geometry(child, icons, groups, transform)]
    if tag == "g" and len(shapes) >= 2 and not _star(shapes):
        groups.append(_fingerprint(shapes))
    return shapes


def _warning(file, code, message, **details):
    return dict(file=str(file), path="/svg", code=code, message=message, **details)


def _shape(node):
    tag = node.tag.split("}")[-1]
    if tag == "path":
        ensure_ppt_master_on_path()
        from svg_to_pptx.drawingml.paths import parse_svg_path, svg_path_to_absolute
        commands = svg_path_to_absolute(parse_svg_path(node.get("d", "")))
        if not commands or any(c.cmd == "A" for c in commands):
            return None
        return "".join(c.cmd for c in commands), tuple(v for c in commands for v in c.args)
    if tag in {"polygon", "polyline"}:
        coords = tuple(map(float, node.get("points", "").replace(",", " ").split()))
        if len(coords) >= 4 and not len(coords) % 2:
            return tag, coords
    keys = {"circle": "cx cy r", "ellipse": "cx cy rx ry", "rect": "x y width height",
            "line": "x1 y1 x2 y2"}.get(tag)
    if keys:
        return tag, tuple(float(node.get(k, 0)) for k in keys.split())


def _fingerprint(shapes):
    """Preserve command order, aspect and spacing relative to the first point."""
    x, y = shapes[0][1][:2]
    offsets = []
    for tag, coords in shapes:
        for i, value in enumerate(coords):
            dimension = i >= 2 and tag in {"circle", "ellipse", "rect"}
            offsets.append(value if dimension else value - (x, y)[i % 2])
    scale = max(map(abs, offsets)) or 1
    return tuple(t for t, _ in shapes), tuple(round(v / scale, 4) for v in offsets)


def _star(shapes):
    # Four triangular rays with a common base midpoint and orthogonal tips.
    if len(shapes) != 4 or not all(t in {"MLLZ", "polygon"} and len(c) == 6 for t, c in shapes):
        return False
    tips = []
    centers = []
    for _, (x, y, a, b, c, d) in shapes:
        cx, cy = (a + c) / 2, (b + d) / 2
        centers.append((cx, cy))
        tips.append((x - cx, y - cy))
    radius = max(hypot(*p) for p in tips)
    return (radius > 0 and all(hypot(x - centers[0][0], y - centers[0][1]) < radius * .01
                               for x, y in centers)
            and {(round(x / radius), round(y / radius)) for x, y in tips}
            == {(1, 0), (-1, 0), (0, 1), (0, -1)})


def _chains(shapes):
    """Count connected routes between ring nodes, including forked connectors."""
    circles = defaultdict(set)
    lines, heads = [], []
    for tag, c in shapes:
        if tag == "circle":
            circles[c[:2]].add(c[2])
        elif tag == "line":
            lines.append(c)
        elif tag in {"MLLZ", "polygon"} and len(c) == 6:
            heads.append(c)
    if not heads or not lines or not circles:
        return 0

    graph = defaultdict(set)

    def connect(a, b):
        graph[a].add(b)
        graph[b].add(a)

    for x, y, end, bottom in lines:
        if x == end:
            # Branch stems may join a riser anywhere between its endpoints.
            for a, b, u, v in lines:
                if u == x and min(y, bottom) <= v <= max(y, bottom):
                    connect((u, v), (x, y))
            connect((x, y), (end, bottom))
        elif y == bottom:
            for point, radii in circles.items():
                if point[1] == y and 0 < x - point[0] <= 2 * max(radii):
                    connect(point, (x, y))
            for tip, ty, a, b, c, d in heads:
                if ty == y and a == c and a <= end <= tip and min(b, d) < y < max(b, d):
                    for point, radii in circles.items():
                        if point[1] == y and 0 < point[0] - tip <= 2 * max(radii):
                            connect((end, y), point)
            connect((x, y), (end, bottom))
    count = 0
    while graph:
        pending = [next(iter(graph))]
        component = set()
        while pending:
            point = pending.pop()
            component.add(point)
            pending.extend(graph.pop(point, set()) - component)
        nodes = component & circles.keys()
        if len(nodes) >= 2 and any(len(circles[p]) > 1 for p in nodes):
            count += 1
    return count


def diversity_warnings(files):
    warnings = []
    shells = {}
    motifs = defaultdict(Counter)
    for file in files:
        try:
            root = ET.parse(file).getroot()
        except ET.ParseError:
            continue  # malformed input is reported by the SVG validator
        icons, groups = Counter(), []
        shapes = _geometry(root, icons, groups)
        for icon, count in icons.items():
            if count > 1:
                warnings.append(_warning(file, "DUPLICATE_ICON_IN_SLIDE_WARNING",
                                         f"{icon} occurs {count} times. Choose distinct semantic icons."))
        for signature in groups:
            motifs["group", signature][str(file)] += 1
        shells[file] = Counter(shapes)
        if chains := _chains(shapes):
            motifs["circle-arrow-chain", ()][str(file)] += chains
        i = 0
        while i < len(shapes):
            group = shapes[i:i + 4]
            if _star(group):
                motifs["four-point-star", _fingerprint(group)][str(file)] += 1
                i += len(group)
                continue
            kind, _ = shapes[i]
            if kind.startswith("M") or kind in {"polygon", "polyline"}:
                motifs["path", _fingerprint([shapes[i]])][str(file)] += 1
            i += 1
    for (a, left), (b, right) in combinations(shells.items(), 2):
        if min(left.total(), right.total()) < 3:
            continue
        score = (left & right).total() / (left | right).total()
        if score > .85:
            warnings.append(_warning(a, "IDENTICAL_SLIDE_SHELL_WARNING",
                                     f"{a.name} and {b.name} share geometry (Jaccard {score:.2f}).",
                                     files=[str(a), str(b)], similarity=score))
    for (kind, _), counts in motifs.items():
        if len(counts) >= 3 or counts.total() >= 6:
            warnings.append(_warning(next(iter(counts)), "REUSED_VECTOR_COMBINATION_ERROR",
                                     f"{kind} occurs {counts.total()} times across {len(counts)} slides.",
                                     motif=kind, count=counts.total(), occurrences=dict(counts)))
    return warnings
