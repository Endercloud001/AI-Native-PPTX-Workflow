"""Calibrate one original page, or shortlist it before drafting any slide."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from lxml import etree as ET

from scripts.ppt_master_runtime import REPO_ROOT
from scripts.project_io import write_text
from scripts.template_layout import (
    title_capacity, vertical_title_problem, directory_kind, standalone_svg, _page, _read, _template, _text, _validate, calibrate, layout_canvas, rank_layouts, verify_calibration,
)


def _estimate(request):
    count = request.get("estimated_blocks")
    if type(count) is not int or count <= 0:
        raise ValueError("estimated_blocks: expected a positive integer")
    layout_canvas(request.get("canvas"))
    terms = request.get("required_terms", [])
    if not isinstance(terms, list):
        raise ValueError("required_terms: expected an array")
    for term in terms:
        phrase = _text(term, "text")
        index = term.get("block")
        if type(index) is not int or not 1 <= index <= count or phrase.splitlines() != [phrase]:
            raise ValueError("required_terms: expected a 1-based block and an unbroken phrase")
    return {"reading_task": _text(request, "reading_task"), "relation": _text(request, "relation"),
            "blocks": [{"block_id": f"b{i + 1}", "content": {"text": ""}} for i in range(count)]}


def _screen(request, estimate, calibration):
    layout = calibration["layout"]
    row, = rank_layouts(estimate, {"canvas": calibration["canvas"], "layouts": [layout]},
                        request["canvas"])
    # Dates and shared dimensions are not known from an estimate. Defer, never fabricate them.
    pending = row.get("code") in {"DATE_ORDER", "CENTER", "DIMENSION"}
    if "code" in row and not pending:
        return {k: row[k] for k in ("code", "reason", "conflict_blocks")}
    for term in request.get("required_terms", []):
        slot = layout["slots"][term["block"] - 1]
        limit = slot.get("max_term_chars")
        if limit and len(term["text"]) > limit:
            return {"code": "REQUIRED_TERM", "conflict_blocks": [f"b{term['block']}"],
                    "reason": f"{slot['slot_id']} 的整词预估上限为 {limit} 字，无法保留「{term['text']}」。"}
    return {"reason": "任务、关系和预计块数匹配。仍须用获批原文和实际字体试排。",
            "pending": [row["reason"]] if pending else [],
            "required_terms": request.get("required_terms", [])}


def _originals(directory, selector, calibrations):
    """Resolve only named pages. With no mapping offer one raw page for manual inspection."""
    ref = selector.get("template_layout_ref")
    wanted_id = selector.get("layout_id")
    name = selector["template_id"]
    pages = {}
    for item in calibrations:
        source = item.get("source")
        if _text(source, "template_id") != name:
            continue
        page = _text(source, "template_layout_ref")
        if ref and ref != page:
            continue
        lid = _text(source, "layout_id")
        if wanted_id and lid != wanted_id:
            continue
        pages.setdefault((lid, page), []).append(item)
    if not pages:
        if not ref:
            layouts = (directory / "layouts").resolve()
            if layouts.parent != directory or layouts.name != "layouts":
                raise ValueError("LAYOUT_REF: invalid layouts directory")
            first = min((p for p in layouts.glob("*.svg")
                         if not wanted_id or p.stem in {wanted_id, f"layout_{wanted_id}"}),
                        key=lambda p: p.name, default=None)
            if first is None:
                return
            ref = "layouts/" + first.name
        if wanted_id and Path(ref).stem not in {wanted_id, f"layout_{wanted_id}"}:
            return
        pages[(wanted_id or Path(ref).stem, ref)] = []
    for (lid, page), items in sorted(pages.items()):
        source, canvas = _page(directory, lid, page)
        matching = [item for item in items if item["source"] == source]
        if len(matching) > 1:
            raise ValueError(f"CALIBRATION: ambiguous calibration for {name}/{lid}")
        yield source, canvas, matching[0] if matching else None, bool(items)


def preselect(templates_root: Path, request: dict, calibration_paths=(), *, probe_convert=False) -> dict:
    """Read only named templates, without an approved outline, Spec or authoring directory."""
    selectors = request.get("sources", [])
    if not isinstance(selectors, list):
        raise ValueError("sources: expected an array")
    if not selectors:
        return {"status": "skipped", "reason": "未指定模板，继续研究。"}
    estimate = _estimate(request)
    calibrations = [_read(path) for path in calibration_paths]
    title_size = request.get("title_size_px", 32)
    if type(title_size) not in (float, int) or not 0 < title_size < float("inf"):
        raise ValueError("Expected positive title_size_px")
    directories = []
    candidates, manual, rejected = [], [], []
    seen = set()
    for selector in sorted(selectors, key=lambda s: _text(s, "template_id")):
        directory = _template(templates_root, selector["template_id"])
        if selector.keys() - {"template_id", "revision_sha256", "layout_id", "template_layout_ref"}:
            raise ValueError("sources: unknown source field")
        for key in selector:
            _text(selector, key)
        found = False
        for source, canvas, item, stale in _originals(directory, selector, calibrations):
            if any(source[k] != v for k, v in selector.items()):
                continue
            found = True
            identity = tuple(source[k] for k in ("template_id", "revision_sha256", "layout_id"))
            if identity in seen:
                raise ValueError(f"CALIBRATION: ambiguous source {identity}")
            seen.add(identity)
            if layout_canvas(canvas) != layout_canvas(request["canvas"]):
                rejected.append({"source": source, "code": "CANVAS", "reason": "原页画布与目标画布不符。"})
            elif not item:
                manual.append({"source": source, "code": "STALE_CALIBRATION" if stale else "UNCALIBRATED",
                               "reason": ("原页或引用素材已变更，旧校准失效。" if stale else "该原页没有校准。")
                               + "可按原页结构人工改编，记录理由并复核实图。"})
            else:
                layout = item.get("layout")
                _validate(layout, canvas)
                if (item.get("canvas") != canvas
                        or any(layout[k] != source[k] for k in ("layout_id", "template_layout_ref"))):
                    raise ValueError("CALIBRATION: layout or canvas does not match source")
                row = {"source": source, **_screen(request, estimate, item)}
                if layout["reading_task"] in {"toc", "directory"}:
                    try:
                        row["skeleton_kind"] = directory_kind(
                            standalone_svg(directory / source["template_layout_ref"]), item)
                        kind = row["skeleton_kind"]
                        columns, chars = title_capacity(layout["title_slot"], title_size,
                                                        kind == "vertical_columns")
                        capacity = columns * chars
                        title = request.get("action_title", "")
                        if "code" not in row and capacity <= 0:
                            row.update(code="TITLE_CAPACITY", reason="目录标题槽无法容纳文字，需调整槽位或字号。")
                        elif title and "code" not in row:
                            if kind == "vertical_columns":
                                if problem := vertical_title_problem(title, columns, chars):
                                    row.update(code="TITLE_CAPACITY", reason=problem)
                            elif len(title) > capacity:
                                row.update(code="TITLE_CAPACITY", reason="目录标题超过预计容量，需调整槽位或字号。")
                        directories.append(dict(source=source, kind="custom" if kind == "generic" else kind,
                                                slots=len(layout["slots"]), title_columns=columns,
                                                title_capacity=capacity, compatible="code" not in row,
                                                reason=row.get("reason", "")))
                    except ValueError as exc:
                        directories.append(dict(source=source, kind="custom", compatible=False, reason=str(exc)))
                        row.update(code="TOC_GEOMETRY", reason=str(exc))
                (rejected if "code" in row else candidates).append(row)
        if not found:
            rejected.append({"source": selector, "code": "SOURCE_MISMATCH",
                             "reason": "找不到指定修订与版式的原页，请重新核对来源。"})
    if probe_convert:
        from scripts.comparison_evidence import probe_originals
        for row in [*candidates, *manual]:
            source = row["source"]
            try:
                probe_originals([templates_root / source["template_id"] / source["template_layout_ref"]])
                row["conversion_compatible"] = True
            except ValueError as exc:
                row.update(conversion_compatible=False, conversion_error=str(exc))
    candidates.sort(key=lambda c: (bool(c["pending"]), c["source"]["template_id"], c["source"]["layout_id"]))
    return {"status": "ready_for_trial" if candidates else "uncalibrated" if manual else "no_match",
            "preferred": candidates[0] if candidates else None,
            "alternative": candidates[1] if len(candidates) > 1 else None,
            "directory_compatibility": directories, "manual": manual, "rejected": rejected}


def _draft(root, name, key, task, relation):
    """Estimate non-overlapping slots. The operator reviews the geometry before selection."""
    from scripts.template_layout import _intersects
    directory = _template(root, name)
    ref = f"layouts/layout_{key}.svg"
    _, canvas = _page(directory, key, ref)
    width, height = layout_canvas(canvas)
    original = standalone_svg(directory / ref)
    candidates = []
    for node in original.iter("{*}text", "{*}rect"):
        if any(a.get("transform") not in (None, "translate(0 0) scale(1)") or a.tag.endswith(("}defs", "}clipPath"))
               or (a is not original and a.tag.endswith("}svg")) for a in [node, *node.iterancestors()]):
            continue
        try:
            x, y = (float(node.get(k, "0")) for k in ("x", "y"))
            if node.tag.endswith("}text"):
                label = "".join(node.itertext()).strip()
                if not label:
                    continue
                size = float(node.get("font-size", "24").removesuffix("px"))
                w, h = min(width*.55, size * len(label)), size*1.2
                x -= w * {"middle": .5, "end": 1}.get(node.get("text-anchor"), 0)
                y -= size
            else:
                w, h = (float(node.get(k, 0)) for k in ("width", "height"))
                if w*h > width*height*.75 or min(w, h) < 20:
                    continue
            left, top = max(0, round(x)), max(0, round(y))
            rect = [left, top, min(width, round(x+w))-left, min(height, round(y+h))-top]
            if min(rect[2:]) > 0:
                candidates.append(rect)
        except (ValueError, OverflowError):
            continue
    slots = []
    for rect in sorted(candidates, key=lambda r: (r[1], r[0])):
        if any(_intersects(rect, s["rect"]) for s in slots):
            continue
        slots.append(dict(slot_id=f"slot{len(slots)}", rect=rect, padding=[0]*4,
                          baseline=rect[1]+round(rect[3]*.8), max_lines=1))
    if len(slots) < 2:
        raise ValueError("CALIBRATION: insufficient title/body anchors. Use manual calibrate.")
    return dict(layout_id=key, template_layout_ref=ref, reading_task=task, relation=relation,
                main_visual=[0, 0, width, height], reserved=[], title_slot=slots[0], slots=slots[1:])


def main(argv):
    parser = argparse.ArgumentParser(prog=f"template_onboard.py {argv[0]}", allow_abbrev=False)
    auto = argv[0] == "auto-calibrate"
    parser.add_argument("input", type=str if auto else Path, help="Layout ID" if auto else "Geometry or reading task JSON")
    if auto:
        parser.add_argument("--reading-task", default="content")
        parser.add_argument("--relation", default="independent")
    parser.add_argument("--templates-root", type=Path, default=REPO_ROOT / "templates")
    parser.add_argument("--json", action="store_true")
    if auto or argv[0] == "calibrate":
        parser.add_argument("--template", required=True)
        parser.add_argument("--output", type=Path, required=True, help="Project-local calibration JSON")
    else:
        parser.add_argument("--probe-convert", action="store_true")
        parser.add_argument("--calibration", type=Path, action="append", default=[])
    args = parser.parse_args(argv[1:])
    try:
        if auto or argv[0] == "calibrate":
            if args.output.resolve().is_relative_to(args.templates_root.resolve()):
                raise ValueError("READ_ONLY: choose an output outside the template library")
            if auto and args.output.exists():
                raise ValueError("Choose a new output for the draft")
            payload = (_draft(args.templates_root, args.template, args.input, args.reading_task, args.relation)
                       if auto else _read(args.input))
            result = calibrate(args.templates_root, args.template, payload)
            write_text(args.output, json.dumps(result, ensure_ascii=False, indent=2) + "\n")
            result = {"status": "draft" if auto else "calibrated", "source": result["source"]}
        else:
            result = preselect(args.templates_root, _read(args.input), args.calibration, probe_convert=args.probe_convert)
    except (OSError, ValueError, ET.XMLSyntaxError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0
