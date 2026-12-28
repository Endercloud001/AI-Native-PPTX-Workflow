"""Generate measured four-stage navigation and a click-to-reveal comparison."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from zipfile import BadZipFile

from lxml import etree as ET
from PIL import Image
from pptx import Presentation
from pptx.exc import PythonPptxError
from pptx.oxml.ns import qn

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import contract_versions
from scripts.plan_validation import validate_spec
from scripts.svg_validation import validate_svg
from scripts.outline_approval import gate1_record
from scripts.pilot_approval import gate2_record
from scripts.project_io import write_text, file_digest, local, read
from scripts.motion_audit import _motion_branch
from scripts.template_contribution import audit_contributions, check_declarations
from scripts.template_duties import verify_source
from scripts.template_measure import selected_measurement, structure
from scripts.template_onboard import SVG, _svg_parser, extract_svg_inner_group, name_picture
from scripts.template_skeleton import _label
from scripts.template_onboard import original_svg as _original


def _rect(parent, name, bounds, color):
    attrs = dict(zip(("x", "y", "width", "height"), map(str, bounds)))
    return ET.SubElement(parent, SVG + "rect", id=name, fill=color, **attrs)


def _text(parent, name, value, x, y, size, color, family, bold=False):
    node = ET.SubElement(parent, SVG + "text", id=name, x=str(x), y=str(y), fill=color,
                         **{"font-family": family, "font-weight": "700" if bold else "400",
                            "font-size": str(size)})
    node.text = value


def _bounds(node):
    return tuple(float(node.get(key, "0")) for key in ("x", "y", "width", "height"))


def _navigation(root, original, row, duty, number, outline):
    slots = row["slots"]
    order = sorted(duty["target_slides"])
    titles = [s["key_points"] for s in outline["slides"] if s["page_type"] == "toc"]
    if (len(order) != 4 or len(slots) != 4 or not titles
            or [s["text"] for s in slots] != titles[0]):
        raise ValueError("Navigation must follow the four approved chapters in directory order")
    current = order.index(number) + 1
    bars = sorted((_bounds(node) for node in original.iter(SVG + "rect")
                   if not node.get("transform") and 0 < _bounds(node)[3] <= 24))
    if (len(bars) != 4 or len({(b[1], b[2], b[3]) for b in bars}) != 1
            or [b[0] for b in bars] != [s["rect"][0] for s in slots]):
        raise ValueError("Original navigation requires four aligned progress segments")
    family = row["typography"]["body"]["family"]
    _text(root, "nav-current", f"正在讲第 {current} 章", 64, 222, 44, "#144F69", family, True)
    _text(root, "nav-complete", f"已完成 {current-1} 章", 940, 218, 32, "#354962", family)
    for i, (bar, slot) in enumerate(zip(bars, slots), 1):
        active = i == current
        color = "#BC4D22" if active else "#19617D" if i < current else "#CAD6DF"
        _rect(root, f"segment-{i}", bar, color)
        _text(root, f"nav-order-{i}", f"0{i}", bar[0]+4, bar[1]-26, 24,
              "#9F3918" if active else "#45576A", family, active)
        _label(root, f"nav-label-{i}", slot, row["typography"]["body"],
               "#9F3918" if active else "#132D46", **{"data-block-id": slot["block_id"]})
    return dict(current=current, completed=current-1)


def _prediction(root, original, path, row, duty, page, approved):
    slots = row["slots"]
    conditions, answers = approved.get("must_show"), approved.get("prediction_answers")
    if (not page["action_title"].endswith(("?", "？")) or len(slots) != 6
            or [s["text"] for s in slots[:4]] != conditions
            or [s["text"] for s in slots[4:]] != answers):
        raise ValueError("Expected a question, four visible conditions, then a result and a conclusion")
    if page.get("group_animations", {}).get("result-reveal", {}).get("trigger") != "on-click":
        raise ValueError("Reveal both answers in the same click group")
    panels = sorted(_bounds(n) for n in original.iter(SVG + "image")
                    if not n.get("transform") and _bounds(n)[3] >= 300)
    if (len(panels) != 2 or panels[0][1] != panels[1][1] or panels[0][0]+panels[0][2] > panels[1][0]
            or [p[2] for p in panels] != [341, 800] or duty["reuse"] != "adapted"):
        raise ValueError("Expected the approved top-aligned 341:800 panel adaptation")
    for i, bounds in enumerate(panels):
        _rect(root, f"panel-{i+1}", tuple(map(int, bounds)), ["#E2F0F3", "#F1F4F7"][i])
    textures = 0
    for item in page.get("template_elements", []):
        if item["duty_id"] != duty["duty_id"] or set(item) != {"duty_id", "element_ref"}:
            raise ValueError("Only declared original texture elements are supported")
        node = ET.fromstring(extract_svg_inner_group(
            path.parent.parent / item["element_ref"], f"texture-{textures}", embed_images=True).encode())
        images = list(node.iter(SVG + "image"))
        if (len(images) != 1 or node.find(".//" + SVG + "text") is not None
                or _bounds(images[0])[3] >= 300 or images[0].get("href") in {
                    n.get("href") for n in original.iter(SVG + "image") if _bounds(n) in panels}):
            raise ValueError("Reject original panels with baked-in labels")
        node.set("data-duty-id", duty["duty_id"])
        textures += 1
        name_picture(images[0], f"texture-{textures}")
        root.append(node)
    family = row["typography"]["body"]["family"]
    _text(root, "experiment-control", "共同条件", 79, 213, 25, "#195464", family, True)
    _text(root, "experiment-group", "光照条件", 463, 198, 25, "#195464", family, True)
    _text(root, "experiment-source", "课堂模拟数据", 64, 672, 19, "#45576A", family)
    for i, slot in enumerate(slots[:4], 1):
        _label(root, f"condition-{i}", slot, row["typography"]["body"], "#132D46",
               **{"data-block-id": slot["block_id"]})
    _rect(root, "rule", (463, 344, 698, 2), "#A6BBC5")
    reveal = ET.SubElement(root, SVG + "g", id="result-reveal")
    for slot, key in zip(slots[4:], ("result", "conclusion")):
        _label(reveal, "answer-"+key, slot, row["typography"]["body"], "#84330F",
               **{"data-block-id": slot["block_id"]})
    return dict(rebuilt_panels=len(panels), original_textures=textures)


def _assemble(deck, number):
    spec, outline = read(deck / "03_spec.json"), read(deck / "02_outline.json")
    if spec["schema_version"] != "1.3" or not 1 <= number <= len(spec["slides"]):
        raise ValueError("Expected a 1.3 original slide")
    gate1_record(deck, outline)
    if number not in spec["pilot_slides"]:
        gate2_record(deck)
    page = spec["slides"][number-1]
    duty = structure(outline, page)
    if not duty or not duty.get("calibration") or page.get("layout_decision", {}).get("mode") != "selected":
        raise ValueError("Select the measured original before generating a story page")
    if errors := list(check_declarations(deck, outline, {"slides": [page]})):
        raise ValueError(str(errors))
    row = selected_measurement(deck, page)
    original_path = verify_source(deck, duty)
    reference = _original(original_path)
    source = duty["source"]
    task = read(deck / duty["calibration"])["layout"]["reading_task"]
    if (spec["canvas"]["width_px"] != 1280 or task not in {"navigation", "prediction"}
            or page["layout_pattern"] != task):
        raise ValueError("Expected a 1280×720 navigation or prediction page")
    root = ET.Element(SVG + "svg", nsmap={None: SVG[1:-1]}, viewBox="0 0 1280 720",
                      width="1280", height="720", **{
                          "data-duty-id": duty["duty_id"], "data-template-revision": source["revision_sha256"],
                          "data-template-layout": source["template_id"] + "/" + source["template_layout_ref"]})
    _rect(root, "base", (0, 0, 1280, 720), "#FFFFFF")
    _label(root, "story-title", row["title_slot"], row["typography"]["title"], "#132D46",
           **{"data-text-role": "title"})
    if task == "navigation":
        detail = _navigation(root, reference, row, duty, number, outline)
    else:
        detail = _prediction(root, reference, original_path, row, duty, page, outline["slides"][number-1])
    return root, reference, dict(svg="04_slides/" + page["output_svg"], source=source, task=task,
                                 reference=f"06_output/review/template-originals/{source['revision_sha256']}.svg",
                                 **detail)


def generate(deck, number):
    deck = Path(deck).resolve()
    contract_versions.require_current(deck)
    if problems := validate_spec(deck / "03_spec.json"):
        raise ValueError(" | ".join(p.message for p in problems))
    root, reference, receipt = _assemble(deck, number)
    for key, element in (("reference", reference), ("svg", root)):
        path = local(deck / receipt[key])
        text = ET.tostring(element, encoding="unicode") + "\n"
        if path.exists() and path.read_text("utf8") != text:
            raise ValueError(f"Preserve existing edits at {receipt[key]} before regenerating")
        if not path.exists():
            write_text(path, text)
    if issues := validate_svg(deck / receipt["svg"], spec=deck / "03_spec.json"):
        raise ValueError(" | ".join(issue.message for issue in issues))
    return receipt


def check_svg(deck, number):
    deck = Path(deck).resolve()
    expected, _, receipt = _assemble(deck, number)
    path = local(deck / receipt["svg"])
    actual = ET.parse(str(path), _svg_parser()).getroot()
    if ET.tostring(expected, method="c14n") != ET.tostring(actual, method="c14n"):
        return [f"slide {number}: changed original structure, chapter progress, conditions or reveal"]
    return []


def _playback(deck, package, number, record):
    if not record:
        return "unverified"
    if (record.get("host") not in {"WPS", "PowerPoint", "LibreOffice"}
            or record.get("pptx_sha256") != file_digest(package) or record.get("slide_number") != number):
        raise ValueError("Wrong playback host, package or original page")
    if "first" not in record or "revealed" not in record or "click_ms" not in record:
        return "unverified"
    times = [record["first"]["ms"], record["click_ms"], record["revealed"]["ms"]]
    if any(type(t) is not int or t < 0 for t in times) or not times[0] < times[1] < times[2]:
        raise ValueError("Expected ordered first frame, click and reveal times")
    frames = []
    for key in ("first", "revealed"):
        frame = record[key]
        path = local(deck / frame["path"])
        if not path.resolve().is_relative_to(deck) or frame["sha256"] != file_digest(path):
            raise ValueError(f"Wrong {key} frame path or digest")
        with Image.open(path) as image:
            if image.format != "PNG":
                raise ValueError("Use original PNG frames")
            frames.append((image.size, image.convert("RGB").tobytes()))
    if frames[0][0] != frames[1][0] or frames[0][1] == frames[1][1]:
        raise ValueError("Expected distinct playback frames with matching dimensions")
    return "reported_not_verified"


def _click(slide, group):
    timing = _motion_branch(slide.element, "timing")
    effects = [] if timing is None else [t for t in timing.iter(qn("p:cTn")) if t.get("presetClass")]
    if len(effects) != 1 or group.shape_type != 6:
        raise ValueError("Expected one click-triggered native answer group")
    effect, = effects
    targets = {node.get("spid") for node in timing.iter(qn("p:spTgt"))}
    parents = list(effect.iterancestors(qn("p:cTn")))
    if (targets != {str(group.shape_id)} or effect.get("nodeType") != "clickEffect"
            or effect.get("presetClass") != "entr" or effect.get("presetID") != "1"
            or not any(t.get("nodeType") == "mainSeq" for t in parents)
            or not any(cond.get("delay") == "indefinite" for t in parents
                       for cond in t.findall(f"{qn('p:stCondLst')}/{qn('p:cond')}"))
            or not any(cond.get("evt") == "onNext" for cond in timing.iter(qn("p:cond")))
            or [node.get("val") for node in effect.iter(qn("p:strVal"))] != ["visible"]):
        raise ValueError("Changed click timing or answer target")


def _check_native(slide, root, receipt):
    nodes = [node for node in root.iter(SVG + "text", SVG + "rect", SVG + "image")
             if node.get("id") != "base"]
    expected = {node.get("id"): node for node in nodes}
    actual = list(slide.shapes)
    top = {shape.name: shape for shape in actual}
    if receipt["task"] == "prediction":
        group = top.get("result-reveal")
        if group is None:
            raise ValueError("Missing click group")
        _click(slide, group)
        if [c.name for c in group.shapes] != ["answer-result", "answer-conclusion"]:
            raise ValueError("Missing or extra answer group members")
        actual.remove(group)
        actual.extend(group.shapes)
    if len(actual) != len(expected) or set(s.name for s in actual) != set(expected):
        raise ValueError("Unexpected native object, missing editable text or extra bitmap")
    for shape in actual:
        node = expected[shape.name]
        if node.tag == SVG + "text":
            if not shape.has_text_frame or shape.text != node.text:
                raise ValueError(f"Incorrect visible text in {shape.name}")
        elif node.tag == SVG + "rect":
            geometry = shape.element.find(f"{qn('p:spPr')}/{qn('a:prstGeom')}")
            box = (shape.left, shape.top, shape.width, shape.height)
            if (geometry is None or geometry.get("prst") != "rect"
                    or any(abs(a - b * 9525) > 1 for a, b in zip(box, _bounds(node)))):
                raise ValueError(f"Native geometry changed in {shape.name}")
            fill = shape.element.find(f"{qn('p:spPr')}/{qn('a:solidFill')}/{qn('a:srgbClr')}")
            if fill is None or fill.get("val").lower() != node.get("fill").lstrip("#").lower():
                raise ValueError(f"Incorrect native progress or panel fill {shape.name}")
        elif shape.shape_type != 13:
            raise ValueError("Texture was not preserved as an independent image")


def audit(deck, package, numbers=None, playback=None):
    """Recheck the package in presentation order. Static screenshots cannot verify a click."""
    deck, package = Path(deck).resolve(), Path(package).absolute()
    if not package.resolve().is_relative_to(deck):
        raise ValueError("Use a project-local package")
    spec = read(deck / "03_spec.json")
    outline = read(deck / "02_outline.json")
    numbers = list(numbers) if numbers is not None else [p["slide_number"] for p in spec["slides"]]
    evidence = audit_contributions(deck, package=package, numbers=numbers)
    if evidence["errors"]:
        raise ValueError(" | ".join(evidence["errors"]))
    result = dict(navigation=[], prediction=None, pptx_sha256=file_digest(package))
    for n, slide in zip(numbers, Presentation(str(package)).slides, strict=True):
        page = spec["slides"][n-1]
        duty = structure(outline, page)
        if not duty or not duty.get("calibration"):
            continue
        task = read(deck / duty["calibration"])["layout"]["reading_task"]
        if task not in {"navigation", "prediction"}:
            continue
        root, _, receipt = _assemble(deck, n)
        actual = ET.parse(str(local(deck / receipt["svg"])), _svg_parser()).getroot()
        if ET.tostring(root, method="c14n") != ET.tostring(actual, method="c14n"):
            raise ValueError(f"slide {n}: changed SVG evidence")
        _check_native(slide, root, receipt)
        if receipt["task"] == "navigation":
            result["navigation"].append(dict(slide_number=n, current=receipt["current"],
                                             completed=receipt["completed"]))
        else:
            result["prediction"] = dict(slide_number=n, native_click=True,
                                        host_timing=_playback(deck, package, n, playback), widths=[341, 800],
                                        original_textures=receipt["original_textures"],
                                        rebuilt_panels=receipt["rebuilt_panels"])
    if not result["navigation"] and result["prediction"] is None:
        raise ValueError("No measured story page in selection")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("deck", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--slide", type=int, help="Generate one measured original page")
    mode.add_argument("--package", type=Path, help="Inspect native objects and reveal targets")
    parser.add_argument("--pages", nargs="+", type=int, help="Original pages in package order")
    parser.add_argument("--playback", type=Path, help="Project-local capture record")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.package:
            if args.playback and not args.playback.resolve().is_relative_to(args.deck.resolve()):
                raise ValueError("Playback record outside the target project")
            data = audit(args.deck, args.package, args.pages, read(args.playback) if args.playback else None)
        else:
            if args.playback or args.pages:
                raise ValueError("Playback or page mapping requires a package")
            data = generate(args.deck, args.slide)
    except (ValueError, KeyError, OSError, TypeError, IndexError, SyntaxError, BadZipFile, PythonPptxError) as exc:
        print(json.dumps(dict(ok=False, error=str(exc)), ensure_ascii=False))
        return 1
    print(json.dumps(dict(ok=True, **data), ensure_ascii=False, indent=None if args.json else 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
