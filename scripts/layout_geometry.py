"""Compare marked SVG blocks with registered template slots without changing the deck."""

from __future__ import annotations

import argparse
import json
from math import isfinite
from pathlib import Path
import re
import sys

from lxml import etree

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.ppt_master_runtime import REPO_ROOT
from scripts.template_layout import layout_canvas, load_layout_catalog


TOLERANCE = 0.0001  # 0.01% of the canvas dimension or area, for rounded SVG coordinates.


def _normalized(rect, canvas):
    x, y, width, height = rect
    w, h = canvas
    return {"x": x / w, "y": y / h, "width": width / w, "height": height / h,
            "area": width * height / (w * h)}


def _difference(expected, actual):
    return {key: actual[key] - value for key, value in expected.items()
            if abs(actual[key] - value) > TOLERANCE}


def _properties(node):
    props = dict(node.attrib)
    for declaration in node.get("style", "").split(";"):
        if ":" in declaration:
            key, value = declaration.split(":", 1)
            props[key.strip().lower()] = re.sub(r"\s*!important\s*$", "", value.strip(), flags=re.I)
    return props


def _painted(chain, properties):
    hidden = {"defs", "clipPath", "symbol", "pattern", "mask", "marker"}
    if any(etree.QName(node).localname in hidden for node in chain):
        return False
    zero = re.compile(r"[+-]?(?:0+(?:\.0*)?|\.0+)(?:px|%)?$")
    inherited = {}
    for props in reversed(properties):
        if props.get("display") == "none" or zero.fullmatch(props.get("opacity", "1")):
            return False
        inherited.update(props)
    if inherited.get("visibility") in {"hidden", "collapse"}:
        return False
    if etree.QName(chain[0]).localname == "image":
        return True
    empty = {"none", "transparent"}
    fill = inherited.get("fill", "black").lower() not in empty and not zero.fullmatch(
        inherited.get("fill-opacity", "1"))
    stroke = (inherited.get("stroke", "none").lower() not in empty
              and not zero.fullmatch(inherited.get("stroke-opacity", "1"))
              and not zero.fullmatch(inherited.get("stroke-width", "1")))
    return fill or stroke


def _transform(rect, expression):
    """SVG transform lists act on local coordinates from right to left."""
    if not expression or expression == "none":
        return rect
    operations = re.compile(r"([a-zA-Z]+)\s*\(([^()]*)\)")
    if operations.sub("", expression).strip(" ,\t\r\n"):
        raise ValueError(f"Invalid transform: {expression}")
    x, y, w, h = rect
    for name, values in reversed(operations.findall(expression)):
        args = [float(v.removesuffix("px") if name == "translate" else v)
                for v in re.split(r"[\s,]+", values.strip())]
        if name == "translate" and len(args) in (1, 2):
            x += args[0]
            y += args[1] if len(args) == 2 else 0
        elif name == "scale" and len(args) in (1, 2):
            x, w, y, h = x * args[0], w * args[0], y * args[-1], h * args[-1]
        elif name == "matrix" and len(args) == 6 and not (args[1] or args[2]):
            sx, _, _, sy, dx, dy = args
            x, w, y, h = x * sx + dx, w * sx, y * sy + dy, h * sy
        else:
            raise ValueError(f"Unsupported transform: {expression}")
    return min(x, x + w), min(y, y + h), abs(w), abs(h)


def _read_svg(path, *, infer_grid=False):
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    tree = etree.parse(str(path), parser)
    root = tree.getroot()
    if tree.docinfo.doctype or etree.QName(root).localname != "svg":
        raise ValueError(f"{path}: expected an SVG without a document type")
    x, y, width, height = map(float, re.split(r"[\s,]+", root.get("viewBox", "").strip()))
    if x or y:
        raise ValueError(f"{path}: expected viewBox origin 0 0")
    size = layout_canvas({"width_px": width, "height_px": height})
    blocks = {}
    for node in root.iter("{*}rect", "{*}image"):
        chain = []
        ancestor = node
        while ancestor is not None:
            chain.append(ancestor)
            ancestor = ancestor.getparent()
        block = next((e.get("data-block-id") for e in chain if e.get("data-block-id")), None)
        if infer_grid and not block:
            block = len(blocks)  # Unmarked shapes have no string ID.
        if block is not None:
            properties = [_properties(elem) for elem in chain]
            if not _painted(chain, properties):
                continue
            if block in blocks:
                raise ValueError(f"{path}: duplicate rectangle for block {block}")
            rect = [float(properties[0].get(key, "0").removesuffix("px"))
                    for key in ("x", "y", "width", "height")]
            if rect[2] <= 0 or rect[3] <= 0:
                raise ValueError(f"{path} block {block}: expected positive width and height")
            for props in properties:
                if "transform-origin" in props and props.get("transform"):
                    raise ValueError(f"{path} block {block}: unsupported transform-origin")
                rect = _transform(rect, props.get("transform"))
            if not all(map(isfinite, rect)) or not rect[2] or not rect[3]:
                raise ValueError(f"{path} block {block}: invalid transformed rectangle")
            blocks[block] = _normalized(rect, size)
    return blocks


