"""Calibrate one original page, or shortlist it before drafting any slide."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

from lxml import etree as ET

from scripts.approvals import digest
from scripts.layout_fit import rank_layouts
from scripts.template_onboard import (
    REPO_ROOT, SVG, _atomic_write_text, _check_layout_geometry,
    _resolve_local_image_source, _svg_parser, layout_canvas,
)


def _read(path):
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path.name}")
    return value


def _text(obj, key):
    value = obj.get(key) if isinstance(obj, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key}: expected nonempty text")
    return value


def _template(root, name):
    if (not re.fullmatch(r"[^/\\:]+", name) or name.startswith(".")
            or name != name.strip() or name.endswith(".")):
        raise ValueError(f"TEMPLATE_DIR: invalid template ID {name!r}")
    root = root.resolve()
    directory = (root / name).resolve()
    if directory.parent != root or directory.name != name:
        raise ValueError(f"TEMPLATE_DIR: invalid template ID {name!r}")
    metadata = (directory / "brand.json").resolve()
    if metadata.parent != directory or metadata.name != "brand.json" or not metadata.is_file():
        raise ValueError(f"TEMPLATE_METADATA: brand.json does not identify {name}")
    return directory


def _page(directory, layout_id, ref):
    if not re.fullmatch(r"layouts/[^/\\:]+\.svg", ref):
        raise ValueError(f"LAYOUT_REF: expected layouts/<name>.svg, got {ref!r}")
    file = (directory / ref).resolve()
    if file.parent != directory / "layouts" or file.name != ref.split("/")[1]:
        raise ValueError(f"LAYOUT_REF: page outside template or aliased: {ref}")
    raw = file.read_bytes()
    svg = ET.fromstring(raw, parser=_svg_parser(huge_tree=True))
    if svg.tag not in ("svg", SVG + "svg") or svg.getroottree().docinfo.doctype:
        raise ValueError(f"LAYOUT_REF: invalid SVG in {ref}")
    brand = _read(directory / "brand.json")
    if brand.get("template_name") != directory.name:
        raise ValueError(f"TEMPLATE_METADATA: brand.json does not identify {directory.name}")
    canvas = brand.get("canvas")
    size = layout_canvas(canvas)
    viewbox = tuple(map(float, re.split(r"[\s,]+", svg.get("viewBox", "").strip())))
    if viewbox != (0, 0, *size):
        raise ValueError(f"CANVAS: {ref} viewBox {viewbox} differs from {size}")
    assets = {}
    for image in svg.iter("{*}image"):
        href = image.get("href") or image.get("{http://www.w3.org/1999/xlink}href", "")
        if not href.startswith("data:"):
            asset = _resolve_local_image_source(file, href)
            assets[asset.relative_to(directory).as_posix()] = hashlib.sha256(asset.read_bytes()).hexdigest()
    revision = digest({"svg": hashlib.sha256(raw).hexdigest(), "assets": assets})
    return {"template_id": directory.name, "revision_sha256": revision,
            "layout_id": layout_id, "template_layout_ref": ref}, canvas


def _intersects(a, b):
    return all(a[i] < b[i] + b[i + 2] and b[i] < a[i] + a[i + 2] for i in (0, 1))


def _validate(layout, canvas):
    for key in ("reading_task", "relation", "layout_id", "template_layout_ref"):
        _text(layout, key)
    size = layout_canvas(canvas)
    _check_layout_geometry(layout, size)
    title = layout.get("title_slot")
    # Use the same padding and baseline rules, but never impose a body row's baseline on the title.
    _check_layout_geometry({**layout, "slots": [title]}, size)
    seen, occupied = set(), list(layout["reserved"])
    for slot in [title, *layout["slots"]]:
        sid = slot["slot_id"]
        if sid in seen or any(_intersects(slot["rect"], rect) for rect in occupied):
            raise ValueError(f"CALIBRATION: duplicate or overlapping slot {sid}")
        if "max_term_chars" in slot:
            limit = slot["max_term_chars"]
            if type(limit) is not int or limit < 1:
                raise ValueError(f"CALIBRATION: invalid max_term_chars for {sid}")
        seen.add(sid)
        occupied.append(slot["rect"])


def calibrate(templates_root: Path, template_id: str, layout: dict) -> dict:
    """Bind a maintainer's geometry to an original page. No writes to the library."""
    directory = _template(templates_root, template_id)
    source, canvas = _page(directory, _text(layout, "layout_id"), _text(layout, "template_layout_ref"))
    _validate(layout, canvas)
    return {"source": source, "canvas": canvas, "layout": layout}


def verify_calibration(templates_root: Path, calibration: dict) -> dict:
    """Reopen the original and referenced media before handing geometry downstream."""
    current = calibrate(templates_root, _text(calibration.get("source"), "template_id"),
                        calibration.get("layout"))
    if current != calibration:
        raise ValueError("STALE_CALIBRATION: recalibrate the current original page")
    return current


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


def preselect(templates_root: Path, request: dict, calibration_paths=()) -> dict:
    """Read only named templates, without an approved outline, Spec or authoring directory."""
    selectors = request.get("sources", [])
    if not isinstance(selectors, list):
        raise ValueError("sources: expected an array")
    if not selectors:
        return {"status": "skipped", "reason": "未指定模板，继续研究。"}
    estimate = _estimate(request)
    calibrations = [_read(path) for path in calibration_paths]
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
                (rejected if "code" in row else candidates).append(row)
        if not found:
            rejected.append({"source": selector, "code": "SOURCE_MISMATCH",
                             "reason": "找不到指定修订与版式的原页，请重新核对来源。"})
    candidates.sort(key=lambda c: (bool(c["pending"]), c["source"]["template_id"], c["source"]["layout_id"]))
    return {"status": "ready_for_trial" if candidates else "uncalibrated" if manual else "no_match",
            "preferred": candidates[0] if candidates else None,
            "alternative": candidates[1] if len(candidates) > 1 else None,
            "manual": manual, "rejected": rejected}


def main(argv):
    parser = argparse.ArgumentParser(prog=f"template_onboard.py {argv[0]}", allow_abbrev=False)
    parser.add_argument("input", type=Path, help="Geometry or reading task JSON")
    parser.add_argument("--templates-root", type=Path, default=REPO_ROOT / "templates")
    parser.add_argument("--json", action="store_true")
    if argv[0] == "calibrate":
        parser.add_argument("--template", required=True)
        parser.add_argument("--output", type=Path, required=True, help="Project-local calibration JSON")
    else:
        parser.add_argument("--calibration", type=Path, action="append", default=[])
    args = parser.parse_args(argv[1:])
    try:
        payload = _read(args.input)
        if argv[0] == "calibrate":
            if args.output.resolve().is_relative_to(args.templates_root.resolve()):
                raise ValueError("READ_ONLY: choose an output outside the template library")
            result = calibrate(args.templates_root, args.template, payload)
            _atomic_write_text(args.output, json.dumps(result, ensure_ascii=False, indent=2) + "\n")
            result = {"status": "calibrated", "source": result["source"]}
        else:
            result = preselect(args.templates_root, payload, args.calibration)
    except (OSError, ValueError, ET.XMLSyntaxError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0
