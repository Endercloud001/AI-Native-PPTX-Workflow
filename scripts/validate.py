"""Validate deck boundaries. Public validate_* functions return lists of Issue.

JSON locations use zero-based indices. Slide numbers identify the expected page
position even when the declared number is wrong. I/O errors propagate to main.
"""
import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote

from jsonschema import Draft202012Validator
from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
STRUCTURAL = {"cover", "toc", "section_divider", "ending"}
ALLOWED_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".svg"}
ALLOWED_RASTER_FORMATS = {"PNG", "JPEG", "BMP", "GIF"}
TEXT_TAGS = {"text", "tspan", "textpath"}
FONT_SIZE_TAGS = TEXT_TAGS | {"g", "svg"}
MIN_FONT_SIZE = 12.0
_FONT_SIZE_RE = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(px|pt)?\s*$", re.I)


@dataclass(frozen=True)
class Issue:
    file: Path
    path: str
    code: str
    message: str
    slide_number: int | None = None


def _reject_constant(value):
    raise ValueError(f"Invalid JSON number {value}")


def _load(path, errors, kind=None):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        errors.append(Issue(path, "$", "JSON_PARSE", str(exc)))
        return
    if kind:
        schema = ROOT / "contracts" / f"{kind}.schema.json"
        validator = Draft202012Validator(json.loads(schema.read_text(encoding="utf-8")))
        for error in validator.iter_errors(data):
            field = error.json_path
            if error.validator == "required":
                field += "." + error.message.split("'")[1]
            parts = list(error.absolute_path)
            page = parts[1] + 1 if len(parts) >= 2 and parts[0] in {"slides", "pages"} else None
            errors.append(Issue(path, field, "SCHEMA_" + error.validator, error.message, page))
    return data


def _numbering(path, slides):
    for i, slide in enumerate(slides):
        if slide["slide_number"] != i + 1:
            yield Issue(path, f"$.slides[{i}].slide_number", "SEQUENCE",
                        f"Expected {i+1}, got {slide['slide_number']}", i + 1)


def _source_ids(path, errors):
    data = _load(path, errors)
    if errors:
        return set()
    rows = data.get("sources") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        errors.append(Issue(path, "$.sources", "MANIFEST", "Expected an array of source records"))
        return set()
    ids = set()
    for i, row in enumerate(rows):
        key = row.get("id") if isinstance(row, dict) else None
        if not isinstance(key, str) or not re.fullmatch(r"S[0-9]{2,}", key):
            errors.append(Issue(path, f"$.sources[{i}].id", "MANIFEST", "Expected an id like S01"))
        else:
            ids.add(key)
    return ids


def validate_outline(path, *, sources_dir=None, allow_no_sources=False):
    """[NO_EXTERNAL_SOURCE] in speaker_notes_hint exempts only that page."""
    path = Path(path)
    errors = []
    data = _load(path, errors, "outline")
    if errors:
        return errors
    directory = Path(sources_dir) if sources_dir else path.parent / "01_sources"
    manifest = directory / "manifest.json"
    ids = _source_ids(manifest, errors) if sources_dir or manifest.exists() else None
    if errors:
        return errors
    slides = data["slides"]
    errors.extend(_numbering(path, slides))
    if len(slides) != data["target_slide_count"]:
        errors.append(Issue(path, "$.target_slide_count", "COUNT", f"Found {len(slides)} slides"))
    streak = 0
    for i, slide in enumerate(slides):
        field = f"$.slides[{i}]"
        refs = slide["source_refs"]
        exempt = allow_no_sources or "[NO_EXTERNAL_SOURCE]" in slide.get("speaker_notes_hint", "")
        if not refs and slide["page_type"] not in STRUCTURAL and not exempt:
            errors.append(Issue(path, field + ".source_refs", "SOURCE_REQUIRED",
                                "Cite a source or add [NO_EXTERNAL_SOURCE] to speaker_notes_hint", i + 1))
        for j, ref in enumerate(refs):
            if ids is not None and ref not in ids:
                errors.append(Issue(path, f"{field}.source_refs[{j}]", "UNKNOWN_SOURCE",
                                    f"{ref} absent from {manifest}", i + 1))
        streak = streak + 1 if slide["density"] == "high" else 0
        if streak >= 4:
            errors.append(Issue(path, field + ".density", "DENSITY",
                                f"Consecutive high-density slide #{streak} (maximum 3 allowed)", i + 1))
    return errors


