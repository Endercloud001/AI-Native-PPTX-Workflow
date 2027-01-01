#!/usr/bin/env python3
"""Lightweight key facts & structured label-value pairing verifier (input SVG/spec or built PPTX)."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import io
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Mapping, Sequence
import zipfile
from xml.etree import ElementTree as ET

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.opc_preserve import RT_SLIDE, _parse_rels, _resolve_target

# Pause punctuation becomes a SINGLE SPACE so "12、34、56" NEVER concatenates into "123456".
# Internal numeric punctuation (., %, -, :, / and comma inside digits like 1,234) is preserved.
_PAUSE_PUNCT_RE = re.compile(r"[，、；。：;\u3000]+")
_COMMA_OUTSIDE_NUM_RE = re.compile(r"(?<!\d),(?!\d)")
_SPACE_RE = re.compile(r"\s+")
_PAREN_UNIT_RE = re.compile(r"[（(]\s*([^（）()]+?)\s*[）)]")
_DECLARED_UNIT_RE = re.compile(r"(?:单位|unit)\s*[：:]\s*([^）)\n]+)", re.IGNORECASE)
_CELL_REF_RE = re.compile(r"^\$?([A-Za-z]+)\$?(\d+)$")
_CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_UNIT_LIST_SPLIT_RE = re.compile(r"\s*[、,，]\s*")
_UNIT_OP_SPACE_RE = re.compile(r"(?<=[A-Za-z\u3400-\u4dbf\u4e00-\u9fff%])\s*([/·])\s*(?=[A-Za-z\u3400-\u4dbf\u4e00-\u9fff%])")
_SCI_SUFFIX_RE = re.compile(r"^e[+-]?\d", re.IGNORECASE)
_MINUS_CHARS = frozenset({"-", "\u2212", "\uff0d"})
_RATE_UNIT_END_CHARS = frozenset("米寸尺里元角分块镑刀克斤两吨升斗瓦度焦帕牛伏安欧赫")
_CN_PER_DENOM_RE = re.compile(r"^每[\u3400-\u4dbf\u4e00-\u9fffA-Za-z0-9]")
_CN_TIME_ADV_ACTION_RE = re.compile(
    r"^每(?:秒|分钟|分|小时|时|天|日|周|星期|月|季度|季|年|晚|夜)[\u3400-\u4dbf\u4e00-\u9fff]{2,}"
)

C_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
S_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


@dataclass(frozen=True)
class _FieldPair:
    label_text: str
    value_text: str
    unit_tokens: frozenset[str] = frozenset()
    is_chart: bool = False


def normalize_fact_text(text: str) -> str:
    """Normalize pause punctuation to a single space while protecting internal numeric punctuation."""
    s = _PAUSE_PUNCT_RE.sub(" ", str(text))
    s = _COMMA_OUTSIDE_NUM_RE.sub(" ", s)
    return _SPACE_RE.sub(" ", s).strip()


def _normalize_unit(unit: str) -> str:
    """Canonicalize unit tokens so 'm / s' and 'm/s' are identical."""
    s = normalize_fact_text(unit).casefold()
    return re.sub(r"\s*([/·])\s*", r"\1", s)


def _normalize_match_text(text: str) -> str:
    """Normalize text for token matching: fold numeric commas, Unicode minus, and unit-operator spacing."""
    s = re.sub(r"(?<=\d),(?=\d)", "", normalize_fact_text(text)).casefold()
    s = s.replace("\u2212", "-").replace("\uff0d", "-")
    return _UNIT_OP_SPACE_RE.sub(r"\1", s)


def _numeric_float(raw: Any) -> float | None:
    try:
        s = str(raw).strip().replace(",", "").replace("\u2212", "-").replace("\uff0d", "-")
        return float(s)
    except ValueError:
        return None


def _numeric_equal(a: Any, b: Any) -> bool:
    fa, fb = _numeric_float(a), _numeric_float(b)
    return fa is not None and fb is not None and math.isclose(fa, fb, rel_tol=1e-9, abs_tol=1e-9)


def _value_variants(value: Any, unit: str = "") -> list[str]:
    """Generate canonical string representations; when ``unit`` is set, never append bare numbers."""
    raw = str(value).strip()
    u = _normalize_unit(unit) if unit.strip() else ""
    cands: list[str] = []

    def add(v: str) -> None:
        norm = normalize_fact_text(v)
        if norm and norm not in cands:
            cands.append(norm)
        no_comma = re.sub(r"(?<=\d),(?=\d)", "", norm)
        if no_comma and no_comma not in cands:
            cands.append(no_comma)

    base_forms = [raw]
    f = _numeric_float(raw)
    if f is not None:
        canonical = str(int(f)) if f.is_integer() else f"{f:g}"
        if canonical not in base_forms:
            base_forms.append(canonical)

    for form in base_forms:
        if u:
            add(f"{form}{u}")
            add(f"{form} {u}")
        else:
            add(form)
    return cands


def _token_regex(needle: str, *, unit_boundary: bool = False) -> tuple[re.Pattern[str] | None, str]:
    norm_ndl = _normalize_match_text(needle)
    if not norm_ndl:
        return None, ""
    prefix = r"(?<!\d)(?<!\d\.)" if norm_ndl[0].isdigit() else ""
    last = norm_ndl[-1]
    suffix = r"(?!\d)(?!\.\d)" if last.isdigit() else ""
    if unit_boundary:
        # Block slash/dot/exponent compound-unit extensions (km/h, m/s, 元/人, kW·h, m²)
        suffix += r"(?!/[A-Za-z\u3400-\u4dbf\u4e00-\u9fff%]|·[A-Za-z\u3400-\u4dbf\u4e00-\u9fff]|[²³^])"
        if last.isascii() and last.isalpha():
            suffix += r"(?![A-Za-z])"
        elif _CJK_CHAR_RE.match(last):
            # Allow normal clauses like 7人参加 / 7人入住 / 7米长 while blocking 7人次 / 7万人(for unit='万')
            suffix += r"(?![元人吨米瓦克升次])" if last in "万亿千百" else r"(?!次)"
    return re.compile(prefix + re.escape(norm_ndl) + suffix), norm_ndl


def _find_valid_token(
    norm_hay: str,
    pat: re.Pattern[str],
    norm_ndl: str,
    *,
    unit_boundary: bool = False,
) -> re.Match[str] | None:
    starts_digit = norm_ndl[0].isdigit()
    ends_digit = norm_ndl[-1].isdigit()
    for m in pat.finditer(norm_hay):
        # Reject unsigned positive number matching a unary negative (-7 / −7人), while preserving dates/ranges (2026-01-07, 1882-1997)
        if starts_digit and m.start() > 0 and norm_hay[m.start() - 1] in _MINUS_CHARS:
            if not (m.start() >= 2 and norm_hay[m.start() - 2].isdigit()):
                continue
        # Reject numeric prefix matching scientific notation (e.g. '7' inside '7E-2')
        if ends_digit and _SCI_SUFFIX_RE.match(norm_hay[m.end() :]):
            continue
        # General '每+<denom>' after a declared unit extends the unit (e.g. 7元每升, 7米每秒),
        # except a countable subject followed by '每+<time adverbial>+<action>' (e.g. 7人每小时轮班).
        if unit_boundary:
            rest = norm_hay[m.end() :]
            if _CN_PER_DENOM_RE.match(rest):
                if norm_ndl[-1] in _RATE_UNIT_END_CHARS or not _CN_TIME_ADV_ACTION_RE.match(rest):
                    continue
        return m
    return None


def _token_present(haystack: str, needle: str, *, unit_boundary: bool = False) -> bool:
    """Boundary-aware substring check preventing signed/scientific/compound-unit false matches."""
    pat, norm_ndl = _token_regex(needle, unit_boundary=unit_boundary)
    if pat is None:
        return False
    return _find_valid_token(_normalize_match_text(haystack), pat, norm_ndl, unit_boundary=unit_boundary) is not None


def _strip_first_token(haystack: str, needle: str) -> str | None:
    pat, norm_ndl = _token_regex(needle)
    if pat is None:
        return None
    norm_hay = _normalize_match_text(haystack)
    m = _find_valid_token(norm_hay, pat, norm_ndl)
    return None if m is None else (norm_hay[: m.start()] + " " + norm_hay[m.end() :])


def _extract_unit_tokens(text: str) -> set[str]:
    """Extract declared unit tokens without splitting compound slash units like 'm / s' or 'km/h'."""
    s = str(text or "").strip()
    if not s:
        return set()
    tokens: set[str] = set()

    def add_chunk(raw_chunk: str) -> None:
        cleaned = re.sub(r"^(?:单位|unit)\s*[：:]\s*", "", raw_chunk.strip(), flags=re.IGNORECASE)
        for part in _UNIT_LIST_SPLIT_RE.split(cleaned):
            norm = _normalize_unit(part)
            if norm:
                tokens.add(norm)

    for m in _PAREN_UNIT_RE.finditer(s):
        add_chunk(m.group(1))
    for m in _DECLARED_UNIT_RE.finditer(s):
        add_chunk(m.group(1))
    return tokens


def _table_evidence(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> tuple[list[str], list[_FieldPair]]:
    """Build shared text items and field-separated cell pairs for both spec and OOXML tables."""
    norm_headers = [normalize_fact_text(str(h)) for h in headers]
    texts = [h for h in norm_headers if h]
    pairs: list[_FieldPair] = []
    for raw_row in rows:
        row = [normalize_fact_text(str(c)) for c in raw_row]
        texts.extend(c for c in row if c)
        row_key = row[0] if row else ""
        for col_idx, cell in enumerate(row):
            header = norm_headers[col_idx] if col_idx < len(norm_headers) else ""
            if col_idx == 0:
                others = " ".join(c for i, c in enumerate(row) if i != 0)
                label_text = normalize_fact_text(f"{header} {others}")
            else:
                label_text = normalize_fact_text(f"{row_key} {header}")
            pairs.append(
                _FieldPair(
                    label_text=label_text,
                    value_text=cell,
                    unit_tokens=frozenset(_extract_unit_tokens(header)),
                    is_chart=False,
                )
            )
    return texts, pairs


def _svg_text_items(svg_path: Path) -> list[str]:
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


def _resolve_series_units(own_units_list: Sequence[set[str]], chart_level_units: set[str]) -> list[frozenset[str]]:
    """Keep each series's own unit isolated; only share a single uniform chart-level unit if no series declares one."""
    if not own_units_list:
        return []
    if len(own_units_list) == 1 and not own_units_list[0]:
        return [frozenset(chart_level_units)]
    if all(not u for u in own_units_list) and len(chart_level_units) == 1:
        return [frozenset(chart_level_units) for _ in own_units_list]
    return [frozenset(u) for u in own_units_list]


