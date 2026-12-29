"""T19. Read-only, advisory comparison of chapter plans and native presentation order."""

import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sys
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from lxml.etree import XMLSyntaxError
from pptx import Presentation
from pptx.exc import PackageNotFoundError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import contract_versions, motion_units
from scripts.choreography import expected_events
from scripts.project_io import local, read
from scripts.render_evidence import current_build
from scripts.slide_selection import parse_slide_selection
from scripts.contract_versions import STRUCTURAL


P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
# Native effect options in pptx_transitions.py omit dir for these values.
IMPLICIT_DIRECTION = {"pull": "l", "cover": "l", "wipe": "l", "reveal": "l", "split": "out"}
OPPOSITE = {"l": "r", "r": "l", "u": "d", "d": "u", "lu": "rd", "rd": "lu",
            "ld": "ru", "ru": "ld", "in": "out", "out": "in"}


def _motion_branch(root, name):
    # A fallback describes the same event for an older host.
    tag = P + name
    for path in (tag, f"{MC}AlternateContent/{MC}Choice/{tag}",
                 f"{MC}AlternateContent/{MC}Fallback/{tag}"):
        branch = root.find(path)
        if branch is not None:
            return branch
    return None


def _transition(root):
    transition = _motion_branch(root, "transition")
    if transition is not None:
        for node in transition:
            if isinstance(node.tag, str) and node.tag not in (P + "sndAc", P + "extLst"):
                family = node.tag.rsplit("}", 1)[-1]
                direction = node.get("dir", IMPLICIT_DIRECTION.get(family))
                return ("uncover" if family == "pull" else family), direction
    return "none", None


def _automatic_entrances(root):
    # One preset row per native group. A fly-in has several child behaviors for one target.
    timing = _motion_branch(root, "timing")
    if timing is None:
        return 0
    total = 0
    for row in timing.iter(P + "cTn"):
        if row.get("presetClass") != "entr" or row.get("nodeType") not in {"afterEffect", "withEffect"}:
            continue
        if any(parent.get("nodeType") == "interactiveSeq" for parent in row.iterancestors(P + "cTn")):
            continue
        total += 1
    return total


def native_motion(root):
    """Extract one slide's effects from its presentation-order XML element."""
    transition, direction = _transition(root)
    timing = _motion_branch(root, "timing")
    observed = motion_units.observe(root, timing)
    return {"transition": transition, "direction": direction, "units": observed,
            "clicks": observed.get("clicks", 0),
            "automatic_entrances": _automatic_entrances(root)}


def _warnings(pages):
    run = []
    for page in pages:
        if page["automatic_entrances"] >= 5:
            yield {"code": "EXCESSIVE_AUTO_ENTRANCE_WARNING", "pages": [page["slide_number"]],
                   "groups": page["automatic_entrances"]}
        if not page["section"] or not page["page_type"] or page["page_type"] in STRUCTURAL:
            run.clear()
            continue
        if run and (run[-1]["section"] != page["section"] or
                    run[-1]["slide_number"] + 1 != page["slide_number"]):
            run.clear()
        if run and page["direction"] and OPPOSITE.get(run[-1]["direction"]) == page["direction"]:
            yield {"code": "DIRECTION_REVERSAL_WARNING",
                   "pages": [run[-1]["slide_number"], page["slide_number"]],
                   "directions": [run[-1]["direction"], page["direction"]]}
        run.append(page)
        window = run[-5:]
        if len(window) == 5 and all(a["transition"] != b["transition"]
                                    for a, b in zip(window, window[1:])):
            yield {"code": "FREQUENT_TRANSITION_WARNING",
                   "pages": [p["slide_number"] for p in window], "changes": 4}


