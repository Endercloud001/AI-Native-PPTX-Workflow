"""Validate deck boundaries. Public validate_* functions return lists of Issue.

JSON locations use zero-based indices. Slide numbers identify the expected page
position even when the declared number is wrong. I/O errors propagate to main.
"""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import re
import sys
from xml.etree.ElementTree import ParseError

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from scripts import contract_versions as versions
from scripts.visual_diversity import diversity_warnings
from scripts.contract_checks import Issue, _inside, _load, check_template_refs, is_structural_slide, optional_plan
from scripts.plan_validation import MEDIA_LAYOUT_PATTERNS, load_spec, validate_outline, validate_spec
from scripts.svg_validation import (
    ALLOWED_IMAGE_SUFFIXES, FM05_EXEMPT_BLOCK_KINDS, FM05_MIN_CHARS, FONT_SIZE_TAGS, MIN_FONT_SIZE,
    TEXT_TAGS, collect_small_font_warnings, static_warnings, svg_files, validate_svg,
)

STRUCTURAL = versions.STRUCTURAL
MIN_SPEAKER_NOTES_CHARS = 25


def collect_svg_static_warnings(path, *, spec=None, templates_root=ROOT / "templates") -> list[dict]:
    """Non-blocking FM-01/FM-02/FM-05/FM-06 heuristics for one SVG or a directory of SVGs.

    With ``spec`` also reports FM-05 underfill, unused template references and
    template directory names exposed in slide text.
    """
    path = Path(path)
    files = svg_files(path)
    warnings = static_warnings(files, spec)
    warnings.extend(diversity_warnings(files))
    if spec is not None:
        from scripts.template_audit import template_grounding_warnings
        svg_dir = path if path.is_dir() else path.parent
        warnings.extend(template_grounding_warnings(files, spec, svg_dir, templates_root))
    return warnings


