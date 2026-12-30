"""1.3 per-page template provenance, measured structure and native media evidence."""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
from io import BytesIO
from pathlib import Path
import re
from zipfile import BadZipFile

from lxml import etree
from PIL import Image
from pptx.exc import PythonPptxError

from scripts.project_io import local, read
from scripts.layout_geometry import _difference, _normalized, _read_svg
from scripts.svg_media import image_data as _media, original_image_digests, read_svg as _svg
from scripts.template_contribution_visible import paint_order, visibility
from scripts.template_duties import duties, verify_source
from scripts.template_layout import layout_canvas


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


class _Originals:
    """One outline index per check. Keep only verified paths and image digests."""
    def __init__(self, deck):
        self.deck = deck
        self.paths = {}
        self.media = {}
        self.elements = {}

    def element_images(self, path, resize):
        # Preserve order and multiplicity. Only a resize needs the decoded bytes.
        if resize:
            return [_media(node, path, path.parent.parent) for node in _svg(path).iter("{*}image")]
        if path not in self.elements:
            self.elements[path] = tuple((h, None) for h in original_image_digests(path))
        return self.elements[path]

    def lookup(self, duty):
        key = duty["duty_id"]
        if key not in self.paths:
            self.paths[key] = verify_source(self.deck, duty)
        path = self.paths[key]
        if path not in self.media:
            self.media[path] = frozenset(original_image_digests(path))
        return path, self.media[path]


def _element(originals, duty, entry):
    original, original_media = originals.lookup(duty)
    library = original.parent.parent
    ref = entry["element_ref"]
    if not re.fullmatch(r"elements/[^/\\:]+\.svg", ref):
        raise ValueError(f"Expected a library-relative SVG element, got {ref!r}")
    path = local(library / ref)
    images = originals.element_images(path, entry.get("resize_px"))
    if entry.get("adapted_object") and (
            duty["reuse"] != "adapted" or not duty.get("reason", "").strip() or "resize_px" in entry):
        raise ValueError("adapted_object requires approved adaptation with reason and no bitmap resize")
    if any(h not in original_media for h, _ in images):
        raise ValueError(f"{ref} contains media absent from {original.name}")
    if entry.get("resize_px") and len(images) != 1:
        raise ValueError("resize_px requires a single original bitmap")
    return path, images


def check_declarations(deck, outline, spec):
    """Check source identity and file confinement before a slide is authored."""
    yield from _declarations(_Originals(deck), outline, spec)


def _declarations(originals, outline, spec):
    index = {d["duty_id"]: d for d in duties(outline or {})}
    for i, page in enumerate(spec["slides"]):
        n = page["slide_number"]
        refs = page.get("duty_refs", [])
        entries = page.get("template_elements", [])
        layout = page.get("template_layout_ref")
        if refs and layout and not any(index.get(key, {}).get("role") == "structure"
                                       and index[key]["source"]["template_layout_ref"] == layout
                                       for key in refs):
            yield n, f"$.slides[{i}].template_layout_ref", "LAYOUT_REF", "No matching structural duty"
        for j, row in enumerate(entries):
            field = f"$.slides[{i}].template_elements[{j}]"
            key = row["duty_id"]
            d = index.get(key)
            if not d or key not in refs or n not in d["target_slides"] or d["role"] == "style":
                yield n, field, "TEMPLATE_DUTY", f"Unexpected element owner {key!r}"
                continue
            try:
                _element(originals, d, row)
            except (ValueError, OSError, etree.XMLSyntaxError) as exc:
                yield n, field, "ELEMENT_REF", f"{key} {row['element_ref']}: {exc}"
        for key in refs:
            d = index.get(key)
            if d and d["role"] == "element" and not any(e["duty_id"] == key for e in entries):
                yield n, f"$.slides[{i}].template_elements", "ELEMENT_REF", f"No declared element for {key}"


def _native_media(package, numbers):
    from pptx import Presentation

    def walk(shapes):
        for shape in shapes:
            if shape.shape_type == 6:
                yield from walk(shape.shapes)
            elif shape.shape_type == 13:
                # Reading the blip through its drawing relationship is essential:
                # unused zip members cannot prove which bytes appear on this page.
                yield shape.name, _sha(shape.image.blob)

    native = {}
    doc = Presentation(str(package)) if isinstance(package, (str, Path)) else package
    for n, slide in zip(numbers, doc.slides, strict=True):
        try:
            native[n] = Counter(walk(slide.shapes))
        except (KeyError, ValueError, OSError, AttributeError) as exc:
            raise ValueError(f"slide {n} NATIVE_MEDIA: broken image relationship") from exc
    return native


