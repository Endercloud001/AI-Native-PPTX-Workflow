"""Audit template markers, image reuse and layout evidence on each original slide."""
from __future__ import annotations

import argparse
import base64
from collections import Counter
import hashlib
from io import BytesIO
import json
from pathlib import Path, PureWindowsPath
import re
import sys
from urllib.parse import unquote

from lxml import etree

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.approvals import read

REPO_ROOT = Path(__file__).resolve().parents[1]


def _svg(path):
    source = str(path) if isinstance(path, Path) else path
    tree = etree.parse(source, etree.XMLParser(resolve_entities=False, no_network=True))
    root = tree.getroot()
    if tree.docinfo.doctype or etree.QName(root).localname != "svg":
        raise ValueError(f"{path}: expected SVG without a document type")
    return root


def _declarations(index, page, brand, root):
    # extract-element stamps <template_dir>/<element stem>. One occurrence can
    # support one declaration on this page, never a second copy or another page.
    markers = Counter(root.xpath("//@data-template-ref"))
    for j, ref in enumerate(page.get("element_refs", [])):
        if not isinstance(ref, str) or not ref.strip():
            raise ValueError(f"slide {page['slide_number']}: invalid element_refs[{j}]")
        marker = f"{brand}/{Path(ref).stem}"
        present = markers[marker] > 0
        if present:
            markers[marker] -= 1
        yield {"slide_number": page["slide_number"], "path": f"$.slides[{index}].element_refs[{j}]",
               "element_ref": ref, "expected_marker": marker, "marked": present}


