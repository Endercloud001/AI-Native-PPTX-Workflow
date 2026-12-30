"""Connect approved source excerpts to planned blocks and original-page native runs."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
import re
from unicodedata import normalize
from xml.etree import ElementTree as ET

if __package__:
    from .project_io import local
else:  # validate.py invoked directly
    from project_io import local


def _where(number, bid, claim):
    return f"slide {number} block {bid} claim {claim['claim_id']} [{claim['source_id']}]"


def _claims(outline):
    return {claim["claim_id"]: (page["slide_number"], claim)
            for page in outline["slides"] for claim in page.get("required_claims", [])}


def _entries(spec):
    for page in spec["slides"]:
        for block in page["blocks"]:
            for item in block.get("evidence", []):
                yield page, block, item


def _normalize(value):
    text = normalize("NFKC", str(value)).replace("−", "-")
    return re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", text)


def _conditions(claim):
    return claim.get("visible_conditions", claim["limitations"])


def _terms(claim, *, local=False):
    conditions = _conditions(claim)
    if local and claim.get("condition_scope", "slide") != "slide":
        conditions = []
    values = [claim["statement"], *claim["numbers"], claim["unit"],
              claim["time_range"], *conditions]
    return list(dict.fromkeys(x for x in values if x.strip()))


def _compact(value):
    return "".join(_normalize(value).split())


def _matches(term, text):
    token = _compact(term)
    left = r"(?<![\d.+-])" if token[0].isdigit() else ""
    right = r"(?!\d|\.\d)" if token[-1].isdigit() else ""
    # Positioned tspans can become distinct shapes. Allow a line boundary
    # between words or glyphs, never fuse separate numeric objects.
    chunks = re.findall(r"[+-]?\d+(?:\.\d+)?%?|.", token)
    pattern = r"\x00*".join(map(re.escape, chunks))
    return re.finditer(left + pattern + right, text)


def _leaves(value, *, legacy=False, omit=(), compact=_compact):
    """Read planned content with one metadata boundary across audits."""
    if isinstance(value, dict):
        for key, child in value.items():
            if (key in {"notes", "speaker_notes", "evidence"} or key in omit
                    or (key == "category_tags" and not legacy)):
                continue
            yield from _leaves(child, legacy=legacy, omit=omit, compact=compact)
    elif isinstance(value, list):
        for child in value:
            yield from _leaves(child, legacy=legacy, omit=omit, compact=compact)
    elif isinstance(value, (str, int, float)):
        yield compact(value)


def _basis(claim, item):
    for field in ("category_tags", "visible_conditions", "condition_scope"):
        if field in item and field not in claim:
            yield f"unapproved {field}"
    if "visible_conditions" in claim and not all(x.strip() for x in (_conditions(claim) or [""])):
        yield "empty visible_conditions"
    for field, value in claim.items():
        if item.get(field) != value:
            yield f"{field} differs from the approved claim, repeat Gate 1 for changes"
    values = [_normalize(value) for value in claim["numbers"]]
    numbers = [n for value in values for n in re.findall(r"[+-]?\d+(?:\.\d+)?", value)]
    rates = [n for value in values for n in re.findall(r"([+-]?\d+(?:\.\d+)?)\s*%", value)]
    # Require both approved operands, excluding the slashes in YYYY/MM/DD.
    ratio = next((m for m in re.finditer(
        r"(?<![\d/])(\d+(?:\.\d+)?)\s*[/÷]\s*(\d+(?:\.\d+)?)(?![\d/])", _normalize(claim["locator"]))
        if m[1] in numbers and m[2] in numbers), None)
    has_counts = "numerator" in item or "denominator" in item or (ratio and claim["unit"] == "%")
    if has_counts:
        for index, key in enumerate(("numerator", "denominator"), 1):
            value = item.get(key)
            if value is None or (key == "denominator" and value <= 0):
                yield f"missing evidence for {key}"
            elif not any(Decimal(n) == Decimal(str(value)) for n in numbers):
                yield f"{key} absent from approved numbers"
            elif ratio and Decimal(ratio[index]) != Decimal(str(value)):
                yield f"{key} differs from the source ratio"
        if rates:
            for key in ("reported_value", "precision", "task", "conflict_status"):
                if key not in item:
                    yield f"missing evidence for {key}"
    if "reported_value" in item:
        matches = [n for n in (rates or numbers) if Decimal(n) == Decimal(str(item["reported_value"]))]
        if not matches:
            yield "reported_value absent from approved numbers"
        elif not any(len(n.partition(".")[2]) == item.get("precision") for n in matches):
            yield "precision differs from the reported value"


def _sections(outline):
    # Repeated chapter names separated by a divider are distinct scopes.
    sections = {}
    previous = None
    for page in outline["slides"]:
        name = page.get("section", "").strip()
        if not name or name != previous or page.get("page_type") == "section_divider":
            start = page["slide_number"]
        sections[page["slide_number"]] = start
        previous = name
    return sections


def _shared(claim, number, sections, spec, proof=None):
    """Return contributing runs (possibly empty). None marks missing proof."""
    scope = claim.get("condition_scope", "slide")
    conditions = _conditions(claim)
    if scope == "slide" or not conditions:
        return []
    if any(not c.strip() for c in conditions):
        return None
    for page in spec["slides"]:
        n = page["slide_number"]
        if scope != "deck_once" and sections.get(n) != sections[number]:
            continue
        remaining = set(conditions)
        objects = []
        for block in page["blocks"]:
            content = list(_leaves(block["content"]))
            for term in conditions:
                if term not in remaining or not any(next(_matches(term, text), None) for text in content):
                    continue
                if proof is not None:
                    runs = proof(n, block["block_id"], [term])
                    if not runs:
                        continue
                    objects.extend(run for run in runs if run not in objects)
                remaining.remove(term)
            if not remaining:
                return objects
    return None


def check_claim_plan(outline: dict, spec: dict) -> list[str]:
    """Check the whole plan, including slides left outside a pilot or preview."""
    expected = _claims(outline)
    sections = _sections(outline)
    errors, seen = [], set()
    for page, block, item in _entries(spec):
        cid = item["claim_id"]
        number, bid = page["slide_number"], block["block_id"]
        if cid not in expected:
            errors.append(f"{_where(number, bid, item)}: unknown claim, repeat Gate 1")
            continue
        original, claim = expected[cid]
        if original != number or cid in seen:
            errors.append(f"{_where(original, bid, claim)}: duplicate or misplaced on slide {number}")
            continue
        seen.add(cid)
        if not bid.strip() or sum(row["block_id"] == bid for row in page["blocks"]) != 1:
            errors.append(f"{_where(number, bid, claim)}: missing or duplicate block_id")
        errors.extend(f"{_where(number, bid, claim)}: {problem}" for problem in _basis(claim, item))
        # In 1.1/1.2 block content was open and had no reserved tag metadata.
        legacy = outline.get("schema_version") == spec.get("schema_version") in ("1.1", "1.2")
        content = list(_leaves(block["content"], legacy=legacy))
        if _shared(claim, number, sections, spec) is None:
            errors.append(f"{_where(number, bid, claim)}: missing shared conditions {_conditions(claim)}")
        for term in _terms(claim, local=True):
            if not any(next(_matches(term, text), None) for text in content):
                errors.append(f"{_where(number, bid, claim)}: missing {term!r} in block content")
    for cid, (number, claim) in expected.items():
        if cid not in seen:
            blocks = [b["block_id"] for page in spec["slides"] if page["slide_number"] == number
                      for b in page["blocks"]]
            errors.append(f"{_where(number, '/'.join(blocks) or '?', claim)}: missing evidence")
    return errors


def _object_indexes(runs, terms):
    """Map matches to every contributing run, including intra-shape style changes."""
    text, spans = "", []
    for i, run in enumerate(runs):
        if i and run["shape_id"] != runs[i-1]["shape_id"]:
            text += "\0"
        start = len(text)
        text += _compact(run["text"])
        spans.append((start, len(text)))
    indexes, missing = set(), []
    for term in terms:
        matches = list(_matches(term, text))
        if not matches:
            missing.append(term)
        for found in matches:
            indexes.update(i for i, (start, end) in enumerate(spans)
                           if start < found.end() and end > found.start())
    return indexes, missing


def visible_svg_blocks(path):
    """Collect explicitly marked visible text. An SVG id alone is not a block marker."""
    groups = defaultdict(list)

    def visit(node, block="", inline=False, painted=True):
        tag = node.tag.rsplit("}", 1)[-1]
        if tag in {"defs", "clipPath", "mask", "pattern", "symbol", "marker", "metadata", "title", "desc"}:
            return
        props = dict(node.attrib)
        for style in props.get("style", "").split(";"):
            if ":" in style:
                key, value = style.split(":", 1)
                props[key.strip()] = value.strip()
        if "fill" in props and props["fill"] != "inherit":
            painted = props["fill"].strip().lower() not in {"none", "transparent"}
        if props.get("display") == "none" or props.get("visibility") in {"hidden", "collapse"}:
            return
        for field in ("opacity", "fill-opacity"):
            if field in props and props[field] != "inherit" and float(props[field].rstrip("%")) <= 0:
                return
        block = node.get("data-block-id", block).strip()
        if tag == "text" or (tag == "tspan" and ("x" in node.attrib or "y" in node.attrib)):
            groups[block].append("\0")
        inline = inline or tag == "text"
        if inline and painted and node.text:
            groups[block].append(node.text)
        for child in node:
            visit(child, block, inline, painted)
            if inline and painted and child.tail:
                groups[block].append(child.tail)

    visit(ET.parse(local(path)).getroot())
    return {key: _compact("".join(texts)) for key, texts in groups.items()}


def audit_claims(deck, outline, spec, original_numbers, native_text):
    """Report evidence for selected original pages and plans for the rest."""
    result = {"errors": check_claim_plan(outline, spec), "manual_review": [], "landings": []}
    if result["errors"]:
        return result
    selected, pages = set(original_numbers), {}
    uncertain = {(r["slide_number"], r["shape_id"], r["run_index"])
                 for r in native_text["manual_review"] if r["reason"] == "unmatched_native_text"}
    sections = _sections(outline)
    for page in spec["slides"]:
        n = page["slide_number"]
        if n in selected and any(b.get("evidence") for b in page["blocks"]):
            pages[n] = visible_svg_blocks(deck / "04_slides" / page["output_svg"])

    def proof(n, bid, conditions):
        if n not in selected or not bid.strip():
            return []
        if n not in pages:
            source = next(p for p in spec["slides"] if p["slide_number"] == n)
            pages[n] = visible_svg_blocks(deck / "04_slides" / source["output_svg"])
        if not all(next(_matches(c, pages[n].get(bid, "")), None) for c in conditions):
            return []
        runs = [r for r in native_text["runs"] if r["slide_number"] == n and r["block_id"] == bid
                and (n, r["shape_id"], r["run_index"]) not in uncertain]
        indexes, missing = _object_indexes(runs, conditions)
        if missing or any((runs[i]["font_pt"] or 0) < max(12, runs[i].get("min_pt", 12)) for i in indexes):
            return []
        return [runs[i] for i in sorted(indexes)]

    for page, block, item in _entries(spec):
        n, bid = page["slide_number"], block["block_id"]
        landing = {key: item[key] for key in ("claim_id", "source_id", "locator")}
        landing.update(slide_number=n, block_id=bid, status="planned", objects=[])
        result["landings"].append(landing)
        if n not in selected:
            continue
        groups = pages[n]
        terms = _terms(item, local=True)
        shared = _shared(item, n, sections, spec, proof)
        if shared is None:
            result["errors"].append(f"{_where(n, bid, item)}: missing rendered conditions {_conditions(item)}")
        elif shared:
            landing["condition_objects"] = shared
        unmarked, absent = [], []
        for term in terms:
            if not next(_matches(term, groups.get(bid, "")), None):
                (unmarked if next(_matches(term, groups.get("", "")), None) else absent).append(term)
        context = {k: landing[k] for k in ("claim_id", "source_id", "locator", "slide_number", "block_id")}
        if unmarked:
            result["manual_review"].append({**context, "reason": "missing_svg_marker", "terms": unmarked})
        if absent:
            result["errors"].append(f"{_where(n, bid, item)}: visible SVG text missing {absent}")
        runs = [run for run in native_text["runs"] if run["slide_number"] == n
                and (run["block_id"] == bid or unmarked or
                     ((n, run["shape_id"], run["run_index"]) in uncertain and
                      bid in run["block_id"].split("/")))]
        indexes, missing = _object_indexes(runs, terms)
        landing["objects"] = [dict(runs[i], min_pt=max(12, runs[i].get("min_pt", 12)))
                              for i in sorted(indexes)]
        if missing:
            result["errors"].append(f"{_where(n, bid, item)}: native text missing {missing}")
            result["manual_review"].append({**context, "reason": "unmapped_native_text", "terms": missing})
        landing["status"] = ("missing" if missing or absent or shared is None else
                             "manual_review" if unmarked else "mapped")
        for obj in landing["objects"]:
            ambiguous = (n, obj["shape_id"], obj["run_index"]) in uncertain
            if ambiguous or obj["font_pt"] is None:
                reason = "unmatched_native_text" if ambiguous else "unknown_native_size"
                result["manual_review"].append({**context, "reason": reason,
                                                "shape_id": obj["shape_id"], "run_index": obj["run_index"]})
                if landing["status"] == "mapped":
                    landing["status"] = "manual_review"
            if obj["font_pt"] is not None and obj["font_pt"] < obj["min_pt"]:
                result["errors"].append(
                    f"[FM-01] {_where(n, bid, item)} shape {obj['shape_id']} run {obj['run_index']} "
                    f"{obj['text']!r}: {obj['font_pt']:g} pt < {obj['min_pt']} pt")
                landing["status"] = "undersized"
    return result