def _spec_native_slot_evidence(slide_spec: Mapping[str, Any]) -> tuple[list[str], list[_FieldPair]]:
    texts: list[str] = []
    pairs: list[_FieldPair] = []
    slots = slide_spec.get("native_slots") or {}
    for cfg in (slots.get("charts") or {}).values():
        cats = [str(c) for c in cfg.get("categories", [])]
        chart_title = str(cfg.get("title") or "")
        if chart_title:
            texts.append(normalize_fact_text(chart_title))
        series_list = list(cfg.get("series", []))
        own_list: list[set[str]] = []
        for ser in series_list:
            sname = str(ser.get("name", ""))
            u = str(ser.get("unit") or "").strip()
            own = _extract_unit_tokens(sname)
            if u:
                own.add(_normalize_unit(u))
            own_list.append(own)
        resolved_units = _resolve_series_units(own_list, _extract_unit_tokens(chart_title))
        for ser, units in zip(series_list, resolved_units):
            sname = str(ser.get("name", ""))
            if sname:
                texts.append(normalize_fact_text(sname))
            for cat, val in zip(cats, ser.get("values", [])):
                texts.append(normalize_fact_text(cat))
                pairs.append(
                    _FieldPair(
                        label_text=normalize_fact_text(f"{cat} {sname}"),
                        value_text=normalize_fact_text(str(val)),
                        unit_tokens=units,
                        is_chart=True,
                    )
                )
    for cfg in (slots.get("tables") or {}).values():
        t_texts, t_pairs = _table_evidence(cfg.get("headers", []), cfg.get("rows", []))
        texts.extend(t_texts)
        pairs.extend(t_pairs)
    return texts, pairs


