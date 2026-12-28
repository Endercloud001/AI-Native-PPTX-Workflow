"""Read-only Gate 1 comparison of ingested sources, anchor sheet and outline."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from collections import Counter, defaultdict
from unicodedata import normalize


_NUMBER = re.compile(
    r"(?<![A-Za-z_\d.])[+−-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[ \t]*[%‰])?"
)


def _numbers(line: str) -> list[str]:
    """Keep sign, precision and percentage distinct. Ignore citation/claim IDs."""
    text = re.sub(r"https?://[^\s)>]+", "", normalize("NFKC", line))
    return ["".join(token.split()).replace(",", "").replace("−", "-")
            for token in _NUMBER.findall(text)]


def _has_id(line: str, identifier: str) -> bool:
    return bool(re.search(rf"(?<![\w.-]){re.escape(identifier)}(?![\w.-])", line, re.ASCII))


def _occurrences(body, locator):
    """Return the physical rows of an unambiguous, literal excerpt."""
    index = body.find(locator)
    if not locator.strip() or index < 0 or body.find(locator, index + 1) != -1:
        return {}
    # Quoting "50%" inside "150%" or "-50%" would reverse the evidence.
    for edge in (index, index + len(locator)):
        left = normalize("NFKC", body[body.rfind("\n", 0, edge) + 1:edge])
        right = normalize("NFKC", body[edge:].partition("\n")[0])
        if any(m.start() < len(left) < m.end() for m in _NUMBER.finditer(left + right)):
            return {}
    start = body.count("\n", 0, index) + 1
    return {n: Counter(_numbers(part)) for n, part in enumerate(locator.splitlines(), start)}


_HEADERS = {
    "id": {"id", "claim id", "claim_id", "编号", "事实编号", "事实id"},
    "fact": {"fact", "finding", "statement", "exact value or finding", "事实", "事实陈述",
             "结论", "发现", "数值", "unit, scope, period, qualifications", "unit", "scope",
             "period", "qualifications", "limitations", "version", "单位", "时间", "版本",
             "范围", "限定", "限制", "限制条件", "限定条件", "单位、范围、时间、限定条件"},
    "source": {"source", "source id", "source_id", "source and locator", "来源",
               "来源id", "来源与定位", "来源及定位"},
    "locator": {"locator", "位置", "定位", "章节", "原文位置", "页码", "intended section",
                "目标章节", "使用章节", "拟用章节"},
}


def _anchor_rows(anchor, ids, errors):
    """Keep legacy rows positional. A Markdown separator scopes a header to one table."""
    records = {}
    def split(line):
        # Historical sources quote entire table rows inside Chinese quotation marks.
        raw = line.strip().removeprefix("|").removesuffix("|")
        raw = re.sub(r"“[^”\n]*”", lambda m: m[0].replace("|", r"\|"), raw)
        return [part.strip().replace(r"\|", "|") for part in re.split(r"(?<!\\)\|", raw)]

    rows = [split(line) for line in anchor.splitlines()]
    header = None
    for i, cells in enumerate(rows):
        if len(cells) < 2:
            header = None
            continue
        if i+1 < len(rows) and all(re.fullmatch(r":?-+:?", v) for v in rows[i+1]):
            header = [next((k for k, names in _HEADERS.items()
                            if v.strip("* ").casefold() in names), None) for v in cells]
            if "id" not in header and not any(v in ids for row in rows[i+2:i+3] for v in row):
                header = None  # Other tables, e.g. visual research terminology.
                continue
            for j, label in enumerate(header):
                if not label:
                    errors.append(f"ANCHOR: row {i+1} column {j+1} unknown header {cells[j]!r}")
            if (header.count("id") != 1 or header.count("source") != 1 or "fact" not in header
                    or len(rows[i+1]) != len(header)):
                errors.append(f"ANCHOR: row {i+1} needs ID, fact and source columns")
                header = None
            continue
        if all(re.fullmatch(r":?-+:?", v) for v in cells):
            continue
        if header:
            if len(cells) != len(header):
                errors.append(f"ANCHOR: row {i+1} expected {len(header)} columns")
                continue
            cells = [cells[header.index("id")], *[v for k,v in zip(header,cells) if k=="fact"],
                     cells[header.index("source")]]
        cid = cells[0].strip("* ")
        if cid not in ids and not re.fullmatch(r"K\d+[\w-]*", cid):
            continue
        if cid not in ids or cid in records:
            errors.append(f"ANCHOR: unassigned or duplicate fact row {i+1}: {cells!r}")
        records[cid] = (cells, bool(header))
    return records


def _check_claims(outline, bodies, anchor, errors):
    retained = defaultdict(Counter)
    ids = {c["claim_id"] for s in outline["slides"] for c in s.get("required_claims", [])}
    records = _anchor_rows(anchor, ids, errors)
    for slide in outline["slides"]:
        for claim in slide.get("required_claims", []):
            ref, cid = claim["source_id"], claim["claim_id"]
            name = f"slide {slide['slide_number']} claim {cid} [{ref}]"
            if ref not in slide["source_refs"]:
                errors.append(f"CLAIM_SOURCE: {name} missing from this page's source_refs")
                continue
            locator = claim["locator"]
            found = _occurrences(bodies[ref], locator)
            if not found:
                errors.append(f"SOURCE_LOCATOR: {name} missing or ambiguous excerpt: {locator!r}")
                continue
            wanted = Counter(n for value in claim["numbers"] for n in _numbers(value))
            original = Counter(_numbers(locator))
            missing = wanted - original
            if missing:
                errors.append(f"CLAIM_NUMBER: {name} absent from excerpt: {list(missing)}")
                continue
            unsupported = Counter(_numbers(claim["statement"])) - original
            if unsupported:
                errors.append(f"CLAIM_NUMBER: {name} statement adds {list(unsupported)}")
            cells, named = records.get(cid, ([], False))
            if named:
                source_col = -1 if _has_id(cells[-1], ref) else None
            else:
                source_col = next((i for i, cell in enumerate(cells) if _has_id(cell, ref)), None)
            fact = " | ".join(cells[1:source_col])
            actual = Counter(_numbers(fact))
            matches = wanted <= actual if wanted else locator in fact or claim["statement"] in fact
            if source_col is None or not matches or actual - original:
                errors.append(f"ANCHOR_MISMATCH: {name} missing or different in KEY_FACTS_ANCHOR.md: "
                              f"{fact!r}, expected {list(wanted.elements())}")
                continue
            for line, values in found.items():
                retained[ref, line] += values & wanted
                wanted -= values
    return retained


def _table_rows(lines):
    """Identify Markdown body rows, including qualitative rows and optional outer pipes."""
    in_table = False
    for n, raw in enumerate(lines, 1):
        cells = raw.strip().strip("|").split("|")
        if len(cells) < 2:
            in_table = False
        elif all(re.fullmatch(r"\s*:?-+:?\s*", cell) for cell in cells):
            in_table = True
        elif in_table and any(cell.strip() for cell in cells):
            yield n


def _compare(outline, bodies, anchor, report):
    errors = report["errors"]
    retained = _check_claims(outline, bodies, anchor, errors)
    decisions = {}
    for choice in outline.get("source_decisions", []):
        ref, locator, reason = choice["source_id"], choice["locator"], choice["reason"].strip()
        found = _occurrences(bodies.get(ref, ""), locator)
        if not reason or not found:
            errors.append(f"SOURCE_DECISION: {ref} needs a unique excerpt and reason: {locator!r}")
            continue
        for line, values in found.items():
            decisions[ref, line] = (values, reason)

    for ref, body in bodies.items():
        lines = body.splitlines()
        table_rows = set(_table_rows(lines))
        for line, raw in enumerate(lines, 1):
            row = raw.strip()
            if re.fullmatch(r"## Page \d+", row):
                continue
            numbers = _numbers(row)
            key = ref, line
            missing = Counter(numbers) - retained.get(key, Counter())
            if not missing and (line not in table_rows or key in retained):
                continue
            selected, reason = decisions.get(key, (Counter(), ""))
            if not reason or missing - selected:
                reason = ""
                values = f" for {list(missing.elements())}" if missing else ""
                errors.append(f"SOURCE_DECISION: {ref} row {line} {row!r} needs a reason{values}")
            report["differences"].append({
                "code": "TABLE_ROW" if line in table_rows else "SOURCE_NUMBER",
                "source_id": ref, "locator": row, "line": line, "source_numbers": numbers,
                "missing_numbers": list(missing.elements()), "reason": reason,
            })


def _read(folder: Path, name: str) -> bytes:
    path = (folder / name).resolve()
    if path.parent != folder or path.name != name:
        raise ValueError(f"Invalid source path: {name!r}")
    return path.read_bytes()


def _source_index(folder):
    manifest = json.loads(_read(folder, "manifest.json").decode("utf-8-sig"))
    files = {}
    for row in manifest["sources"]:
        ref = row["id"]
        if not re.fullmatch(r"S[0-9]{2,}", ref) or ref in files:
            raise ValueError(f"manifest.json: invalid or duplicate ID {ref!r}")
        files[ref] = row.get("filename")
    return files


def _source_body(data, ref):
    text = data.decode("utf-8-sig").replace("\r\n", "\n")
    header = re.match(r"\A---\n(.*?)\n---\n", text, re.S)
    if header:
        if not re.search(rf"^source_id: {ref}$", header[1], re.M):
            raise ValueError(f"{ref} Markdown frontmatter has a different source_id")
        text = text[header.end():]
    return text


def audit_sources(deck: Path, outline: dict) -> dict:
    """Bind each cited ID to the actual Markdown bytes before approval."""
    report = {"sources": {}, "anchor_sha256": None, "differences": [], "errors": []}
    refs = {ref for slide in outline["slides"] for ref in slide["source_refs"]}
    if not refs:
        return report
    try:
        root = deck.resolve()
        folder = (root / "01_sources").resolve()
        if folder.parent != root or folder.name != "01_sources":
            raise ValueError("Invalid 01_sources directory")
        files = _source_index(folder)
        anchor = _read(folder, "KEY_FACTS_ANCHOR.md")
        report["anchor_sha256"] = hashlib.sha256(anchor).hexdigest()
        bodies = {}
        for ref in sorted(refs):
            filename = files.get(ref)
            if not isinstance(filename, str) or not re.fullmatch(rf"{ref}_[^/\\:]+\.md", filename):
                raise ValueError(f"manifest.json: missing or invalid file for {ref}: {filename!r}")
            data = _read(folder, filename)
            report["sources"][ref] = hashlib.sha256(data).hexdigest()
            bodies[ref] = _source_body(data, ref)
        _compare(outline, bodies, anchor.decode("utf-8-sig"), report)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        report["errors"].append(f"SOURCE_INPUT: {exc}")
    return report
