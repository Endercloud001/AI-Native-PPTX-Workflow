"""Record the Coordinator's explicit choice and hand off one approved slide."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.approvals import atomic, digest, gate1_record, read
from scripts import contract_versions


def _selection_digest(page):
    decision = page["layout_decision"]
    return digest({k: page[k] for k in ("slide_number", "action_title", "layout_pattern", "template_layout_ref", "blocks")}
                  | {k: decision.get(k) for k in ("layout_id", "assignments", "report_sha256")})


def _style_digest(spec):
    return digest({"canvas": spec["canvas"], "theme": spec["theme"]})


def check_layout_plan(spec: dict, *, deck=None) -> list[str]:
    """A production plan needs exactly one decision per page, including manual matches."""
    errors = []
    for page in spec["slides"]:
        decision = page.get("layout_decision", {})
        if ("template_layout_ref" not in page or decision.get("mode") not in {"manual", "selected"}
                or not decision.get("layout_id", "").strip() or not decision.get("reason", "").strip()):
            errors.append(f"LAYOUT_DECISION slide {page['slide_number']}: select one layout and give a reason")
        elif decision["mode"] == "selected" and (
            not decision.get("report_sha256") or not decision.get("assignments")
            or decision.get("input_sha256") != _selection_digest(page)
            or ("canvas" in spec and decision.get("style_sha256") != _style_digest(spec))
        ):
            errors.append(f"STALE_LAYOUT slide {page['slide_number']}: remeasure and select again")
        elif (spec.get("schema_version") == "1.3" and decision["mode"] == "selected"
              and deck is not None):
            from scripts.template_measure import selected_measurement
            try:
                selected_measurement(deck, page)
            except (OSError, KeyError, TypeError, ValueError, IndexError) as exc:
                errors.append(f"STALE_LAYOUT slide {page['slide_number']}: {exc}")
    return errors


def _lines(path):
    """Use actual marked SVG positions, including transforms and positioned spans."""
    from lxml import etree
    from scripts.layout_geometry import _painted, _properties, _transform

    root = etree.parse(str(path), etree.XMLParser(resolve_entities=False, no_network=True)).getroot()
    lines = defaultdict(list)
    for text in root.iter("{*}text"):
        x = y = 0
        current = None
        for node in text.iter("{*}text", "{*}tspan"):
            chain = [node, *node.iterancestors()]
            style = [_properties(n) for n in chain]
            block = next((n.get("data-block-id") for n in chain if n.get("data-block-id")), "")
            if not block or not _painted(chain, style):
                continue
            x = float(node.get("x", x)) + float(node.get("dx", 0))
            y = float(node.get("y", y)) + float(node.get("dy", 0))
            pos = (x, y, 0, 0)
            for props in style:
                pos = _transform(pos, props.get("transform"))
            if current != (block, pos[1]):
                lines[block].append([pos[0], pos[1], ""])
                current = block, pos[1]
            lines[block][-1][2] += "".join(((node.text or "") + (node.tail or "")).split())
    return lines


def check_layout_svg(page: dict, svg_path: Path) -> list[str]:
    errors = check_layout_plan({"slides": [page]})
    if not errors and page.get("duty_refs") and page["layout_decision"]["mode"] == "selected":
        deck = svg_path.parent.parent
        outline = read(deck / "02_outline.json")
        number = page["slide_number"]
        if outline.get("schema_version") == "1.3" and outline["slides"][number - 1]["page_type"] == "toc":
            from scripts.template_skeleton import check_svg
            errors.extend(check_svg(deck, number))
    blocks = page["blocks"]
    dual = page["layout_pattern"] == "dual_flow" or any(b["content"].get("flow") for b in blocks)
    if errors or not (dual or any(b["content"].get("keep_together") for b in blocks)):
        return errors
    lines = _lines(svg_path)
    number = page["slide_number"]
    flows = {"upper": [], "lower": []}
    examples = []
    for block in blocks:
        bid, content = block["block_id"], block["content"]
        where = f"slide {number} block {bid}"
        rows = lines[bid]
        for phrase in content.get("keep_together", []):
            if not any("".join(phrase.split()) in text for _, _, text in rows):
                errors.append(f"{where}: missing or split phrase {phrase!r}")
        if not dual:
            continue
        flow = content.get("flow")
        if flow in flows:
            key = content.get("step_id")
            label = "".join(content.get("text", "").split())
            if not key or not label or not rows or "".join(r[2] for r in rows) != label:
                errors.append(f"{where}: missing or changed step")
            else:
                flows[flow].append((bid, key, label, rows[0][0], rows[0][1]))
        if content.get("role") == "acceptance_example":
            if not rows or [r[2] for r in rows] != ["".join(s.split()) for s in content.get("lines", [])]:
                errors.append(f"{where}: missing or changed example lines")
            else:
                examples.append((bid, min(r[0] for r in rows)))
    if not dual:
        return errors
    if not all(flows.values()) or len(examples) != 1:
        return errors + [f"slide {number}: expected two flows and one example block"]
    for steps in flows.values():
        for prev, step in zip(steps, steps[1:]):
            if step[3] <= prev[3] + 1 or abs(step[4] - prev[4]) > 1:
                errors.append(f"slide {number} blocks {prev[0]}, {step[0]}: overlapping or reordered steps")
    for upper in flows["upper"]:
        for lower in flows["lower"]:
            shared = upper[1] == lower[1] and upper[2] == lower[2]
            aligned = abs(upper[3] - lower[3]) <= 1
            if shared != aligned or upper[4] >= lower[4]:
                errors.append(f"slide {number} blocks {upper[0]}, {lower[0]}: false or missing alignment")
    example, x = examples[0]
    if x <= max(step[3] for steps in flows.values() for step in steps):
        errors.append(f"slide {number} block {example}: put the acceptance example to the right")
    return errors


def _choose(page, report, layout_id, reason):
    rows = [r for r in report["candidates"] if r["layout_id"] == layout_id]
    rejected = [r for r in report["rejected"] if r["layout_id"] == layout_id]
    if report.get("status") != "candidates" or len(rows) != 1 or rejected:
        conflicts = [b for r in rejected for b in r.get("conflict_blocks", [])]
        raise ValueError(f"REFLOW {layout_id}: {conflicts}，先精简冗余、试宽列或共用表头，再调整装饰。")
    row = rows[0]
    if row.get("code") or row.get("conflict_blocks") or row.get("overflow_lines"):
        raise ValueError(f"REFLOW {layout_id}: unresolved overflow or review")
    slots = row.get("slots", [])
    mapping = row.get("assignments") or {s["slot_id"]: s["block_id"] for s in slots}
    blocks = {b["block_id"]: b["content"] for b in page["blocks"]}
    if not mapping or set(mapping.values()) != set(blocks) or len(mapping) != len(page["blocks"]):
        raise ValueError(f"STALE_LAYOUT {layout_id}: slots and content blocks differ")
    for slot in slots:
        if slot.get("issues") or slot.get("overflow_lines"):
            raise ValueError(f"REFLOW {layout_id} block {slot['block_id']}")
        if blocks[slot["block_id"]].get("text") != slot["text"]:
            raise ValueError(f"STALE_LAYOUT {layout_id} block {slot['block_id']}: text changed")
    page["template_layout_ref"] = row.get("template_layout_ref", "")
    page["layout_decision"] = {"mode": "selected", "layout_id": layout_id, "reason": reason,
                               "assignments": mapping, "report_sha256": digest(report)}
    page["layout_decision"]["input_sha256"] = _selection_digest(page)


def _run(args):
    from scripts import validate
    from scripts.release_evidence import _check_page

    deck = args.deck.resolve()
    contract_versions.require_current(deck)
    outline = read(deck / "02_outline.json")
    path = deck / "03_spec.json"
    spec = read(path)
    try:
        gate = gate1_record(deck, outline)
    except (OSError, KeyError, ValueError) as exc:
        if args.handoff:
            raise ValueError("Gate 1: 请主控核对来源和批准记录。") from exc
        raise ValueError(f"Gate 1: {exc}") from exc
    issues = [e for e in validate.validate_spec(path) if e.code != "LAYOUT_DECISION"]
    if issues:
        # Validation messages can quote an entire block, including another author's text.
        raise ValueError(" | ".join(
            f"{e.code}: {e.message}" if not args.handoff or e.slide_number == args.slide
            else f"{e.code} slide {e.slide_number}" if e.slide_number else e.code
            for e in issues))
    for slide, original in zip(spec["slides"], outline["slides"], strict=True):
        try:
            _check_page(slide, original, None)
        except ValueError as exc:
            if args.handoff and slide["slide_number"] != args.slide:
                raise ValueError(f"Gate 1 slide {slide['slide_number']}: 请主控核对本页与大纲。") from exc
            raise
    if not 1 <= args.slide <= len(spec["slides"]):
        raise ValueError(f"Unknown slide {args.slide}")
    page = spec["slides"][args.slide-1]
    approved = outline["slides"][args.slide-1]
    candidate = spec["schema_version"] == contract_versions.CANDIDATE
    if candidate:
        from scripts import template_measure
        duty = template_measure.structure(outline, page)
        if duty and (duty.get("calibration") or duty["reuse"] != "adapted"):
            if args.manual or (args.handoff and page.get("layout_decision", {}).get("mode") != "selected"):
                raise ValueError("STALE_LAYOUT: measure the approved original before authoring")
    if args.handoff:
        from scripts.media_slots import slots_for
        from scripts.typeset import suggest_title
        if errors := check_layout_plan(spec):
            raise ValueError(" | ".join(errors))
        author = {k: page[k] for k in ("slide_number", "output_svg", "action_title", "blocks", "layout_pattern",
                                      "template_layout_ref", "layout_decision")}
        if candidate and page["layout_decision"]["mode"] == "selected":
            author["measurement"] = template_measure.selected_measurement(deck, page)
            author["source"] = duty["source"]
            if approved["page_type"] == "toc" and (deck / "04_slides" / page["output_svg"]).is_file():
                from scripts.template_skeleton import check_svg
                if issues := check_svg(deck, args.slide):
                    raise ValueError(" | ".join(issues))
                author["skeleton"] = {"svg": "04_slides/" + page["output_svg"],
                                      "reserved": read(deck / duty["calibration"])["layout"]["reserved"]}
        elif candidate and duty and duty["reuse"] == "adapted":
            author["adaptation"] = {"source": duty["source"], "reason": duty["reason"],
                                    "required_features": duty["required_features"], "compare_render": True}
        return {**author, "canvas": spec["canvas"], "theme": spec["theme"],
                "image_slots": slots_for(page), "element_refs": page.get("element_refs", []),
                "title_suggestion": suggest_title(page, spec["canvas"], spec["theme"]),
                "required_claims": approved.get("required_claims", [])}
    if not args.split and "layout_decision" not in page and any(
            (deck / "04_slides" / p["output_svg"]).is_file() for p in spec["slides"]):
        raise ValueError(f"slide {args.slide}: select before authoring the first production SVG")
    if args.select is not None or args.split:
        if not args.report or not args.report.resolve().is_relative_to(deck):
            raise ValueError("Expected --report inside this project")
        report = read(args.report.resolve())
        if not isinstance(report, dict) or not all(
            isinstance(report.get(k), list) and all(isinstance(r, dict) for r in report[k])
            for k in ("candidates", "rejected")
        ):
            raise ValueError("Expected a layout_fit report with candidates and rejected")
        if args.split:
            if (report.get("status") != "reflow" or report["candidates"] or not report["rejected"]
                    or not args.reflow_note.strip() or not args.reason.strip()):
                raise ValueError("REFLOW: 先精简冗余、试宽列或共用表头，再调整装饰。记录重排结果和拆页理由。")
            # Retire the pointer first. Neither the archived reply nor a restored boolean can approve a split.
            root = deck / "06_output/review/gate1"
            record = {"status": "gate1_required", "retired_snapshot": gate["snapshot"],
                      "slide_number": args.slide, "reflow_note": args.reflow_note,
                      "reason": args.reason, "report_sha256": digest(report)}
            atomic(root / gate["snapshot"] / "split.json", record)
            atomic(root / "current.json", {"snapshot": None, "retired_snapshot": gate["snapshot"]})
            atomic(deck / "02_outline.json", {**outline, "approved_by_user": False})
            page.pop("layout_decision", None)
            atomic(path, {**spec, "pilot_approved_by_user": False})
            return record
        if candidate:
            template_measure.verify_report(deck, args.slide, report)
        _choose(page, report, args.select, args.reason)
        page["layout_decision"]["style_sha256"] = _style_digest(spec)
        if candidate:
            atomic(template_measure.archive_path(deck, digest(report)), report)
    else:
        page.setdefault("template_layout_ref", "")
        page["layout_decision"] = {"mode": "manual", "layout_id": args.manual, "reason": args.reason}
    if errors := check_layout_plan({"slides": [page]}):
        raise ValueError(" | ".join(errors))
    spec["pilot_approved_by_user"] = False
    atomic(path, spec)
    return {"status": "selected", "slide_number": args.slide, "layout_decision": page["layout_decision"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("deck", type=Path)
    parser.add_argument("--slide", type=int, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--manual", metavar="LAYOUT_ID")
    mode.add_argument("--select", metavar="LAYOUT_ID")
    mode.add_argument("--handoff", action="store_true")
    mode.add_argument("--split", action="store_true", help="Retire Gate 1 after failed reflow")
    parser.add_argument("--reflow-note", default="")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--reason", default="")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = _run(args)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=None if args.json else 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