def _col_to_index(col: str) -> int:
    idx = 0
    for ch in col.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx


def _index_to_col(idx: int) -> str:
    chars: list[str] = []
    n = idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


def _expand_cell_range(formula: str) -> tuple[str | None, list[str]]:
    raw = str(formula or "").strip()
    if not raw:
        return None, []
    sheet: str | None = None
    ref_part = raw
    if "!" in raw:
        raw_sheet, ref_part = raw.split("!", 1)
        sheet = raw_sheet.strip().strip("'")
    parts = ref_part.split(":")
    m1 = _CELL_REF_RE.match(parts[0].strip())
    if not m1:
        return sheet, []
    c1, r1 = _col_to_index(m1.group(1)), int(m1.group(2))
    if len(parts) == 1:
        return sheet, [f"{_index_to_col(c1)}{r1}"]
    m2 = _CELL_REF_RE.match(parts[1].strip())
    if not m2:
        return sheet, []
    c2, r2 = _col_to_index(m2.group(1)), int(m2.group(2))
    return sheet, [
        f"{_index_to_col(c)}{r}"
        for r in range(min(r1, r2), max(r1, r2) + 1)
        for c in range(min(c1, c2), max(c1, c2) + 1)
    ]


def _internal_rel_map(zf: zipfile.ZipFile, part_path: str) -> dict[str, str]:
    return {
        r["id"]: _resolve_target(part_path, r["target"])
        for r in _parse_rels(zf, part_path)
        if r["target_mode"].lower() != "external" and r["id"] and r["target"]
    }


def _read_xlsx_sheets(xlsx_bytes: bytes) -> tuple[dict[str, dict[str, str]], list[str]]:
    """Parse an embedded .xlsx workbook strictly via xl/workbook.xml + rels (no orphaned sheet1.xml fallback)."""
    sheets: dict[str, dict[str, str]] = {}
    wb_errors: list[str] = []
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes)) as xzf:
        xnames = set(xzf.namelist())
        if "xl/workbook.xml" not in xnames:
            return sheets, ["Workbook missing xl/workbook.xml"]
        shared: list[str] = []
        if "xl/sharedStrings.xml" in xnames:
            sroot = ET.fromstring(xzf.read("xl/sharedStrings.xml"))
            shared = ["".join(t.text or "" for t in si.iter(f"{{{S_NS}}}t")) for si in sroot.findall(f"{{{S_NS}}}si")]

        wb_root = ET.fromstring(xzf.read("xl/workbook.xml"))
        rel_map = _internal_rel_map(xzf, "xl/workbook.xml")
        for sh in wb_root.findall(f".//{{{S_NS}}}sheet"):
            name = sh.get("name") or ""
            rid = sh.get(f"{{{R_NS}}}id") or ""
            if not rid or rid not in rel_map:
                wb_errors.append(f"Workbook sheet {name!r} missing relationship {rid!r}")
                continue
            part = rel_map[rid]
            if part not in xnames:
                wb_errors.append(f"Workbook sheet {name!r} target missing: {part}")
                continue
            ws_root = ET.fromstring(xzf.read(part))
            cells: dict[str, str] = {}
            for cell in ws_root.findall(f".//{{{S_NS}}}c"):
                ref = cell.get("r")
                if not ref:
                    continue
                ctype = cell.get("t", "")
                if ctype == "s":
                    v_el = cell.find(f"{{{S_NS}}}v")
                    val = shared[int(v_el.text)] if (v_el is not None and v_el.text and int(v_el.text) < len(shared)) else ""
                elif ctype == "inlineStr":
                    val = "".join(t.text or "" for t in cell.iter(f"{{{S_NS}}}t"))
                else:
                    v_el = cell.find(f"{{{S_NS}}}v")
                    val = v_el.text or "" if v_el is not None else ""
                cells[ref.upper()] = val
            sheets[name] = cells
    return sheets, wb_errors