def _resized_digest(original, size):
    width, height = size
    if min(size) < 1 or width * height > 16_777_216:
        raise ValueError("Invalid resize_px")
    with Image.open(BytesIO(original)) as source:
        output = BytesIO()
        source.resize((width, height), Image.Resampling.LANCZOS).save(output, format="PNG")
    return _sha(output.getvalue())


def _match_media(entry, original, marker, slide, native, used):
    current = list(marker.iter("{*}image"))
    if len(current) != len(original):
        raise ValueError("MEDIA: number of element images differs from original")
    rows = []
    for (source, raw), image in zip(original, current):
        if image in used:
            raise ValueError("MEDIA: image already credited to another declaration")
        used.add(image)
        try:
            svg_hash, svg_raw = _media(image, slide, slide.parent)
            expected = _resized_digest(raw, entry["resize_px"]) if entry.get("resize_px") else source
            if expected != svg_hash:
                raise ValueError("original → SVG digest mismatch")
        except (OSError, ValueError) as exc:
            raise ValueError(f"MEDIA: {exc}") from exc
        name = image.get("id")
        try:
            with Image.open(BytesIO(svg_raw)) as bitmap:
                alpha = bitmap.convert("RGBA").getchannel("A").getextrema()
        except OSError:  # SVG images require the host to establish visibility.
            alpha = (0, 255)
        row = dict(id=name, source_sha256=source, svg_sha256=svg_hash, alpha=alpha,
                   resize_px=entry.get("resize_px"), native_sha256=None)
        if native is not None:
            candidates = [(k, h) for (k, h), count in native.items()
                          if count and h == svg_hash and (not name or k == name)]
            if not candidates:
                raise ValueError(f"NATIVE_MEDIA: {name!r} lacks matching picture relationship and bytes")
            native[candidates[0]] -= 1
            row["native_sha256"] = candidates[0][1]
        rows.append(row)
    return rows


def _layout_result(deck, page, duty, slide, marker, order):
    """Text anchors and uncalibrated geometry require the independent comparison."""
    reason = visibility(order, marker)
    if reason in {"DUPLICATE_BASE", "HIDDEN", "OCCLUDED"}:
        return "none", reason
    if duty["role"] == "style":
        return "review", "STYLE_REFERENCE"
    if not duty.get("calibration"):
        return "review", "NO_CALIBRATION"
    calibration = read(deck / duty["calibration"])
    assignments = page.get("layout_decision", {}).get("assignments", {})
    if not assignments:
        return "review", "NO_SLOT_MAPPING"
    size = layout_canvas(calibration["canvas"])
    try:
        boxes = _read_svg(slide)
    except ValueError:
        return "review", "UNCERTAIN"
    identifiers = set(marker.xpath("descendant-or-self::*/@data-block-id"))
    slots = calibration["layout"]["slots"]
    unknown = False
    for slot in slots:
        key = slot["slot_id"]
        block = assignments.get(key)
        if block not in boxes or block not in identifiers:
            unknown = True
        elif _difference(_normalized(slot["rect"], size), boxes[block]):
            if duty["reuse"] == "adapted":
                if page.get("layout_decision", {}).get("semantic_override"):
                    return "review", "SEMANTIC_OVERRIDE"
                return "review", "ADAPTED_GEOMETRY"
            raise ValueError(f"LAYOUT_DRIFT: slot {key} block {block}")
    # Even exact rectangles do not prove reading order, a retained symbol or timing.
    return "review", "TEXT_OR_UNKNOWN" if unknown else "COMPARE_FEATURES"


def _status(reason):
    if reason in {"HIDDEN", "DUPLICATE_BASE", "OCCLUDED", "MISSING"}:
        return "none"
    return "verified" if reason == "VISIBLE" else "review"