def template_grounding_warnings(files, spec, svg_dir, templates_root):
    """Nonblocking marker diagnostics for the SVGs in the current validation scope.

    Marker evidence is available even when the original library is offline.
    """
    label = str(svg_dir) if isinstance(spec, dict) else str(spec)
    if isinstance(spec, (str, Path)):
        try:
            spec = json.loads(Path(spec).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            return []
    theme = spec.get("theme") if isinstance(spec, dict) else None
    if not isinstance(theme, dict) or theme.get("source_type") != "user_template":
        return []
    slides = spec.get("slides")
    if not isinstance(slides, list):
        return []
    brand = str(theme.get("template_dir", "")).strip()
    by_name = {p.name: p for p in files}
    warnings = []
    for i, page in enumerate(slides):
        refs = page.get("element_refs") if isinstance(page, dict) else None
        if not isinstance(refs, list) or not refs:
            continue
        number = page.get("slide_number")
        if type(number) is not int:
            continue
        filename = page.get("output_svg", f"slide_{number:02}.svg")
        if not isinstance(filename, str) or filename not in by_name:
            continue
        try:
            rows = list(_declarations(i, page, brand, _svg(by_name[filename])))
        except (OSError, ValueError, etree.XMLSyntaxError):
            continue  # validate.py reports unreadable SVGs separately.
        for row in rows:
            if not row["marked"]:
                warnings.append({"slide_number": number, "file": label, "path": row["path"],
                                 "code": "UNUSED_TEMPLATE_REF_WARNING",
                                 "message": f"Slide {number}: {row['element_ref']} lacks same-page "
                                            f"data-template-ref={row['expected_marker']!r}. "
                                            "Check image reuse and explain the missing marker."})
    return warnings


def _resource(base, ref, boundary):
    """Allow ../assets from template elements, never external files or URLs."""
    if not ref or ":" in ref or PureWindowsPath(ref).anchor:
        raise ValueError(f"Invalid local reference: {ref!r}")
    path = (base / ref).resolve()
    if not path.is_relative_to(boundary) or not path.is_file():
        raise ValueError(f"Missing or outside {boundary}: {ref!r}")
    return path


def _image_digest(raw, label, *, is_svg=False):
    from scripts.validate import _valid_raster_image

    if is_svg:
        try:
            _svg(BytesIO(raw))
        except (ValueError, etree.XMLSyntaxError) as exc:
            raise ValueError(f"Invalid SVG image: {label}") from exc
    elif not _valid_raster_image(BytesIO(raw)):
        raise ValueError(f"Invalid raster image: {label}")
    return hashlib.sha256(raw).hexdigest()


def _image_hashes(root, svg, boundary):
    from scripts.layout_geometry import _painted, _properties
    from scripts.template_onboard import _DATA_IMG_RE

    hashes = set()
    for image in root.iter("{*}image"):
        chain = [image, *image.iterancestors()]
        if not _painted(chain, [_properties(node) for node in chain]):
            continue
        href = (image.get("href") or image.get("{http://www.w3.org/1999/xlink}href", "")).strip()
        if match := _DATA_IMG_RE.fullmatch(href):
            try:
                raw = base64.b64decode(re.sub(r"\s+", "", match.group(2)), validate=True)
            except ValueError as exc:
                raise ValueError(f"{svg.name}: invalid base64 image") from exc
            hashes.add(_image_digest(raw, svg.name, is_svg=match.group(1).lower() == "image/svg+xml"))
        else:
            name = unquote(href.split("#")[0].split("?")[0]).strip()
            try:
                path = _resource(svg.parent, name, boundary)
                hashes.add(_image_digest(path.read_bytes(), name, is_svg=path.suffix.lower() == ".svg"))
            except (OSError, ValueError) as exc:
                raise ValueError(f"{svg.name} image href={href!r}: {exc}") from exc
    return hashes


def _element_hashes(template, ref):
    from scripts.validate import ALLOWED_IMAGE_SUFFIXES

    path = _resource(template, ref, template)
    if path.suffix.lower() == ".svg":
        return _image_hashes(_svg(path), path, template)
    if path.suffix.lower() not in ALLOWED_IMAGE_SUFFIXES:
        raise ValueError(f"Expected a template element or image: {ref!r}")
    return {_image_digest(path.read_bytes(), ref)}


def _layout(page, svg, catalog):
    """Compare selected slots with the actual geometry, without consulting images or markers."""
    from scripts.layout_geometry import _difference, _normalized, _read_svg, _selection
    from scripts.template_onboard import layout_canvas

    ref = page.get("template_layout_ref")
    decision = page.get("layout_decision", {})
    if not isinstance(decision, dict):
        raise ValueError(f"slide {page['slide_number']}: invalid layout_decision")
    if not ref or not decision.get("assignments"):
        return {"matches": None, "reason": "NO_SLOT_MAPPING"}
    if not catalog:
        return {"matches": None, "reason": "NO_LAYOUT_CAPACITY"}
    by_id = {layout["layout_id"]: layout for layout in catalog["layouts"]}
    layout_id = decision.get("layout_id")
    if not isinstance(layout_id, str) or layout_id not in by_id:
        raise ValueError(f"slide {page['slide_number']}: unknown layout_id {layout_id!r}")
    selection = {**page, "layout_id": layout_id, "reading_task": by_id[layout_id]["reading_task"],
                 "assignments": decision["assignments"]}
    layout = _selection(selection, catalog["brand"], by_id, set())
    actual = _read_svg(svg)
    size = layout_canvas(catalog["canvas"])
    deviations = []
    for slot in layout["slots"]:
        key = slot["slot_id"]
        block = decision["assignments"][key]
        expected = _normalized(slot["rect"], size)
        entry = {"slot_id": key, "block_id": block, "expected": expected}
        if block not in actual:
            deviations.append({**entry, "code": "MISSING_BLOCK"})
        elif delta := _difference(expected, actual[block]):
            deviations.append({**entry, "code": "LAYOUT_DRIFT", "actual": actual[block], "delta": delta})
    return {"template_layout_ref": ref, "layout_id": layout_id,
            "matches": not deviations, "deviations": deviations}


def audit_templates(deck: Path, *, templates_root: Path = REPO_ROOT / "templates",
                    package=None, numbers=None) -> dict:
    """Read the declared project only. Report unresolved markers by spec position."""
    deck = deck.resolve()
    spec = read(deck / "03_spec.json")
    if isinstance(spec, dict) and spec.get("schema_version") == "1.3":
        from scripts.template_contribution import audit_contributions
        return audit_contributions(deck, package=package, numbers=numbers)
    if package is not None or numbers is not None:
        raise ValueError("Package and page selection require the candidate 1.3 contract")
    theme = spec.get("theme") if isinstance(spec, dict) else None
    if not isinstance(theme, dict) or theme.get("source_type") != "user_template":
        raise ValueError("Expected a user_template theme")
    brand = theme.get("template_dir")
    if not isinstance(brand, str) or not brand or Path(brand).name != brand:
        raise ValueError(f"Invalid template_dir: {brand!r}")
    root = templates_root.resolve()
    template = (root / brand).resolve()
    if template.parent != root or not template.is_dir():
        raise ValueError(f"Missing or invalid template_dir: {brand!r}")
    slides = spec.get("slides")
    if not isinstance(slides, list) or not slides:
        raise ValueError("Expected a nonempty slides array")
    directory = deck / "04_slides"
    seen = set()
    pages = []
    element_hashes = {}
    catalog = None
    if (template / "layout_capacity.json").is_file():
        from scripts.template_onboard import load_layout_catalog
        catalog = {"brand": brand, **load_layout_catalog(root, brand)}
    for i, page in enumerate(slides):
        number = page.get("slide_number") if isinstance(page, dict) else None
        if type(number) is not int or number < 1 or number in seen:
            raise ValueError(f"Invalid or duplicate slide_number: {number!r}")
        seen.add(number)
        name = page.get("output_svg")
        if name not in (f"slide_{number:02}.svg", f"slide_{number:03}.svg"):
            raise ValueError(f"slide {number}: invalid output_svg")
        svg = (directory / name).resolve()
        if svg.parent != directory:
            raise ValueError(f"slide {number}: output_svg outside 04_slides")
        if not isinstance(page.get("element_refs", []), list):
            raise ValueError(f"slide {number}: expected element_refs array")
        try:
            actual = _svg(svg)
            rows = list(_declarations(i, page, brand, actual))
            images = _image_hashes(actual, svg, directory)
            for row in rows:
                ref = row["element_ref"]
                if ref not in element_hashes:
                    element_hashes[ref] = _element_hashes(template, ref)
                shared = images & element_hashes[ref]
                row.update(asset_reused=bool(shared), matching_image_sha256=sorted(shared))
            pages.append({"slide_number": number, "output_svg": name, "declarations": rows,
                          "image_sha256": sorted(images), "layout": _layout(page, svg, catalog)})
        except (OSError, ValueError, etree.XMLSyntaxError) as exc:
            raise ValueError(f"slide {number}: {exc}") from exc
    pages.sort(key=lambda item: item["slide_number"])
    all_rows = [item for p in pages for item in p["declarations"]]
    missing = [r for r in all_rows if not r["marked"]]
    return {"declared_count": len(all_rows), "marked_count": len(all_rows) - len(missing),
            "missing_markers": missing, "pages": pages}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("deck", type=Path)
    parser.add_argument("--templates-root", type=Path, default=REPO_ROOT / "templates")
    parser.add_argument("--package", type=Path, help="1.3 project-local PPTX to check against the SVGs")
    parser.add_argument("--pages", type=int, nargs="+", help="Original pages in presentation order")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.package and not args.package.resolve().is_relative_to(args.deck.resolve()):
            raise ValueError("Package outside the target project")
        result = audit_templates(args.deck, templates_root=args.templates_root,
                                 package=args.package, numbers=args.pages)
    except (OSError, KeyError, TypeError, ValueError, etree.XMLSyntaxError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(str(exc), file=sys.stderr)
        return 1
    ok = not result.get("errors")
    print(json.dumps({"ok": ok, **result}, ensure_ascii=False, indent=None if args.json else 2))
    return int(not ok)


if __name__ == "__main__":
    raise SystemExit(main())