def _pptx_slide_parts(zf: zipfile.ZipFile) -> tuple[list[str], list[dict[str, Any]]]:
    """Return ordered slide part paths strictly from ppt/presentation.xml + RT_SLIDE rels with p:sld root."""
    names = set(zf.namelist())
    if "ppt/presentation.xml" not in names:
        return [], [_err(0, "PPTX_INVALID", "Missing ppt/presentation.xml")]
    proot = ET.fromstring(zf.read("ppt/presentation.xml"))
    rel_rows = {
        r["id"]: r
        for r in _parse_rels(zf, "ppt/presentation.xml")
        if r["target_mode"].lower() != "external" and r["id"] and r["target"]
    }
    sld_lst = proot.find(f"{{{P_NS}}}sldIdLst")
    if sld_lst is None:
        return [], []
    parts: list[str] = []
    errors: list[dict[str, Any]] = []
    for pos, sld_id in enumerate(sld_lst.findall(f"{{{P_NS}}}sldId"), 1):
        rid = sld_id.get(f"{{{R_NS}}}id") or ""
        rel = rel_rows.get(rid)
        if not rid or rel is None:
            errors.append(_err(pos, "PPTX_SLIDE_REL_MISSING", f"Presentation slide {pos} missing relationship for r:id={rid!r}"))
            parts.append("")
            continue
        if rel["type"] != RT_SLIDE:
            errors.append(_err(pos, "PPTX_SLIDE_REL_INVALID", f"Presentation slide {pos} relationship {rid!r} has non-slide type {rel['type']!r}"))
            parts.append("")
            continue
        target = _resolve_target("ppt/presentation.xml", rel["target"])
        if target not in names:
            errors.append(_err(pos, "PPTX_SLIDE_PART_MISSING", f"Presentation slide {pos} target missing in archive: {target}"))
            parts.append("")
            continue
        try:
            sroot = ET.fromstring(zf.read(target))
        except ET.ParseError as exc:
            errors.append(_err(pos, "PPTX_SLIDE_PART_INVALID", f"Presentation slide {pos} target {target} is unreadable XML: {exc}"))
            parts.append("")
            continue
        if sroot.tag != f"{{{P_NS}}}sld":
            errors.append(_err(pos, "PPTX_SLIDE_PART_INVALID", f"Presentation slide {pos} target {target} root tag is {sroot.tag}, expected p:sld"))
            parts.append("")
            continue
        parts.append(target)
    return parts, errors


def _parse_chart_cache(parent: ET.Element | None, kind: str, slide_number: int) -> tuple[dict[int, str], list[dict[str, Any]]]:
    """Parse chart cache <c:pt idx='k'> preserving actual indices; reject duplicate/missing/invalid idx."""
    if parent is None:
        return {}, []
    pts_map: dict[int, str] = {}
    errs: list[dict[str, Any]] = []
    pt_count_el = parent.find(f".//{{{C_NS}}}ptCount")
    declared_count: int | None = None
    if pt_count_el is not None:
        raw_cnt = pt_count_el.get("val", "")
        if raw_cnt.isdigit():
            declared_count = int(raw_cnt)
        else:
            errs.append(_err(slide_number, "CHART_CACHE_INDEX_ERROR", f"Invalid {kind} ptCount val={raw_cnt!r}"))

    for pt in parent.findall(f".//{{{C_NS}}}pt"):
        idx_raw = pt.get("idx")
        if idx_raw is None or not idx_raw.isdigit():
            errs.append(_err(slide_number, "CHART_CACHE_INDEX_ERROR", f"Chart {kind} point missing valid integer idx ({idx_raw!r})"))
            continue
        idx = int(idx_raw)
        if idx in pts_map:
            errs.append(_err(slide_number, "CHART_CACHE_INDEX_ERROR", f"Duplicate chart {kind} cache idx={idx}"))
            continue
        v_el = pt.find(f"{{{C_NS}}}v")
        pts_map[idx] = (v_el.text or "") if v_el is not None else ""

    if declared_count is not None and declared_count != len(pts_map):
        errs.append(_err(slide_number, "CHART_CACHE_INDEX_ERROR", f"Chart {kind} ptCount={declared_count} != actual {len(pts_map)}"))
    if pts_map and set(pts_map.keys()) != set(range(len(pts_map))):
        errs.append(_err(slide_number, "CHART_CACHE_INDEX_ERROR", f"Chart {kind} cache indices {sorted(pts_map.keys())} have gap or out-of-range idx"))
    return pts_map, errs