def _evidence(originals, slide, duty, entry, marker, order, native, used):
    path, images = _element(originals, duty, entry)
    if entry.get("adapted_object"):
        if any(True for _ in marker.iter("{*}image")):
            raise ValueError("MEDIA: a vector rebuild may not contain undeclared images")
        images = []
    media = _match_media(entry, images, marker, slide, native, used)
    reason = visibility(order, marker)
    if media:
        reasons = []
        for image, m in zip(marker.iter("{*}image"), media, strict=True):
            visible = visibility(order, image)
            low, high = m["alpha"]
            if high == 0:
                visible = "HIDDEN"
            elif low < 255 and visible == "VISIBLE":
                visible = "UNCERTAIN"
            reasons.append(visible)
        reason = min(reasons, key=lambda x: ("none", "review", "verified").index(_status(x)))
    if reason == "VISIBLE":
        if duty["reuse"] == "adapted":
            reason = "ADAPTED"
        elif not images:
            reason = "COMPARE_VECTOR"
        elif native is None:
            reason = "AWAITING_PACKAGE"
        elif any(not m["id"] for m in media):
            reason = "AMBIGUOUS_PICTURE"
    return dict(element_ref=entry["element_ref"], element_sha256=_sha(path.read_bytes()),
                adapted_object=entry.get("adapted_object"),
                status=_status(reason), reason=reason, media=media)


def _page(originals, page, index, native, known, brand):
    deck = originals.deck
    number = page["slide_number"]
    name = page["output_svg"]
    if name not in (f"slide_{number:02}.svg", f"slide_{number:03}.svg"):
        raise ValueError("Unexpected output_svg path")
    slide = local(deck / "04_slides" / name)
    root = _svg(slide)
    order = paint_order(root)
    refs = page.get("duty_refs", [])
    markers, carriers = defaultdict(list), defaultdict(list)
    errors, rows, used, adapted = [], [], set(), set()
    legacy = Counter(f"{brand}/{Path(ref).stem}" for ref in page.get("element_refs", []))
    for node in root.iter(etree.Element):
        key = node.get("data-duty-id")
        element = node.get("data-template-ref")
        layout = node.get("data-template-layout")
        if key is None and element is not None and legacy[element]:
            legacy[element] -= 1
            continue
        if key is None and element is None and layout is None:
            continue
        if key not in refs or key not in index:
            errors.append(f"UNDECLARED_DUTY line {node.sourceline}: {key!r} {element!r}")
            continue
        duty = index[key]
        source = duty["source"]
        expected = f"{source['template_id']}/{source['template_layout_ref']}"
        if layout is not None and layout != expected:
            errors.append(f"LAYOUT_SOURCE {key}: {layout!r} != {expected!r}")
        if element is not None:
            markers[key, element].append(node)
        else:
            carriers[key].append(node)
    for key, count in legacy.items():
        if count:
            errors.append(f"MARKER {key} missing {count} legacy occurrence(s)")
    for key in refs:
        if key not in index or number not in index[key]["target_slides"]:
            errors.append(f"DUTY: unexpected {key!r}")
            continue
        duty = index[key]
        elements = []
        row = dict(duty_id=key, source=duty["source"], reuse=duty["reuse"], role=duty["role"],
                   status="none", reason="MISSING", elements=elements)
        rows.append(row)
        for entry in page.get("template_elements", []):
            if entry["duty_id"] != key:
                continue
            expected = f"{duty['source']['template_id']}/{Path(entry['element_ref']).stem}"
            stack = markers[key, expected]
            if object_id := entry.get("adapted_object"):
                candidates = root.xpath("descendant-or-self::*[@id=$name]", name=object_id)
                if (len(candidates) != 1 or object_id in adapted or stack
                        or candidates[0].get("data-template-ref") is not None):
                    errors.append(f"MARKER {key}: need one unclaimed object {object_id}")
                    continue
                adapted.add(object_id)
                stack = candidates
            if not stack:
                errors.append(f"MARKER {key}: missing {expected}")
                continue
            try:
                elements.append(_evidence(originals, slide, duty, entry, stack.pop(0), order, native, used))
            except (OSError, ValueError, etree.XMLSyntaxError) as exc:
                errors.append(f"{key} {expected}: {exc}")
        if duty["role"] == "element":
            if carriers[key]:
                errors.append(f"UNDECLARED {key}: extra carrier without element marker")
            if elements:
                worst = min(elements, key=lambda e: ("none", "review", "verified").index(e["status"]))
                row.update(status=worst["status"], reason=worst["reason"])
        elif len(carriers[key]) != 1:
            errors.append(f"MARKER {key}: expected one structural or style carrier")
        else:
            marker = carriers[key][0]
            if not marker.get("data-template-layout"):
                errors.append(f"LAYOUT_SOURCE {key}: missing original page marker")
            try:
                status, reason = _layout_result(deck, page, duty, slide, marker, order)
                row.update(status=status, reason=reason)
            except ValueError as exc:
                errors.append(f"{key}: {exc}")
    for (key, element), remaining in markers.items():
        if remaining:
            errors.append(f"UNDECLARED {key}: {len(remaining)} extra {element!r} marker(s)")
    for image in root.iter("{*}image"):
        if image not in used:
            try:
                digest, _ = _media(image, slide, slide.parent)
                if digest in known:
                    errors.append(f"UNDECLARED template MEDIA {image.get('id')!r} on line {image.sourceline}")
            except (OSError, ValueError) as exc:
                errors.append(f"MEDIA: {exc}")
    if native is not None:
        credited = {m["svg_sha256"] for row in rows for e in row["elements"] for m in e["media"]}
        for (name, digest), count in native.items():
            if count and digest in (known | credited):
                errors.append(f"UNDECLARED native template MEDIA {name!r}")
    return dict(slide_number=number, duties=rows), list(dict.fromkeys(errors))