def _inside(root, name):
    try:
        candidate = (root / name).resolve()
        if candidate.is_relative_to(root) and candidate != root:
            return candidate
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def check_template_refs(path, spec, templates_root):
    """Resolve template_dir under templates_root and all files under template_dir."""
    root = Path(templates_root).resolve()
    name = spec["theme"].get("template_dir", "").strip()
    directory = _inside(root, name)
    if not directory or not directory.is_dir():
        return [Issue(path, "$.theme.template_dir", "TEMPLATE_DIR",
                      f"Expected a template directory under {root}, got {name!r}")]
    errors = []
    for filename in ("brand.json", "catalog.md"):
        entry = _inside(directory, filename)
        if not entry or not entry.is_file():
            errors.append(Issue(path, "$.theme.template_dir", "TEMPLATE_METADATA",
                                f"Missing {filename} under {directory}"))
    for i, slide in enumerate(spec["slides"]):
        ref = slide.get("template_layout_ref")
        if ref:
            layout = _inside(directory, ref)
            if not layout or not layout.is_file():
                errors.append(Issue(path, f"$.slides[{i}].template_layout_ref", "LAYOUT_REF",
                                    f"Missing template layout {ref!r} under {directory}", i + 1))
        for j, ref in enumerate(slide.get("element_refs", [])):
            element = _inside(directory, ref)
            if not element or not element.is_file():
                errors.append(Issue(path, f"$.slides[{i}].element_refs[{j}]", "ELEMENT_REF",
                                    f"Missing template file {ref!r} under {directory}", i + 1))
    return errors


def validate_spec(path, *, outline=None, templates_root=ROOT / "templates", check_templates=False,
                  allow_unapproved=False):
    path = Path(path)
    errors = []
    data = _load(path, errors, "spec")
    if errors:
        return errors
    slides = data["slides"]
    errors.extend(_numbering(path, slides))
    names = set()
    for i, slide in enumerate(slides):
        name = slide["output_svg"]
        if name in names:
            errors.append(Issue(path, f"$.slides[{i}].output_svg", "DUPLICATE_SVG", name, i + 1))
        names.add(name)
        number = int(slide["slide_number"])
        if name not in {f"slide_{number:02}.svg", f"slide_{number:03}.svg"}:
            errors.append(Issue(path, f"$.slides[{i}].output_svg", "SVG_NUMBER",
                                f"Filename must match slide {slide['slide_number']}", i + 1))
    numbers = {s["slide_number"] for s in slides}
    for i, number in enumerate(data["pilot_slides"]):
        if number not in numbers:
            errors.append(Issue(path, f"$.pilot_slides[{i}]", "PILOT", "Slide does not exist", int(number)))
    canvas = data["canvas"]
    if (canvas["width_px"], canvas["height_px"]) not in {(1280, 720), (1920, 1080)}:
        errors.append(Issue(path, "$.canvas", "CANVAS", "Expected 1280x720 or 1920x1080"))
    theme = data["theme"]
    if theme["source_type"] == "user_template" and not theme.get("template_dir", "").strip():
        errors.append(Issue(path, "$.theme.template_dir", "TEMPLATE_REQUIRED", "Specify template_dir"))
    elif check_templates and (theme.get("template_dir") or any(
        s.get("template_layout_ref") or s.get("element_refs") for s in slides
    )):
        errors.extend(check_template_refs(path, data, templates_root))
    if outline:
        outline_path = Path(outline)
        related = []
        other = _load(outline_path, related, "outline")
        errors.extend(related)
        if not related:
            if not allow_unapproved and other.get("approved_by_user") is not True:
                errors.append(Issue(outline_path, "$.approved_by_user", "OUTLINE_UNAPPROVED",
                                    "Outline must have approved_by_user: true before spec validation"))
            if data["project_slug"] != other["project_slug"]:
                errors.append(Issue(path, "$.project_slug", "SLUG", f"Does not match {outline}"))
            if len(slides) != len(other["slides"]) or len(slides) != other["target_slide_count"]:
                errors.append(Issue(path, "$.slides", "COUNT", f"Slide count differs from {outline}"))
    return errors


def _valid_raster_image(candidate):
    from PIL import Image

    try:
        with Image.open(candidate) as img:
            if (img.format or "").upper() not in ALLOWED_RASTER_FORMATS:
                return False
            img.verify()
        return True
    except Exception:
        return False