def _chart_ref_formula(parent: ET.Element | None) -> str:
    if parent is None:
        return ""
    f_el = parent.find(f".//{{{C_NS}}}f")
    return (f_el.text or "").strip() if f_el is not None else ""


def _err(slide_number: int, code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"slide_number": slide_number, "code": code, "message": message, **extra}


def _verify_series_workbook(
    sname: str,
    cat_map: Mapping[int, str],
    val_map: Mapping[int, str],
    tx_el: ET.Element | None,
    cat_el: ET.Element | None,
    val_el: ET.Element | None,
    xlsx_sheets: Mapping[str, Mapping[str, str]],
    slide_number: int,
) -> tuple[str, list[dict[str, Any]]]:
    """Cross-check one chart series header, categories, and values strictly by formula sheet & pt idx."""
    errs: list[dict[str, Any]] = []
    xlsx_header = ""

    if tx_el is not None or sname:
        tx_formula = _chart_ref_formula(tx_el)
        tx_sheet, tx_refs = _expand_cell_range(tx_formula)
        if not tx_formula or len(tx_refs) != 1:
            errs.append(_err(slide_number, "CHART_WORKBOOK_MISMATCH", f"Chart header ref {tx_formula!r} must resolve to 1 workbook cell"))
        elif not tx_sheet or tx_sheet not in xlsx_sheets:
            errs.append(_err(slide_number, "CHART_WORKBOOK_MISMATCH", f"Chart header references missing worksheet {tx_sheet!r}"))
        else:
            xlsx_header = normalize_fact_text(xlsx_sheets[tx_sheet].get(tx_refs[0], ""))
            if xlsx_header != sname:
                errs.append(_err(slide_number, "CHART_WORKBOOK_MISMATCH", f"Chart series header {sname!r} != workbook {tx_sheet}!{tx_refs[0]} {xlsx_header!r}"))

    def check_range(el: ET.Element | None, pts_map: Mapping[int, str], kind: str, numeric: bool) -> None:
        formula = _chart_ref_formula(el)
        if not formula:
            if pts_map:
                errs.append(_err(slide_number, "CHART_WORKBOOK_MISMATCH", f"Chart {kind} missing workbook formula reference"))
            return
        sheet, refs = _expand_cell_range(formula)
        if not sheet or sheet not in xlsx_sheets:
            errs.append(_err(slide_number, "CHART_WORKBOOK_MISMATCH", f"Chart {kind} references missing worksheet {sheet!r}"))
            return
        if len(refs) != len(pts_map):
            errs.append(_err(slide_number, "CHART_WORKBOOK_MISMATCH", f"Chart {kind} count {len(pts_map)} != workbook range length {len(refs)}"))
            return
        cells = xlsx_sheets[sheet]
        for idx in sorted(pts_map):
            if idx < 0 or idx >= len(refs):
                errs.append(_err(slide_number, "CHART_CACHE_INDEX_ERROR", f"Chart {kind} idx={idx} out of workbook range length {len(refs)}"))
                continue
            ref = refs[idx]
            cval = pts_map[idx]
            xval = cells.get(ref, "")
            ok = (
                (_numeric_equal(cval, xval) or (bool(xval) and normalize_fact_text(cval) == normalize_fact_text(xval)))
                if numeric
                else (normalize_fact_text(cval) == normalize_fact_text(xval))
            )
            if not ok:
                errs.append(_err(slide_number, "CHART_WORKBOOK_MISMATCH", f"Chart {kind}[{idx}] {cval!r} != workbook {sheet}!{ref} {xval!r}"))

    check_range(cat_el, cat_map, "category", numeric=False)
    check_range(val_el, val_map, "value", numeric=True)
    return xlsx_header, errs


