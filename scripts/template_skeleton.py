"""Materialize an approved four-chapter directory and inspect its native objects."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

from lxml import etree as ET
from pptx import Presentation
from pptx.exc import PythonPptxError
from pptx.oxml.ns import qn

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import contract_versions
from scripts.typeset import optical_center_y
from scripts.outline_approval import gate1_record
from scripts.pilot_approval import gate2_record
from scripts.project_io import write_text, local, read
from scripts.template_duties import verify_source
from scripts.template_layout import CROSS, require_cross as _cross, directory_kind
from scripts.template_measure import directory_page, selected_measurement, structure
from scripts.template_onboard import (SVG, original_svg as _original, _svg_parser,
                                      extract_svg_inner_group, name_picture)

ROMAN = "ⅠⅡⅢⅣ"


def _label(parent, name, slot, style, color, **attributes):
    vertical = name == "toc-title" and slot.get("writing_mode") == "vertical-rl"
    if vertical:
        attributes["data-writing-mode"] = "vertical-rl"
        from math import ceil
        padding = list(slot["padding"])
        rows = ceil(len(slot["text"]) / slot["required_lines"])
        spare = max(0, slot["rect"][3]-padding[0]-padding[2]-(rows+.5)*style["size_px"])
        padding[0] += spare/2
        padding[2] += spare/2
        attributes["data-padding"] = json.dumps(padding)
    if (not vertical and slot["required_lines"] != 1) or slot["issues"]:
        raise ValueError(f"{name}: expected a single measured line")
    node = ET.SubElement(parent, SVG + "text", id=name, x=str(slot["rect"][0] + slot["padding"][3]),
                         y=str(slot["baseline"]), fill=color, **attributes,
                         **{"font-size": str(style["size_px"]), "font-weight": str(style["weight"]),
                            "font-family": style["family"], "data-slot-id": slot["slot_id"],
                            "data-slot-rect": json.dumps(slot["rect"])})
    node.text = slot["text"]
    if name == "toc-title" and not vertical:
        _, y, _, height = slot["rect"]
        top, _, bottom, _ = slot["padding"]
        node.set("y", str(optical_center_y(node.text, y+top, height-top-bottom, style)))


def title_axis(root, title_rect, body_rects):
    """Choose the tightest enclosing left frame, independent of text and padding."""
    from scripts.layout_geometry import _painted, _properties, _transform

    x, y, width, height = title_rect
    right = min(rect[0] for rect in body_rects)
    if x + width > right:
        return None
    frames = []
    for node in root.iter(SVG + "rect", SVG + "path"):
        chain = [node, *node.iterancestors()]
        if any(parent.tag == SVG + "svg" and parent is not root for parent in chain):
            continue
        props = [_properties(item) for item in chain]
        if not _painted(chain, props):
            continue
        if node.tag == SVG + "path":
            match = re.fullmatch(r"\s*M\s*([-\d.]+)[ ,]+([-\d.]+)\s*H\s*([-\d.]+)"
                                 r"\s*V\s*([-\d.]+)\s*H\s*([-\d.]+)\s*[Zz]\s*", node.get("d", ""))
            if not match:
                continue
            a, b, c, d, end = map(float, match.groups())
            if end != a:
                continue
            rect = a, b, c-a, d-b
        else:
            rect = tuple(float(node.get(k, "0").removesuffix("px")) for k in ("x", "y", "width", "height"))
        try:
            for prop in props:
                rect = _transform(rect, prop.get("transform"))
        except ValueError:
            continue
        left, top, w, h = rect
        if left <= x and top <= y and x+width <= left+w <= right and y+height <= top+h:
            frames.append((w*h, left+w/2))
    return min(frames)[1] if frames else x + width/2


def _assemble(deck, number):
    from scripts.template_contribution import check_declarations

    spec, outline = read(deck / "03_spec.json"), read(deck / "02_outline.json")
    if spec["schema_version"] != "1.3" or outline["schema_version"] != "1.3":
        raise ValueError("Directory skeleton requires a 1.3 project")
    gate1_record(deck, outline)
    if number not in spec["pilot_slides"]:
        gate2_record(deck)
    if not 1 <= number <= len(spec["slides"]) or not directory_page(deck, outline, spec["slides"][number-1]):
        raise ValueError("Expected the original slide number of a directory")
    page = spec["slides"][number - 1]
    duty = structure(outline, page)
    if not duty or not duty.get("calibration") or page.get("layout_decision", {}).get("mode") != "selected":
        raise ValueError("Unmeasured directory. Supply a calibrated selection or document an adaptation.")
    if errors := list(check_declarations(deck, outline, {"slides": [page]})):
        raise ValueError(str(errors))
    measurement = selected_measurement(deck, page)
    calibration = read(deck / duty["calibration"])
    geo, slots = calibration["layout"], measurement["slots"]
    source = duty["source"]
    original_path = verify_source(deck, duty)
    reference = _original(original_path)
    kind = directory_kind(reference, calibration)
    width, height = (spec["canvas"][k] for k in ("width_px", "height_px"))
    palette = spec["theme"]["palette"]
    root = ET.Element(SVG + "svg", nsmap={None: SVG[1:-1]}, viewBox=f"0 0 {width} {height}",
                      width=str(width), height=str(height))
    ET.SubElement(root, SVG + "rect", width=str(width), height=str(height), fill=palette["bg_primary"])
    # The converter maps a <g> to one selected object in PowerPoint.
    # Putting provenance on the canvas keeps all nine text boxes directly selectable.
    carrier = root
    carrier.attrib.update({
        "data-duty-id": duty["duty_id"], "data-template-layout":
        source["template_id"] + "/" + source["template_layout_ref"],
        "data-template-revision": source["revision_sha256"], "data-reserved": json.dumps(geo["reserved"])})
    for name, coords in (CROSS.items() if kind == "cross_quadrant" else ()):
        ET.SubElement(carrier, SVG + "line", id=name, stroke=palette["accent_primary"],
                      **{"stroke-width": "2", **dict(zip(("x1", "y1", "x2", "y2"), map(str, coords)))})
    style = measurement["typography"]
    _label(carrier, "toc-title", measurement["title_slot"], style["title"], palette["text_primary"],
           **{"data-text-role": "title"})
    for i, slot in enumerate(slots, 1):
        if kind == "cross_quadrant":
            x = slot["rect"][0] + slot["padding"][3]
            y = optical_center_y(ROMAN[i-1], slot["baseline"] - 94, 30,
                                 {**style["body"], "size_px": 30})
            numeral = ET.SubElement(carrier, SVG + "text", id=f"number-{i}", x=str(x), y=str(y),
                                     fill=palette["accent_primary"],
                                     **{"font-family": style["body"]["family"], "font-size": "30",
                                        "font-weight": str(style["body"]["weight"])})
            numeral.text = ROMAN[i-1]
        _label(carrier, f"chapter-{i}", slot, style["body"], palette["text_primary"],
               **{"data-text-role": "body", "data-block-id": slot["block_id"]})
    for i, element in enumerate(page.get("template_elements", []), 1):
        if element["duty_id"] != duty["duty_id"] or set(element) != {"duty_id", "element_ref"}:
            raise ValueError("Only original elements belonging to this directory can be carried automatically")
        path = original_path.parent.parent / element["element_ref"]
        group = ET.fromstring(extract_svg_inner_group(path, f"toc-{i}", embed_images=True).encode("utf8"))
        if any(True for _ in group.iter(SVG + "text")):
            raise ValueError("Remove template example text from the reusable element")
        group.set("data-duty-id", duty["duty_id"])
        for index, image in enumerate(group.iter(SVG + "image"), 1):
            name_picture(image, f"toc-image-{i}-{index}")
        carrier.append(group)
    axis = title_axis(root, measurement["title_slot"]["rect"], [s["rect"] for s in slots])
    if axis is not None and kind != "vertical_columns":
        title = root.find("./" + SVG + "text[@id='toc-title']")
        title.set("x", str(axis))
        title.set("text-anchor", "middle")
    receipt = dict(svg="04_slides/" + page["output_svg"], source=source, skeleton_kind=kind,
                   intersection=[640, 360] if kind == "cross_quadrant" else None,
                   reference=f"06_output/review/template-originals/{source['revision_sha256']}.svg",
                   reserved=geo["reserved"], slots=slots, title_slot=measurement["title_slot"])
    # Replay the complete V7.0 serialization only. Never accept a mixture
    # of baselines, arbitrary y offsets or edits to the approved geometry.
    path = local(deck / receipt["svg"])
    if kind != "vertical_columns" and path.is_file():
        from copy import deepcopy
        legacy = deepcopy(root)
        legacy.find("./" + SVG + "text[@id='toc-title']").set("y", str(receipt["title_slot"]["baseline"]))
        if kind == "cross_quadrant":
            for i, slot in enumerate(slots, 1):
                numeral = legacy.find("./" + SVG + f"text[@id='number-{i}']")
                numeral.set("y", str(slot["baseline"] - 68))
        if path.read_text("utf8") == ET.tostring(legacy, encoding="unicode") + "\n":
            root = legacy
    return root, reference, receipt


def generate(deck, number):
    """Write one approved page, never overwrite an author's edits or work past either gate."""
    from scripts.plan_validation import validate_spec
    from scripts.svg_validation import validate_svg

    deck = Path(deck).resolve()
    contract_versions.require_current(deck)
    if problems := validate_spec(deck / "03_spec.json"):
        raise ValueError(" | ".join(e.message for e in problems))
    root, original, receipt = _assemble(deck, number)
    folder = local(deck / "04_slides")
    with TemporaryDirectory(dir=folder) as temp:
        draft = Path(temp) / Path(receipt["svg"]).name
        draft.write_bytes(ET.tostring(root, encoding="utf-8"))
        if problems := validate_svg(draft, spec=deck / "03_spec.json"):
            raise ValueError(" | ".join(e.message for e in problems))
    for key, node in [("reference", original), ("svg", root)]:
        target = local(deck / receipt[key])
        text = ET.tostring(node, encoding="unicode") + "\n"
        if target.exists() and target.read_text(encoding="utf-8") != text:
            raise ValueError(f"Preserve existing edits at {receipt[key]} before regenerating")
        if not target.exists():
            write_text(target, text)
    return receipt