def _style_context(node):
    from scripts.layout_geometry import _properties
    chain = [_properties(n) for n in (node, *node.iterancestors())]
    props = {}
    for attrs in reversed(chain):
        props.update((k, v) for k, v in attrs.items() if v != "inherit")
    return props, chain


def _visual_lines(frame):
    """Use the same line starts and running baseline as native conversion."""
    from scripts.svg_validation import _length
    from svg_finalize.flatten_tspan import _is_new_line_tspan, compute_line_positions

    def runs(node):
        if node.text:
            yield node, node.text
        for child in node:
            if isinstance(child.tag, str):
                if child.getparent() is frame and _is_new_line_tspan(child):
                    yield child, None
                elif child.get("dx") is not None:
                    yield child, ""  # Cursor advance, including before nested content.
                yield from runs(child)
            if child.tail:
                yield node, child.tail

    def position(node, x, y):
        if any(_length(node.get(k, "0")) is None for k in ("x", "y", "dx", "dy")):
            raise ValueError("semantic_override: unresolved text margins")
        return compute_line_positions(frame, node, x, y)

    x, y = position(frame, 0, 0)
    line = []
    for node, text in runs(frame):
        if text is None:
            if line:
                yield x, y, line
            x, y = position(node, x, y)
            line = []
        else:
            line.append((node, text))
    if line:
        yield x, y, line


def _override_run(node, text, fonts, height, is_title):
    from scripts.layout_geometry import _transform
    from scripts.native_runs import MIN_PT
    from scripts.ppt_master_runtime import _split_font_stack
    from scripts.svg_validation import _length
    from scripts.typeset import _face, role_font
    from svg_to_pptx.drawingml.text_properties import parse_project_font_weight

    props, chain = _style_context(node)
    role = "title" if is_title else props.get("data-text-role", "body").strip().lower().replace("-", "_")
    if role in {"code", "command", "mono"}:
        key = "mono"
    elif role in {"title", "heading", "heading_cjk", "heading_latin"}:
        key = "heading"
    else:
        key = "body"
    family = fonts.get(role) if role in {"display_cjk", "display_latin"} else None
    families = _split_font_stack(family or role_font(fonts, key, text))
    actual = _split_font_stack(props.get("font-family", ""))
    if not actual or actual[0].casefold() not in {f.casefold() for f in families}:
        raise ValueError(f"semantic_override: changed {key} font")
    size = _length(props.get("font-size", "16"))
    if not size or not 0 < size <= height:
        raise ValueError("semantic_override: invalid font size")
    bold = parse_project_font_weight(props.get("font-weight", "400")).value
    font = _face(dict(family=actual[0], size_px=size, weight=700 if bold else 400))
    if not font:
        raise ValueError("semantic_override: cannot measure font")
    effective_size = size
    for attrs in chain:
        effective_size = _transform((0, 0, effective_size, effective_size), attrs.get("transform"))[3]
    if text.strip() and effective_size * .75 < MIN_PT.get(role, 12):
        raise ValueError(f"semantic_override: {role} font size below native minimum")
    return font, size, chain