def _verify_chart_part(
    zf: zipfile.ZipFile,
    names: set[str],
    cpart: str,
    slide_number: int,
) -> tuple[list[str], list[_FieldPair], list[dict[str, Any]]]:
    texts: list[str] = []
    pairs: list[_FieldPair] = []
    errors: list[dict[str, Any]] = []
    croot = ET.fromstring(zf.read(cpart))

    chart_title = normalize_fact_text(" ".join(t.text or "" for t in croot.findall(f".//{{{C_NS}}}chart/{{{C_NS}}}title//{{{A_NS}}}t")))
    val_axis_title = normalize_fact_text(" ".join(t.text or "" for t in croot.findall(f".//{{{C_NS}}}valAx/{{{C_NS}}}title//{{{A_NS}}}t")))
    texts.extend(t for t in (chart_title, val_axis_title) if t)

    # Strictly follow <c:externalData r:id="..."/>; never fall back to an arbitrary .xlsx in rels
    ext_el = croot.find(f".//{{{C_NS}}}externalData")
    ext_rid = ext_el.get(f"{{{R_NS}}}id") if ext_el is not None else None
    chart_rels = _internal_rel_map(zf, cpart)
    xlsx_sheets: dict[str, dict[str, str]] | None = None
    if not ext_rid or ext_rid not in chart_rels:
        errors.append(_err(slide_number, "CHART_WORKBOOK_MISSING", f"Chart {cpart} missing c:externalData relationship ({ext_rid or 'none'})"))
    else:
        xlsx_part = chart_rels[ext_rid]
        if xlsx_part not in names:
            errors.append(_err(slide_number, "CHART_WORKBOOK_MISSING", f"Chart {cpart} references missing workbook {xlsx_part}"))
        else:
            try:
                xlsx_sheets, wb_errs = _read_xlsx_sheets(zf.read(xlsx_part))
                for msg in wb_errs:
                    errors.append(_err(slide_number, "CHART_WORKBOOK_INVALID", f"{xlsx_part}: {msg}"))
            except (zipfile.BadZipFile, ET.ParseError) as exc:
                errors.append(_err(slide_number, "CHART_WORKBOOK_INVALID", f"Chart workbook {xlsx_part} unreadable: {exc}"))

    dlbl_fmt_el = croot.find(f".//{{{C_NS}}}dLbls/{{{C_NS}}}numFmt")
    dlbl_fmt = (dlbl_fmt_el.get("formatCode") or "") if dlbl_fmt_el is not None else ""

    raw_series: list[tuple[str, dict[int, str], dict[int, str], set[str], bool]] = []
    for ser_idx, ser in enumerate(croot.iter(f"{{{C_NS}}}ser")):
        tx_el, cat_el, val_el = ser.find(f"{{{C_NS}}}tx"), ser.find(f"{{{C_NS}}}cat"), ser.find(f"{{{C_NS}}}val")
        sname = normalize_fact_text(" ".join(t.text or "" for t in ser.findall(f".//{{{C_NS}}}tx//{{{C_NS}}}v")))
        cat_map, cat_errs = _parse_chart_cache(cat_el, "category", slide_number)
        val_map, val_errs = _parse_chart_cache(val_el, "value", slide_number)
        errors.extend(cat_errs)
        errors.extend(val_errs)

        aligned = not cat_errs and not val_errs
        if len(cat_map) != len(val_map):
            errors.append(_err(slide_number, "CHART_SERIES_LENGTH_MISMATCH", f"Chart {cpart} series[{ser_idx}] has {len(cat_map)} categories != {len(val_map)} values"))
            aligned = False
        elif set(cat_map.keys()) != set(val_map.keys()):
            errors.append(_err(slide_number, "CHART_CACHE_INDEX_ERROR", f"Chart {cpart} series[{ser_idx}] category indices {sorted(cat_map)} != value indices {sorted(val_map)}"))
            aligned = False

        fmt_el = val_el.find(f".//{{{C_NS}}}formatCode") if val_el is not None else None
        fmt_code = ((fmt_el.text or "") if fmt_el is not None else "") + " " + dlbl_fmt
        xlsx_header = ""
        if xlsx_sheets is not None:
            xlsx_header, wb_ser_errs = _verify_series_workbook(sname, cat_map, val_map, tx_el, cat_el, val_el, xlsx_sheets, slide_number)
            errors.extend(wb_ser_errs)

        own_units = _extract_unit_tokens(sname) | _extract_unit_tokens(xlsx_header)
        if "%" in fmt_code:
            own_units.add("%")
        raw_series.append((sname, cat_map, val_map, own_units, aligned))

    chart_level_units = _extract_unit_tokens(val_axis_title) | _extract_unit_tokens(chart_title)
    for (sname, cat_map, val_map, _, aligned), units in zip(raw_series, _resolve_series_units([item[3] for item in raw_series], chart_level_units)):
        if sname:
            texts.append(sname)
        texts.extend(c for idx in sorted(cat_map) if (c := normalize_fact_text(cat_map[idx])))
        if aligned:
            for idx in sorted(cat_map):
                pairs.append(_FieldPair(normalize_fact_text(f"{cat_map[idx]} {sname}"), normalize_fact_text(val_map[idx]), units, is_chart=True))

    return texts, pairs, errors


