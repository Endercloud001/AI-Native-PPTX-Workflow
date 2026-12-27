"""Read-only FM-06 review signals for authored SVGs and native slide packages."""
from __future__ import annotations

import argparse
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
    # A native table is one graphic frame, even with many populated cells.
    for shape in slide_root.iter(qn("p:sp"), qn("p:graphicFrame")):
        before = chars
        for run in shape.iter(qn("a:r"), qn("a:fld")):
            text = "".join(run.findtext(qn("a:t"), "").split())
            if not text:
                continue
            chars += len(text)
            size = _run_size(run)
            if size is None:
                unknown += 1
            elif size < 1200:  # DrawingML stores hundredths of a point.
                small += 1
        objects += chars > before
    counts = {"text_objects": objects, "non_whitespace_chars": chars, "small_runs": small}
    signals = [key for key, minimum in _LIVE_TALK_MINIMUMS.items()
               if scenario == "live_talk" and counts[key] >= minimum]
    combined = len(signals) == len(_LIVE_TALK_MINIMUMS)
    warnings = []
    if signals:
        summary = ", ".join(f"{key}={counts[key]}" for key in signals)
        label = "Combined density" if combined else "Density"
        warnings.append(f"{label}: {summary}. Review readability on the rendered page.")
    return {
        **counts,
        "unknown_size_runs": unknown,
        "signals": signals,
        "combined": combined,
        "warnings": warnings,
    }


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