def _native_line_runs(line, fonts, width, height, is_title):
    """Preserve style ownership, then measure the runs that DrawingML joins."""
    from svg_to_pptx.drawingml.context import ConvertContext
    from svg_to_pptx.drawingml.elements import _coalesce_text_runs, _override_run_attrs
    from svg_to_pptx.drawingml.hyperlinks import hyperlink_run_metadata
    from svg_to_pptx.drawingml.text_properties import normalize_project_text_segments
    from svg_to_pptx.drawingml.utils import parse_font_family, parse_svg_length

    ctx = ConvertContext(viewport_width=width, viewport_height=height)
    space = "{http://www.w3.org/XML/1998/namespace}space"
    text = dict(normalize_project_text_segments([
        (_style_context(node)[0].get(space, "default"), raw) for node, raw in line]))
    runs = []
    for i, (node, raw) in enumerate(line):
        if i not in text and raw:
            continue
        attrs = {"font_size": 16, "fill_raw": "#000000"}
        for parent in reversed([node, *node.iterancestors()]):
            attrs = _override_run_attrs(attrs, parent, ctx)
            href = parent.get("href") or parent.get("{http://www.w3.org/1999/xlink}href")
            if href:
                attrs.update(hyperlink_run_metadata(ctx, href))
        if raw == "":
            dx = parse_svg_length(node.get("dx"), percent_base=width, font_size=attrs["font_size"])
            if dx:
                runs.append(dict(text=" ", _inline_dx=dx))
            continue
        # Validate each declared role before any adjacent formats merge.
        metrics = _override_run(node, text[i], fonts, height, is_title)
        runs.append(dict(attrs, text=text[i], metrics=metrics))
    return _coalesce_text_runs(runs, parse_font_family(fonts["body"], ctx.primary_language), ctx)


def _line_ink(line, fonts, width, height, is_title):
    """Compute advances and occupied ink separately, including negative dx."""
    from svg_to_pptx.drawingml.text_properties import drawingml_letter_spacing
    from svg_to_pptx.drawingml.utils import split_project_text_clusters

    cursor = extent = 0
    boxes = []
    for run in _native_line_runs(line, fonts, width, height, is_title):
        if "_inline_dx" in run:
            cursor += run["_inline_dx"]
            continue
        font, size, chain = run["metrics"]
        spacing = drawingml_letter_spacing(run.get("letter_spacing", 0)) / 75
        shift = size * run.get("baseline_shift", 0) / 100000
        clusters = split_project_text_clusters(run["text"]) if spacing else [run["text"]]
        for pos, part in enumerate(clusters):
            if pos:
                cursor += spacing
            if part.strip():
                l, t, r, b = font.getbbox(part, anchor="ls")
                boxes.append((cursor+l, t-shift, r-l, b-t, chain))
            cursor += font.getlength(part)
            extent = max(extent, cursor)
    return extent, boxes


def _override_text(frame, props, fonts, canvas, title):
    from scripts.layout_geometry import _transform

    width, height = layout_canvas(canvas)
    is_title = title and "".join("".join(frame.itertext()).split()) == "".join(title.split())
    anchor = {"start": 0, "middle": .5, "end": 1}.get(props.get("text-anchor", "start"))
    if anchor is None:
        yield "semantic_override: invalid text anchor"
        return
    scale = width / 1280
    for x, y, line in _visual_lines(frame):
        extent, boxes = _line_ink(line, fonts, width, height, is_title)
        for left, top, w, h, chain in boxes:
            box = (x - anchor*extent + left, y+top, w, h)
            for attrs in chain:
                transform = attrs.get("transform")
                if transform and "transform-origin" in attrs:
                    raise ValueError("semantic_override: unsupported transform origin")
                box = _transform(box, transform)
            left, top, w, h = box
            if not (64*scale <= left < left+w <= width-64*scale
                    and 48*scale <= top < top+h <= height-24*scale):
                yield "semantic_override: text outside safe margins"


def _text_strokes(root):
    """The native fill iterator omits outline-only glyphs."""
    from scripts.layout_geometry import _painted, _properties

    for frame in root.iter("{*}text"):
        for owner in frame.iter(etree.Element):
            if not any((part or "").strip() for part in [owner.text, *(c.tail for c in owner)]):
                continue
            nodes = [owner, *owner.iterancestors()]
            chain = [_properties(n) for n in nodes]
            # Evaluate the stroke independently of the fill, including
            # effective stroke width, channel opacity and group visibility.
            chain[0]["fill"] = "none"
            if _painted(nodes, chain):
                yield owner


