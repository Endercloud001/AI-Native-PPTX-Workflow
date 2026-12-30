"""Validate outline commitments, slide plans and their approved inputs."""
from pathlib import Path
import re

from scripts import contract_versions as versions, media_evidence
from scripts.choreography import compile_groups
from scripts.contract_checks import CANVASES, Issue, _load, check_template_refs, style_digest
from scripts.project_io import digest

ROOT = Path(__file__).resolve().parents[1]
MEDIA_LAYOUT_PATTERNS = {"hero_photo", "split_media", "editorial_feature"}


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
        from scripts.template_duties import check_outline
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
        if not refs and slide["page_type"] not in versions.STRUCTURAL and not exempt:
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


def selection_digest(page):
    decision = page["layout_decision"]
    return digest({k: page[k] for k in ("slide_number", "action_title", "layout_pattern", "template_layout_ref", "blocks")}
                  | {k: decision.get(k) for k in ("layout_id", "assignments", "report_sha256")})


def check_layout_plan(spec: dict, *, deck=None) -> list[str]:
    """A production plan needs exactly one decision per page, including manual matches."""
    return _check_layout_plan(spec, deck, None)


def _check_layout_plan(spec, deck, checked):
    errors = []
    measurements = None
    for page in spec["slides"]:
        decision = page.get("layout_decision", {})
        if ("template_layout_ref" not in page or decision.get("mode") not in {"manual", "selected"}
                or not decision.get("layout_id", "").strip() or not decision.get("reason", "").strip()):
            errors.append(f"LAYOUT_DECISION slide {page['slide_number']}: select one layout and give a reason")
        elif decision["mode"] == "selected" and (
            not decision.get("report_sha256") or not decision.get("assignments")
            or decision.get("input_sha256") != selection_digest(page)
            or ("canvas" in spec and decision.get("style_sha256") != style_digest(spec))
        ):
            errors.append(f"STALE_LAYOUT slide {page['slide_number']}: remeasure and select again")
        elif (spec.get("schema_version") == "1.3" and decision["mode"] == "selected"
              and deck is not None):
            from scripts.template_measure import MeasurementBatch
            try:
                if measurements is None:
                    measurements = MeasurementBatch(deck, _checked=checked)
                measurements.selected(page)
            except (OSError, KeyError, TypeError, ValueError, IndexError) as exc:
                errors.append(f"STALE_LAYOUT slide {page['slide_number']}: {exc}")
    return errors


def validate_spec(path, *, outline=None, templates_root=ROOT / "templates", check_templates=False,
                  allow_unapproved=False, check_media=True):
    return load_spec(path, outline=outline, templates_root=templates_root, check_templates=check_templates,
                     allow_unapproved=allow_unapproved, check_media=check_media)[1]


