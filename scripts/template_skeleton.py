"""Materialize an approved four-chapter directory and inspect its native objects."""
from __future__ import annotations

import argparse
import base64
import json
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
from scripts.approvals import gate1_record, gate2_record, local, read
from scripts.template_duties import verify_source
from scripts.template_measure import selected_measurement, structure
from scripts.template_onboard import (SVG, _atomic_write_text, _resolve_local_image_source, _svg_parser,
                                      extract_svg_inner_group)

ROMAN = "ⅠⅡⅢⅣ"
CROSS = {"toc-horizontal": (0, 360, 1280, 360), "toc-vertical": (640, 0, 640, 720)}


def _original(path):
    root = ET.parse(str(path), _svg_parser()).getroot()
    for node in root.iter(SVG + "image"):
        key = "href" if node.get("href") else "{http://www.w3.org/1999/xlink}href"
        if node.get(key, "").startswith("data:"):
            continue
        file = _resolve_local_image_source(path, node.get(key, ""))
        suffix = file.suffix.lower()[1:]
        mime = {"jpg": "jpeg", "svg": "svg+xml"}.get(suffix, suffix)
        node.set(key, f"data:image/{mime};base64," + base64.b64encode(file.read_bytes()).decode("ascii"))
    return root


def _cross(original, reserved):
    """Only clip separators that actually cross the approved original page."""
    lines = [tuple(float(node.get(key, "0")) for key in ("x1", "y1", "x2", "y2"))
             for node in original.iter(SVG + "line") if not node.get("transform")]
    for name, expected in CROSS.items():
        axis = 0 if name == "toc-horizontal" else 1
        center = expected[1 - axis]
        if not any(line[1 - axis] == line[3 - axis] == center
                   and min(line[axis::2]) <= 0 and max(line[axis::2]) >= expected[axis + 2]
                   for line in lines):
            raise ValueError(f"{name}: no matching original separator; use a reviewed adaptation")
        if not any(r[1 - axis] <= center <= r[1 - axis] + r[3 - axis]
                   and r[axis] == 0 and r[axis + 2] == expected[axis + 2] for r in reserved):
            raise ValueError(f"{name}: missing calibrated exclusion band")


def _label(parent, name, slot, style, color, **attributes):
    if slot["required_lines"] != 1 or slot["issues"]:
        raise ValueError(f"{name}: expected a single measured line")
    node = ET.SubElement(parent, SVG + "text", id=name, x=str(slot["rect"][0] + slot["padding"][3]),
                         y=str(slot["baseline"]), fill=color, **attributes,
                         **{"font-size": str(style["size_px"]), "font-weight": str(style["weight"]),
                            "font-family": style["family"], "data-slot-id": slot["slot_id"],
                            "data-slot-rect": json.dumps(slot["rect"])})
    node.text = slot["text"]


def _assemble(deck, number):
    from scripts.template_contribution import check_declarations

    spec, outline = read(deck / "03_spec.json"), read(deck / "02_outline.json")
    if spec["schema_version"] != "1.3" or outline["schema_version"] != "1.3":
        raise ValueError("Directory skeleton requires a 1.3 project")
    gate1_record(deck, outline)
    if number not in spec["pilot_slides"]:
        gate2_record(deck)
    if not 1 <= number <= len(spec["slides"]) or outline["slides"][number - 1]["page_type"] != "toc":
        raise ValueError("Expected the original slide number of a directory")
    page = spec["slides"][number - 1]
    duty = structure(outline, page)
    if not duty or not duty.get("calibration") or page.get("layout_decision", {}).get("mode") != "selected":
        raise ValueError("Unmeasured directory. Supply a calibrated selection or document an adaptation.")
    if errors := list(check_declarations(deck, outline, {"slides": [page]})):
        raise ValueError(str(errors))
    measurement = selected_measurement(deck, page)
    geo = read(deck / duty["calibration"])["layout"]
    slots = measurement["slots"]
    if (len(slots) != 4 or spec["canvas"]["width_px"] != 1280
            or [(s["rect"][0] > 640, s["rect"][1] > 360) for s in slots] !=
            [(False, False), (True, False), (False, True), (True, True)]):
        raise ValueError("Expected four reading zones in row order on a 1280×720 canvas")
    source = duty["source"]
    original_path = verify_source(deck, duty)
    reference = _original(original_path)
    _cross(reference, geo["reserved"])
    palette = spec["theme"]["palette"]
    root = ET.Element(SVG + "svg", nsmap={None: SVG[1:-1]}, viewBox="0 0 1280 720",
                      width="1280", height="720")
    ET.SubElement(root, SVG + "rect", width="1280", height="720", fill=palette["bg_primary"])
    # The converter maps a <g> to one selected object in PowerPoint.
    # Putting provenance on the canvas keeps all nine text boxes directly selectable.
    carrier = root
    carrier.attrib.update({
        "data-duty-id": duty["duty_id"], "data-template-layout":
        source["template_id"] + "/" + source["template_layout_ref"],
        "data-template-revision": source["revision_sha256"], "data-reserved": json.dumps(geo["reserved"])})
    for name, coords in CROSS.items():
        ET.SubElement(carrier, SVG + "line", id=name, stroke=palette["accent_primary"],
                      **{"stroke-width": "2", **dict(zip(("x1", "y1", "x2", "y2"), map(str, coords)))})
    style = measurement["typography"]
    _label(carrier, "toc-title", measurement["title_slot"], style["title"], palette["text_primary"],
           **{"data-text-role": "title"})
    for i, (slot, roman) in enumerate(zip(slots, ROMAN), 1):
        x = slot["rect"][0] + slot["padding"][3]
        y = slot["baseline"] - 68
        numeral = ET.SubElement(carrier, SVG + "text", id=f"number-{i}", x=str(x), y=str(y),
                                 fill=palette["accent_primary"],
                                 **{"font-family": style["body"]["family"], "font-size": "30",
                                    "font-weight": str(style["body"]["weight"])})
        numeral.text = roman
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
            image.set("id", f"toc-image-{i}-{index}")
        carrier.append(group)
    receipt = dict(svg="04_slides/" + page["output_svg"], source=source, intersection=[640, 360],
                   reference=f"06_output/review/template-originals/{source['revision_sha256']}.svg",
                   reserved=geo["reserved"], slots=slots, title_slot=measurement["title_slot"])
    return root, reference, receipt


def generate(deck, number):
    """Write one approved page, never overwrite an author's edits or work past either gate."""
    from scripts.validate import validate_spec, validate_svg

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
            _atomic_write_text(target, text)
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
    presentation = Presentation(str(package))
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
                result["native"] = audit_native_toc(args.package, args.position, approved["action_title"],
                                                    approved["key_points"])
        else:
            result = generate(args.deck, args.slide)
    except (OSError, SyntaxError, ValueError, KeyError, TypeError, BadZipFile, PythonPptxError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=None if args.json else 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
