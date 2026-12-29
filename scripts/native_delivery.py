"""Verify package text, notes and motion in the original page order."""
from pathlib import Path
import re
from lxml import etree
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx import Presentation
from pptx.oxml.ns import qn
from scripts.project_io import digest, file_digest, read
from scripts.template_contribution import audit_contributions
from scripts.template_skeleton import audit_directory
from scripts.template_layout import directory_kind, standalone_svg
from scripts.template_duties import verify_source


def compact(value):
    return "".join(value.split())


def _run_properties(slide):
    """Pair DrawingML runs with the same shape/index keys as iter_native_runs."""
    for shape in slide.element.iter(qn("p:sp"), qn("p:graphicFrame")):
        identity = shape.find(f"*/{qn('p:cNvPr')}")
        index = 0
        for paragraph in shape.iter(qn("a:p")):
            for run in paragraph.iterchildren(qn("a:r"), qn("a:fld")):
                index += 1
                yield (int(identity.get("id")), index), (shape, paragraph, run)


def _properties(slide, shape, paragraph, run):
    yield "run", run.find(qn("a:rPr"))
    ppr = paragraph.find(qn("a:pPr"))
    level = int(ppr.get("lvl", 0)) + 1 if ppr is not None else 1
    yield "paragraph", paragraph.find(f"{qn('a:pPr')}/{qn('a:defRPr')}")
    level_path = f"{qn(f'a:lvl{level}pPr')}/{qn('a:defRPr')}"
    placeholder = shape.find(".//" + qn("p:ph"))
    kind = "otherStyle"
    if placeholder is not None:
        kind = "titleStyle" if placeholder.get("type") in {"title", "ctrTitle"} else "bodyStyle"
    for name, node in [("shape", shape), ("layout", slide.slide_layout.element),
                       ("master", slide.slide_layout.slide_master.element)]:
        if name != "shape":
            if placeholder is None:
                break
            node = next((sp for sp in node.iter(qn("p:sp"))
                         if (ph := sp.find(".//" + qn("p:ph"))) is not None and
                         ph.get("idx", "0") == placeholder.get("idx", "0")), None)
            if node is None:
                continue
        yield name, node.find(f".//{qn('a:lstStyle')}/{level_path}")
        yield name, node.find(f".//{qn('a:lstStyle')}/{qn('a:defPPr')}/{qn('a:defRPr')}")
    master = slide.slide_layout.slide_master.element
    yield "master-style", master.find(f".//{qn('p:'+kind)}/{level_path}")


def _resolve_font(slide, nodes, script):
    lang, chain = "", []
    for origin, props in _properties(slide, *nodes):
        if props is None:
            continue
        lang = lang or props.get("altLang", "") or props.get("lang", "")
        font = props.find(qn("a:" + script))
        if font is None:
            continue
        face = font.get("typeface", "")
        chain.append(f"{origin}={face}")
        if not face:
            continue
        if not face.startswith("+"):
            return face, chain
        if face not in {"+mj-ea", "+mn-ea", "+mj-lt", "+mn-lt"}:
            return None, chain
        master = slide.slide_layout.slide_master
        try:
            theme = etree.fromstring(master.part.part_related_by(RT.THEME).blob,
                                     etree.XMLParser(resolve_entities=False, no_network=True))
        except (KeyError, ValueError, etree.XMLSyntaxError):
            return None, chain
        group = "majorFont" if face.startswith("+mj") else "minorFont"
        family = theme.find(".//" + qn("a:"+group))
        if family is None:
            return None, chain
        selector = "ea" if face.endswith("-ea") else "latin"
        item = family.find(qn("a:" + selector))
        chosen = item.get("typeface") if item is not None else None
        if not chosen and selector == "ea":
            script_id = {"ja": "Jpan", "ko": "Hang", "zh-tw": "Hant", "zh-hk": "Hant"}.get(
                lang.lower(), {"ja": "Jpan", "ko": "Hang"}.get(lang[:2].lower(), "Hans"))
            item = family.find(f"{qn('a:font')}[@script='{script_id}']")
            chosen = item.get("typeface") if item is not None else None
        chain.append(f"{group}/{selector}={chosen}")
        return chosen, chain
    return None, chain


_EAST_ASIAN = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\uf900-\ufaff\U00020000-\U000323af]")


def check_fonts(slide, number, measurement, runs, aliases=None):
    """Only measured text can prove its role. A decorative font elsewhere proves nothing."""
    by_id = dict(_run_properties(slide))
    slots = [("title", measurement["title_slot"]), *(("body", s) for s in measurement["slots"])]
    checks = []
    for role, slot in slots:
        expected = measurement["typography"][role]["family"]
        matches = {expected.casefold(), *(name.casefold() for name in (aliases or {}).get(role, []))}
        target = compact(slot["text"])
        candidates = [r for r in runs if r["slide_number"] == number and r["role"] == role and
                      (role == "title" or r["block_id"] == slot["block_id"])]
        text = "".join(compact(r["text"]) for r in candidates)
        start = text.find(target)
        if start < 0 or not target:
            raise ValueError(f"slide {number} {role} {slot['block_id']}: unresolved measured text {target!r}, expected {expected}")
        script = "ea" if _EAST_ASIAN.search(target) else "latin"
        cursor = 0
        for r in candidates:
            end = cursor + len(compact(r["text"]))
            part = text[max(cursor, start):min(end, start + len(target))]
            cursor = end
            if not part or (script == "ea" and not _EAST_ASIAN.search(part)):
                continue
            key = r["shape_id"], r["run_index"]
            actual, chain = _resolve_font(slide, by_id[key], script)
            if not actual or actual.casefold() not in matches:
                reason = "font mismatch" if actual else "font unresolved"
                raise ValueError(f"slide {number} shape {key[0]} run {key[1]} {role} {part!r}: "
                                 f"{reason}, expected {expected}, got {actual}, chain={chain}")
            checks.append(dict(role=role, shape_id=key[0], run_index=key[1], family=actual, chain=chain))
    return checks