def check_svg(deck, number):
    """Compare geometry, visibility and exact text against the current approved structure."""
    deck = Path(deck).resolve()
    expected, _, receipt = _assemble(deck, number)
    path = local(deck / receipt["svg"])
    actual = ET.parse(str(path), _svg_parser()).getroot()
    errors = []
    left = list(expected.iter(ET.Element))
    right = list(actual.iter(ET.Element))
    if len(left) != len(right):
        errors.append("TOC: missing or extra object, sample text or opaque overlay")
    for a, b in zip(left, right):
        label = a.get("id", ET.QName(a).localname)
        if (a.tag != b.tag or a.attrib != b.attrib or (a.text or "").strip() != (b.text or "").strip()
                or (b.tail or "").strip() or len(a) != len(b)):
            errors.append(f"TOC {label}: changed text, slot geometry, paint or asset")
    return errors


def audit_native_toc(package, position, title, chapters):
    """Read editable drawing objects at a 1-based package position, independent of SVG metadata."""
    presentation = package if hasattr(package, "slides") else Presentation(str(package))
    if len(chapters) != 4 or not 1 <= position <= len(presentation.slides):
        raise ValueError("Expected four chapters and a valid package position")
    if (presentation.slide_width, presentation.slide_height) != (1280 * 9525, 720 * 9525):
        raise ValueError("TOC: unexpected native canvas")
    shapes = presentation.slides[position - 1].shapes
    expected = {"toc-title": title, **{f"number-{i}": s for i, s in enumerate(ROMAN, 1)},
                **{f"chapter-{i}": s for i, s in enumerate(chapters, 1)}}
    text, lines, geometry = {}, {}, {}
    for shape in shapes:
        name = shape.name
        rect = [shape.left, shape.top, shape.width, shape.height]
        if name in geometry:
            raise ValueError(f"TOC duplicate shape {name}")
        geometry[name] = rect
        if shape.has_text_frame and shape.text:
            if (shape.shape_type != 17 or shape.left < 0 or shape.top < 0
                    or shape.left + shape.width > presentation.slide_width
                    or shape.top + shape.height > presentation.slide_height):
                raise ValueError(f"TOC text must be an in-bounds native textbox: {name}")
            text[name] = shape.text
        geometry_node = shape.element.find(f"{qn('p:spPr')}/{qn('a:prstGeom')}")
        if geometry_node is not None and geometry_node.get("prst") == "line":
            direction = "toc-horizontal" if shape.width > shape.height else "toc-vertical"
            x1, y1, x2, y2 = CROSS[direction]
            target = (x1, y1, x2-x1, y2-y1)
            if direction in lines or any(abs(px * 9525 - emu) > 1 for px, emu in zip(target, rect)):
                raise ValueError(f"TOC moved or duplicate {direction}")
            lines[direction] = rect
        if shape.shape_type == 13 and shape.width >= presentation.slide_width and shape.height >= presentation.slide_height:
            raise ValueError("TOC: full-page bitmap obscures native content")
    if text != expected or set(lines) != set(CROSS):
        raise ValueError(f"TOC native object mismatch: {text!r}, separators {lines!r}")
    return {"text": text, "lines": lines, "geometry": geometry}