def load_spec(path, *, outline=None, templates_root=ROOT / "templates", check_templates=False,
              allow_unapproved=False, check_media=True):
    """Return the checked snapshot and issues. None enables automatic user-template checks."""
    path = Path(path)
    errors = []
    data = _load(path, errors, "spec")
    if errors:
        return None, errors
    if data.get("schema_version") == "1.3":
        from scripts.font_pairing import theme_issues
        for issue in theme_issues(data["theme"]["fonts"]):
            if issue.code.endswith("_ERROR"):
                errors.append(Issue(path, "$.theme.fonts." + issue.location, issue.code, str(issue)))
    if check_templates is None:
        check_templates = data["theme"]["source_type"] == "user_template"
    slides = data["slides"]
    errors.extend(_numbering(path, slides))
    from scripts.numeric_evidence import check_numeric_plan
    for message in check_numeric_plan(data):
        errors.append(Issue(path, "$.slides", "NUMERIC_EVIDENCE", message))
    names = set()
    for i, slide in enumerate(slides):
        instruction = slide.get("author_notes", "").strip()
        if instruction and instruction in slide.get("speaker_notes", ""):
            errors.append(Issue(path, f"$.slides[{i}].speaker_notes", "AUTHOR_NOTES_LEAK",
                                "Remove the production instruction from speaker notes", i + 1))
        if "choreography" in slide:
            try:
                compile_groups(slide["choreography"])
            except ValueError as exc:
                errors.append(Issue(path, f"$.slides[{i}].choreography", "CHOREOGRAPHY", str(exc), i + 1))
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
            slots = media_evidence.slots_for(slide)
            if pattern in MEDIA_LAYOUT_PATTERNS and not slots:
                errors.append(Issue(path, f"$.slides[{i}].{field}", "IMAGE_SLOT_REQUIRED",
                                    f"layout_pattern {pattern!r} requires {field}", i + 1))
        except ValueError as exc:
            errors.append(Issue(path, f"$.slides[{i}].{field}", "IMAGE_SLOT", str(exc), i + 1))
    if data["schema_version"] in versions.MULTI and check_media and not errors:
        try:
            media_evidence.check_media(path.parent, data)
        except (OSError, ValueError) as exc:
            errors.append(Issue(path, "$.slides", "MEDIA_EVIDENCE", str(exc)))
    numbers = {s["slide_number"] for s in slides}
    if len(set(data["pilot_slides"])) > 3:
        errors.append(Issue(path, "$.pilot_slides", "PILOT", "Select at most three distinct pilot pages"))
    for i, number in enumerate(data["pilot_slides"]):
        if number not in numbers:
            errors.append(Issue(path, f"$.pilot_slides[{i}]", "PILOT", "Slide does not exist", int(number)))
    canvas = data["canvas"]
    if (canvas["width_px"], canvas["height_px"]) not in CANVASES:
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
    approved = None
    if outline:
        outline_path = Path(outline)
        if outline_path.resolve() != outline_path.absolute():
            return None, errors + [Issue(outline_path, "$", "GATE1", "Redirected outline")]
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
                from scripts.outline_approval import gate1_record
                try:
                    if outline_path.resolve() != (path.parent / "02_outline.json").resolve():
                        raise ValueError("Use this project's 02_outline.json")
                    gate = gate1_record(path.parent, other)
                    if other["schema_version"] == data["schema_version"] == versions.CANDIDATE:
                        approved = gate
                    # Reuse only the current approved project's fully checked live inputs.
                    checked = None
                    if (approved is not None and check_media and not errors and path.name == "03_spec.json"
                            and path.resolve() == path.absolute()):
                        checked = (other, data, approved)
                    for message in _check_layout_plan(data, path.parent, checked):
                        errors.append(Issue(path, "$.slides", "LAYOUT_DECISION", message))
                except (KeyError, ValueError, OSError, TypeError) as exc:
                    errors.append(Issue(outline_path, "$.approved_by_user", "GATE1",
                                        f"Repeat Gate 1 presentation and approval: {exc}"))
            from scripts.claim_evidence import check_claim_plan
            for message in check_claim_plan(other, data):
                errors.append(Issue(path, "$.slides", "CLAIM_EVIDENCE", message))
            if data["project_slug"] != other["project_slug"]:
                errors.append(Issue(path, "$.project_slug", "SLUG", f"Does not match {outline}"))
            if len(slides) != len(other["slides"]) or len(slides) != other["target_slide_count"]:
                errors.append(Issue(path, "$.slides", "COUNT", f"Slide count differs from {outline}"))
    if data["schema_version"] == versions.CANDIDATE and (not outline or not related):
        from scripts import template_duties
        check_spec = template_duties._check_spec if approved is not None else template_duties.check_spec
        errors.extend(Issue(path, "$.slides", "TEMPLATE_DUTY", message)
                      for message in check_spec(path.parent, other, data))
        if any(s.get("template_elements") or s.get("duty_refs") for s in slides):
            from scripts.template_contribution import check_declarations
            errors.extend(Issue(path, field, code, message, n) for n, field, code, message
                          in check_declarations(path.parent, other, data))
    return (None if errors else data), errors


# NFKC makes equivalent quantities comparable (e.g. ℃ becomes °C).
# Tokenize both pages so surrounding prose never becomes part of the unit.
_QUANTITY = re.compile(
    r"(?<![\d.+-])[+-]?\d+(?:\.\d+)?"
    r"(?:[%‰]|°[CF]?|[A-Za-zμΩ]+(?:/[A-Za-z]+)?|个百分点|"
    r"(?:平方|立方)?(?:[毫微纳厘千公兆]?[秒米瓦克升吨帕焦伏安赫]|公里|小时|分钟|"
    r"元|年|月|周|天|日|度|分|倍|人|次|个|件|组|页))?"
)


def _spoiler_match(phrases, visible, prompt):
    from difflib import SequenceMatcher

    quantities = set(_QUANTITY.findall(visible)) - set(_QUANTITY.findall(prompt))
    for phrase in phrases:
        if not re.fullmatch(r"[\u3400-\u9fff]+", phrase):
            if phrase in quantities:
                return phrase
            continue
        for text in re.findall(r"[\u3400-\u9fff]{4,}", visible):
            overlap = SequenceMatcher(None, phrase, text, autojunk=False).find_longest_match()
            if overlap.size >= max(4, .6 * min(len(phrase), len(text))):
                match = phrase[overlap.a:overlap.a+overlap.size]
                if match not in prompt:
                    return match