def _local_image(path, href, *, asset_root=None):
    if href.lower().startswith("data:image/"):
        return True
    filename = unquote(href.split("#")[0].split("?")[0]).strip()
    if not filename or re.match(r"^[\w+.-]+:|^[/\\]", filename) or Path(filename).is_absolute():
        return False
    if Path(filename).suffix.lower() not in ALLOWED_IMAGE_SUFFIXES:
        return False
    base_dir = path.parent.resolve()
    boundary = Path(asset_root).resolve() if asset_root is not None else base_dir
    try:
        candidate = (base_dir / filename).resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    if not (candidate.is_relative_to(boundary) and candidate != boundary):
        return False
    suffix = candidate.suffix.lower()
    if not (candidate.is_file() and suffix in ALLOWED_IMAGE_SUFFIXES):
        return False
    if suffix == ".svg":
        return True
    return _valid_raster_image(candidate)


def _small_font_size(value):
    cleaned = re.sub(r"\s*!important\s*$", "", value.strip(), flags=re.I)
    match = _FONT_SIZE_RE.fullmatch(cleaned)
    if not match:
        return None
    size = float(match.group(1))
    unit = (match.group(2) or "px").lower()
    if size < MIN_FONT_SIZE:
        return size, unit
    return None


def _style_font_sizes(css):
    cleaned = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for decl in cleaned.split(";"):
        if ":" not in decl:
            continue
        prop, val = decl.split(":", 1)
        if prop.strip().lower() == "font-size":
            yield val.strip()


def _iter_css_small_font_sizes(css, *, inline=False):
    cleaned = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    bodies = [cleaned] if inline else [body for _, body in re.findall(r"([^{}]+)\{([^{}]*)\}", cleaned)]
    for body in bodies:
        for raw_val in _style_font_sizes(body):
            parsed = _small_font_size(raw_val)
            if parsed is not None:
                yield raw_val, parsed[0], parsed[1]


def _css_checks(css, field, report, text=False, selectors=(), *, inline=False, check_font_size=True):
    raw_css = css
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S).lower()
    if "@import" in css:
        report(field, "STYLESHEET", "External CSS imports are forbidden")
    if re.search(r"@font-face\s*\{[^}]*url\(\s*['\"]?(?:https?:)?//", css):
        report(field, "FONT", "Remote font dependency")
    if re.search(r"javascript\s*:", css):
        report(field, "JAVASCRIPT", "JavaScript URL")
    if re.search(r"\b(?:backdrop-)?filter\s*:", css):
        report(field, "FM-08", "CSS filter risks rasterization")
    rules = [("", css)] if (inline or text) else re.findall(r"([^{}]+)\{([^{}]*)\}", css)
    for selector, body in rules:
        if not re.search(r"\b(?:fill|clip-path|mask)\s*:\s*url\(", body):
            continue
        if text or (not inline and any(token in selectors for token in re.findall(r"[.#]?[\w-]+", selector))):
            report(field, "FM-08", "Gradient or clipped text risks rasterization")
            break
    if check_font_size:
        first = next(_iter_css_small_font_sizes(raw_css, inline=inline or text), None)
        if first is not None:
            report(field, "FM-01", f"Font size {first[0]!r} is below minimum 12px/12pt")