def _plan(slide, motion, chapter):
    default = motion.get("default_transition", "fade") if isinstance(motion, dict) else "none"
    config = motion if isinstance(motion, dict) else {}
    trigger = config.get("animation_trigger", "after-previous")
    animation = slide.get("animation", config.get("default_animation", "none"))
    groups = slide.get("group_animations", {})
    # A global animation can affect undeclared SVG groups. Only count explicit groups here.
    declared = groups.values() if isinstance(groups, dict) else ()
    auto = 0
    for group in declared:
        rows = group.get("effects", [group]) if isinstance(group, dict) else []
        for row in rows if isinstance(rows, list) else ():
            if not isinstance(row, dict):
                continue
            effect = row.get("effect", animation)
            if (effect == "auto" or str(effect).startswith("entrance_")) and row.get(
                    "trigger", trigger) in ("after-previous", "with-previous"):
                auto += 1
    return {"slide_number": slide["slide_number"], "section": chapter.get("section"),
            "page_type": chapter.get("page_type"), "transition": slide.get("transition", default),
            "automatic_entrances": auto, "direction": None}


def planned_warnings(slides, motion, outline_slides):
    # validate.py also calls this for invalid specs. Leave malformed fields to schema diagnostics.
    chapters = {p["slide_number"]: p for p in outline_slides or []
                if isinstance(p, dict) and type(p.get("slide_number")) is int
                and isinstance(p.get("section"), str) and isinstance(p.get("page_type"), str)}
    pages = [_plan(s, motion, chapters.get(s["slide_number"], {})) for s in slides
             if type(s.get("slide_number")) is int]
    return list(_warnings(pages))


def native_summary(spec, outline, numbers, effects):
    """Use observed effects for warnings, keeping plan values separate for comparison."""
    planned = {p["slide_number"]: p for p in spec["slides"]}
    chapters = {p["slide_number"]: p for p in outline.get("slides", [])}
    pages = []
    issues = []
    errors = []
    for n, actual in zip(numbers, effects, strict=True):
        actual = dict(actual)
        observed = actual.pop("units", {})
        declared = planned[n].get("choreography")
        if declared and expected_events(declared) != observed.get("events", []):
            errors.append(dict(code="CHOREOGRAPHY_MISMATCH", pages=[n],
                               detail="native click targets or order differ from beats"))
        for finding in motion_units.lint(planned[n], chapters.get(n, {}), observed):
            strict = declared and declared.get("policy") == "all_units_on_click"
            if ((strict and finding["code"] == "ASYMMETRIC_CLICK0_PEER_WARNING")
                    or (declared and finding["code"] == "BULK_QUIZ_REVEAL_ERROR")):
                errors.append(finding)
            else:
                issues.append(finding)
        plan = _plan(planned[n], spec.get("motion"), chapters.get(n, {}))
        pages.append({"slide_number": n, "section": plan["section"], "page_type": plan["page_type"],
                      "planned_transition": plan["transition"],
                      "planned_automatic_entrances": plan["automatic_entrances"], **actual})
    return {"pages": pages, "transition_count": sum(p["transition"] != "none" for p in pages),
            "warnings": list(_warnings(pages)) + issues, "errors": errors}


def warning_message(warning):
    numbers = ", ".join(map(str, warning["pages"]))
    if "detail" in warning:
        detail = warning["detail"]
    elif "groups" in warning:
        detail = f"{warning['groups']} automatic entrance groups"
    elif "changes" in warning:
        detail = f"{warning['changes']} consecutive changes of transition type"
    else:
        detail = "opposite transition directions " + " -> ".join(warning["directions"])
    return f"Original slide(s) {numbers}: {detail}."


def _index(data, label):
    pages = {}
    for row in data["slides"]:
        n = row["slide_number"]
        if type(n) is not int or n < 1 or n in pages:
            raise ValueError(f"{label}: duplicate or invalid slide_number {n!r}")
        pages[n] = row
    if not pages:
        raise ValueError(f"{label}: empty slide list")
    return pages