def _override_style(root, theme, canvas, title=None):
    from copy import deepcopy
    from scripts.ppt_master_runtime import ensure_ppt_master_on_path
    from scripts.template_contribution_visible import _solid

    ensure_ppt_master_on_path()
    from svg_to_pptx.drawingml.text_properties import (
        iter_visible_text_styles, materialize_project_text_metrics,
    )

    # Apply native declaration-site metrics before splitting visual rows.
    # Retain the lxml proxies while the converter keys its maps by id().
    # The authored tree and the approved source must remain untouched.
    root = deepcopy(root)
    etree.strip_tags(root, etree.Comment, etree.PI)
    nodes = list(root.iter(etree.Element))
    try:
        materialize_project_text_metrics(root)
        fills = {owner for _, owner, _ in iter_visible_text_styles(root)}
        strokes = set(_text_strokes(root))
    except ValueError as exc:
        yield f"semantic_override: unresolved text style: {exc}"
        return
    palette = {v.lower() for v in theme["palette"].values() if isinstance(v, str)}
    for style in root.iter("{*}style"):
        if re.search(r"(?i)\b(?:fill|stroke|stop-color|font(?:-family|-size|-weight)?|transform|text-anchor|letter-spacing|baseline-shift)\s*:",
                     "".join(style.itertext())):
            yield "semantic_override: cannot verify stylesheet overrides of palette, fonts or geometry"
    gradients = {f"url(#{n.get('id')})" for n in root.iter("{*}linearGradient")
                 if n.get("id") and n.find("{*}stop") is not None}
    graphics = {"rect", "circle", "ellipse", "line", "path", "polyline", "polygon", "stop"}
    for node in nodes:
        tag = etree.QName(node).localname
        if tag != "text" and tag not in graphics and node not in fills and node not in strokes:
            continue
        props, _ = _style_context(node)
        if tag == "text":
            try:
                yield from _override_text(node, props, theme["fonts"], canvas, title)
            except ValueError as exc:
                yield str(exc)
        paints = []
        if tag == "stop":
            paints.append(props.get("stop-color", "#000000"))
        else:
            if tag in graphics or node in strokes:
                paints.append(props.get("stroke", "none"))
            if (tag in graphics and tag != "line") or node in fills:
                paints.append(props.get("fill", "#000000"))
        for paint in paints:
            if paint not in gradients and paint.lower() not in {"none", "transparent"} and _solid(paint) not in palette:
                yield f"semantic_override: {tag} outside approved palette"


def audit_contributions(deck, *, package=None, numbers=None):
    """Return page-local evidence only. A structural comparison still needs review."""
    deck = Path(deck).resolve()
    outline, spec = read(deck / "02_outline.json"), read(deck / "03_spec.json")
    if spec.get("schema_version") != "1.3" or outline.get("schema_version") != "1.3":
        raise ValueError("Contribution audit requires matching 1.3 contracts")
    pages = {p["slide_number"]: p for p in spec["slides"]}
    numbers = list(pages) if numbers is None else list(numbers)
    if len(set(numbers)) != len(numbers) or not numbers or set(numbers) - pages.keys():
        raise ValueError("Invalid original slide selection")
    index = {d["duty_id"]: d for d in duties(outline)}
    known, errors, output = set(), [], []
    scoped = {"slides": [pages[n] for n in numbers]}
    originals = _Originals(deck)
    for n, field, code, message in _declarations(originals, outline, scoped):
        errors.append(f"slide {n} {code} {field}: {message}")
    for key, duty in index.items():
        for n in set(numbers).intersection(duty["target_slides"]):
            if duty["required"] and key not in pages[n].get("duty_refs", ()):
                errors.append(f"slide {n} DUTY: missing {key}")
            try:
                _, hashes = originals.lookup(duty)
                known.update(hashes)
            except (OSError, ValueError, etree.XMLSyntaxError) as exc:
                errors.append(f"slide {n} SOURCE {key}: {exc}")
    try:
        native = _native_media(package, numbers) if package else {}
    except (OSError, ValueError, KeyError, BadZipFile, PythonPptxError, etree.XMLSyntaxError) as exc:
        native = {}
        errors.append(f"NATIVE_MEDIA: {exc}")
    brand = spec["theme"].get("template_dir", "")
    for n in numbers:
        try:
            page, issues = _page(originals, pages[n], index, native.get(n), known, brand)
            if pages[n].get("layout_decision", {}).get("semantic_override"):
                svg = _svg(local(deck / "04_slides" / pages[n]["output_svg"]))
                issues.extend(_override_style(svg, spec["theme"], spec["canvas"], pages[n]["action_title"]))
            output.append(page)
            errors.extend(f"slide {n} {message}" for message in issues)
        except (OSError, ValueError, etree.XMLSyntaxError) as exc:
            errors.append(f"slide {n}: {exc}")
    return {"pages": output, "errors": list(dict.fromkeys(errors))}
