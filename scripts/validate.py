"""Validate deck boundaries. Public validate_* functions return lists of Issue.

JSON locations use zero-based indices. Slide numbers identify the expected page
position even when the declared number is wrong. I/O errors propagate to main.
"""
import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path, PureWindowsPath
import re
import sys
from urllib.parse import unquote
from xml.etree.ElementTree import ParseError

from jsonschema import Draft202012Validator
from lxml import etree

if __package__:
    from .density import svg_density
    from . import contract_versions as versions
    from .ppt_master_runtime import validate_svg_project_gradients
else:  # python scripts/validate.py
    from density import svg_density
    import contract_versions as versions
    from ppt_master_runtime import validate_svg_project_gradients

ROOT = Path(__file__).resolve().parents[1]
STRUCTURAL = {"cover", "toc", "section_divider", "ending"}
MIN_SPEAKER_NOTES_CHARS = 25
ALLOWED_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".svg"}
ALLOWED_RASTER_FORMATS = {"PNG", "JPEG", "BMP", "GIF"}
MEDIA_LAYOUT_PATTERNS = {"hero_photo", "split_media", "editorial_feature"}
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
        version = data.get("schema_version") if isinstance(data, dict) else None
        try:
            directory = versions.schema_dir(version)
        except ValueError as exc:
            errors.append(Issue(path, "$.schema_version", "SCHEMA_const" if version else "SCHEMA_required", str(exc)))
            return
        if kind in ("outline", "spec") and path.name in versions.FILES and version in versions.MULTI and not any(part in (".migration", ".slot-migration") for part in path.parts):
            try:
                for other, message in versions.project_conflicts(path.parent, expected=version, exclude=path):
                    errors.append(Issue(other, "$.schema_version", "VERSION_MISMATCH", message))
            except (ValueError, OSError) as exc:
                errors.append(Issue(path, "$", "VERSION_MISMATCH", str(exc)))
        if isinstance(data, dict) and data.get("schema_version") == "1.0":
            errors.append(Issue(path, "$.schema_version", "LEGACY_READ_ONLY",
                                "Version 1.0 is read-only. Matching tools: 8c08936. "
                                "Preview with migrate_deck.py. Writes require the registered 1.1 tools."))
        schema = directory / f"{kind}.schema.json"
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
    if data["schema_version"] == versions.CANDIDATE:
        if __package__:
            from .template_duties import check_outline
        else:
            from template_duties import check_outline
        errors.extend(Issue(path, "$.visual_strategy", "TEMPLATE_DUTY", message)
                      for message in check_outline(path.parent, data))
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
    candidate = spec.get("schema_version") == versions.CANDIDATE
    if candidate and any(s.get("duty_refs") for s in spec["slides"]):
        # Duty-owned paths are validated against each approved original below.
        # Historical string declarations still belong to the one theme directory.
        if not spec["theme"].get("template_dir") and not any(
            s.get("element_refs") or (s.get("template_layout_ref") and not s.get("duty_refs"))
            for s in spec["slides"]
        ):
            return []
        if __package__:
            from .template_duties import library_root
        else:
            from template_duties import library_root
        try:
            templates_root = library_root(path.parent)
        except ValueError as exc:
            return [Issue(path, "$.theme.template_dir", "TEMPLATE_DIR", str(exc))]
    root = Path(templates_root).resolve()
    name = spec["theme"].get("template_dir", "").strip()
    if name.lower().startswith(("templates/", "templates\\")):
        return [Issue(path, "$.theme.template_dir", "TEMPLATE_DIR",
                      "template_dir must be only the directory name relative to templates/ "
                      f"(e.g. '拉特兰数理风'), not a path starting with 'templates/': {name!r}")]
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
        if ref and not (candidate and slide.get("duty_refs")):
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
                  allow_unapproved=False, check_media=True):
    path = Path(path)
    errors = []
    data = _load(path, errors, "spec")
    if errors:
        return errors
    slides = data["slides"]
    errors.extend(_numbering(path, slides))
    if __package__:
        from .numeric_evidence import check_numeric_plan
        from . import media_slots
    else:
        from numeric_evidence import check_numeric_plan
        import media_slots
    for message in check_numeric_plan(data):
        errors.append(Issue(path, "$.slides", "NUMERIC_EVIDENCE", message))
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
        pattern = slide.get("layout_pattern")
        field = "image_slots" if data["schema_version"] in versions.MULTI else "image_slot"
        try:
            slots = media_slots.slots_for(slide)
            if pattern in MEDIA_LAYOUT_PATTERNS and not slots:
                errors.append(Issue(path, f"$.slides[{i}].{field}", "IMAGE_SLOT_REQUIRED",
                                    f"layout_pattern {pattern!r} requires {field}", i + 1))
        except ValueError as exc:
            errors.append(Issue(path, f"$.slides[{i}].{field}", "IMAGE_SLOT", str(exc), i + 1))
    if data["schema_version"] in versions.MULTI and check_media and not errors:
        try:
            media_slots.check_media(path.parent, data)
        except (OSError, ValueError) as exc:
            errors.append(Issue(path, "$.slides", "MEDIA_EVIDENCE", str(exc)))
    numbers = {s["slide_number"] for s in slides}
    if len(set(data["pilot_slides"])) > 3:
        errors.append(Issue(path, "$.pilot_slides", "PILOT", "Select at most three distinct pilot pages"))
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
    if outline is None and (path.parent / "06_output/review/gate1/current.json").exists() and not (
        path.parent / "02_outline.json"
    ).is_file():
        errors.append(Issue(path, "$", "GATE1", "Missing Gate 1 outline: 02_outline.json"))
    if outline is None and (path.parent / "02_outline.json").is_file():
        outline = path.parent / "02_outline.json"
    other = None
    if outline:
        outline_path = Path(outline)
        if outline_path.resolve() != outline_path.absolute():
            return errors + [Issue(outline_path, "$", "GATE1", "Redirected outline")]
        related = []
        other = _load(outline_path, related, "outline")
        errors.extend(related)
        if not related:
            if other["schema_version"] != data["schema_version"]:
                errors.append(Issue(outline_path, "$.schema_version", "VERSION_MISMATCH",
                                    f"Outline and spec versions differ from {data['schema_version']}"))
            if not allow_unapproved and other.get("approved_by_user") is not True:
                errors.append(Issue(outline_path, "$.approved_by_user", "OUTLINE_UNAPPROVED",
                                    "Outline must have approved_by_user: true before spec validation"))
            elif not allow_unapproved:
                if __package__:
                    from .approvals import gate1_record
                else:
                    from approvals import gate1_record
                try:
                    if outline_path.resolve() != (path.parent / "02_outline.json").resolve():
                        raise ValueError("Use this project's 02_outline.json")
                    gate1_record(path.parent, other)
                    if __package__:
                        from .layout_decision import check_layout_plan
                    else:
                        from layout_decision import check_layout_plan
                    for message in check_layout_plan(data, deck=path.parent):
                        errors.append(Issue(path, "$.slides", "LAYOUT_DECISION", message))
                except (KeyError, ValueError, OSError, TypeError) as exc:
                    errors.append(Issue(outline_path, "$.approved_by_user", "GATE1",
                                        f"Repeat Gate 1 presentation and approval: {exc}"))
            if __package__:
                from .claim_evidence import check_claim_plan
            else:
                from claim_evidence import check_claim_plan
            for message in check_claim_plan(other, data):
                errors.append(Issue(path, "$.slides", "CLAIM_EVIDENCE", message))
            if data["project_slug"] != other["project_slug"]:
                errors.append(Issue(path, "$.project_slug", "SLUG", f"Does not match {outline}"))
            if len(slides) != len(other["slides"]) or len(slides) != other["target_slide_count"]:
                errors.append(Issue(path, "$.slides", "COUNT", f"Slide count differs from {outline}"))
    if data["schema_version"] == versions.CANDIDATE and (not outline or not related):
        if __package__:
            from .template_duties import check_spec
        else:
            from template_duties import check_spec
        errors.extend(Issue(path, "$.slides", "TEMPLATE_DUTY", message)
                      for message in check_spec(path.parent, other, data))
        if any(s.get("template_elements") or s.get("duty_refs") for s in slides):
            from scripts.template_contribution import check_declarations
            errors.extend(Issue(path, field, code, message, n) for n, field, code, message
                          in check_declarations(path.parent, other, data))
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