def _svg_file(path, *, expected_canvas=None, asset_root=None, allow_small_fonts=False):
    match = re.fullmatch(r"slide_(\d+)", path.stem, re.I)
    page = int(match[1]) if match else None
    errors = []

    def report(field, code, message):
        errors.append(Issue(path, field, code, message, page))

    try:
        parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)
        with path.open("rb") as stream:
            tree = etree.parse(stream, parser)
    except etree.XMLSyntaxError as exc:
        report("/", "XML_PARSE", str(exc))
        return errors
    root = tree.getroot()
    if root.tag not in ("svg", "{http://www.w3.org/2000/svg}svg"):
        report("/", "SVG_ROOT", "Expected <svg>")
        return errors
    if tree.docinfo.doctype:
        report("/", "DOCTYPE", "SVG must not depend on DTDs")
    if tree.xpath('//processing-instruction("xml-stylesheet")'):
        report("/", "STYLESHEET", "External XML stylesheets are forbidden")
    raw_viewbox = root.get("viewBox", "").strip()
    box = re.split(r"\s*,\s*|\s+", raw_viewbox)
    if expected_canvas is not None:
        w, h = expected_canvas
        if box != ["0", "0", str(w), str(h)]:
            report("/svg/@viewBox", "VIEWBOX",
                   f"Expected 0 0 {w} {h} to match spec canvas, got {raw_viewbox!r}")
    elif box not in (["0", "0", "1280", "720"], ["0", "0", "1920", "1080"]):
        report("/svg/@viewBox", "VIEWBOX", "Expected 0 0 1280 720 or 0 0 1920 1080")
    ids = {node.get("id") for node in root.iter(etree.Element) if node.get("id")}
    selectors = set(TEXT_TAGS)
    for node in root.iter(etree.Element):
        if etree.QName(node).localname.lower() in TEXT_TAGS:
            selectors.update("." + name.lower() for name in node.get("class", "").split())
            if node.get("id"):
                selectors.add("#" + node.get("id").lower())
    for node in root.iter(etree.Element):
        tag = etree.QName(node).localname.lower()
        relative = re.sub(r"\{[^}]*\}", "", tree.getelementpath(node))
        field = "/svg" if node is root else "/svg/" + relative
        if tag == "script":
            report(field, "SCRIPT", "Scripts are forbidden")
        if tag == "link":
            report(field, "STYLESHEET", "Linked stylesheets are forbidden")
        if tag in {"filter", "fegaussianblur", "fedropshadow", "foreignobject", "mask"}:
            report(field, "FM-08", f"<{etree.QName(node).localname}> risks rasterization")
        if tag == "style":
            css = "".join(node.itertext())
            _css_checks(css, field, report, selectors=selectors,
                        check_font_size=not allow_small_fonts)
        is_text = tag in TEXT_TAGS
        for key, value in node.attrib.items():
            attr = etree.QName(key).localname
            location = field + "/@" + attr
            value = value.strip()
            if attr == "style":
                _css_checks(value, location, report, is_text, inline=True,
                            check_font_size=(not allow_small_fonts) and (tag in FONT_SIZE_TAGS))
            elif tag in FONT_SIZE_TAGS and attr == "font-size":
                if not allow_small_fonts and _small_font_size(value) is not None:
                    report(location, "FM-01", f"Font size {value!r} is below minimum 12px/12pt")
            elif "javascript:" in re.sub(r"\s+", "", value.lower()):
                report(location, "JAVASCRIPT", "JavaScript URL")
            elif tag == "image" and attr == "href":
                valid = value[1:] in ids if value.startswith("#") else _local_image(
                    path, value, asset_root=asset_root)
                if not valid:
                    report(location, "IMAGE", "Expected embedded image or existing local file")
            elif attr in {"filter", "backdrop-filter"} or (
                is_text and attr in {"fill", "clip-path", "mask"} and value.lower().startswith("url(")
            ):
                report(location, "FM-08", f"{attr} risks rasterization")
    return errors


def _collect_svg_small_fonts(file_path):
    warnings = []
    try:
        parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)
        with file_path.open("rb") as stream:
            tree = etree.parse(stream, parser)
    except etree.XMLSyntaxError:
        return warnings
    root = tree.getroot()
    if root.tag not in ("svg", "{http://www.w3.org/2000/svg}svg"):
        return warnings

    def add_warning(location, raw_val, size_float, unit):
        warnings.append({
            "file": str(file_path),
            "path": location,
            "font_size": raw_val,
            "size_px": size_float,
            "unit": unit,
            "message": f"Font size {raw_val!r} is below minimum 12px/12pt",
        })

    for node in root.iter(etree.Element):
        tag = etree.QName(node).localname.lower()
        relative = re.sub(r"\{[^}]*\}", "", tree.getelementpath(node))
        field = "/svg" if node is root else "/svg/" + relative
        if tag == "style":
            css = "".join(node.itertext())
            for raw_val, size_float, unit in _iter_css_small_font_sizes(css, inline=False):
                add_warning(field, raw_val, size_float, unit)
        if tag not in FONT_SIZE_TAGS:
            continue
        for key, value in node.attrib.items():
            attr = etree.QName(key).localname
            location = field + "/@" + attr
            raw_val = value.strip()
            if attr == "style":
                for css_val, size_float, unit in _iter_css_small_font_sizes(raw_val, inline=True):
                    add_warning(location, css_val, size_float, unit)
            elif attr == "font-size":
                parsed = _small_font_size(raw_val)
                if parsed is not None:
                    add_warning(location, raw_val, parsed[0], parsed[1])
    return warnings


