"""Audit visible native text against the corresponding SVG, in presentation order."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict, deque
from itertools import groupby
from pathlib import Path
from typing import Any, Sequence
from xml.etree import ElementTree as ET

from pptx import Presentation
from pptx.oxml.ns import qn


MIN_PT = {"title": 18, "source": 9, "page_number": 9}
EMU_PER_POINT = 12700


def _svg_text(root: ET.Element):
    """Walk text and tspan tails in reading order, inheriting group annotations."""
    spans = []

    def visit(node, role="body", block="", in_text=False, svg_id=None):
        tag = node.tag.rsplit("}", 1)[-1]
        if tag in {"defs", "title", "desc", "metadata", "style"}:
            return
        role = node.get("data-text-role", role).strip().lower().replace("-", "_")
        block = node.get("data-block-id", block).strip()
        if tag == "text":
            in_text = True
            svg_id = node.get("id")
            block = block or svg_id or f"text-{len(spans) + 1}"

        def add(value):
            if in_text and value and value.strip():
                spans.append({
                    "role": role, "block_id": block, "svg_id": svg_id, "text": value.strip(),
                })

        add(node.text)
        for child in node:
            visit(child, role, block, in_text, svg_id)
            add(child.tail)

    visit(root)
    return spans


def iter_native_runs(slide_element):
    """Yield nonblank runs, including grouped text, fields and table cells."""
    for shape in slide_element.iter(qn("p:sp"), qn("p:graphicFrame")):
        identity = shape.find(f"*/{qn('p:cNvPr')}")
        index = 0
        for paragraph in shape.iter(qn("a:p")):
            defaults = paragraph.find(f"{qn('a:pPr')}/{qn('a:defRPr')}")
            for run in paragraph.iterchildren(qn("a:r"), qn("a:fld")):
                index += 1
                text = run.findtext(qn("a:t"), "").strip()
                if not text:
                    continue
                props = dict(defaults.attrib) if defaults is not None else {}
                explicit = run.find(qn("a:rPr"))
                if explicit is not None:
                    props.update(explicit.attrib)
                yield {
                    "shape_id": int(identity.get("id")),
                    "shape_name": identity.get("name"),
                    "run_index": index,
                    "text": text,
                    "font_pt": int(props["sz"]) / 100 if "sz" in props else None,
                    "bold": props.get("b") in ("1", "true"),
                }


def _match(source, native, number, review):
    """Only pair equal visible text. Losing one object must not shift later roles."""
    names = {s["svg_id"] for s in source if s["svg_id"]} & {r["shape_name"] for r in native}

    def key(name, text):
        if name and name not in names:
            # The converter names positioned continuations <id>-line-2, etc.
            base, _, suffix = name.rpartition("-line-")
            if suffix.isdigit() and base in names:
                name = base
        return name if name in names else None, text

    available = defaultdict(deque)
    for span in source:
        available[key(span["svg_id"], span["text"])].append(span)

    # A font or weight change can split one SVG span across several runs.
    # Only join within one object and when its complete text is a source span.
    units = []
    for _, group in groupby(native, key=lambda run: run["shape_id"]):
        runs = list(group)
        whole = key(runs[0]["shape_name"], "".join(r["text"] for r in runs))
        if len(runs) > 1 and whole in available:
            units.append((whole, runs))
        else:
            units.extend((key(r["shape_name"], r["text"]), [r]) for r in runs)
    counts = Counter(lookup for lookup, _ in units)
    ambiguous = {
        lookup for lookup, spans in available.items()
        if len({(s["role"], s["block_id"]) for s in spans}) > 1
    }
    for lookup, runs in units:
        candidates = available[lookup]
        if lookup not in ambiguous and candidates and len(candidates) == counts[lookup]:
            svg = candidates.popleft()
            counts[lookup] -= 1
            for run in runs:
                yield svg, run
        else:
            blocks = sorted({s["block_id"] for s in candidates})
            for run in runs:
                svg = {"role": "body", "block_id": "/".join(blocks) or f"shape-{run['shape_id']}"}
                review.append({
                    **svg, **run, "slide_number": number, "reason": "unmatched_native_text",
                })
                yield svg, run
    for remaining in available.values():
        for span in remaining:
            review.append({**span, "slide_number": number, "reason": "unmatched_svg_text"})


def audit_native_text(
    pptx_path: Path, pages: Sequence[tuple[int, Path]]
) -> dict[str, Any]:
    """Read the finished package and pair its slides with original page numbers."""
    try:
        presentation = Presentation(str(pptx_path))
        slides = list(presentation.slides)
    except Exception as exc:
        raise ValueError(f"Cannot read native package {pptx_path}: {exc}") from exc
    if not presentation.slide_width or presentation.slide_width < 0:
        raise ValueError(f"Invalid slide width in {pptx_path}")
    if len(slides) != len(pages):
        raise ValueError(f"Slide count mismatch: expected {len(pages)}, found {len(slides)}")
    width_pt = presentation.slide_width / EMU_PER_POINT
    runs, errors, review = [], [], []
    for (number, path), slide in zip(pages, slides):
        try:
            source = _svg_text(ET.parse(path).getroot())
        except ET.ParseError as exc:
            raise ValueError(f"Invalid source SVG {path}: {exc}") from exc
        for svg, native in _match(source, list(iter_native_runs(slide.element)), number, review):
            minimum = MIN_PT.get(svg["role"], 12)
            size = native["font_pt"]
            relative = size / width_pt if size is not None else None
            record = {
                **svg, **native, "slide_number": number,
                "min_pt": minimum,
                "relative_height": relative,
                "projected_px_at_1920": round(relative * 1920, 6) if relative is not None else None,
            }
            runs.append(record)
            if size is None:
                review.append({**record, "reason": "unknown_native_size"})
            elif size < minimum:
                errors.append(
                    f"[FM-01] slide {number} block {svg['block_id']} "
                    f"shape {native['shape_id']} run {native['run_index']} "
                    f"{svg['role']} {native['text']!r}: {native['font_pt']:g} pt < {minimum} pt"
                )
    return {"runs": runs, "manual_review": review, "errors": errors}


def _audit_project(args):
    # Import only in CLI mode. The build command itself imports audit_native_text.
    if not __package__:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts import validate
    from scripts.build_pptx import parse_slide_selection

    deck = args.deck_dir.resolve()

    def inside(path):
        path = path.resolve()
        if not path.is_relative_to(deck):
            raise ValueError(f"Path outside target deck: {path}")
        return path

    spec_path = inside(deck / "03_spec.json")
    for issue in validate.validate_spec(spec_path):
        if issue.code != "LEGACY_READ_ONLY":
            raise ValueError(f"{issue.file} {issue.path} [{issue.code}] {issue.message}")
    spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    paths = {s["slide_number"]: deck / "04_slides" / s["output_svg"] for s in spec["slides"]}
    if args.pilot:
        numbers, filename = sorted(set(spec["pilot_slides"])), "pilot.pptx"
    elif args.slides is not None:
        numbers, filename = parse_slide_selection(args.slides), "preview.pptx"
    else:
        numbers, filename = sorted(paths), "deck.pptx"
    if missing := set(numbers).difference(paths):
        raise ValueError(f"Unknown slide numbers: {sorted(missing)}")
    package = inside(args.pptx or deck / "06_output" / filename)
    pages = [(n, inside(paths[n])) for n in numbers]
    # Builds already run the SVG gate. Standalone diagnostics must also retain
    # the source minimum when the converter rounds a sub-12 px font up to 9 pt.
    source_errors = []
    for number, path in pages:
        for issue in validate.validate_svg(path):
            if issue.code in {"DOCTYPE", "XML_PARSE", "SVG_ROOT"}:
                raise ValueError(f"{path} [{issue.code}] {issue.message}")
            if issue.code == "FM-01":
                source_errors.append(f"[FM-01] slide {number} {issue.path} {issue.message}")
    report = audit_native_text(package, pages)
    report["errors"].extend(source_errors)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("deck_dir", type=Path)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--pilot", action="store_true")
    selection.add_argument("--slides", help="Original page numbers, e.g. 1,7-9")
    parser.add_argument("--pptx", type=Path, help="Custom package inside the project")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = _audit_project(args)
    except (OSError, ValueError) as exc:
        if args.json:
            print(json.dumps({"errors": [str(exc)]}, ensure_ascii=False))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=None if args.json else 2))
    return int(bool(report["errors"]))


if __name__ == "__main__":
    sys.exit(main())