def _pptx_slide_evidence(
    zf: zipfile.ZipFile,
    slide_xml_name: str,
    slide_number: int,
) -> tuple[list[str], list[_FieldPair], list[dict[str, Any]]]:
    """Extract evidence strictly from a built PPTX slide: textboxes, tables, charts, and embedded .xlsx."""
    names = set(zf.namelist())
    text_items: list[str] = []
    field_pairs: list[_FieldPair] = []
    errors: list[dict[str, Any]] = []
    if slide_xml_name not in names:
        return text_items, field_pairs, errors

    sroot = ET.fromstring(zf.read(slide_xml_name))

    # 1. Regular text boxes (<p:sp>) and grouped text cards (<p:grpSp>)
    for sp in sroot.iter(f"{{{P_NS}}}sp"):
        tx_body = sp.find(f"{{{P_NS}}}txBody")
        if tx_body is None:
            continue
        paras = [
            normalize_fact_text("".join(t.text or "" for t in p.iter(f"{{{A_NS}}}t")))
            for p in tx_body.findall(f"{{{A_NS}}}p")
        ]
        paras = [p for p in paras if p]
        if paras:
            text_items.append(" ".join(paras))

    for grp in sroot.iter(f"{{{P_NS}}}grpSp"):
        grp_texts = [
            t
            for sp in grp.iter(f"{{{P_NS}}}sp")
            if (tx := sp.find(f"{{{P_NS}}}txBody")) is not None
            and (t := normalize_fact_text("".join(el.text or "" for el in tx.iter(f"{{{A_NS}}}t"))))
        ]
        if len(grp_texts) >= 2:
            text_items.append(" ".join(grp_texts))

    # 2. Native tables (<a:tbl>) — reuse shared table field assembly
    for tbl in sroot.iter(f"{{{A_NS}}}tbl"):
        rows_data = [
            [
                normalize_fact_text(" ".join("".join(t.text or "" for t in tc.iter(f"{{{A_NS}}}t")).split()))
                for tc in tr.findall(f"{{{A_NS}}}tc")
            ]
            for tr in tbl.findall(f"{{{A_NS}}}tr")
        ]
        if rows_data:
            t_texts, t_pairs = _table_evidence(rows_data[0], rows_data[1:])
            text_items.extend(t_texts)
            field_pairs.extend(t_pairs)

    # 3. Native charts strictly via in-slide <c:chart r:id="..."/> references (orphaned rels ignored)
    chart_refs = sroot.findall(f".//{{{C_NS}}}chart")
    if chart_refs:
        slide_rels = _internal_rel_map(zf, slide_xml_name)
        for chart_el in chart_refs:
            rid = chart_el.get(f"{{{R_NS}}}id") or ""
            if not rid or rid not in slide_rels:
                errors.append(
                    {
                        "slide_number": slide_number,
                        "code": "CHART_REL_MISSING",
                        "message": f"Slide {slide_number} <c:chart> missing relationship for r:id={rid!r}",
                    }
                )
                continue
            cpart = slide_rels[rid]
            if cpart not in names:
                errors.append(
                    {
                        "slide_number": slide_number,
                        "code": "CHART_PART_MISSING",
                        "message": f"Referenced chart part missing from PPTX: {cpart}",
                    }
                )
                continue
            c_texts, c_pairs, c_errs = _verify_chart_part(zf, names, cpart, slide_number)
            text_items.extend(c_texts)
            field_pairs.extend(c_pairs)
            errors.extend(c_errs)

    return text_items, field_pairs, errors


def _field_pair_matches_value(pair: _FieldPair, value: Any, unit: str) -> bool:
    u = _normalize_unit(unit) if unit.strip() else ""
    if pair.is_chart:
        # Chart data points are exact numeric values; never use substring matching before numeric equality.
        val_num = _numeric_float(value)
        pair_num = _numeric_float(pair.value_text)
        if val_num is not None or pair_num is not None:
            if not _numeric_equal(pair.value_text, value):
                return False
        elif _normalize_match_text(pair.value_text) != _normalize_match_text(str(value)):
            return False
        return (not u) or (u in pair.unit_tokens)

    strict_end = bool(u)
    variants = _value_variants(value, u)
    if any(_token_present(pair.value_text, v, unit_boundary=strict_end) for v in variants):
        return True
    if u and u in pair.unit_tokens:
        return any(_token_present(pair.value_text, v) for v in _value_variants(value, ""))
    return False


def _evaluate_slide_facts(
    facts: Sequence[Mapping[str, Any]],
    *,
    text_items: Sequence[str],
    field_pairs: Sequence[_FieldPair],
) -> dict[str, Any]:
    all_text = " ".join(text_items)
    errors: list[dict[str, Any]] = []
    checked: list[dict[str, Any]] = []

    for fact in facts:
        label = str(fact.get("label") or "").strip()
        value = fact["value"]
        unit = str(fact.get("unit") or "").strip()
        strict_end = bool(unit)
        variants = _value_variants(value, unit)

        if label:
            paired = any(
                _token_present(pair.label_text, label) and _field_pair_matches_value(pair, value, unit)
                for pair in field_pairs
            )
            if not paired:
                for item in text_items:
                    rest = _strip_first_token(item, label)
                    if rest is not None and any(_token_present(rest, v, unit_boundary=strict_end) for v in variants):
                        paired = True
                        break
            if not paired:
                errors.append(
                    {
                        "code": "FACT_PAIR_MISMATCH",
                        "label": label,
                        "value": str(value),
                        "unit": unit,
                        "message": f"Label-value pair ({label!r} -> {value}{unit}) not matched by field in any card, chart datum, or table row",
                    }
                )
            else:
                checked.append({"label": label, "value": str(value), "unit": unit, "matched": True})
        else:
            found = any(_token_present(all_text, v, unit_boundary=strict_end) for v in variants) or any(
                _field_pair_matches_value(pair, value, unit) for pair in field_pairs
            )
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


