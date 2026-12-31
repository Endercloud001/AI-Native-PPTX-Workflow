#!/usr/bin/env python3
"""Lightweight key facts & structured label-value pairing verifier (SVG + native c:chart + native a:tbl)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any, Mapping, Sequence
import zipfile
from xml.etree import ElementTree as ET

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Pause punctuation becomes a SINGLE SPACE so "12、34、56" NEVER concatenates into "123456".
# Internal numeric punctuation (., %, -, :, / and comma inside digits like 1,234) is preserved.
_PAUSE_PUNCT_RE = re.compile(r"[，、；。：;\u3000]+")
_COMMA_OUTSIDE_NUM_RE = re.compile(r"(?<!\d),(?!\d)")
_SPACE_RE = re.compile(r"\s+")

C_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"


def normalize_fact_text(text: str) -> str:
    """Normalize pause punctuation to a single space while protecting internal numeric punctuation."""
    s = _PAUSE_PUNCT_RE.sub(" ", str(text))
    s = _COMMA_OUTSIDE_NUM_RE.sub(" ", s)
    return _SPACE_RE.sub(" ", s).strip()


def _value_variants(value: Any, unit: str = "") -> list[str]:
    """Generate canonical string representations for numeric/text fact matching."""
    raw = str(value).strip()
    u = unit.strip()
    cands: list[str] = []

    def add(v: str) -> None:
        norm = normalize_fact_text(v)
        if norm and norm not in cands:
            cands.append(norm)
        # Also allow matching comma-formatted numbers (e.g. 1234 vs 1,234)
        no_comma = re.sub(r"(?<=\d),(?=\d)", "", norm)
        if no_comma and no_comma not in cands:
            cands.append(no_comma)

    if u:
        add(f"{raw}{u}")
        add(f"{raw} {u}")
    add(raw)
    try:
        f = float(raw.replace(",", ""))
        if f.is_integer():
            iv = str(int(f))
            if u:
                add(f"{iv}{u}")
                add(f"{iv} {u}")
            add(iv)
        else:
            fv = f"{f:g}"
            if u:
                add(f"{fv}{u}")
                add(f"{fv} {u}")
            add(fv)
    except ValueError:
        pass
    return cands


def _token_present(haystack: str, needle: str) -> bool:
    """Boundary-aware substring check preventing '12' from matching inside '123'."""
    norm_hay = re.sub(r"(?<=\d),(?=\d)", "", normalize_fact_text(haystack)).casefold()
    norm_ndl = re.sub(r"(?<=\d),(?=\d)", "", normalize_fact_text(needle)).casefold()
    if not norm_ndl:
        return False
    # If needle starts/ends with ASCII digit, enforce non-digit boundary on that side
    prefix = r"(?<!\d)" if norm_ndl[0].isdigit() else ""
    suffix = r"(?!\d)" if norm_ndl[-1].isdigit() else ""
    return re.search(prefix + re.escape(norm_ndl) + suffix, norm_hay) is not None


def _svg_text_items(svg_path: Path) -> list[str]:
    """Extract normalized text items grouped by SVG <g> container plus individual text lines."""
    if not svg_path.is_file():
        return []
    root = ET.parse(svg_path).getroot()
    items: list[str] = []

    def walk(node: ET.Element) -> None:
        tag = node.tag.split("}")[-1].lower()
        if tag == "g":
            texts = [normalize_fact_text("".join(t.itertext())) for t in node.iter() if t.tag.split("}")[-1].lower() == "text"]
            texts = [t for t in texts if t]
            if texts:
                items.append(" ".join(texts))
        elif tag == "text":
            txt = normalize_fact_text("".join(node.itertext()))
            if txt:
                items.append(txt)
        for child in node:
            walk(child)

    walk(root)
    return items


def _spec_native_slot_items(slide_spec: Mapping[str, Any]) -> list[str]:
    """Extract structured label-value items from spec.json native_slots (charts & tables)."""
    items: list[str] = []
    slots = slide_spec.get("native_slots") or {}
    for cfg in (slots.get("charts") or {}).values():
        cats = [str(c) for c in cfg.get("categories", [])]
        for ser in cfg.get("series", []):
            sname = str(ser.get("name", ""))
            unit = str(ser.get("unit", ""))
            for cat, val in zip(cats, ser.get("values", [])):
                items.append(normalize_fact_text(f"{cat} {sname} {val}{unit}"))
    for cfg in (slots.get("tables") or {}).values():
        headers = [str(h) for h in cfg.get("headers", [])]
        for row in cfg.get("rows", []):
            row_label = str(row[0]) if row else ""
            for h, cell in zip(headers, row):
                items.append(normalize_fact_text(f"{row_label} {h} {cell}"))
            items.append(normalize_fact_text(" ".join(str(c) for c in row)))
    return items


def _pptx_slide_native_items(pptx_path: Path, slide_idx_1based: int) -> list[str]:
    """Extract structured label-value items directly from native OOXML c:chart and a:tbl on a slide."""
    items: list[str] = []
    if not pptx_path.is_file():
        return items
    slide_xml_name = f"ppt/slides/slide{slide_idx_1based}.xml"
    slide_rels_name = f"ppt/slides/_rels/slide{slide_idx_1based}.xml.rels"
    with zipfile.ZipFile(pptx_path) as zf:
        names = set(zf.namelist())
        if slide_xml_name not in names:
            return items
        sroot = ET.fromstring(zf.read(slide_xml_name))

        # 1. Native tables (<a:tbl>)
        for tbl in sroot.iter(f"{{{A_NS}}}tbl"):
            rows_data: list[list[str]] = []
            for tr in tbl.findall(f"{{{A_NS}}}tr"):
                row_cells = [
                    normalize_fact_text(" ".join("".join(t.text or "" for t in tc.iter(f"{{{A_NS}}}t")).split()))
                    for tc in tr.findall(f"{{{A_NS}}}tc")
                ]
                rows_data.append(row_cells)
            if rows_data:
                headers = rows_data[0]
                for row in rows_data[1:]:
                    rlabel = row[0] if row else ""
                    for h, cell in zip(headers, row):
                        items.append(normalize_fact_text(f"{rlabel} {h} {cell}"))
                    items.append(normalize_fact_text(" ".join(row)))

        # 2. Native charts linked via slide rels
        if slide_rels_name in names:
            rroot = ET.fromstring(zf.read(slide_rels_name))
            for rel in rroot:
                target = rel.get("Target", "")
                if "charts/" not in target:
                    continue
                cpart = "ppt/" + target.lstrip("../")
                if cpart not in names:
                    continue
                croot = ET.fromstring(zf.read(cpart))
                for ser in croot.iter(f"{{{C_NS}}}ser"):
                    sname = " ".join(t.text or "" for t in ser.findall(f".//{{{C_NS}}}tx//{{{C_NS}}}v"))
                    cats = [v.text or "" for v in ser.findall(f".//{{{C_NS}}}cat//{{{C_NS}}}pt/{{{C_NS}}}v")]
                    vals = [v.text or "" for v in ser.findall(f".//{{{C_NS}}}val//{{{C_NS}}}pt/{{{C_NS}}}v")]
                    for cat, val in zip(cats, vals):
                        items.append(normalize_fact_text(f"{cat} {sname} {val}"))
    return items


def check_slide_facts(
    facts: Sequence[Mapping[str, Any]],
    *,
    svg_path: Path | None = None,
    slide_spec: Mapping[str, Any] | None = None,
    pptx_path: Path | None = None,
    slide_index: int | None = None,
) -> dict[str, Any]:
    """Verify every declared fact against SVG text and native chart/table structured items."""
    structured_items: list[str] = []
    if svg_path is not None:
        structured_items.extend(_svg_text_items(svg_path))
    if slide_spec is not None:
        structured_items.extend(_spec_native_slot_items(slide_spec))
    if pptx_path is not None and slide_index is not None:
        structured_items.extend(_pptx_slide_native_items(pptx_path, slide_index))

    all_text = " ".join(structured_items)
    errors: list[dict[str, Any]] = []
    checked: list[dict[str, Any]] = []

    for fact in facts:
        label = str(fact.get("label") or "").strip()
        value = fact["value"]
        unit = str(fact.get("unit") or "").strip()
        variants = _value_variants(value, unit)

        if label:
            # Structured label-value pairing: BOTH label and value must co-occur in the SAME item!
            paired = any(
                _token_present(item, label) and any(_token_present(item, v) for v in variants)
                for item in structured_items
            )
            if not paired:
                errors.append(
                    {
                        "code": "FACT_PAIR_MISMATCH",
                        "label": label,
                        "value": str(value),
                        "unit": unit,
                        "message": f"Label-value pair ({label!r} -> {value}{unit}) not co-located in any SVG card, chart datum, or table row",
                    }
                )
            else:
                checked.append({"label": label, "value": str(value), "unit": unit, "matched": True})
        else:
            found = any(_token_present(all_text, v) for v in variants)
            if not found:
                errors.append(
                    {
                        "code": "FACT_VALUE_MISSING",
                        "value": str(value),
                        "unit": unit,
                        "message": f"Required fact value {value}{unit} not found on slide",
                    }
                )
            else:
                checked.append({"value": str(value), "unit": unit, "matched": True})

    return {"ok": len(errors) == 0, "checked": checked, "errors": errors}


def check_deck_facts(deck_dir: str | Path, *, pptx_path: str | Path | None = None) -> dict[str, Any]:
    """Check all declared slide facts across a deck workspace (SVG + spec native_slots + optional PPTX)."""
    deck = Path(deck_dir).expanduser().resolve()
    spec_path = deck / "spec.json" if (deck / "spec.json").is_file() else deck / "03_spec.json"
    spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    slides_dir = deck / "slides" if (deck / "slides").is_dir() else deck / "04_slides"
    resolved_pptx = Path(pptx_path).resolve() if pptx_path else (deck / "output" / "deck.pptx")
    if not resolved_pptx.is_file():
        resolved_pptx = None

    all_errors: list[dict[str, Any]] = []
    total_checked = 0
    for idx, entry in enumerate(spec.get("slides", []), 1):
        facts = entry.get("facts") or []
        if not facts:
            continue
        svg_path = (slides_dir / entry["output_svg"]) if entry.get("output_svg") else None
        res = check_slide_facts(
            facts,
            svg_path=svg_path,
            slide_spec=entry,
            pptx_path=resolved_pptx,
            slide_index=idx,
        )
        total_checked += len(res["checked"])
        for err in res["errors"]:
            all_errors.append({"slide_number": entry["slide_number"], **err})

    return {"ok": len(all_errors) == 0, "checked_count": total_checked, "errors": all_errors}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deck_dir", type=Path)
    parser.add_argument("--pptx", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    res = check_deck_facts(args.deck_dir, pptx_path=args.pptx)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        status = "PASS" if res["ok"] else "FAIL"
        print(f"[{status}] checked={res['checked_count']} errors={len(res['errors'])}")
        for e in res["errors"]:
            print(f"  ERROR slide {e['slide_number']} [{e['code']}]: {e['message']}", file=sys.stderr)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