def audit_directory(doc, position, approved, measurement):
    """Check the objects in the package against the chosen original and measured slots."""
    kind = measurement["skeleton_kind"]
    if kind == "cross_quadrant":
        return audit_native_toc(doc, position, approved["action_title"], approved["key_points"])
    slots = {"toc-title": measurement["title_slot"],
             **{f"chapter-{i}": slot for i, slot in enumerate(measurement["slots"], 1)}}
    expected = [approved["action_title"], *approved["key_points"]]
    if [slot["text"] for slot in slots.values()] != expected:
        raise ValueError("TOC: changed approved chapter order")
    found = {}
    for shape in doc.slides[position-1].shapes:
        if not shape.has_text_frame or not shape.text:
            if shape.width >= doc.slide_width and shape.height >= doc.slide_height and found:
                raise ValueError("TOC: full-page overlay")
            continue
        name = shape.name
        if (name not in slots or name in found or shape.text != slots[name]["text"] or shape.shape_type != 17
                or shape.element.find(".//" + qn("p:cNvPr")).get("hidden") in {"1", "true"}):
            raise ValueError(f"TOC: unexpected native object {name}")
        if name == "toc-title" and kind == "vertical_columns":
            if shape.element.find(".//" + qn("a:bodyPr")).get("vert") != "eaVert":
                raise ValueError("TOC: missing native vertical title")
        x, y, w, h = slots[name]["rect"]
        left, top, width, height = [v / 9525 for v in (shape.left, shape.top, shape.width, shape.height)]
        if not (x-1 <= left < x+w and y <= top+height/2 <= y+h and left+width <= x+w+2 and height > 0):
            raise ValueError(f"TOC: {name} outside measured slot {slots[name]['slot_id']}")
        found[name] = shape.text
    if list(found) != list(slots):
        raise ValueError("TOC: missing or reordered native chapter")
    return {"text": found, "kind": kind}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("deck", type=Path)
    parser.add_argument("--slide", type=int, required=True)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--package", type=Path)
    parser.add_argument("--position", type=int, help="One-based page position in the package")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if (args.package is None) != (args.position is None) or (args.package and not args.check):
            raise ValueError("Check the package with --check --package FILE --position N")
        if args.check:
            issues = check_svg(args.deck, args.slide)
            if issues:
                raise ValueError(" | ".join(issues))
            result = {"status": "checked"}
            if args.package:
                if not local(args.package).resolve().is_relative_to(args.deck.resolve()):
                    raise ValueError("Package outside the current project")
                approved = read(args.deck / "02_outline.json")["slides"][args.slide - 1]
                _, _, receipt = _assemble(args.deck, args.slide)
                result["native"] = audit_directory(Presentation(args.package), args.position, approved, receipt)
        else:
            result = generate(args.deck, args.slide)
    except (OSError, SyntaxError, ValueError, KeyError, TypeError, BadZipFile, PythonPptxError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=None if args.json else 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