def _font_runs(slide, number, annotations):
    from scripts.font_pairing import Run
    for (shape_id, index), nodes in _run_properties(slide):
        shape, _, run = nodes
        text = run.findtext(qn("a:t"), "")
        bold = next((p.get("b") in {"1", "true"} for _, p in _properties(slide, *nodes)
                     if p is not None and "b" in p.attrib), False)
        group = shape.getparent()
        card = group.getroottree().getpath(group) if group.tag == qn("p:grpSp") else ""
        source = annotations.get((number, shape_id, index), {})
        role = source.get("role", "")
        card = source.get("card_id") or card
        ea = _resolve_font(slide, nodes, "ea")[0] if _EAST_ASIAN.search(text) else None
        latin = _resolve_font(slide, nodes, "latin")[0] if not ea or re.search("[a-zA-Z0-9]", text) else None
        location = f"shape {shape_id} run {index}"
        if ea:
            part = "".join(_EAST_ASIAN.findall(text)) if latin and latin != ea else text
            yield Run(location, ea, part, bold, role, card)
        if latin and latin != ea:
            yield Run(location, latin, _EAST_ASIAN.sub(" ", text) if ea else text, bold, role, card)


def audit_font_pairing(doc, spec, numbers, native_text=None):
    """Use original page numbers even for a pilot subset."""
    from scripts.font_pairing import check_runs, theme_issues
    annotations = {(r["slide_number"], r["shape_id"], r["run_index"]): r
                   for r in (native_text or {}).get("runs", [])}
    issues = list(theme_issues(spec["theme"]["fonts"]))
    for number, slide in zip(numbers, doc.slides, strict=True):
        issues.extend(check_runs(_font_runs(slide, number, annotations), number))
    return issues


def inspect_package(deck, package, numbers, *, native_text=None, legacy=False):
    deck, package = Path(deck).resolve(), Path(package).resolve()
    if not package.is_relative_to(deck):
        raise ValueError("Expected this project's package")
    outline, spec = read(deck/"02_outline.json"), read(deck/"03_spec.json")
    doc = Presentation(package)
    numbers = list(numbers)
    if len(doc.slides) != len(numbers) or len(set(numbers)) != len(numbers):
        raise ValueError("Package page mapping mismatch")
    pairing = [] if legacy else audit_font_pairing(doc, spec, numbers, native_text)
    blockers = [str(i) for i in pairing if i.code.endswith("_ERROR")]
    if blockers:
        raise ValueError(" | ".join(blockers))
    pages = []
    measurements = None
    for position, (number, slide) in enumerate(zip(numbers, doc.slides), 1):
        plan, source = spec["slides"][number-1], outline["slides"][number-1]
        text = [p.text for p in slide._element.iter(qn("a:t")) if p.text]
        expected = [source["action_title"], *source["key_points"], *source.get("must_show", []),
                    *source.get("prediction_answers", [])]
        for phrase in expected:
            if compact(phrase) not in compact("".join(text)):
                raise ValueError(f"slide {number}: missing native text {phrase}")
        notes = slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else ""
        if not notes.strip() or notes != plan.get("speaker_notes", "").replace("\r\n", "\n"):
            raise ValueError(f"slide {number}: native notes differ")
        fonts = sorted({node.get("typeface") for tag in ("a:ea", "a:latin")
                        for node in slide._element.iter(qn(tag)) if node.get("typeface")})
        if plan.get("layout_decision", {}).get("mode") == "selected":
            from scripts.template_measure import MeasurementBatch
            if measurements is None:
                measurements = MeasurementBatch(deck)
            row = measurements.selected(plan)
            if legacy:
                families = {row["typography"][k]["family"].casefold() for k in ("body", "title")}
                if not families <= {f.casefold() for f in fonts}:
                    raise ValueError(f"slide {number}: measured font missing from package")
            else:
                if native_text is None:
                    from scripts.native_text import audit_native_text
                    native_text = audit_native_text(doc, [(n, deck / "04_slides" / spec["slides"][n-1]["output_svg"])
                                                           for n in numbers])
                from scripts.template_measure import archive_path
                meta = read(archive_path(deck, plan["layout_decision"]["report_sha256"]))["fonts"]
                check_fonts(slide, number, row, native_text["runs"], {k: v["aliases"] for k, v in meta.items()})
            measurement = row
        if not fonts:
            raise ValueError(f"slide {number}: no native font assignments")
        row = dict(slide_number=number, position=position, native_runs=len(text), fonts=fonts,
                   notes_sha256=digest(notes), timing=slide._element.find(qn("p:timing")) is not None)
        if plan.get("group_animations") and not row["timing"]:
            raise ValueError(f"slide {number}: missing action")
        from scripts.template_measure import directory_page, structure
        if (plan.get("duty_refs") and plan["layout_decision"]["mode"] == "selected"
                and directory_page(deck, outline, plan)):
            duty = structure(outline, plan)
            kind = directory_kind(standalone_svg(verify_source(deck, duty)), read(deck / duty["calibration"]))
            row["toc"] = audit_directory(doc, position, source, dict(measurement, skeleton_kind=kind))
        warnings = [str(i) for i in pairing if i.page in {None, number}]
        if warnings:
            row["font_warnings"] = warnings
        pages.append(row)
    evidence = audit_contributions(deck, package=doc, numbers=numbers)
    if evidence["errors"]:
        raise ValueError(" | ".join(evidence["errors"]))
    return dict(pages=pages, contribution=evidence["pages"], pptx_sha256=file_digest(package))