def _same_geometry(left, right):
    """Match rectangles one-to-one, allowing nearby coordinates to exchange sort order."""
    if len(left) != len(right):
        return False
    owners = {}

    def assign(block, seen):
        for other, rect in right.items():
            if other in seen or _difference(left[block], rect):
                continue
            seen.add(other)
            if other not in owners or assign(owners[other], seen):
                owners[other] = block
                return True
        return False

    return all(assign(block, set()) for block in left)


def _repeat_warnings(pages):
    for first, middle, last in zip(pages, pages[1:], pages[2:]):
        triple = first, middle, last
        numbers = [page["slide_number"] for page in triple]
        tasks = [page["reading_task"] for page in triple]
        if numbers != list(range(numbers[0], numbers[0] + 3)) or len(set(tasks)) != 3:
            continue
        if first["series_id"] and all(page["series_id"] == first["series_id"] for page in triple):
            continue
        if any(d["code"] == "MISSING_BLOCK" for p in triple for d in p["deviations"]):
            continue
        a, b, c = (page["rectangles"] for page in triple)
        if _same_geometry(a, b) and _same_geometry(a, c) and _same_geometry(b, c):
            yield {"code": "REPEATED_LAYOUT", "slide_numbers": numbers,
                   "reading_tasks": tasks, "reason": "连续三页任务不同，内容块的位置和面积相同。"}


def _selection(row, template, by_id, seen):
    number = row.get("slide_number") if isinstance(row, dict) else None
    if type(number) is not int or number < 1 or number in seen:
        raise ValueError(f"Missing, invalid or duplicate slide_number: {number!r}")
    seen.add(number)
    for field in ("reading_task", "layout_id", "output_svg", "series_id"):
        if field == "series_id" and field not in row:
            continue
        if not isinstance(row.get(field), str) or not row[field].strip():
            raise ValueError(f"slide {number}: expected nonempty {field}")
    if row.get("template_dir", template) != template:
        raise ValueError(f"slide {number}: template_dir differs from {template}")
    if row["output_svg"] not in (f"slide_{number:02}.svg", f"slide_{number:03}.svg"):
        raise ValueError(f"slide {number}: invalid output_svg")
    layout = by_id.get(row["layout_id"])
    if layout is None:
        raise ValueError(f"slide {number}: unknown layout_id {row['layout_id']!r}")
    if row.get("template_layout_ref", layout["template_layout_ref"]) != layout["template_layout_ref"]:
        raise ValueError(f"slide {number}: template_layout_ref conflicts with layout_id")
    ids = {slot["slot_id"] for slot in layout["slots"]}
    mapping = row.get("assignments")
    if (not isinstance(mapping, dict) or set(mapping) != ids or
            not all(isinstance(v, str) and v.strip() for v in mapping.values()) or
            len(set(mapping.values())) != len(ids)):
        raise ValueError(f"slide {number}: assignments must map each slot to a distinct block")
    return layout


def audit_layout_geometry(request_path: Path, *, templates_root=REPO_ROOT / "templates",
                          template: str | None = None) -> dict:
    """Read a project-local selection manifest and inspect its authored slides."""
    path = Path(request_path).resolve()
    request = json.loads(path.read_text(encoding="utf-8-sig"))
    rows = request.get("slides") if isinstance(request, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a nonempty slides array")
    name = request.get("template_dir", template)
    if not isinstance(name, str) or not name.strip() or (template is not None and template != name):
        raise ValueError("Expected one template_dir matching --template")
    catalog = load_layout_catalog(Path(templates_root), name)
    size = layout_canvas(catalog["canvas"])
    by_id = {item["layout_id"]: item for item in catalog["layouts"]}
    seen = set()
    pages = []
    directory = path.parent / "04_slides"
    for row in rows:
        layout = _selection(row, name, by_id, seen)
        source = (directory / row["output_svg"]).resolve()
        if source.parent != directory:
            raise ValueError(f"slide {row['slide_number']}: output_svg outside 04_slides")
        actual = _read_svg(source)
        deviations = []
        for slot in layout["slots"]:
            block = row["assignments"][slot["slot_id"]]
            expected = _normalized(slot["rect"], size)
            entry = {"slot_id": slot["slot_id"], "block_id": block, "expected": expected}
            if block not in actual:
                deviations.append({**entry, "code": "MISSING_BLOCK"})
                continue
            delta = _difference(expected, actual[block])
            if delta:
                deviations.append({**entry, "code": "LAYOUT_DRIFT",
                                   "actual": actual[block], "delta": delta})
        pages.append({"slide_number": row["slide_number"], "layout_id": row["layout_id"],
                      "template_layout_ref": layout["template_layout_ref"],
                      "reading_task": row["reading_task"].strip(), "rectangles": actual,
                      "series_id": row.get("series_id") if layout["relation"] == "same_dimension" else None,
                      "matches": not deviations, "deviations": deviations})
    pages.sort(key=lambda page: page["slide_number"])
    return {"pages": pages, "warnings": list(_repeat_warnings(pages))}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("request", type=Path)
    parser.add_argument("--template")
    parser.add_argument("--templates-root", type=Path, default=REPO_ROOT / "templates")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = audit_layout_geometry(
            args.request, templates_root=args.templates_root, template=args.template)
    except (OSError, ValueError, etree.XMLSyntaxError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=None if args.json else 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
