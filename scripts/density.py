"""Read-only FM-06 review signals for authored SVGs and native slide packages."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from zipfile import BadZipFile

from lxml import etree
from pptx import Presentation
from pptx.exc import PythonPptxError
from pptx.oxml.ns import qn


_UNPAINTED = {
    "defs", "clipPath", "mask", "marker", "symbol", "pattern", "style", "title",
    "desc", "metadata", "linearGradient", "radialGradient", "filter",
}
_NUMBER = re.compile(r"\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)")
_OBJECT_LIMIT = 28
_LIVE_TALK_MINIMUMS = {"text_objects": _OBJECT_LIMIT + 1, "non_whitespace_chars": 550,
                       "small_runs": 25}


def _tag(node) -> str:
    return etree.QName(node).localname if isinstance(node.tag, str) else ""


def _line_count(node) -> int:
    name = _tag(node)
    if not name or name in _UNPAINTED:
        return 0
    if name != "text":
        return sum(_line_count(child) for child in node)

    # Match the exporter's line starts. Inline emphasis and its tail stay
    # on this line. An indented <text> wrapping only tspans adds no line.
    lines = 0
    occupied = bool((node.text or "").strip())
    for child in node:
        if _tag(child) in {"tspan", "a", "textPath"}:
            dy = _NUMBER.match(child.get("dy", ""))
            if "x" in child.attrib or "y" in child.attrib or (dy and float(dy[1])):
                lines += occupied
                occupied = False
            occupied |= any(part.strip() for part in child.itertext())
        occupied |= bool((child.tail or "").strip())
    return lines + occupied


def svg_density(root) -> dict:
    """Count nonempty positioned lines before DrawingML conversion."""
    lines = _line_count(root)
    warnings = []
    if lines > _OBJECT_LIMIT:
        warnings.append(f"Dense slide: {lines} positioned text lines (> {_OBJECT_LIMIT}). "
                        "Review readability on the rendered page.")
    return {"positioned_lines": lines, "warnings": warnings}


def _run_size(run) -> int | None:
    """Use explicit and local inherited sizes. Unresolved theme sizes stay unknown."""
    props = run.find(qn("a:rPr"))
    if props is not None and "sz" in props.attrib:
        return int(props.get("sz"))
    paragraph = run.getparent()
    default = paragraph.find(f"{qn('a:pPr')}/{qn('a:defRPr')}")
    if default is not None and "sz" in default.attrib:
        return int(default.get("sz"))
    return None


def native_density(slide_root, scenario: str = "live_talk") -> dict:
    """Read native text frames recursively, including shapes inside groups."""
    objects = chars = small = unknown = 0
    fragments = body_runs = small_body = 0
    # A native table is one graphic frame, even with many populated cells.
    for shape in slide_root.iter(qn("p:sp"), qn("p:graphicFrame")):
        before = chars
        sizes = []
        for run in shape.iter(qn("a:r"), qn("a:fld")):
            text = "".join(run.findtext(qn("a:t"), "").split())
            if not text:
                continue
            chars += len(text)
            size = _run_size(run)
            # A table is one object, but short labels belong to individual cells.
            if size is not None and (shape.tag == qn("p:sp") or len(text) > 2):
                sizes.append(size)
            if size is None:
                unknown += 1
            elif size < 1200:  # DrawingML stores hundredths of a point.
                small += 1
        objects += chars > before
        if shape.tag == qn("p:sp") and 0 < chars-before <= 2:
            fragments += 1
        ph = shape.find(".//"+qn("p:ph"))
        name = shape.find(".//"+qn("p:cNvPr"))
        header = ph is not None and ph.get("type") in {"hdr","ftr","dt","sldNum","title","ctrTitle"}
        if name is not None:
            header |= bool(re.search(r"header|footer|title|页眉|页脚", name.get("name",""), re.I))
        if not header and chars-before > 2:
            body_runs += len(sizes)
            small_body += sum(size < 1800 for size in sizes)
    counts = {"text_objects": objects, "non_whitespace_chars": chars, "small_runs": small}
    signals = [key for key, minimum in _LIVE_TALK_MINIMUMS.items()
               if scenario == "live_talk" and counts[key] >= minimum]
    combined = len(signals) == len(_LIVE_TALK_MINIMUMS)
    warnings = []
    if signals:
        summary = ", ".join(f"{key}={counts[key]}" for key in signals)
        label = "Combined density" if combined else "Density"
        warnings.append(f"{label}: {summary}. Review readability on the rendered page.")
    if fragments >= 6:
        warnings.append(f"FRAGMENTED_TEXTBOX_WARNING: {fragments} short independent text boxes")
    if scenario == "live_talk" and small_body > body_runs * .35:
        warnings.append(f"SMALL_BODY_SHARE_WARNING: {small_body}/{body_runs} body runs below 18 pt")
    return {
        **counts,
        "unknown_size_runs": unknown,
        "signals": signals,
        "combined": combined,
        "warnings": warnings,
    }


def _vectors(path):
    root = etree.parse(str(path), etree.XMLParser(resolve_entities=False, no_network=True)).getroot()

    def excluded(node):
        layer = " ".join(node.get(k, "") for k in ("id", "class", "data-layer", "data-role"))
        return ("data-template-ref" in node.attrib or _tag(node) in _UNPAINTED or
                re.search(r"(?:^|[\s_-])(header|footer|background|bg|页眉|页脚|背景)(?:$|[\s_-])", layer, re.I))

    def signature(node):
        attrs = sorted((k,v) for k,v in node.attrib.items() if k != "id" and not k.startswith("data-"))
        return _tag(node), attrs, [signature(c) for c in node if _tag(c)]

    for group in root.iter("{*}g"):
        if any(excluded(n) for n in group.iterancestors()) or any(excluded(n) for n in group.iter(etree.Element)):
            continue
        if any(_tag(n) in {"text", "image"} for n in group.iter()):
            continue
        if sum(_tag(n) in {"path","rect","circle","ellipse","line","polygon","polyline"}
               for n in group.iter()) >= 5:
            yield hashlib.sha256(json.dumps(signature(group)).encode()).hexdigest()


def _page_grid(page, path):
    """Prefer transformed visible block geometry over authoring labels."""
    from scripts.layout_geometry import _read_svg
    if path is not None:
        try:
            boxes = _read_svg(path, infer_grid=True)
            marked = [b for key, b in boxes.items() if isinstance(key, str)]
            grid = sorted(tuple(round(b[k], 4) for k in ("x", "y", "width", "height"))
                          for b in (marked or boxes.values()) if b["area"] < 1)
            if grid:
                return grid
        except (OSError, ValueError, etree.XMLSyntaxError):
            pass  # Plan diagnostics also run before the SVG exists.
    decision = page.get("layout_decision")
    return (page.get("layout_archetype"), page.get("template_layout_ref"),
            decision.get("layout_id") if isinstance(decision, dict) else None)


def deck_homogeneity_warnings(spec, slides_dir):
    from scripts.contract_checks import is_structural_slide
    from scripts.project_io import local
    seen, warnings, streak = {}, [], []
    previous = None
    for page in spec["slides"]:
        n = page.get("slide_number")
        if type(n) is not int or is_structural_slide(page) or page.get("layout_archetype") in (
                "cover_hero", "toc_nav", "section_divider", "closing_action"):
            previous, streak = None, []
            continue
        name = page.get("output_svg")
        path = None
        if isinstance(name, str) and re.fullmatch(r"slide_\d+\.svg", name):
            try:
                path = local(Path(slides_dir) / name)
            except (OSError, ValueError):
                pass
        key = page.get("layout_pattern"), _page_grid(page, path)
        if key != previous or not streak or n != streak[-1]+1:
            streak = []
        streak.append(n)
        previous = key
        if key[0] and len(streak) == 3:
            warnings.append(dict(code="CONSECUTIVE_LAYOUT_WARNING", pages=streak,
                                 message=f"Repeated {key[0]} grid from slide {streak[0]}"))
        if path is None:
            continue
        try:
            for sha in sorted(set(_vectors(path))):
                first = seen.setdefault(sha, n)
                if first != n:
                    warnings.append(dict(code="DUPLICATE_VECTOR_GROUP_WARNING", pages=[first,n],
                                         message=f"Same vector group on slides {first} and {n}"))
        except (OSError, etree.XMLSyntaxError, ValueError):
            continue
    return warnings


def _read(path: Path, scenario: str) -> list[dict]:
    if path.suffix.lower() == ".svg":
        parser = etree.XMLParser(resolve_entities=False, no_network=True)
        root = etree.parse(str(path), parser).getroot()
        if _tag(root) != "svg":
            raise ValueError("Expected an SVG document")
        match = re.fullmatch(r"slide_(\d+)", path.stem, re.I)
        return [{"slide_number": int(match[1]) if match else 1, **svg_density(root)}]
    if path.suffix.lower() == ".pptx":
        return [{"slide_number": i, **native_density(slide.element, scenario)}
                for i, slide in enumerate(Presentation(str(path)).slides, 1)]
    raise ValueError("Expected an .svg or .pptx file")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("path", type=Path)
    parser.add_argument("--scenario", default="live_talk", choices=(
        "live_talk", "executive_review", "read_only_doc", "defense_or_pitch", "training",
    ))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        slides = _read(args.path, args.scenario)
    except (OSError, ValueError, etree.XMLSyntaxError, PythonPptxError, BadZipFile, KeyError) as exc:
        message = f"{args.path}: {exc}"
        if args.json:
            print(json.dumps({"ok": False, "error": message}))
        else:
            print(message, file=sys.stderr)
        return 2
    print(json.dumps({"ok": True, "slides": slides}, indent=None if args.json else 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
