"""Advisory image placement checks. Never grant build or review authority."""
from __future__ import annotations

from math import isfinite
from pathlib import Path
import re

from lxml import etree

from scripts.project_io import digest
from scripts.layout_geometry import _properties, _transform
from scripts.media_slots import _images, _local


def _box(values):
    if len(values) != 4 or not all(type(v) in (int, float) and isfinite(v) for v in values):
        raise ValueError("--target-box requires four finite canvas coordinates")
    if min(values[2:]) <= 0:
        raise ValueError("--target-box requires positive width and height")
    return list(map(float, values))


def _svg_boxes(deck, page, canvas):
    """Missing slots may use a planned box. Unsupported geometry stays unknown."""
    path = _local(deck, Path("04_slides") / page["output_svg"])
    if not path.is_file():
        return {}
    try:
        tree, nodes = _images(path)
        root = tree.getroot()
        view = [float(v) for v in re.split(r"[\s,]+", root.get("viewBox", "").strip())]
        if tree.docinfo.doctype or view != [0, 0, canvas["width_px"], canvas["height_px"]]:
            return None
        for style in root.iter("{*}style"):
            if re.search(r"\b(?:width|height|x|y|transform|clip-path|mask)\s*:", style.text or "", re.I):
                return None
        for node in root.iter("{*}g"):
            if slot := node.get("data-pending-image-slot"):
                if slot in nodes:
                    return None
                nodes[slot] = node
    except (OSError, ValueError, etree.XMLSyntaxError):
        return None
    boxes = {}
    for slot, node in nodes.items():
        try:
            props = _properties(node)
            rect = _box([float(props.get(k, "0").removesuffix("px"))
                         for k in ("x", "y", "width", "height")])
            for element in (node, *node.iterancestors()):
                style = _properties(element)
                if ("transform-origin" in style or "clip-path" in style or "mask" in style
                        or element is not root and etree.QName(element).localname == "svg"):
                    raise ValueError("Unsupported geometry")
                rect = _transform(rect, style.get("transform"))
            boxes[slot] = (_box(rect), node.get("preserveAspectRatio", "xMidYMid meet"))
        except ValueError:
            boxes[slot] = (None, None)
    return boxes


def check_options(count, target_box, exception):
    """Reject invalid requests before acquiring any bytes."""
    if target_box is not None:
        if count != 1:
            raise ValueError("--target-box requires a single slide and slot")
        _box(target_box)
    if exception is not None and (len(exception) != 2 or not re.fullmatch("[a-f0-9]{64}", exception[0])
                                  or not exception[1].strip()):
        raise ValueError("--review-exception requires a placement ID and a reason")


def placement_reviews(deck, spec, items, target_box=None, exception=None):
    """Recompute from normalized pixels and current geometry, even on cache hits."""
    if target_box is not None:
        target_box = _box(target_box)
    pages = {p["slide_number"]: p for p in spec["slides"]}
    by_page = {}
    reviews = []
    for item in items:
        number, slot = item["slide_number"], item["slot_id"]
        if number not in by_page:
            by_page[number] = _svg_boxes(deck, pages[number], spec["canvas"])
        boxes = by_page[number]
        box, fit = (boxes.get(slot, (target_box, "xMidYMid meet"))
                    if boxes is not None else (None, None))
        width, height = item["width"], item["height"]
        review = dict(slide_number=number, slot_id=slot, effective_px=[width, height],
                      target_box=box, placement_id=None, scale=None, status="unknown")
        reviews.append(review)
        if box is None:
            continue
        # Conservative upper bound for a fill or non-uniform stretch, not an
        # assessment of sharpness. Equal pixels can come from different crops.
        scale = max(box[2] / width, box[3] / height)
        identity = digest([spec["project_slug"], spec["canvas"], number, slot,
                           item["raw_sha256"], item["final_sha256"], item.get("crop"), box, fit])
        review.update(placement_id=identity, scale=scale,
                      status="review" if scale > 1 else "within_target")
        if scale > 1 and exception and exception[0] == identity:
            review.update(status="exception", reason=exception[1])
    return reviews


def placement_message(review):
    width, height = review["effective_px"]
    label = f"slide {review['slide_number']} slot {review['slot_id']}: {width}x{height}px"
    if review["status"] == "unknown":
        return f"{label} 目标尺寸未知，补齐目标框后复看"
    _, _, w, h = review["target_box"]
    action = {"review": "放大风险，复看实图", "within_target": "无需放大",
              "exception": f"本次例外 {review.get('reason', '')}"}[review["status"]]
    return f"{label} → {w:g}x{h:g}px ({review['scale']:.2f}x) {action} [{review['placement_id']}]"