def collect_small_font_warnings(path) -> list[dict]:
    path = Path(path)
    if path.is_dir():
        files = sorted(p for p in path.iterdir() if p.suffix.lower() == ".svg" and p.is_file())
    elif path.suffix.lower() == ".svg" and path.is_file():
        files = [path]
    else:
        raise FileNotFoundError(f"Expected an SVG file or directory at {path}")
    warnings = []
    for file_path in files:
        warnings.extend(_collect_svg_small_fonts(file_path))
    return warnings


def _normalize_canvas(canvas):
    if isinstance(canvas, dict):
        w, h = canvas.get("width_px"), canvas.get("height_px")
    elif isinstance(canvas, (tuple, list)) and len(canvas) == 2:
        w, h = canvas
    else:
        raise ValueError(f"Invalid canvas: {canvas!r}")
    if (not isinstance(w, int) or isinstance(w, bool)
            or not isinstance(h, int) or isinstance(h, bool) or w <= 0 or h <= 0):
        raise ValueError(f"Invalid canvas dimensions: {canvas!r}")
    return (w, h)


def _resolve_expected_canvas(spec, canvas, errors):
    expected = _normalize_canvas(canvas) if canvas is not None else None
    if spec is not None:
        if isinstance(spec, dict):
            spec_canvas = _normalize_canvas(spec["canvas"])
        else:
            spec_path = Path(spec)
            spec_errors = []
            spec_data = _load(spec_path, spec_errors, "spec")
            errors.extend(spec_errors)
            if spec_errors:
                return None
            raw = spec_data["canvas"]
            spec_canvas = (raw["width_px"], raw["height_px"])
            if spec_canvas not in {(1280, 720), (1920, 1080)}:
                errors.append(Issue(spec_path, "$.canvas", "CANVAS", "Expected 1280x720 or 1920x1080"))
                return None
        if expected is not None and expected != spec_canvas:
            raise ValueError(f"Conflicting canvas {expected} and spec canvas {spec_canvas}")
        expected = spec_canvas
    return expected


def validate_svg(path, *, spec=None, canvas=None, asset_root=None, allow_small_fonts=False):
    path = Path(path)
    if path.is_dir():
        files = sorted(p for p in path.iterdir() if p.suffix.lower() == ".svg" and p.is_file())
        if not files:
            raise FileNotFoundError(f"No SVG files in {path}")
    elif path.suffix.lower() == ".svg" and path.is_file():
        files = [path]
    else:
        raise FileNotFoundError(f"Expected an SVG file or directory at {path}")
    errors = []
    expected_canvas = _resolve_expected_canvas(spec, canvas, errors)
    if errors:
        return errors
    resolved_asset_root = Path(asset_root).resolve() if asset_root is not None else None
    for file in files:
        errors.extend(_svg_file(
            file,
            expected_canvas=expected_canvas,
            asset_root=resolved_asset_root,
            allow_small_fonts=allow_small_fonts,
        ))
    return errors


def _qa_asset_exists(report_path, raw_path):
    candidate = Path(raw_path)
    if candidate.is_absolute():
        return candidate.is_file()
    return (report_path.parent / candidate).is_file() or candidate.is_file()