def _playback(record, digest, numbers):
    if record is None:
        return {"status": "not_supplied"}
    data = read(record)
    if not isinstance(data, dict) or data.get("kind") != "host_playback":
        raise ValueError("Playback kind must be host_playback")
    extra = data.keys() - {"kind", "host", "method", "pptx_sha256", "observations"}
    if extra:
        raise ValueError(f"Unknown playback fields: {sorted(extra)}")
    if data.get("host") not in ("WPS", "PowerPoint", "LibreOffice"):
        raise ValueError("Unknown playback host")
    if data.get("pptx_sha256") != digest:
        raise ValueError("Playback pptx_sha256 does not match this package")
    if not isinstance(data.get("method"), str) or not data["method"].strip():
        raise ValueError("Missing playback method and clock reference")
    if not isinstance(data.get("observations"), list) or not data["observations"]:
        raise ValueError("Missing playback observations")
    rows = []
    for index, item in enumerate(data["observations"], 1):
        if not isinstance(item, dict):
            raise ValueError(f"Invalid playback observation {index}")
        extra = item.keys() - {"slide_number", "answer", "answer_ms", "explanation", "explanation_ms"}
        if extra:
            raise ValueError(f"Unknown observation fields: {sorted(extra)}")
        n = item.get("slide_number")
        if type(n) is not int or n not in numbers:
            raise ValueError(f"Observation {index}: slide_number {n!r} missing from package")
        for field in ("answer", "explanation"):
            if not isinstance(item.get(field), str) or not item[field].strip():
                raise ValueError(f"Slide {n}: missing playback {field}")
            ms = item.get(field + "_ms")
            if type(ms) is not int or ms < 0:
                raise ValueError(f"Slide {n}: {field}_ms must be a nonnegative integer")
        delta = item["answer_ms"] - item["explanation_ms"]
        rows.append({**item, "delta_ms": delta, "early": delta < 0})
    return {"status": "reported_not_verified", "host": data["host"], "method": data["method"],
            "observations": rows}


def _project_file(deck, path):
    path = local(path.absolute())
    if not path.is_relative_to(deck):
        raise ValueError(f"Input outside project: {path.name}")
    return path


def audit(deck, package, slides, playback):
    deck = deck.resolve()
    package = _project_file(deck, package or deck / "06_output/deck.pptx")
    if playback is not None:
        playback = _project_file(deck, playback)
    raw = read(deck / "02_outline.json")
    spec = read(deck / "03_spec.json")
    contract_versions.require_current(deck)
    outline = _index(raw, "02_outline.json")
    planned = _index(spec, "03_spec.json")
    if planned.keys() != outline.keys():
        raise ValueError("Different original pages in outline and spec")
    if "motion" in spec and not isinstance(spec["motion"], dict):
        raise ValueError("Expected a motion object in 03_spec.json")
    build = current_build(deck, package)
    numbers = build["pages"] if build else sorted(outline)
    if slides is not None:
        requested = parse_slide_selection(slides)
        if build and numbers != requested:
            raise ValueError(f"--slides differs from original pages in build: {numbers}")
        numbers = requested
    if missing := set(numbers) - outline.keys():
        raise ValueError(f"Missing original pages: {sorted(missing)}")
    content = local(package).read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    if build and digest != build["pptx_sha256"]:
        raise ValueError("Package changed during audit")
    native = Presentation(BytesIO(content))
    if len(native.slides) != len(numbers):
        raise ValueError("Package length disagrees with original pages. Supply --slides for subsets.")
    for n in numbers:
        plan = outline[n]
        if not isinstance(plan.get("section"), str) or not plan["section"].strip():
            raise ValueError(f"Missing section on slide {n}")
        if plan.get("page_type") not in STRUCTURAL | {"content", "comparison", "data_chart", "timeline", "summary"}:
            raise ValueError(f"Unknown page_type on slide {n}")
    summary = native_summary(spec, raw, numbers, (native_motion(s.element) for s in native.slides))
    return {**summary, "build_id": build["build_id"] if build else None, "pptx_sha256": digest,
            "playback": _playback(playback, digest, numbers)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deck", type=Path)
    parser.add_argument("--pptx", type=Path, help="Local package (default: 06_output/deck.pptx)")
    parser.add_argument("--slides", help="Original page selection used to build a subset")
    parser.add_argument("--playback", type=Path, help="Separate host playback observations (JSON)")
    parser.add_argument("--json", action="store_true", help="Print compact JSON")
    args = parser.parse_args()
    try:
        report = audit(args.deck, args.pptx, args.slides, args.playback)
    except (ValueError, KeyError, TypeError, OSError, BadZipFile, PackageNotFoundError,
            XMLSyntaxError, ParseError) as exc:
        print(json.dumps({"errors": [str(exc)]}, ensure_ascii=False))
        return 1
    print(json.dumps(report, indent=None if args.json else 2, ensure_ascii=False))
    return int(bool(report["errors"]))


if __name__ == "__main__":
    sys.exit(main())
