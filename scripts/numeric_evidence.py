"""T07/T08. Recompute declared values before comparing planned and published text."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from collections import defaultdict
import re
from unicodedata import normalize
from xml.etree import ElementTree as ET


def _compact(value):
    text = "".join(normalize("NFKC", str(value)).split()).replace("−", "-")
    return re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", text)


def _leaves(value):
    if isinstance(value, dict):
        for key, field in value.items():
            if key not in {"notes", "speaker_notes", "evidence"}:
                yield from _leaves(field)
    elif isinstance(value, list):
        for field in value:
            yield from _leaves(field)
    elif isinstance(value, (str, int, float)):
        yield _compact(value)


def _where(page, block, item):
    return (f"slide {page['slide_number']} block {block['block_id']} "
            f"claim {item['claim_id']} [{item['source_id']}]")


def _round(value, places):
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _ratio(block, item, text):
    required = ("numerator", "denominator", "precision", "reported_value")
    for key in required:
        if item.get(key) is None:
            yield f"missing evidence for {key}"
            return
    top, base = (Decimal(str(item[k])) for k in required[:2])
    if base <= 0:
        yield "denominator must be positive"
        return
    places = item["precision"]
    actual = _round(top * 100 / base, places)
    reported = Decimal(str(item["reported_value"]))
    value = f"{reported:.{places}f}%"
    if "computed_value" in item and Decimal(str(item["computed_value"])) != actual:
        yield f"computed_value must be {actual}%"
    if reported == actual:
        if value not in _RATE.findall(text):
            yield f"show the exact reported percentage: {value}"
        return
    if block.get("kind") == "svg_chart":
        yield "do not plot a precise chart for unresolved percentages"
    if item.get("conflict_status") != "unresolved":
        yield "reported and recomputed percentages differ: conflict_status must be unresolved"
    if not re.search(r"(?:通报|报道|报告值|原文|reported)" + re.escape(value), text, re.I):
        yield f"show the reported percentage: 通报 {value}"
    equation = rf"(?<![\d.+-]){re.escape(str(top))}[/÷]{re.escape(str(base))}(?:≈|约为?){re.escape(str(actual))}%"
    if not re.search(equation, text):
        yield f"show the calculation: {top} ÷ {base} ≈ {actual}%"
    if "计数与比例不符" not in text or "原始口径待核" not in text:
        yield "show unresolved conflict: 计数与比例不符，原始口径待核"
    for sentence in re.split(r"[,，。;；\n]", text):
        if (re.search(r"分母(?:必然|肯定|明显|确实|一定|存在|有|是|写|算|填|的|了)*(?:错误|错了?|有误|不正确)", sentence)
                and not re.search(r"(?:不能|无法|不足以|尚未|不可)(?:断定|认定|确认|证明|推断)", sentence)):
            yield "unsupported assertion that the denominator is wrong"


_COLUMNS = ["研究对象", "对照", "结论", "限制"]
_QUALITATIVE = {"qualitative", "incomparable"}
_CHANGE = {"percentage_points", "relative_change"}
_RATE = re.compile(r"(?<![\d.+-])[+-]?\d+(?:\.\d+)?%")


def _kind(item):
    if "numerator" in item or "denominator" in item:
        return "ratio"
    if not item.get("numbers") and "显著退化" in item.get("statement", ""):
        return "qualitative"
    return item.get("comparison")


def _change(item, text):
    rates = [s for n in item["numbers"] for s in _RATE.findall(_compact(n))]
    if len(rates) != 2 or "precision" not in item:
        yield "declare two percentage endpoints and precision"
        return
    start, end = (Decimal(v[:-1]) for v in rates)
    if item["comparison"] == "percentage_points":
        value, unit = end - start, "pp"
    elif not start:
        yield "relative change requires a nonzero baseline"
        return
    else:
        value, unit = (end - start) * 100 / start, "%"
    value = _round(value, item["precision"])
    expected = f"{value:+f}{unit}"
    if "computed_value" in item and Decimal(str(item["computed_value"])) != value:
        yield f"computed_value must be {value}"
    visible = _RATE.findall(text)
    if [s for s in visible if s in rates][:2] != rates:
        yield f"show both endpoints in source order {rates}"
    labels = re.findall(r"[+-]\d+(?:\.\d+)?(?:pp|%)", text)
    if not labels or any(label != expected for label in labels):
        yield f"expected {expected}, found {labels}"


def _table(block, item, text):
    content = block["content"]
    rows = content.get("rows")
    if (block.get("kind") != "table" or content.get("columns") != _COLUMNS or
            not isinstance(rows, list) or not rows or
            any(not isinstance(row, list) or len(row) != 4 or
                not all(isinstance(c, str) and c.strip() for c in row) for row in rows)):
        yield "use four columns: 研究对象、对照、结论、限制"
        return
    for cell in [*_COLUMNS, *(c for row in rows for c in row)]:
        if _compact(cell) not in text:
            yield f"missing visible table cell {cell!r}"
    effects = re.findall(r"[+-]?\d+(?:\.\d+)?(?:%|pp)|[+-]\d+(?:\.\d+)?", text)
    declared = {_compact(s) for s in item.get("numbers", [])}
    if any(value not in declared for value in effects):
        yield "unsupported quantitative effect for qualitative or incomparable evidence"


def _problems(block, item, text):
    kind = _kind(item)
    if kind in _QUALITATIVE:
        yield from _table(block, item, text)
        return
    try:
        with localcontext() as context:
            # Retain guard digits until the final quantization step.
            context.prec = 80
            if kind == "ratio":
                yield from _ratio(block, item, text)
            elif kind in _CHANGE:
                yield from _change(item, text)
            elif len(_RATE.findall(_compact(" ".join(item.get("numbers", []))))) == 2 and re.search(
                    r"[+-]\d+(?:\.\d+)?(?:pp|%)", text):
                yield "declare percentage_points or relative_change for this comparison"
    except (InvalidOperation, OverflowError):
        yield "invalid numeric value or precision"


def check_numeric_plan(spec: dict) -> list[str]:
    """Check every planned original page, including pages outside the pilot."""
    errors = []
    for page in spec["slides"]:
        axes = {}
        for block in page["blocks"]:
            text = "\n".join(_leaves(block["content"]))
            for item in block.get("evidence", []):
                where = _where(page, block, item)
                errors.extend(f"{where}: {e}" for e in _problems(block, item, text))
                axis = item.get("axis_id")
                if not axis and block.get("kind") == "svg_chart":
                    axis = block["block_id"]
                if axis:
                    basis = tuple(item.get(k, "") for k in ("unit", "magnitude", "task"))
                    if axes.setdefault(axis, basis) != basis:
                        errors.append(f"{where}: mixed unit, scale or task on axis {axis}")
    return errors


def _bar(name, color, width, height, canvas_width):
    if re.search(r"(?:^|[ _-])(?:bar|progress|column|histogram|ratio-bar)(?:$|[ _-]|\d)", name, re.I):
        return True
    if width >= canvas_width * .99 and height <= canvas_width * .02:
        return False  # a full-width horizontal separator, not a proportional length
    color = color.strip("#")
    if len(color) == 3:
        color = "".join(c * 2 for c in color)
    if not re.fullmatch(r"[a-f\d]{6}", color, re.I) or min(width, height) <= 0:
        return False
    red, green, blue = bytes.fromhex(color)
    return red > 1.5 * max(green, blue) and max(width, height) >= 2 * min(width, height)


def _track_pair(rects, item):
    """A foreground bar can preserve the disputed proportion after recoloring."""
    spans = defaultdict(list)
    for x, y, w, h in rects:
        if min(w, h) <= 0:
            continue
        spans[x, y, h, "horizontal"].append(w)
        spans[x, y, w, "vertical"].append(h)
    for lengths in spans.values():
        if len(lengths) < 2:
            continue
        track = max(lengths)
        for value in lengths:
            if value == track:
                continue
            if _kind(item) in _QUALITATIVE:
                return True
            measured = _round(Decimal(str(value)) * 100 / Decimal(str(track)), item["precision"])
            calculated = _round(Decimal(str(item["numerator"])) * 100 /
                                Decimal(str(item["denominator"])), item["precision"])
            if measured in (Decimal(str(item["reported_value"])), calculated):
                return True
    return False


def _svg_chart(path, item):
    rects = []
    root = ET.parse(path).getroot()
    width_px = float(re.split(r"[\s,]+", root.get("viewBox").strip())[2])
    for element in root.iter():
        kind = element.tag.rsplit("}", 1)[-1]
        if element.get("data-chart-role") in {"bar", "column", "pie", "negative_bar", "proportion"}:
            return True
        if kind not in {"rect", "path", "line", "polygon"}:
            continue
        style = dict(part.strip().split(":", 1) for part in element.get("style", "").split(";") if ":" in part)
        color = style.get("fill", element.get("fill", "")).strip()
        x, y, width, height = (float(element.get(key, "0").removesuffix("px").rstrip("%"))
                               for key in ("x", "y", "width", "height"))
        if kind == "rect":
            rects.append((x, y, width, height))
        if _bar(element.get("id", ""), color, width, height, width_px):
            return True
    return _track_pair(rects, item)


def _native_chart(slide, item, slide_width):
    """Inspect the package itself, so an added chart has no dependency on SVG annotations."""
    from pptx.oxml.ns import qn

    if next(slide.element.iter(qn("c:chart")), None) is not None:
        return True
    rects = []
    for shape in slide.element.iter(qn("p:sp")):
        props = shape.find(qn("p:spPr"))
        if props is None or next(shape.iter(qn("a:t")), None) is not None:
            continue
        ext = props.find(f"{qn('a:xfrm')}/{qn('a:ext')}")
        if ext is None:
            continue
        meta = shape.find(f"{qn('p:nvSpPr')}/{qn('p:cNvPr')}")
        color = props.find(f"{qn('a:solidFill')}/{qn('a:srgbClr')}")
        offset = props.find(f"{qn('a:xfrm')}/{qn('a:off')}")
        geom = props.find(qn("a:prstGeom"))
        if offset is not None and geom is not None and geom.get("prst") in {"rect", "roundRect"}:
            rects.append((int(offset.get("x")), int(offset.get("y")),
                          int(ext.get("cx")), int(ext.get("cy"))))
        if _bar(meta.get("name", "") if meta is not None else "",
                color.get("val", "") if color is not None else "",
                int(ext.get("cx")), int(ext.get("cy")), slide_width):
            return True
    return _track_pair(rects, item)


def _native_blocks(slide, page_no, native_text):
    from scripts.native_runs import iter_native_runs

    mapping = {(r["shape_id"], r["run_index"]): r["block_id"]
               for r in native_text["runs"] if r["slide_number"] == page_no}
    groups = defaultdict(dict)
    for run in iter_native_runs(slide.element):
        sid = run["shape_id"]
        bid = mapping.get((sid, run["run_index"]))
        if bid:
            groups[bid][sid] = groups[bid].get(sid, "") + _compact(run["text"])
    return {k: "\n".join(shapes.values()) for k, shapes in groups.items()}


def audit_numeric_evidence(deck, spec, original_numbers, native_text, pptx_path) -> dict:
    """Verify both representations, retaining visual checks for the current host PNGs."""
    from pptx import Presentation
    from scripts.project_io import local
    from scripts.claim_evidence import visible_svg_blocks

    result = {"checks": [], "errors": check_numeric_plan(spec), "manual_review": []}
    if result["errors"]:
        return result
    pages = {p["slide_number"]: p for p in spec["slides"]}
    selected = [(pages[n], [(b, e) for b in pages[n]["blocks"]
                             for e in b.get("evidence", []) if _kind(e)]) for n in original_numbers]
    if not any(entries for _, entries in selected):
        return result
    prs = Presentation(str(pptx_path))
    slides = prs.slides
    if len(slides) != len(selected):
        raise ValueError("Numeric evidence: original page mapping does not match package")
    for (page, entries), slide in zip(selected, slides):
        if not entries:
            continue
        n = page["slide_number"]
        path = local(deck / "04_slides" / page["output_svg"])
        svg, native = visible_svg_blocks(path), _native_blocks(slide, n, native_text)
        for block, item in entries:
            bid, mode = block["block_id"], _kind(item)
            check = dict(slide_number=n, block_id=bid, claim_id=item["claim_id"], comparison=mode)
            forbid_chart = mode in _QUALITATIVE
            if mode == "ratio":
                value = _round(Decimal(str(item["numerator"])) * 100 / Decimal(str(item["denominator"])),
                               item["precision"])
                check["computed_value"] = str(value)
                forbid_chart = Decimal(str(item["reported_value"])) != value
            for kind, groups in (("SVG", svg), ("native", native)):
                text = groups.get(bid, "").replace("\0", "\n")
                where = f"{_where(page, block, item)} {kind}"
                if not text.strip():
                    result["errors"].append(f"{where}: missing marked text")
                    continue
                result["errors"].extend(f"{where}: {e}" for e in _problems(block, item, text))
                if forbid_chart and (_svg_chart(path, item) if kind == "SVG"
                                     else _native_chart(slide, item, prs.slide_width)):
                    result["errors"].append(f"{where}: unsupported quantitative chart or bar")
            result["checks"].append(check)
            result["manual_review"].append({**check, "reason": "verify_numeric_graphics_and_visibility"})
    return result
