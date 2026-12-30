"""Measure a calibrated 1.3 structure against its live Gate 1 approval."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import ImageFont

from scripts import contract_versions, media_evidence, typeset
from scripts.contract_checks import style_digest
from scripts.outline_approval import gate1_record
from scripts.project_io import atomic, digest, file_digest, local, read
from scripts.ppt_master_runtime import _split_font_stack, font_is_installed, get_installed_windows_fonts
from scripts.slide_inputs import check_page
from scripts.template_duties import duties
from scripts.template_layout import layout_canvas, rank_layouts


def _fold(name):
    return " ".join(name.split()).casefold()


def _font(style, theme_family, faces, substitution_reason, checksums):
    family = style["family"]
    names = [f for f in faces if _fold(family) in {_fold(a) for a in f[2]}]
    if not names:
        installed = font_is_installed(family, get_installed_windows_fonts())
        return None, {"code": "FONT_UNRESOLVED" if installed else "MISSING_FONT",
                      "reason": f"{family} 已登记但无法解析字体文件或别名。" if installed else f"未安装 {family}。"}
    candidates = [f for f in names if f[3] == style["weight"]]
    if not candidates:
        return None, {"code": "FONT_WEIGHT", "reason": f"{family} 无请求字重 {style['weight']}。",
                      "available_weights": sorted({f[3] for f in names})}
    path, index, aliases, weight = candidates[0]
    if _fold(theme_family) not in {_fold(a) for a in aliases} and not substitution_reason:
        return None, {"code": "FONT_SUBSTITUTION", "reason": f"请记录从 {theme_family} 换到 {family} 的依据。"}
    try:
        font = ImageFont.truetype(str(path), style["size_px"], index=index)
        if path not in checksums:
            checksums[path] = file_digest(path.resolve())
    except (OSError, RuntimeError, ValueError):
        return None, {"code": "FONT_UNRESOLVED", "reason": f"无法测量 {family}。"}
    return font, {"family": font.getname()[0], "style": font.getname()[1], "index": index,
                  "weight": weight, "sha256": checksums[path], "aliases": sorted(aliases)}


def structure(outline, page):
    return next((d for d in duties(outline) if d["role"] == "structure"
                 and page["slide_number"] in d["target_slides"]
                 and (d["required"] or d["duty_id"] in page.get("duty_refs", []))), None)


def directory_page(deck, outline, page):
    """Progress-bar chapter pages belong to template_story, not the directory generator."""
    kind = outline["slides"][page["slide_number"]-1]["page_type"]
    if kind != "section_divider":
        return kind == "toc"
    duty = structure(outline, page)
    return bool(duty and duty.get("calibration") and
                read(deck / duty["calibration"])["layout"]["reading_task"] in {"directory", "toc"})


def _request(families, request):
    if not isinstance(request, dict) or set(request) - {"title", "body", "substitution_reason"}:
        raise ValueError("Expected title and body typography with optional substitution_reason")
    reason = request.get("substitution_reason", "")
    if not isinstance(reason, str):
        raise ValueError("Expected a substitution reason")
    result = {"substitution_reason": reason.strip()}
    for role, key, size in [("title", "heading", 32), ("body", "body", 44)]:
        family = families[key]
        supplied = request.get(role, {})
        if not isinstance(supplied, dict):
            raise ValueError("Expected a font request")
        result[role] = typeset._style({"typography": {"family": family, "size_px": size, **supplied}})
    return result


class MeasurementBatch:
    """Live deck inputs shared only by pages of one validation pass."""

    def __init__(self, deck, *, _checked=None):
        self.deck = deck.resolve()
        if _checked is None:
            self.outline = read(self.deck / "02_outline.json")
            self.spec = read(self.deck / "03_spec.json")
        else:
            # Only plan_validation supplies these exact inputs after checking Gate 1 and media.
            self.outline, self.spec, self.gate = _checked
        if self.spec["schema_version"] != "1.3" or self.outline["schema_version"] != "1.3":
            raise ValueError("Expected an explicit 1.3 outline and spec")
        if _checked is None:
            self.gate = gate1_record(self.deck, self.outline)
            media_evidence.check_media(self.deck, self.spec)
        self.faces = list(typeset.font_faces())
        self.fonts = {}
        self.checksums = {}

    def font(self, style, theme_family, reason):
        key = (style["family"], style["weight"], style["size_px"], theme_family, reason)
        if key not in self.fonts:
            self.fonts[key] = _font(style, theme_family, self.faces, reason, self.checksums)
        return self.fonts[key]

    def verify(self, number, report):
        if (not isinstance(report, dict) or report.get("schema_version") != "1.3" or not report.get("request")
                or report.get("status") != "candidates" or not report.get("fonts")):
            raise ValueError("STALE_LAYOUT: a measured 1.3 report is required")
        current = _measure(self, number, report["request"])
        if digest(current) != digest(report):
            raise ValueError(f"STALE_LAYOUT slide {number}: inputs changed; remeasure before selecting")
        return current["candidates"][0]

    def selected(self, page):
        number = page["slide_number"]
        decision = page["layout_decision"]
        checksum = decision["report_sha256"]
        report = read(archive_path(self.deck, checksum))
        if digest(report) != checksum:
            raise ValueError(f"STALE_LAYOUT slide {number}: damaged measurement")
        row = self.verify(number, report)
        if (row["layout_id"] != decision["layout_id"] or row["assignments"] != decision["assignments"]
                or row["template_layout_ref"] != page["template_layout_ref"]):
            raise ValueError(f"STALE_LAYOUT slide {number}: changed measured assignments")
        return row


def measure(deck: Path, number: int, request: dict | None = None) -> dict:
    """Return reproducible evidence or a rejection, never a layout decision."""
    return _measure(MeasurementBatch(deck), number, request)


def _measure(batch, number, request):
    deck, outline, spec = batch.deck, batch.outline, batch.spec
    if not 1 <= number <= min(len(spec["slides"]), len(outline["slides"])):
        raise ValueError("Unknown original slide")
    page, approved = spec["slides"][number - 1], outline["slides"][number - 1]
    duty = structure(outline, page)
    if not duty or "calibration" not in duty or duty["duty_id"] not in page.get("duty_refs", []):
        raise ValueError("UNCALIBRATED: select a calibrated and approved structural duty")
    calibration = read(deck / duty["calibration"])
    if layout_canvas(calibration["canvas"]) != layout_canvas(spec["canvas"]):
        raise ValueError("CANVAS: remeasure with geometry matching the approved original")
    layout = calibration["layout"]
    blocks = page["blocks"]
    if (len({b["block_id"] for b in blocks}) != len(blocks)
            or any(not isinstance(b["content"].get("text"), str) or not b["content"]["text"].strip()
                   for b in blocks)):
        raise ValueError("Each measured block needs a unique ID and nonempty text")
    fonts = spec["theme"]["fonts"]
    families = {role: _split_font_stack(typeset.role_font(fonts, role, text))[0]
                for role, text in (("heading", page["action_title"]),
                                   ("body", " ".join(b["content"]["text"] for b in blocks)))}
    style = _request(families, {} if request is None else request)
    report = dict(schema_version="1.3", slide_number=number, source=duty["source"], request=style,
                  gate1_sha256=digest(batch.gate), calibration_sha256=digest(calibration), fonts={},
                  page_sha256=digest({k: page.get(k) for k in ("blocks", "action_title", "layout_pattern",
                                                               "image_slots", "duty_refs", "template_elements")}),
                  style_sha256=style_digest(spec),
                  candidates=[], rejected=[])
    slide = {"blocks": blocks, "reading_task": layout["reading_task"], "relation": layout["relation"]}
    row, = rank_layouts(slide, {"canvas": spec["canvas"], "layouts": [layout]}, spec["canvas"])

    def reject(problem):
        report["status"] = "reflow"
        report["rejected"] = [{**row, **problem}]
        return report

    if "code" in row:
        return reject(row)
    if approved["page_type"] == "toc":
        if len(blocks) != len(approved["key_points"]):
            raise ValueError("Gate 1: directory slots differ from the approved chapter count")
        for block, original in zip(blocks, approved["key_points"]):
            if block["content"]["text"] != original:
                raise ValueError(f"Gate 1: {block['block_id']} differs from the approved chapter text")
    check_page(page, approved, None)
    if any(b["content"]["text"] == page["action_title"] for b in blocks):
        return reject({"code": "TITLE_IN_BODY", "reason": "整页标题不能占用正文槽。"})
    title = {"block_id": "title", "content": {"text": approved["action_title"]}}
    measurements = {}
    for role, theme_key, group in (("title", "heading", [title]), ("body", "body", blocks)):
        theme_family = families[theme_key]
        font, meta = batch.font(style[role], theme_family, style["substitution_reason"])
        if font is None:
            return reject({**meta, "role": role, "conflict_blocks": [b["block_id"] for b in group]})
        report["fonts"][role] = meta
        if missing := typeset._missing(font, style[role], group):
            return reject({**missing, "role": role})
        geometry = {**layout, "slots": [layout["title_slot"]]} if role == "title" else layout
        measurements[role] = typeset._assess(geometry, group, font, style[role]["line_height_px"])
    title_slot = measurements["title"]["slots"][0]
    from scripts.template_layout import vertical_slot, title_capacity
    if layout["reading_task"] in {"toc", "directory"} and vertical_slot(layout):
        import re
        from math import ceil
        slot = layout["title_slot"]
        text = title["content"]["text"]
        columns, rows = title_capacity(slot, style["title"]["size_px"], True)
        if not re.fullmatch(r"[㐀-鿿]+", text) or len(text) > rows*columns:
            return reject(dict(code="TYPESET", reason="竖排标题超出容量或含非汉字。", conflict_blocks=["title"]))
        title_slot = dict(slot, block_id="title", text=text, required_lines=ceil(len(text)/rows),
                          writing_mode="vertical-rl", issues=[], overflow_lines=0, lines=[])
    row.update(measurements["body"], title_slot=title_slot, typography=style)
    if title_slot["issues"]:
        row.update(code="TYPESET", reason="标题区无法容纳获批标题。",
                   conflict_blocks=["title", *row["conflict_blocks"]],
                   overflow_lines=row["overflow_lines"] + title_slot["overflow_lines"])
    if row["conflict_blocks"]:
        return reject(row)
    report.update(status="candidates", candidates=[row])
    return report


def verify_report(deck, number, report):
    return MeasurementBatch(deck).verify(number, report)


def archive_path(deck, checksum):
    return local(deck / "04_slides/measurements" / f"{checksum}.json")


def selected_measurement(deck, page):
    return MeasurementBatch(deck).selected(page)


def main(argv):
    parser = argparse.ArgumentParser(prog="layout_fit.py measure", allow_abbrev=False)
    parser.add_argument("deck", type=Path)
    parser.add_argument("--slide", type=int, required=True)
    parser.add_argument("--style", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        deck = args.deck.resolve()
        contract_versions.require_current(deck)
        report = measure(deck, args.slide, read(args.style) if args.style else {})
        if args.output:
            target = local(args.output.absolute())
            if target.parent != deck / "04_slides/measurements" or target.suffix != ".json":
                raise ValueError("Expected a JSON report under this project's 04_slides/measurements")
            atomic(target, report)
        print(json.dumps(report, ensure_ascii=False, indent=None if args.json else 2))
        return 0
    except (OSError, TypeError, KeyError, IndexError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1


def require_ready(outline, page):
    duty = structure(outline, page)
    if not duty:
        return
    if duty.get("calibration"):
        if page.get("layout_decision", {}).get("mode") != "selected":
            raise ValueError(f"Slide {page['slide_number']} needs a selected measurement")
    elif duty["reuse"] != "adapted" or not duty.get("reason", "").strip():
        raise ValueError("Uncalibrated structure requires a justified adaptation")