def collect_outline_warnings(path, *, sources_dir=None) -> list[dict]:
    """Non-blocking Stage 1 advice; never affects validate_outline()."""
    path = Path(path)
    warnings = []
    outline_data = optional_plan(path)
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

    if outline_data and outline_data.get("schema_version") == versions.CANDIDATE:
        from scripts.template_duties import duties, select_pilot
        try:
            pilot = select_pilot(outline_data, deck=path.parent) if duties(outline_data) else None
        except (KeyError, TypeError, AttributeError, ValueError):
            pilot = None  # validate_outline reports malformed input separately.
        if pilot and pilot["next_step"] != "prepare_pilot":
            warnings.append({
                "file": str(path),
                "path": "$.visual_strategy.template_duties",
                "code": "PILOT_COVERAGE_WARNING",
                "message": (f"No 2–3 pages cover all required duties. Best {pilot['pilot_slides']} "
                            f"misses {pilot['missing']}. Revisit the mapping before Gate 1."),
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
            icons = vs.get("icon_count", 0) if isinstance(vs, dict) else 0
            advice = ""
            if (outline_data.get("scenario") == "live_talk" and slide_count >= 10
                    and (type(icons) is not int or icons < 6)):
                advice = (". Fewer than 6 planned icons. Explain the visual strategy at Gate 1 "
                          "or plan distinct icons with scripts/icon_catalog.py search and key diagrams "
                          "from references/diagram-patterns.md")
            warnings.append({
                "file": str(path),
                "path": "$.visual_strategy",
                "code": "ZERO_MEDIA_WARNING",
                "message": (
                    f"Deck has {slide_count} slides (>= 6) with 0 web_photo_count and 0 ai_generate_count "
                    "in visual_strategy; plan 2-3 real/AI media slides unless the user explicitly requested "
                    "a vector-only deck at Gate 1" + advice
                ),
            })

    if outline_data and outline_data.get("schema_version") == "1.3":
        from scripts.layout_diversity import template_warnings
        warnings.extend(template_warnings(path, outline_data))
    return warnings


def collect_spec_warnings(path, *, outline=None, templates_root=None) -> list[dict]:
    """Non-blocking Stage 3 advice; never affects validate_spec()."""
    path = Path(path)
    data = optional_plan(path) or {}
    slides = data.get("slides")
    if not isinstance(slides, list) or not all(isinstance(slide, dict) for slide in slides):
        return []
    from scripts.layout_diversity import layout_warnings, template_warnings
    plan = optional_plan(outline if outline is not None else path.parent / "02_outline.json") or {}
    outline_slides = plan.get("slides") if isinstance(plan.get("slides"), list) else []
    warnings = _motion_warnings(path, slides, data.get("motion"), outline_slides)
    if data.get("schema_version") == "1.3":
        from scripts.density import deck_homogeneity_warnings
        chapters = {p.get("slide_number"): p.get("page_type") for p in outline_slides or []
                    if isinstance(p, dict) and type(p.get("slide_number")) is int}
        pages = [dict(p, page_type=chapters.get(p["slide_number"])) for p in slides
                 if type(p.get("slide_number")) is int]
        warnings.extend(dict(w, file=str(path), path="$.slides")
                        for w in deck_homogeneity_warnings({"slides": pages}, path.parent / "04_slides"))
        from scripts.plan_validation import check_cross_slide_spoilers
        spoilers = check_cross_slide_spoilers(plan, data, slides_dir=path.parent / "04_slides")
        warnings.extend(dict(w, file=str(path), path="$.slides") for w in spoilers)
        warnings.extend(layout_warnings(path, slides, plan))
        warnings.extend(template_warnings(path, plan, templates_root))
    if data.get("schema_version") == "1.3" and isinstance(data.get("theme"), dict):
        from scripts.font_pairing import theme_issues
        fonts = data["theme"].get("fonts")
        if isinstance(fonts, dict):
            warnings.extend(dict(file=str(path), path="$.theme.fonts." + i.location,
                                 code=i.code, message=str(i)) for i in theme_issues(fonts)
                            if i.code.endswith("_WARNING"))
    for i, slide in enumerate(slides):
        if is_structural_slide(slide):
            continue
        if (isinstance(outline_slides, list) and i < len(outline_slides)
                and isinstance(outline_slides[i], dict) and is_structural_slide(outline_slides[i])):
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
    from scripts.motion_audit import planned_warnings, warning_message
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


def _qa_asset_exists(report_path, raw_path):
    """Resolve only against the report, including legacy in-scope absolute paths."""
    report = report_path.absolute()
    directory = report.parent
    standard = directory.name == "05_qa" and report.name == "qa_report.json"
    allowed_root = (directory.parent if standard else directory).resolve()
    candidate = _inside(allowed_root, directory / raw_path)
    return candidate is not None and candidate.is_file()


def validate_qa(path, *, allow_pending=False, for_review=False):
    from scripts.score_commit import heads
    target = Path(path).resolve()
    root = target if target.is_dir() else target.parent
    if root.name == "05_qa":
        root = root.parent
    if allow_pending or for_review or not (root / "06_output/review").is_dir():
        return _validate_qa(path, allow_pending=allow_pending, for_review=for_review)
    for _ in range(2):
        try:
            snapshot = heads(root)
            errors = _validate_qa(path)
            if errors or heads(root) == snapshot:
                return errors
        except (ValueError, OSError) as exc:
            return [Issue(target, "$", "RELEASE_EVIDENCE", str(exc))]
    return [Issue(target, "$", "CONFLICT", "Release evidence changed during verification")]


def _validate_qa(path, *, allow_pending=False, for_review=False, rendered=None):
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
    if data["schema_version"] == versions.CANDIDATE:
        from scripts.project_io import local
        if local(project / "06_output/review/score-intent.json").exists():
            errors.append(Issue(report_path, "$", "INCOMPLETE_SCORE",
                                "Incomplete score commit. Retry the original review request."))
    for other, message in versions.project_conflicts(
            project, exclude=report_path, expected=data["schema_version"],
            structural=allow_pending and data.get("status") == "pending_visual_review"):
        errors.append(Issue(other, "$.schema_version", "VERSION_MISMATCH", message))
    # Recovery already ran the strict superset of this structural check at Gate 2.
    if rendered is not None and rendered.release.deck != project.resolve():
        raise ValueError("Mismatched release inspection")
    if data["schema_version"] in versions.MULTI and not errors and rendered is None:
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
            from scripts.signoff import final_errors, _final_errors
            if report_path.resolve() != project.resolve() / "05_qa/qa_report.json" or data.get("purpose") != "final":
                errors.append(Issue(report_path, "$", "RELEASE_EVIDENCE",
                                    "A current registered final is required for sign-off"))
            else:
                messages = (final_errors(project.resolve(), data) if rendered is None else
                            _final_errors(rendered, data))
                for message in messages:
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
        elif handler is validate_svg and (not errors or any(
                e.code in {"DISPLAY_FONT_IN_BODY_ERROR", "FAUX_BOLD_ON_LIGHT_FONT_ERROR"} for e in errors)):
            warnings = collect_svg_static_warnings(args["path"], spec=args.get("spec"))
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