def validate_qa(path, *, allow_pending=False):
    path = Path(path)
    if path.is_dir():
        direct = path / "qa_report.json"
        nested = path / "05_qa" / "qa_report.json"
        if direct.is_file():
            report_path = direct
        elif nested.is_file():
            report_path = nested
        else:
            raise FileNotFoundError(f"Expected qa_report.json or 05_qa/qa_report.json under {path}")
    elif path.is_file():
        report_path = path
    else:
        raise FileNotFoundError(f"Expected qa_report.json file or deck/05_qa directory at {path}")
    errors = []
    data = _load(report_path, errors, "qa_report")
    if errors:
        return errors
    pages = data["pages"]
    if len(pages) != data["slide_count"]:
        errors.append(Issue(report_path, "$.slide_count", "COUNT",
                            f"Found {len(pages)} pages, expected {data['slide_count']}"))
    for i, page in enumerate(pages):
        if page["slide_number"] != i + 1:
            errors.append(Issue(report_path, f"$.pages[{i}].slide_number", "SEQUENCE",
                                f"Expected {i + 1}, got {page['slide_number']}", i + 1))
    if not _qa_asset_exists(report_path, data["contact_sheet_path"]):
        errors.append(Issue(report_path, "$.contact_sheet_path", "MISSING_FILE",
                            f"Contact sheet not found: {data['contact_sheet_path']}"))
    actual_p0 = 0
    actual_p1 = 0
    has_blank = False
    for i, page in enumerate(pages):
        if not _qa_asset_exists(report_path, page["png_path"]):
            errors.append(Issue(report_path, f"$.pages[{i}].png_path", "MISSING_FILE",
                                f"Page PNG not found: {page['png_path']}", i + 1))
        if page["non_blank"] is not True:
            has_blank = True
            errors.append(Issue(report_path, f"$.pages[{i}].non_blank", "BLANK_PAGE",
                                f"Slide {page['slide_number']} is blank", i + 1))
        for item in page["issues"]:
            if item["severity"] == "P0":
                actual_p0 += 1
            elif item["severity"] == "P1":
                actual_p1 += 1
    if data["p0_count"] != actual_p0:
        errors.append(Issue(report_path, "$.p0_count", "P0_COUNT",
                            f"Declared p0_count {data['p0_count']} does not match actual {actual_p0}"))
    if data["p1_count"] != actual_p1:
        errors.append(Issue(report_path, "$.p1_count", "P1_COUNT",
                            f"Declared p1_count {data['p1_count']} does not match actual {actual_p1}"))
    if data["status"] == "passed" and (data["p0_count"] > 0 or actual_p0 > 0 or has_blank):
        errors.append(Issue(report_path, "$.status", "QA_STATUS",
                            "status cannot be 'passed' while P0 issues or blank pages exist"))
    elif not allow_pending and data["status"] != "passed":
        errors.append(Issue(report_path, "$.status", "QA_STATUS",
                            f"status must be 'passed' for final QA gate, got {data['status']!r} "
                            "(pass --allow-pending for intermediate states)"))
    return errors


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    machine = "--json" in argv
    parser = Parser(description="Check a deck boundary.", allow_abbrev=False)
    parser.add_argument("--json", action="store_true", help="Print structured diagnostics")
    commands = parser.add_subparsers(required=True)
    for name, handler in [("outline", validate_outline), ("spec", validate_spec),
                          ("svg", validate_svg), ("qa", validate_qa)]:
        command = commands.add_parser(name, allow_abbrev=False)
        command.set_defaults(handler=handler)
        command.add_argument("path", type=Path)
        command.add_argument("--json", action="store_true", help="Print structured diagnostics")
        if name == "outline":
            command.add_argument("--sources-dir", type=Path)
            command.add_argument("--allow-no-sources", action="store_true",
                                 help="Allow empty source_refs globally. For one page put "
                                      "[NO_EXTERNAL_SOURCE] in speaker_notes_hint.")
        elif name == "spec":
            command.add_argument("--outline", type=Path)
            command.add_argument("--templates-root", type=Path, default=ROOT / "templates")
            command.add_argument("--check-templates", action="store_true",
                                 help="Check template_dir under templates-root, metadata, layout and element files "
                                      "relative to that directory.")
            command.add_argument("--allow-unapproved", action="store_true",
                                 help="Allow validating spec against an outline whose approved_by_user is not true.")
        elif name == "svg":
            command.add_argument("--spec", type=Path,
                                 help="Check that every SVG viewBox strictly matches the spec canvas.")
            command.add_argument("--asset-root", type=Path, default=None,
                                 help="Allow relative image hrefs that resolve strictly within this directory.")
        elif name == "qa":
            command.add_argument("--allow-pending", action="store_true",
                                 help="Allow intermediate QA statuses (pending_visual_review / needs_fix) "
                                      "to pass structural validation.")
    try:
        args = vars(parser.parse_args(argv))
        args.pop("json")
        handler = args.pop("handler")
        errors = handler(**args)
        status = int(bool(errors))
    except ValueError as exc:
        errors = [Issue(Path("validate.py"), "$", "CLI", str(exc))]
        status = 2
    except OSError as exc:
        errors = [Issue(Path(exc.filename or args["path"]), "$", "IO", str(exc))]
        status = 2
    if machine:
        print(json.dumps({"ok": not errors, "errors": [asdict(e) for e in errors]}, default=str))
    elif errors:
        for error in errors:
            page = f" slide {error.slide_number}" if error.slide_number is not None else ""
            print(f"{error.file}{page} {error.path} [{error.code}] {error.message}", file=sys.stderr)
    else:
        print(f"OK {args['path']}")
    return status


if __name__ == "__main__":
    sys.exit(main())