def _reveal_text(slides_dir, slide, groups):
    from scripts.project_io import local
    from scripts.slide_inputs import _painted_text
    from scripts.svg_media import read_svg

    number, name = slide["slide_number"], slide.get("output_svg")
    if slides_dir is None or name not in (f"slide_{number:02}.svg", f"slide_{number:03}.svg"):
        return {}
    try:
        root = read_svg(local(slides_dir / name))
        return {node.get("id"): list(_painted_text(node)) for node in root
                if isinstance(node.tag, str) and node.get("id") in groups}
    except (OSError, ValueError, SyntaxError):
        return {}  # SVG may not exist yet or be mid-edit. Remain advisory.


def check_cross_slide_spoilers(outline, spec, *, slides_dir=None):
    """Advisory only. Look back across at most five pages in the same chapter."""
    from scripts.claim_evidence import _leaves, _sections
    chapters = outline.get("slides")
    if not isinstance(chapters, list) or not all(isinstance(p, dict) and
            type(p.get("slide_number")) is int and isinstance(p.get("section"), str) for p in chapters):
        return []
    sections = _sections(outline)
    slides = {p["slide_number"]: p for p in spec["slides"] if type(p.get("slide_number")) is int}
    warnings, history = [], []
    for page in chapters:
        n = page["slide_number"]
        slide = slides.get(n, {})
        raw_blocks = slide.get("blocks")
        blocks = [b for b in raw_blocks if isinstance(b, dict)] if isinstance(raw_blocks, list) else []
        answers = list(_leaves(page.get("prediction_answers")))
        motion = slide.get("choreography")
        beats = motion.get("beats") if isinstance(motion, dict) else []
        quiz = (page.get("page_type") in ("prediction", "quiz")
                or slide.get("layout_pattern") in ("prediction", "quiz"))
        groups = []
        for beat in beats if isinstance(beats, list) else ():
            if not isinstance(beat, dict):
                continue
            swap = beat.get("swap_in_place")
            if (beat.get("intent") == "reveal_answer" or ((quiz or answers) and
                    (beat.get("intent") == "reveal_conclusion" or isinstance(swap, dict)))):
                if isinstance(swap, dict) and swap.get("in"):
                    groups.append(swap["in"])
                elif isinstance(beat.get("groups"), list):
                    groups.extend(beat["groups"])
        if answers or groups or quiz:
            answers.extend(_leaves([page.get("reveal"), slide.get("reveal"),
                *[b["content"].get("reveal") for b in blocks if isinstance(b.get("content"), dict)]]))
            # Keep the prompt separate. A repeated question can share most
            # of its wording with the answer without revealing the result.
            initial = motion.get("stage_0_visible", []) if isinstance(motion, dict) else []
            initial = initial if isinstance(initial, list) else []
            rendered = _reveal_text(slides_dir, slide, groups + initial) if groups else {}

            def texts(ids, *, omit=()):
                for key in ids:
                    if not isinstance(key, str):
                        continue
                    if key in rendered:
                        yield from _leaves(rendered[key])
                    else:
                        yield from _leaves([b.get("content") for b in blocks if b.get("block_id") == key],
                                           omit=omit)

            prompt = "\n".join(texts(initial, omit=("reveal",)))
            answers.extend(texts(groups))
            if groups and not answers and not rendered:
                # An authored answer block may precede its SVG group.
                # Never infer answers from arbitrary unmapped content.
                answers.extend(texts(["answer", "conclusion"]))
            phrases = [p for a in answers for p in
                       (*_QUANTITY.findall(a), *re.findall(r"[\u3400-\u9fff]{4,}", a))]
            for prior, visible in history[-5:]:
                if sections[prior] != sections[n]:
                    continue
                match = _spoiler_match(phrases, visible, prompt)
                if match:
                    warnings.append(dict(code="CROSS_SLIDE_SPOILER_WARNING", quiz_slide=n,
                                         spoiler_slide=prior, matched_phrase=match,
                                         message=f"Slide {prior} may reveal slide {n}: {match}"))
        history.append((n, "\n".join(_leaves([page.get("key_points"), page.get("must_show"),
            page.get("footer"), slide.get("footer"), *[b.get("content") for b in blocks]]))))
    return warnings