"""Deterministic static geometry prechecks (FM-01 bounds, FM-04 contrast, FM-02/FM-01/FM-06 warnings).

Everything here is deliberately conservative: when a transform, unit, paint or
geometry cannot be resolved with certainty the element is skipped, never guessed.
"""
_SKIP_SUBTREES = {"defs", "clippath", "mask", "marker", "symbol", "pattern", "style", "title",
                  "desc", "metadata", "lineargradient", "radialgradient", "filter"}
_PAINTED = {"rect", "circle", "ellipse", "polygon", "polyline", "path", "line", "image", "use"}
_NUM = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?"
_TRANSLATE_RE = re.compile(r"\s*translate\(\s*(" + _NUM + r")(?:\s*[,\s]\s*(" + _NUM + r"))?\s*\)\s*,?")
_HEX_RE = re.compile(r"^#(?:[0-9a-f]{3}|[0-9a-f]{6})$", re.I)
_LENGTH_RE = re.compile(r"^\s*(" + _NUM + r")\s*(px|pt)?\s*$", re.I)
if __package__:
    from .contrast import svg_threshold
else:
    from contrast import svg_threshold


def _local(node):
    return etree.QName(node).localname.lower() if isinstance(node.tag, str) else ""


def _style_map(node):
    out = {}
    for decl in re.sub(r"/\*.*?\*/", "", node.get("style", ""), flags=re.S).split(";"):
        if ":" in decl:
            key, val = decl.split(":", 1)
            out[key.strip().lower()] = re.sub(r"\s*!important\s*$", "", val.strip(), flags=re.I)
    return out


def _prop(node, name):
    """Inline style wins over presentation attribute; None when unset."""
    style = _style_map(node)
    if name in style:
        return style[name]
    value = node.get(name)
    return value.strip() if value is not None else None


def _length(value):
    match = _LENGTH_RE.match(value) if isinstance(value, str) else None
    if not match:
        return None
    number = float(match.group(1))
    if (match.group(2) or "").lower() == "pt":
        number *= 96.0 / 72.0
    return number


def _first_number(value):
    if not isinstance(value, str):
        return None
    tokens = [t for t in re.split(r"[\s,]+", value.strip()) if t]
    return _length(tokens[0]) if tokens else None


def _parse_translate(value):
    """Return (tx, ty); None for any transform other than pure translate()."""
    if value is None or not value.strip():
        return (0.0, 0.0)
    pos, tx, ty = 0, 0.0, 0.0
    while pos < len(value):
        match = _TRANSLATE_RE.match(value, pos)
        if not match:
            return None
        tx += float(match.group(1))
        ty += float(match.group(2) or 0)
        pos = match.end()
    return (tx, ty)


def _opacity(node):
    result = 1.0
    for name in ("opacity", "fill-opacity"):
        raw = _prop(node, name)
        if raw is None:
            continue
        try:
            result *= float(raw[:-1]) / 100 if raw.endswith("%") else float(raw)
        except ValueError:
            return None
    return result