def check_slide_facts(
    facts: Sequence[Mapping[str, Any]],
    *,
    svg_path: Path | None = None,
    slide_spec: Mapping[str, Any] | None = None,
    pptx_path: Path | None = None,
    slide_index: int | None = None,
) -> dict[str, Any]:
    """Verify every declared fact against either built PPTX evidence or input SVG/spec evidence."""
    text_items: list[str] = []
    field_pairs: list[_FieldPair] = []
    structural_errors: list[dict[str, Any]] = []

    if pptx_path is not None:
        resolved = Path(pptx_path).expanduser().resolve()
        if not resolved.is_file():
            return {"ok": False, "checked": [], "errors": [{"code": "PPTX_MISSING", "message": f"PPTX file not found: {resolved}"}]}
        with zipfile.ZipFile(resolved) as zf:
            slide_parts, pres_errors = _pptx_slide_parts(zf)
            structural_errors.extend(pres_errors)
            idx = slide_index or 1
            if idx < 1 or idx > len(slide_parts):
                return {
                    "ok": False,
                    "checked": [],
                    "errors": structural_errors + [{"code": "PPTX_SLIDE_MISSING", "message": f"Slide {idx} missing from PPTX (total {len(slide_parts)} slide(s))"}],
                }
            if slide_parts[idx - 1]:
                text_items, field_pairs, slide_errs = _pptx_slide_evidence(zf, slide_parts[idx - 1], idx)
                structural_errors.extend(slide_errs)
    else:
        if svg_path is not None:
            text_items.extend(_svg_text_items(svg_path))
        if slide_spec is not None:
            spec_texts, spec_pairs = _spec_native_slot_evidence(slide_spec)
            text_items.extend(spec_texts)
            field_pairs.extend(spec_pairs)

    res = _evaluate_slide_facts(facts, text_items=text_items, field_pairs=field_pairs)
    if structural_errors:
        res["errors"] = structural_errors + res["errors"]
        res["ok"] = False
    return res


def check_deck_facts(deck_dir: str | Path, *, pptx_path: str | Path | None = None) -> dict[str, Any]:
    """Check all declared slide facts across a deck workspace.

    - When ``pptx_path`` is provided, evidence is read STRICTLY from that PPTX artifact.
    - When ``pptx_path`` is omitted, checks input SVG + spec.json native_slots.
    """
    deck = Path(deck_dir).expanduser().resolve()
    spec_path = deck / "spec.json" if (deck / "spec.json").is_file() else deck / "03_spec.json"
    spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    slides = sorted(spec.get("slides", []), key=lambda s: int(s["slide_number"]))
    all_errors: list[dict[str, Any]] = []
    total_checked = 0

    if pptx_path is not None:
        resolved_pptx = Path(pptx_path).expanduser().resolve()
        if not resolved_pptx.is_file():
            return {
                "ok": False,
                "mode": "pptx",
                "checked_count": 0,
                "errors": [{"slide_number": 0, "code": "PPTX_MISSING", "message": f"PPTX file not found: {resolved_pptx}"}],
            }
        try:
            zf = zipfile.ZipFile(resolved_pptx)
        except zipfile.BadZipFile as exc:
            return {
                "ok": False,
                "mode": "pptx",
                "checked_count": 0,
                "errors": [{"slide_number": 0, "code": "PPTX_INVALID", "message": f"Invalid PPTX archive {resolved_pptx}: {exc}"}],
            }
        with zf:
            slide_parts, pres_errors = _pptx_slide_parts(zf)
            all_errors.extend(pres_errors)
            if len(slide_parts) != len(slides):
                all_errors.append(
                    {
                        "slide_number": 0,
                        "code": "PPTX_SLIDE_COUNT_MISMATCH",
                        "message": f"PPTX has {len(slide_parts)} slide(s), spec.json declares {len(slides)}",
                    }
                )
            for idx, entry in enumerate(slides, 1):
                snum = entry["slide_number"]
                facts = entry.get("facts") or []
                if idx > len(slide_parts):
                    if facts:
                        all_errors.append(
                            {
                                "slide_number": snum,
                                "code": "PPTX_SLIDE_MISSING",
                                "message": f"Slide {snum} missing from PPTX ({len(facts)} fact(s) unchecked)",
                            }
                        )
                    continue
                if not slide_parts[idx - 1]:
                    continue
                text_items, field_pairs, struct_errs = _pptx_slide_evidence(zf, slide_parts[idx - 1], snum)
                all_errors.extend(struct_errs)
                if not facts:
                    continue
                res = _evaluate_slide_facts(facts, text_items=text_items, field_pairs=field_pairs)
                total_checked += len(res["checked"])
                for err in res["errors"]:
                    all_errors.append({"slide_number": snum, **err})

        return {"ok": len(all_errors) == 0, "mode": "pptx", "checked_count": total_checked, "errors": all_errors}

    slides_dir = deck / "slides" if (deck / "slides").is_dir() else deck / "04_slides"
    for entry in slides:
        facts = entry.get("facts") or []
        if not facts:
            continue
        svg_path = (slides_dir / entry["output_svg"]) if entry.get("output_svg") else None
        res = check_slide_facts(facts, svg_path=svg_path, slide_spec=entry)
        total_checked += len(res["checked"])
        for err in res["errors"]:
            all_errors.append({"slide_number": entry["slide_number"], **err})

    return {"ok": len(all_errors) == 0, "mode": "input", "checked_count": total_checked, "errors": all_errors}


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
        print(f"[{status}] mode={res.get('mode', 'input')} checked={res['checked_count']} errors={len(res['errors'])}")
        for e in res["errors"]:
            print(f"  ERROR slide {e['slide_number']} [{e['code']}]: {e['message']}", file=sys.stderr)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
