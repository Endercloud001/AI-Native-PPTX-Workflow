"""Resolve real per-slide file dependencies and check approved visible text."""
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from scripts.project_io import file_digest, local


def slide_inputs(deck, pages):
    slides = deck / "04_slides"
    files = {}
    for page in pages:
        path = local(slides / page["output_svg"])
        files[path.name] = file_digest(path)
        root = ET.parse(path).getroot()
        for image in root.iter():
            if image.tag.rsplit("}", 1)[-1] != "image":
                continue
            ref = image.get("href") or image.get("{http://www.w3.org/1999/xlink}href", "")
            if ref.lower().startswith("data:"):
                continue
            name = unquote(ref.split("#")[0].split("?")[0])
            asset = (slides / name).resolve()
            if not asset.is_relative_to(slides):
                raise ValueError(f"Asset outside slide directory: {name}")
            files[asset.relative_to(slides).as_posix()] = file_digest(asset)
    return files


def _words(obj):
    if isinstance(obj, list):
        for value in obj:
            yield from _words(value)
    elif isinstance(obj, dict):
        for value in obj.values():
            yield from _words(value)
    elif isinstance(obj, (str, int, float)):
        yield str(obj)


def _compact(text):
    return "".join(text.split())


def _painted_text(node, inline=False, painted=True):
    if not isinstance(node.tag, str):
        return  # The parent still emits the tail of comments and processing instructions.
    tag = node.tag.rsplit("}", 1)[-1]
    if tag in {"defs", "clipPath", "metadata", "mask", "pattern", "symbol", "marker", "title", "desc"}:
        return
    props = dict(node.attrib)
    for rule in node.get("style", "").split(";"):
        if ":" in rule:
            key, value = rule.split(":", 1)
            props[key.strip()] = value.strip()
    if "fill" in props and props["fill"] != "inherit":
        painted = props["fill"].strip().lower() not in {"none", "transparent"}
    if props.get("display") == "none" or props.get("visibility") in {"hidden", "collapse"}:
        return
    for key in ("opacity", "fill-opacity"):
        if key in props and props[key] != "inherit" and float(props[key].rstrip("%")) <= 0:
            return
    if tag == "text" or inline:
        parts = [node.text or ""] if painted else []
        for child in node:
            parts.extend(_painted_text(child, inline=True, painted=painted))
            if painted:
                parts.append(child.tail or "")
        yield _compact("".join(parts))
    else:
        for child in node:
            yield from _painted_text(child, painted=painted)


def check_page(page, approved, svg):
    n = page["slide_number"]
    if approved["slide_number"] != n or page["action_title"] != approved["action_title"]:
        raise ValueError(f"Gate 1 slide {n}: action_title or page order changed")
    content = [_compact(s) for b in page["blocks"] for s in _words(b["content"])]
    for point in approved["key_points"]:
        if _compact(point) not in content:
            raise ValueError(f"Gate 1 slide {n}: missing block content {point!r}")
    if svg:
        root = ET.parse(svg).getroot()
        visible = set(_painted_text(root))
        for phrase in approved.get("must_show", []):
            if not any(_compact(phrase) in text for text in visible):
                raise ValueError(f"Gate 1 slide {n}: missing visible condition {phrase!r}")
        for text in [approved["action_title"], *approved["key_points"]]:
            if _compact(text) not in visible:
                raise ValueError(f"Gate 1 slide {n}: missing SVG text {text!r}")


def check_approved_sizes(outline, plans, native_text):
    """Enforce role floors even when the SVG labels an approved sentence as a folio."""
    for plan in plans:
        n = plan.slide_number
        page = outline["slides"][n-1]
        runs = [r for r in native_text["runs"] if r["slide_number"] == n]
        text, ranges = "", []
        for run in runs:
            start = len(text)
            text += _compact(run["text"])
            ranges.append((start, len(text), run))
        for phrase, floor in [(page["action_title"], 18), *((p, 12) for p in page["key_points"])]:
            term = _compact(phrase)
            pos = text.find(term)
            if pos < 0:
                raise ValueError(f"Gate 1 slide {n}: missing approved native text {phrase!r}")
            while pos >= 0:
                for start, end, run in ranges:
                    if start < pos + len(term) and pos < end:
                        run["min_pt"] = max(run["min_pt"], floor)
                        if run["font_pt"] is None or run["font_pt"] < floor:
                            raise ValueError(f"FM-01 slide {n} block {run['block_id']}: "
                                             f"approved text {phrase!r} requires {floor} pt")
                pos = text.find(term, pos + 1)