def _hex_rgb(value):
    if not isinstance(value, str) or not _HEX_RE.match(value.strip()):
        return None
    h = value.strip()[1:]
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _luminance(rgb):
    def lin(c):
        c /= 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(fg, bg):
    hi, lo = sorted((_luminance(fg), _luminance(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _is_wide(ch):
    code = ord(ch)
    return (0x2E80 <= code <= 0xA4CF or 0xAC00 <= code <= 0xD7AF or 0xF900 <= code <= 0xFAFF
            or 0xFE30 <= code <= 0xFE6F or 0xFF00 <= code <= 0xFF60 or 0xFFE0 <= code <= 0xFFE6
            or 0x1F300 <= code <= 0x1FAFF)


def _text_width(text, size, *, lower_bound):
    """Estimated advance width. lower_bound=True never over-estimates normal fonts."""
    total = 0.0
    for ch in text:
        if _is_wide(ch):
            total += 1.0
        elif ch.isspace():
            total += 0.25 if lower_bound else 0.28
        elif lower_bound:
            total += 0.42
        else:
            total += 0.58 if (ch.isupper() or ch.isdigit()) else 0.5
    return total * size


def _walk(root):
    """Yield painted/text elements in DOM (paint) order with resolved absolute translate.

    Each item: dict(node, tag, tx, ty, ok, parent, opacity, fill, anchor, size). `ok` is False
    when a non-translate transform is on the element or any ancestor (geometry unknowable).
    """
    items = []

    def visit(node, tx, ty, ok, opacity, inherited, parent):
        tag = _local(node)
        if not tag or tag in _SKIP_SUBTREES:
            return
        shift = _parse_translate(node.get("transform")) if tag != "svg" or node is not root else (0.0, 0.0)
        if shift is None:
            ok = False
        else:
            tx, ty = tx + shift[0], ty + shift[1]
        own = _opacity(node)
        opacity = None if (opacity is None or own is None) else opacity * own
        state = dict(inherited)
        for key, name in (("fill", "fill"), ("anchor", "text-anchor"), ("size", "font-size")):
            value = _prop(node, name)
            if value is not None:
                state[key] = value
        if node is not root and tag == "svg":
            ok = False
        items.append(dict(node=node, tag=tag, tx=tx, ty=ty, ok=ok, parent=parent,
                          opacity=opacity, **state))
        for child in node:
            visit(child, tx, ty, ok, opacity, state, node)

    visit(root, 0.0, 0.0, True, 1.0, {}, None)
    return items


def _canvas_size(root):
    box = [t for t in re.split(r"[\s,]+", root.get("viewBox", "").strip()) if t]
    try:
        x, y, w, h = (float(t) for t in box)
    except ValueError:
        return None
    return (w, h) if (x, y) == (0.0, 0.0) and w > 0 and h > 0 else None


def _child_font_size(child, parent_size):
    raw = _prop(child, "font-size")
    if raw is not None:
        parsed = _length(raw)
        if parsed and parsed > 0:
            return parsed
    return parent_size


def _single_line_width(node, parent_size, *, lower_bound):
    raw_parts = []
    if node.text:
        raw_parts.append((node.text, parent_size))
    for child in node:
        c_size = _child_font_size(child, parent_size) if _local(child) == "tspan" else parent_size
        c_text = "".join(child.itertext())
        if c_text:
            raw_parts.append((c_text, c_size))
        if child.tail:
            raw_parts.append((child.tail, parent_size))
    normalized = []
    prev_space = True
    for text, seg_size in raw_parts:
        collapsed = re.sub(r"\s+", " ", text)
        if prev_space and collapsed.startswith(" "):
            collapsed = collapsed[1:]
        if not collapsed:
            continue
        prev_space = collapsed.endswith(" ")
        normalized.append([collapsed, seg_size])
    while normalized and normalized[-1][0].endswith(" "):
        normalized[-1][0] = normalized[-1][0].rstrip(" ")
        if not normalized[-1][0]:
            normalized.pop()
    if not normalized:
        return None
    return sum(_text_width(text, seg_size, lower_bound=lower_bound) for text, seg_size in normalized)


def _text_info(item, *, lower_bound):
    """Resolve a text item to dict(lines=[(left, right)], y, size, anchor, content) or None."""
    node = item["node"]
    if item["tag"] != "text" or not item["ok"]:
        return None
    raw_size = item.get("size")
    size = 16.0 if raw_size is None else _length(raw_size)
    if not size or size <= 0:
        return None
    tspans = [c for c in node if _local(c) == "tspan"]
    multiline = any(c.get("x") is not None or c.get("dy") is not None for c in tspans)
    x = _first_number(node.get("x"))
    y = _first_number(node.get("y"))
    if x is None and tspans:
        x = _first_number(tspans[0].get("x"))
    if y is None and tspans:
        y = _first_number(tspans[0].get("y"))
    if x is None or y is None:
        return None
    if any(_prop(c, "fill") is not None for c in tspans):
        fill_override = True
    else:
        fill_override = False
    anchor = (item.get("anchor") or "start").strip().lower()
    if anchor not in {"start", "middle", "end"}:
        return None
    lines = []
    if multiline:
        segments = []
        if node.text and node.text.strip():
            segments.append((x, node.text, size))
        for c in tspans:
            cx = _first_number(c.get("x")) if c.get("x") is not None else x
            if cx is None:
                return None
            segments.append((cx, "".join(c.itertext()), _child_font_size(c, size)))
        for sx, content, seg_size in segments:
            content = re.sub(r"\s+", " ", content).strip()
            if not content:
                continue
            width = _text_width(content, seg_size, lower_bound=lower_bound)
            sx += item["tx"]
            if anchor == "start":
                lines.append((sx, sx + width))
            elif anchor == "middle":
                lines.append((sx - width / 2, sx + width / 2))
            else:
                lines.append((sx - width, sx))
    else:
        width = _single_line_width(node, size, lower_bound=lower_bound)
        if width is not None:
            sx = x + item["tx"]
            if anchor == "start":
                lines.append((sx, sx + width))
            elif anchor == "middle":
                lines.append((sx - width / 2, sx + width / 2))
            else:
                lines.append((sx - width, sx))
    if not lines:
        return None
    return dict(lines=lines, x=x + item["tx"], y=y + item["ty"], size=size, anchor=anchor,
                fill_override=fill_override, content=re.sub(r"\s+", " ", "".join(node.itertext())).strip())


def _bounds_issues(items, canvas):
    width, height = canvas
    for item in items:
        info = _text_info(item, lower_bound=True)
        if info is None:
            continue
        left = min(l for l, _ in info["lines"])
        right = max(r for _, r in info["lines"])
        label = info["content"][:40]
        if info["x"] < -10 or info["x"] > width + 10:
            yield item, f"Text {label!r} x={info['x']:g} lies outside the {width:g}x{height:g} canvas"
        elif info["y"] < 0 or info["y"] > height + 10:
            yield item, f"Text {label!r} y={info['y']:g} lies outside the {width:g}x{height:g} canvas"
        elif right > width + 20 or left < -20:
            yield item, (f"Text {label!r} (estimated {left:g}..{right:g}) overflows the "
                         f"{width:g}px canvas edge")


def _rect_box(item, canvas):
    """Absolute (x0, y0, x1, y1, inset); None when geometry cannot be resolved."""
    node = item["node"]
    if not item["ok"]:
        return None
    vals = {}
    for key, default, span in (("x", 0.0, canvas[0]), ("y", 0.0, canvas[1]),
                               ("width", None, canvas[0]), ("height", None, canvas[1])):
        raw = node.get(key)
        if raw is None:
            vals[key] = default
        elif raw.strip().endswith("%"):
            pct = _length(raw.strip()[:-1])
            vals[key] = None if pct is None else pct / 100.0 * span
        else:
            vals[key] = _length(raw)
        if vals[key] is None:
            return None
    inset = max(_length(node.get("rx")) or 0.0, _length(node.get("ry")) or 0.0)
    x0, y0 = vals["x"] + item["tx"], vals["y"] + item["ty"]
    return (x0, y0, x0 + vals["width"], y0 + vals["height"], inset)


def _solid_fill(item):
    """('none',) / ('solid', rgb) / ('unknown',) for a shape's fill."""
    value = item.get("fill")
    if value is None:
        return ("unknown",)  # defaults to black; do not guess
    value = value.strip().lower()
    if value == "none" or value == "transparent":
        return ("none",)
    rgb = _hex_rgb(value)
    return ("solid", rgb) if rgb else ("unknown",)


def _background_at(items, upto, point, canvas):
    """Topmost explicit solid colour behind `point`, or None if unidentifiable/unknown."""
    px, py = point
    for item in reversed(items[:upto]):
        tag = item["tag"]
        if tag not in _PAINTED or tag == "line":
            continue
        if tag == "rect":
            box = _rect_box(item, canvas)
            fill = _solid_fill(item)
            if fill[0] == "none":
                continue
            if box is None:
                return None
            x0, y0, x1, y1, inset = box
            if not (x0 + inset <= px <= x1 - inset and y0 + inset <= py <= y1 - inset):
                if x0 - 1 <= px <= x1 + 1 and y0 - 1 <= py <= y1 + 1:
                    return None  # inside the rounded-corner zone: uncertain
                continue
            opacity = item["opacity"]
            if fill[0] != "solid" or opacity is None or opacity < 1:
                return None
            return fill[1]
        if tag in {"circle", "ellipse", "image", "polygon", "polyline", "path", "use"}:
            if tag in {"polygon", "polyline", "path"} and _solid_fill(item)[0] == "none":
                continue
            box = None
            if tag == "image":
                rect_box = _rect_box(item, canvas)
                box = rect_box[:4] if rect_box else None
            elif tag in {"circle", "ellipse"}:
                node = item["node"]
                cx, cy = _length(node.get("cx") or "0"), _length(node.get("cy") or "0")
                rx = _length(node.get("r") or node.get("rx") or "")
                ry = _length(node.get("r") or node.get("ry") or "")
                if item["ok"] and None not in (cx, cy, rx, ry):
                    box = (cx - rx + item["tx"], cy - ry + item["ty"],
                           cx + rx + item["tx"], cy + ry + item["ty"])
            elif tag == "polygon" and item["ok"]:
                nums = [float(n) for n in re.findall(_NUM, item["node"].get("points", ""))]
                if len(nums) >= 6 and len(nums) % 2 == 0:
                    xs, ys = nums[0::2], nums[1::2]
                    box = (min(xs) + item["tx"], min(ys) + item["ty"],
                           max(xs) + item["tx"], max(ys) + item["ty"])
            elif tag == "path":
                box = _path_box(item)
            if box is not None and not (box[0] - 1 <= px <= box[2] + 1 and box[1] - 1 <= py <= box[3] + 1):
                continue
            return None  # shape covers point or extent unknown: refuse to guess
    return None


def _contrast_issues(items, canvas, has_css_fill):
    if has_css_fill:
        return
    for index, item in enumerate(items):
        if item["tag"] != "text":
            continue
        fg = _hex_rgb(item.get("fill"))
        info = _text_info(item, lower_bound=True)
        if fg is None or info is None or info["fill_override"] or not info["content"]:
            continue
        if item["opacity"] is None or item["opacity"] < 1:
            continue
        left = min(l for l, _ in info["lines"])
        right = max(r for _, r in info["lines"])
        py = info["y"] - 0.35 * info["size"]
        backgrounds = {_background_at(items, index, (px, py), canvas)
                       for px in ((left + right) / 2, left + 1, right - 1)}
        if len(backgrounds) != 1 or None in backgrounds:
            continue
        bg = next(iter(backgrounds))
        ratio = _contrast(fg, bg)
        minimum = svg_threshold(item["node"], info["size"])
        if ratio < minimum:
            yield item, (f"Text {info['content'][:40]!r} fill {item['fill'].strip()} on solid "
                         f"#{bg[0]:02X}{bg[1]:02X}{bg[2]:02X} has contrast {ratio:.2f}:1 (< {minimum:g}:1)")


def _css_has_fill(root):
    return any(_local(n) == "style" and "fill" in "".join(n.itertext()).lower()
               for n in root.iter(etree.Element))


def _static_block_issues(tree, root, *, slide_spec=None, allow_small_fonts=False):
    if __package__:
        from .svg_text import conversion_issues
    else:
        from svg_text import conversion_issues

    items = _walk(root)
    found = list(conversion_issues(root, items, slide_spec))
    canvas = _canvas_size(root)
    if canvas is None or allow_small_fonts:
        return found
    for item, message in _bounds_issues(items, canvas):
        found.append((item["node"], "FM-01", message))
    for item, message in _contrast_issues(items, canvas, _css_has_fill(root)):
        found.append((item["node"], "FM-04", message))
    return found


def _bbox_overlap(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def _path_box(item):
    d = item["node"].get("d", "")
    if not item["ok"] or re.search(r"[^MLCSQTZ0-9eE.,+\-\s]", d):
        return None
    nums = [float(n) for n in re.findall(_NUM, d)]
    if len(nums) < 4 or len(nums) % 2:
        return None
    xs, ys = nums[0::2], nums[1::2]
    return (min(xs) + item["tx"], min(ys) + item["ty"], max(xs) + item["tx"], max(ys) + item["ty"])


def _shape_box(item, canvas):
    """Occluding bounding box + overlap threshold, or None."""
    tag, node = item["tag"], item["node"]
    if not item["ok"]:
        return None
    if tag == "line":
        sw = _length(_prop(node, "stroke-width") or "")
        stroke = _prop(node, "stroke")
        if (not sw or sw < 2 or not stroke or stroke.strip().lower() in {"none", "transparent"}
                or item["opacity"] is None or item["opacity"] < 0.3):
            return None
        coords = [_length(node.get(k) or "0") for k in ("x1", "y1", "x2", "y2")]
        if None in coords:
            return None
        x1, y1, x2, y2 = coords
        h = sw / 2
        return (min(x1, x2) + item["tx"] - h, min(y1, y2) + item["ty"] - h,
                max(x1, x2) + item["tx"] + h, max(y1, y2) + item["ty"] + h), 0.10
    fill = _solid_fill(item)
    if fill[0] == "none" or item["opacity"] is None or item["opacity"] < 0.3:
        return None
    if tag == "rect":
        box = _rect_box(item, canvas)
        return (box[:4], 0.25) if box else None
    if tag in {"circle", "ellipse"}:
        cx, cy = _length(node.get("cx") or "0"), _length(node.get("cy") or "0")
        rx = _length(node.get("r") or node.get("rx") or "")
        ry = _length(node.get("r") or node.get("ry") or "")
        if None in (cx, cy, rx, ry):
            return None
        return (cx - rx + item["tx"], cy - ry + item["ty"], cx + rx + item["tx"], cy + ry + item["ty"]), 0.25
    if tag == "polygon":
        nums = [float(n) for n in re.findall(_NUM, node.get("points", ""))]
        if len(nums) < 6 or len(nums) % 2:
            return None
        xs, ys = nums[0::2], nums[1::2]
        return (min(xs) + item["tx"], min(ys) + item["ty"], max(xs) + item["tx"], max(ys) + item["ty"]), 0.25
    if tag == "path":
        box = _path_box(item)
        return (box, 0.25) if box else None
    return None


def _warning(path, page, item_node, tree, code, message):
    try:
        rel = re.sub(r"\{[^}]*\}", "", tree.getelementpath(item_node))
    except (ValueError, KeyError):
        rel = ""
    return {"slide_number": page, "file": str(path), "code": code, "message": message,
            "path": "/svg" if not rel or rel == "." else "/svg/" + rel}


FM05_MIN_CHARS = 40
FM05_EXEMPT_BLOCK_KINDS = {"quote", "svg_chart", "svg_diagram"}
_BASIC_SHAPES = {"line", "rect", "path", "circle", "polygon"}


def _load_spec_dict(spec):
    if isinstance(spec, dict):
        return spec
    if isinstance(spec, (str, Path)):
        try:
            loaded = json.loads(Path(spec).read_text(encoding="utf-8-sig"))
            return loaded if isinstance(loaded, dict) else None
        except (OSError, ValueError, RecursionError):
            return None
    return None


def _match_slide_spec(spec_data, file_path, page):
    if not isinstance(spec_data, dict):
        return None
    slides = spec_data.get("slides")
    if not isinstance(slides, list):
        return None
    for entry in slides:
        if not isinstance(entry, dict):
            continue
        if entry.get("output_svg") == file_path.name:
            return entry
        num = entry.get("slide_number")
        if page is not None and not isinstance(num, bool) and num == page:
            return entry
    return None


def _is_structural_slide(slide):
    layout = str(slide.get("layout_pattern") or "").strip().lower()
    page_type = str(slide.get("page_type") or "").strip().lower()
    return layout in STRUCTURAL or layout == "hero_cover" or page_type in STRUCTURAL


def _is_fm05_content_slide(slide_spec):
    if not isinstance(slide_spec, dict):
        return False
    if not any(k in slide_spec for k in ("layout_pattern", "page_type", "blocks")):
        return False
    if _is_structural_slide(slide_spec):
        return False
    blocks = slide_spec.get("blocks")
    if isinstance(blocks, list):
        for block in blocks:
            if isinstance(block, dict) and str(block.get("kind") or "").strip().lower() in FM05_EXEMPT_BLOCK_KINDS:
                return False
    return True


def _static_warnings_for_file(file_path, *, slide_spec=None, template_dir=""):
    if __package__:
        from .svg_text import readability_hints
    else:
        from svg_text import readability_hints

    match = re.fullmatch(r"slide_(\d+)", file_path.stem, re.I)
    page = int(match[1]) if match else None
    try:
        parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)
        with file_path.open("rb") as stream:
            tree = etree.parse(stream, parser)
    except etree.XMLSyntaxError:
        return []
    root = tree.getroot()
    canvas = _canvas_size(root) if root.tag in ("svg", "{http://www.w3.org/2000/svg}svg") else None
    if canvas is None:
        return []
    items = _walk(root)
    warnings = [_warning(file_path, page, node, tree, "FM-01", message)
                for node, message in readability_hints(items, _length)]
    texts = [(i, it) for i, it in enumerate(items) if it["tag"] == "text"]
    if template_dir:
        for _, item in texts:
            if template_dir in "".join(item["node"].itertext()):
                warnings.append(_warning(
                    file_path, page, item["node"], tree, "TEMPLATE_NAME_LEAK_WARNING",
                    f"Slide text contains the template directory name {template_dir!r}."))
    # FM-02: later opaque shape covering an earlier text.
    for i, item in texts:
        info = _text_info(item, lower_bound=True)
        if info is None or item["opacity"] is None:
            continue
        for later in items[i + 1:]:
            if later["tag"] not in {"rect", "circle", "ellipse", "polygon", "path", "line"}:
                continue
            shape = _shape_box(later, canvas)
            if shape is None:
                continue
            box, threshold = shape
            hit = False
            for left, right in info["lines"]:
                line_y = info["y"]
                t_box = (left, line_y - 0.75 * info["size"], right, line_y + 0.05 * info["size"])
                area = (t_box[2] - t_box[0]) * (t_box[3] - t_box[1])
                if area > 0 and _bbox_overlap(box, t_box) / area >= threshold:
                    hit = True
                    break
            if hit:
                warnings.append(_warning(
                    file_path, page, later["node"], tree, "FM-02",
                    f"Possible occlusion: <{later['tag']}> drawn after text {info['content'][:40]!r} "
                    "overlaps its estimated bounds"))
                break
    # FM-01: text sticking out of its enclosing card.
    for i, item in texts:
        info = _text_info(item, lower_bound=False)
        if info is None:
            continue
        right = max(r for _, r in info["lines"])
        left = min(l for l, _ in info["lines"])
        ref_x = {"start": left, "middle": info["x"], "end": right}[info["anchor"]]
        best = None
        for earlier in items[:i]:
            if earlier["tag"] != "rect" or earlier["parent"] is not item["parent"]:
                continue
            if _solid_fill(earlier)[0] == "none" and not earlier["node"].get("stroke"):
                continue
            box = _rect_box(earlier, canvas)
            if box is None:
                continue
            w, h = box[2] - box[0], box[3] - box[1]
            if w < 60 or h < 24 or (w >= canvas[0] * 0.95 and h >= canvas[1] * 0.95):
                continue
            if box[0] <= ref_x <= box[2] and box[1] <= info["y"] <= box[3]:
                if best is None or w * h < best[2] * best[3]:
                    best = (box[0], box[1], w, h, box[2])
        if best and (right > best[4] + 12 or left < best[0] - 12):
            over = max(right - best[4], best[0] - left)
            warnings.append(_warning(
                file_path, page, item["node"], tree, "FM-01",
                f"Possible card overflow: text {info['content'][:40]!r} extends ~{over:.0f}px "
                "past its enclosing card"))
    # FM-05: underfilled content slide (when spec identifies a non-exempt content slide).
    if _is_fm05_content_slide(slide_spec):
        visible_chars = sum(
            len(re.sub(r"\s+", "", "".join(it["node"].itertext())))
            for _, it in texts
            if it["opacity"] is None or it["opacity"] > 0
        )
        image_count = sum(1 for it in items if it["tag"] == "image")
        if visible_chars < FM05_MIN_CHARS and image_count == 0:
            warnings.append(_warning(
                file_path, page, root, tree, "FM-05",
                f"Underfilled content slide: only {visible_chars} visible text characters "
                f"(< {FM05_MIN_CHARS}) and no <image>; enrich content or add a visual"))
    # FM-06: density / vector overload.
    line_count = sum(1 for it in items if it["tag"] == "line")
    path_count = sum(1 for it in items if it["tag"] == "path")
    basic_shape_count = sum(1 for it in items if it["tag"] in _BASIC_SHAPES)
    for message in svg_density(root)["warnings"]:
        warnings.append(_warning(file_path, page, root, tree, "FM-06", message))
    vector_reasons = []
    if line_count > 40:
        vector_reasons.append(f"{line_count} <line> elements (> 40)")
    if path_count > 60:
        vector_reasons.append(f"{path_count} <path> elements (> 60)")
    if basic_shape_count > 75:
        vector_reasons.append(f"{basic_shape_count} basic shapes (> 75)")
    if vector_reasons:
        warnings.append(_warning(
            file_path, page, root, tree, "FM-06",
            f"Vector overload: {', '.join(vector_reasons)}; prefer a real chart or background asset"))
    return warnings


def _template_grounding_warnings(files, spec, svg_dir, templates_root):
    if __package__:
        from .template_audit import template_grounding_warnings
    else:
        from template_audit import template_grounding_warnings
    return template_grounding_warnings(files, spec, svg_dir, templates_root)


def collect_svg_static_warnings(path, *, spec=None, templates_root=ROOT / "templates") -> list[dict]:
    """Non-blocking FM-01/FM-02/FM-05/FM-06 heuristics for one SVG or a directory of SVGs.

    With ``spec`` also reports FM-05 underfill, unused template references and
    template directory names exposed in slide text.
    """
    path = Path(path)
    if path.is_dir():
        files = sorted(p for p in path.iterdir() if p.suffix.lower() == ".svg" and p.is_file())
    elif path.suffix.lower() == ".svg" and path.is_file():
        files = [path]
    else:
        raise FileNotFoundError(f"Expected an SVG file or directory at {path}")
    spec_data = _load_spec_dict(spec)
    theme = (spec_data or {}).get("theme")
    template_dir = ""
    if isinstance(theme, dict) and theme.get("source_type") == "user_template":
        template_dir = PureWindowsPath(str(theme.get("template_dir") or "").strip()).name
    warnings = []
    for file_path in files:
        match = re.fullmatch(r"slide_(\d+)", file_path.stem, re.I)
        page = int(match[1]) if match else None
        slide_spec = _match_slide_spec(spec_data, file_path, page)
        warnings.extend(_static_warnings_for_file(
            file_path, slide_spec=slide_spec, template_dir=template_dir))
    if spec is not None:
        svg_dir = path if path.is_dir() else path.parent
        warnings.extend(_template_grounding_warnings(files, spec, svg_dir, templates_root))
    return warnings


def collect_outline_warnings(path, *, sources_dir=None) -> list[dict]:
    """Non-blocking Stage 1 advice; never affects validate_outline()."""
    path = Path(path)
    warnings = []
    outline_data = None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(loaded, dict):
            outline_data = loaded
    except (OSError, ValueError, RecursionError):
        outline_data = None

    slide_count = 0
    if outline_data is not None:
        raw_count = outline_data.get("target_slide_count")
        if isinstance(raw_count, int) and not isinstance(raw_count, bool):
            slide_count = raw_count
        else:
            slides = outline_data.get("slides")
            if isinstance(slides, list):
                slide_count = len(slides)

    directory = Path(sources_dir) if sources_dir else path.parent / "01_sources"
    manifest = directory / "manifest.json"
    raw = path.parent / "00_raw"
    try:
        manifest_data = json.loads(manifest.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        manifest_data = None
    sources = manifest_data.get("sources") if isinstance(manifest_data, dict) else None
    if isinstance(sources, list) and len(sources) == 1:
        has_raw = raw.is_dir() and any(p.name != ".gitkeep" for p in raw.iterdir())
        if slide_count >= 6 or not has_raw:
            warnings.append({
                "file": str(path),
                "path": "$",
                "code": "SINGLE_SOURCE_WARNING",
                "message": (
                    "Only one source in 01_sources for a >=6-slide deck; "
                    "supplement at least one independent external verification source (S02)"
                    if (slide_count >= 6 and has_raw)
                    else "Only one source in 01_sources and no 00_raw drop-in inputs; "
                         "cross-verify key facts against multiple independent sources"
                ),
            })

    if outline_data is not None and slide_count >= 6:
        vs = outline_data.get("visual_strategy")
        if not isinstance(vs, dict):
            zero_media = True
        else:
            web_count = vs.get("web_photo_count", 0)
            ai_count = vs.get("ai_generate_count", 0)
            web_num = web_count if isinstance(web_count, int) and not isinstance(web_count, bool) else 0
            ai_num = ai_count if isinstance(ai_count, int) and not isinstance(ai_count, bool) else 0
            zero_media = (web_num == 0 and ai_num == 0)
        if zero_media:
            warnings.append({
                "file": str(path),
                "path": "$.visual_strategy",
                "code": "ZERO_MEDIA_WARNING",
                "message": (
                    f"Deck has {slide_count} slides (>= 6) with 0 web_photo_count and 0 ai_generate_count "
                    "in visual_strategy; plan 2-3 real/AI media slides unless the user explicitly requested "
                    "a vector-only deck at Gate 1"
                ),
            })

    return warnings


def collect_spec_warnings(path, *, outline=None) -> list[dict]:
    """Non-blocking Stage 3 advice; never affects validate_spec()."""
    path = Path(path)
    data = _load_spec_dict(path) or {}
    slides = data.get("slides")
    if not isinstance(slides, list) or not all(isinstance(slide, dict) for slide in slides):
        return []
    outline_slides = (_load_spec_dict(outline) or {}).get("slides")
    warnings = _motion_warnings(path, slides, data.get("motion"), outline_slides)
    for i, slide in enumerate(slides):
        if _is_structural_slide(slide):
            continue
        if (isinstance(outline_slides, list) and i < len(outline_slides)
                and isinstance(outline_slides[i], dict) and _is_structural_slide(outline_slides[i])):
            continue
        notes = slide.get("speaker_notes")
        length = len(re.sub(r"\s+", "", notes)) if isinstance(notes, str) else 0
        if length < MIN_SPEAKER_NOTES_CHARS:
            warnings.append({
                "file": str(path), "slide_number": i + 1,
                "path": f"$.slides[{i}].speaker_notes",
                "code": "SHORT_SPEAKER_NOTES_WARNING",
                "message": f"Speaker notes contain {length} non-whitespace characters. "
                           f"Provide at least {MIN_SPEAKER_NOTES_CHARS} for a content slide.",
            })
    return warnings


def _motion_warnings(path, slides, motion, outline_slides=None):
    warnings = _monotonous_motion_warnings(path, slides, motion)
    if not any("transition" in s or s.get("group_animations") for s in slides):
        return warnings
    if __package__:
        from .motion_audit import planned_warnings, warning_message
    else:
        from motion_audit import planned_warnings, warning_message
    chapters = outline_slides if isinstance(outline_slides, list) else []
    for issue in planned_warnings(slides, motion, chapters):
        number = issue["pages"][-1]
        field = "group_animations" if "groups" in issue else "transition"
        warnings.append({**issue, "file": str(path), "slide_number": number,
                         "path": f"$.slides[{number - 1}].{field}", "evidence": "plan",
                         "message": "Planned motion. " + warning_message(issue)})
    return warnings


def _monotonous_motion_warnings(path, slides, motion):
    if not isinstance(motion, dict) or len(slides) < 6:
        return []
    default_transition = str(motion.get("default_transition", "fade"))
    default_animation = str(motion.get("default_animation", "none"))
    if default_transition == "none" and default_animation == "none":
        return []
    if any(slide.get("group_animations") for slide in slides):
        return []
    transitions = {str(slide.get("transition", default_transition)) for slide in slides}
    animations = {str(slide.get("animation", default_animation)) for slide in slides}
    if len(transitions) != 1 or len(animations) != 1:
        return []
    return [{
        "file": str(path),
        "path": "$.motion",
        "code": "MONOTONOUS_MOTION_WARNING",
        "message": (
            f"All {len(slides)} slides share transition {next(iter(transitions))!r} and "
            f"animation {next(iter(animations))!r} with no per-slide overrides or "
            "group_animations; vary slide transition/animation (e.g. cover vs content vs "
            "ending) or add group_animations for differentiated native motion."
        ),
    }]


def _svg_file(path, *, expected_canvas=None, asset_root=None, allow_small_fonts=False, spec_data=None):
    match = re.fullmatch(r"slide_(\d+)", path.stem, re.I)
    page = int(match[1]) if match else None
    slide_spec = _match_slide_spec(spec_data, path, page)
    if page is None and slide_spec:
        page = slide_spec.get("slide_number")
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
    elif next(root.iter("{*}linearGradient", "{*}radialGradient"), None) is not None:
        try:
            for message in validate_svg_project_gradients(path):
                report("/svg", "GRADIENT", message)
        except (ParseError, LookupError, ValueError) as exc:
            report("/", "XML_PARSE", str(exc))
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
    for node, code, message in _static_block_issues(
            tree, root, slide_spec=slide_spec, allow_small_fonts=allow_small_fonts):
        relative = re.sub(r"\{[^}]*\}", "", tree.getelementpath(node))
        report("/svg" if node is root else "/svg/" + relative, code, message)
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


def _resolve_svg_inputs(spec, canvas, errors):
    expected = _normalize_canvas(canvas) if canvas is not None else None
    spec_data = spec
    if spec is not None:
        if isinstance(spec, dict):
            spec_canvas = _normalize_canvas(spec["canvas"])
        else:
            spec_path = Path(spec)
            spec_errors = []
            spec_data = _load(spec_path, spec_errors, "spec")
            errors.extend(spec_errors)
            if spec_errors:
                return None, None
            raw = spec_data["canvas"]
            spec_canvas = (raw["width_px"], raw["height_px"])
            if spec_canvas not in {(1280, 720), (1920, 1080)}:
                errors.append(Issue(spec_path, "$.canvas", "CANVAS", "Expected 1280x720 or 1920x1080"))
                return None, None
        if expected is not None and expected != spec_canvas:
            raise ValueError(f"Conflicting canvas {expected} and spec canvas {spec_canvas}")
        expected = spec_canvas
    return expected, spec_data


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
    expected_canvas, spec_data = _resolve_svg_inputs(spec, canvas, errors)
    if errors:
        return errors
    resolved_asset_root = Path(asset_root).resolve() if asset_root is not None else None
    for file in files:
        errors.extend(_svg_file(
            file,
            spec_data=spec_data,
            expected_canvas=expected_canvas,
            asset_root=resolved_asset_root,
            allow_small_fonts=allow_small_fonts,
        ))
    return errors


def _qa_asset_exists(report_path, raw_path):
    """Resolve only against the report, including legacy in-scope absolute paths."""
    report = report_path.absolute()
    directory = report.parent
    standard = directory.name == "05_qa" and report.name == "qa_report.json"
    allowed_root = (directory.parent if standard else directory).resolve()
    candidate = _inside(allowed_root, directory / raw_path)
    return candidate is not None and candidate.is_file()


def validate_qa(path, *, allow_pending=False, for_review=False):
    path = Path(path)
    if path.is_dir():
        direct = path / "qa_report.json"
        nested = path / "05_qa" / "qa_report.json"
        if nested.is_file():
            report_path = nested
        elif direct.is_file():
            report_path = direct
        else:
            raise FileNotFoundError(f"Expected qa_report.json or 05_qa/qa_report.json under {path}")
    elif path.is_file():
        report_path = path
    else:
        raise FileNotFoundError(f"Expected qa_report.json file or deck/05_qa directory at {path}")
    if not _qa_asset_exists(report_path, report_path.name):
        return [Issue(report_path, "$", "MISSING_FILE", "QA report missing or outside QA root")]
    errors = []
    data = _load(report_path, errors, "qa_report")
    if errors:
        return errors
    project = report_path.parent.parent if report_path.parent.name == "05_qa" else report_path.parent
    for other, message in versions.project_conflicts(
            project, exclude=report_path, expected=data["schema_version"],
            structural=allow_pending and data.get("status") == "pending_visual_review"):
        errors.append(Issue(other, "$.schema_version", "VERSION_MISMATCH", message))
    if data["schema_version"] in versions.MULTI and not errors:
        errors.extend(validate_spec(project / "03_spec.json", allow_unapproved=True))
    pages = data["pages"]
    if len(pages) != data["slide_count"]:
        errors.append(Issue(report_path, "$.slide_count", "COUNT",
                            f"Found {len(pages)} pages, expected {data['slide_count']}"))
    for i, page in enumerate(pages):
        if data.get("purpose") in {"pilot", "preview"}:
            if i and page["slide_number"] <= pages[i-1]["slide_number"]:
                errors.append(Issue(report_path, f"$.pages[{i}].slide_number", "SEQUENCE",
                                    "Expected unique original pages in ascending order"))
        elif page["slide_number"] != i + 1:
            errors.append(Issue(report_path, f"$.pages[{i}].slide_number", "SEQUENCE",
                                f"Expected {i + 1}, got {page['slide_number']}", i + 1))
    for field in ("pptx_path", "contact_sheet_path"):
        if not _qa_asset_exists(report_path, data[field]):
            errors.append(Issue(report_path, f"$.{field}", "MISSING_FILE",
                                f"File missing or outside QA root: {data[field]}"))
    actual_p0 = 0
    actual_p1 = 0
    has_blank = False
    for i, page in enumerate(pages):
        if not _qa_asset_exists(report_path, page["png_path"]):
            errors.append(Issue(report_path, f"$.pages[{i}].png_path", "MISSING_FILE",
                                f"Page PNG missing or outside QA root: {page['png_path']}", page["slide_number"]))
        if page["non_blank"] is not True:
            has_blank = True
            errors.append(Issue(report_path, f"$.pages[{i}].non_blank", "BLANK_PAGE",
                                f"Slide {page['slide_number']} is blank", page["slide_number"]))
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
    elif not allow_pending and not for_review and data["status"] != "passed":
        errors.append(Issue(report_path, "$.status", "QA_STATUS",
                            f"status must be 'passed' for final QA gate, got {data['status']!r} "
                            "(pass --allow-pending for intermediate states)"))
    if for_review and not errors:
        if not __package__:
            sys.path.insert(0, str(ROOT))
        from scripts.render_evidence import check_render
        try:
            check_render(project, data)
        except (OSError, ValueError, TypeError, KeyError, ParseError) as exc:
            errors.append(Issue(report_path, "$", "RENDER_EVIDENCE", str(exc)))
    if data["status"] == "passed" and not errors:
        if [r["slide_number"] for r in data["page_reviews"]] != [p["slide_number"] for p in pages]:
            errors.append(Issue(report_path, "$.page_reviews", "REVIEW_PAGES",
                                "Review each original page exactly once in order"))
        if not allow_pending:
            if not __package__:
                sys.path.insert(0, str(ROOT))
            from scripts.signoff import final_errors
            if report_path.resolve() != project.resolve() / "05_qa/qa_report.json" or data.get("purpose") != "final":
                errors.append(Issue(report_path, "$", "RELEASE_EVIDENCE",
                                    "A current registered final is required for sign-off"))
            else:
                for message in final_errors(project.resolve(), data):
                    errors.append(Issue(report_path, "$", "RELEASE_EVIDENCE", message))
    return errors


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    machine = "--json" in argv
    warnings = None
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
                                 help="Check the SVG canvas and report static slide and template warnings.")
            command.add_argument("--asset-root", type=Path, default=None,
                                 help="Allow relative image hrefs that resolve strictly within this directory.")
        elif name == "qa":
            command.add_argument("--for-review", action="store_true", help="Verify current pilot or final images")
            command.add_argument("--allow-pending", action="store_true",
                                 help="Allow intermediate QA statuses (pending_visual_review / needs_fix) "
                                      "to pass structural validation.")
    try:
        args = vars(parser.parse_args(argv))
        args.pop("json")
        handler = args.pop("handler")
        errors = handler(**args)
        status = int(bool(errors))
        if handler is validate_outline:
            warnings = collect_outline_warnings(args["path"], sources_dir=args.get("sources_dir"))
        elif handler is validate_spec:
            warnings = collect_spec_warnings(args["path"], outline=args.get("outline"))
        elif handler is validate_svg and args.get("spec") and not errors:
            warnings = collect_svg_static_warnings(args["path"], spec=args["spec"])
    except ValueError as exc:
        errors = [Issue(Path("validate.py"), "$", "CLI", str(exc))]
        status = 2
    except OSError as exc:
        errors = [Issue(Path(exc.filename or args["path"]), "$", "IO", str(exc))]
        status = 2
    if machine:
        payload = {"ok": not errors, "errors": [asdict(e) for e in errors]}
        if warnings is not None:
            payload["warnings"] = warnings
        print(json.dumps(payload, default=str))
        return status
    for warning in warnings or []:
        print(f"WARNING: {warning['file']} {warning['path']} [{warning['code']}] {warning['message']}",
              file=sys.stderr)
    if errors:
        for error in errors:
            page = f" slide {error.slide_number}" if error.slide_number is not None else ""
            print(f"{error.file}{page} {error.path} [{error.code}] {error.message}", file=sys.stderr)
    else:
        print(f"OK {args['path']}")
    return status


if __name__ == "__main__":
    sys.exit(main())
