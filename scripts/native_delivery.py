"""Verify package text, notes and motion in the original page order."""
from pathlib import Path
from pptx import Presentation
from pptx.oxml.ns import qn
from scripts.approvals import digest, read
from scripts.release_evidence import file_digest
from scripts.template_contribution import audit_contributions
from scripts.template_skeleton import audit_native_toc


def compact(value):
    return "".join(value.split())


def inspect_package(deck, package, numbers):
    deck, package = Path(deck).resolve(), Path(package).resolve()
    if not package.is_relative_to(deck):
        raise ValueError("Expected this project's package")
    outline, spec = read(deck/"02_outline.json"), read(deck/"03_spec.json")
    doc = Presentation(package)
    numbers = list(numbers)
    if len(doc.slides) != len(numbers) or len(set(numbers)) != len(numbers):
        raise ValueError("Package page mapping mismatch")
    pages = []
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
            from scripts.template_measure import selected_measurement
            row = selected_measurement(deck, plan)
            families = {row["typography"][k]["family"].casefold() for k in ("body", "title")}
            if not families <= {f.casefold() for f in fonts}:
                raise ValueError(f"slide {number}: measured font missing from package")
        if not fonts:
            raise ValueError(f"slide {number}: no native font assignments")
        row = dict(slide_number=number, position=position, native_runs=len(text), fonts=fonts,
                   notes_sha256=digest(notes), timing=slide._element.find(qn("p:timing")) is not None)
        if plan.get("group_animations") and not row["timing"]:
            raise ValueError(f"slide {number}: missing action")
        if source["page_type"] == "toc" and plan.get("duty_refs") and plan["layout_decision"]["mode"] == "selected":
            row["toc"] = audit_native_toc(package, position, source["action_title"], source["key_points"])
        pages.append(row)
    evidence = audit_contributions(deck, package=package, numbers=numbers)
    if evidence["errors"]:
        raise ValueError(" | ".join(evidence["errors"]))
    return dict(pages=pages, contribution=evidence["pages"], pptx_sha256=file_digest(package))
