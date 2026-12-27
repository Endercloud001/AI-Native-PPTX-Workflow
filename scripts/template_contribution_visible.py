"""Conservative SVG paint evidence. Unknown compositing goes to visual review."""

from math import isfinite
import re

from lxml import etree

from scripts.layout_geometry import _painted, _properties, _transform


PAINT = {"rect", "circle", "ellipse", "line", "path", "polygon", "polyline", "text", "use", "image"}


def tag(node):
    return etree.QName(node).localname


def _opacity(raw):
    try:
        return float(raw[:-1]) / 100 if raw.endswith("%") else float(raw)
    except ValueError:
        return None


def _rect(chain):
    try:
        x, y, w, h = [float(chain[0].get(k, "0").removesuffix("px"))
                      for k in ("x", "y", "width", "height")]
        for own in chain:
            if "transform-origin" in own:
                return None
            x, y, w, h = _transform((x, y, w, h), own.get("transform"))
        if all(map(isfinite, (x, y, w, h))):
            return x, y, x + w, y + h
    except ValueError:
        pass
    return None


def _solid(color):
    color = color.lower()
    if re.fullmatch(r"#[0-9a-f]{3}", color):
        return "#" + "".join(ch * 2 for ch in color[1:])
    if re.fullmatch(r"#[0-9a-f]{6}", color):
        return color
    return {"white": "#ffffff", "black": "#000000"}.get(color)


def _contains(outer, inner):
    return all(a <= b for a, b in zip(outer[:2], inner[:2])) and all(
        a >= b for a, b in zip(outer[2:], inner[2:]))


def _overlap(a, b):
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def paint_order(root):
    """Record conservative bounds, compositing uncertainty and inherited paint."""
    canvas = tuple(map(float, re.split(r"[\s,]+", root.get("viewBox", "").strip())))
    if len(canvas) != 4 or canvas[:2] != (0, 0) or not all(map(isfinite, canvas)):
        raise ValueError("Invalid viewBox")
    css = root.find(".//{*}style") is not None
    layers = []
    for node in root.iter(etree.Element):
        kind = tag(node)
        if kind not in PAINT:
            continue
        parents = [node, *node.iterancestors()]
        chain = [_properties(elem) for elem in parents]
        if not _painted(parents, chain):
            continue
        props = {}
        for own in reversed(chain):
            props.update(own)
        if kind == "line" and props.get("stroke", "none") in ("none", "transparent"):
            continue
        if kind == "text" and not "".join(node.itertext()).strip():
            continue
        box = _rect(chain) if kind in {"rect", "image"} else None
        if box and (box[2] <= box[0] or box[3] <= box[1] or not _overlap(box, canvas)):
            continue
        uncertain = css or box is None or any(
            _opacity(p.get("opacity", "1")) != 1 or any(p.get(k, "none") != "none"
            for k in ("clip-path", "mask", "filter", "mix-blend-mode")) for p in chain)
        fill = None
        if kind == "rect":
            fill = _solid(props.get("fill", "black"))
            uncertain |= (not fill or _opacity(props.get("fill-opacity", "1")) != 1
                          or "rx" in node.attrib or "ry" in node.attrib
                          or props.get("stroke", "none") != "none")
        layers.append((node, box, fill if not uncertain else None, uncertain, parents))
    return canvas, layers


def visibility(order, carrier):
    """One reason per location even when a duplicate is also covered."""
    canvas, layers = order
    outcomes = []
    for i, (_, box, fill, uncertain, parents) in enumerate(layers):
        if carrier not in parents:
            continue
        reason = "UNCERTAIN" if uncertain else "VISIBLE"
        if (fill and _contains(box, canvas) and any(
                color == fill and _contains(bounds, canvas)
                for _, bounds, color, _, _ in layers[:i])):
            reason = "DUPLICATE_BASE"
        elif box:
            for other, bounds, color, _, _ in layers[i + 1:]:
                if bounds and not _overlap(bounds, box):
                    continue
                if color and _contains(bounds, box):
                    reason = "OCCLUDED"
                    break
                if bounds or tag(other) != "text":
                    reason = "UNCERTAIN"
        outcomes.append(reason)
    for reason in ("VISIBLE", "UNCERTAIN", "DUPLICATE_BASE", "OCCLUDED"):
        if reason in outcomes:
            return reason
    return "HIDDEN"
