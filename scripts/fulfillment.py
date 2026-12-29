"""Gate 1 fixes the denominator. Final comparison and package evidence supply the numerator."""
import argparse
import json
from pathlib import Path

if not __package__:
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.outline_approval import gate1_record
from scripts.project_io import read
from scripts.playback import Beat, check_files, check_steps
from scripts.template_duties import duties, measure_duties as measure
from scripts.template_contribution import audit_contributions


def structural(deck, package, numbers):
    report = audit_contributions(deck, package=package, numbers=numbers)
    return _require_structure(duties(read(deck / "02_outline.json")), report["pages"], report["errors"])


def _require_structure(rows, pages, issues=()):
    required = {row["duty_id"] for row in rows if row["required"]}
    errors = list(issues)
    for page in pages:
        for row in page["duties"]:
            if row["duty_id"] in required and row["status"] == "none":
                errors.append(f"slide {page['slide_number']} {row['duty_id']}: {row['reason']}")
    if errors:
        raise ValueError(" | ".join(errors))
    return pages


def require_timing(deck, package, number, proof):
    from scripts.template_story import _playback
    if not proof or proof.get("first_answer_visible") is not False or proof.get("revealed_together") is not True:
        raise ValueError(f"slide {number}: missing independent playback observation")
    if _playback(deck, package, number, proof) != "reported_not_verified":
        raise ValueError(f"slide {number}: missing playback frames")


def targets(package, slides=None):
    from pptx import Presentation
    from scripts.choreography import expected_events
    from scripts.motion_audit import native_motion

    presentation = Presentation(package)
    w, h = presentation.slide_width, presentation.slide_height
    plans = []
    for i, slide in enumerate(presentation.slides):
        observed = native_motion(slide.element)
        events = observed["units"].get("events", [])
        declared = slides[i].get("choreography") if slides else None
        if declared and expected_events(declared) != events:
            raise ValueError("CHOREOGRAPHY_MISMATCH")
        def bounds(name):
            shape, = [s for s in slide.shapes if s.name == name]
            return (shape.left/w, shape.top/h, (shape.left+shape.width)/w,
                    (shape.top+shape.height)/h)

        beats = [Beat() for _ in range(observed["clicks"])]
        for k, name, _ in events:
            if k:
                beats[k-1][name] = bounds(name)
        for k, name in observed["units"].get("deferred", []):
            if k <= len(beats):
                beats[k-1].deferred[name] = bounds(name)
        plans.append(beats)
    return plans


def require_steps(deck, report):
    from scripts.project_io import file_digest
    package = deck / "06_output/deck.pptx"
    if file_digest(package) != report["pptx_sha256"]:
        raise ValueError("Playback package changed")
    out = deck / "05_qa"
    check_files(out, report)
    slides = read(deck / "03_spec.json")["slides"]
    for n, beats in enumerate(targets(package, slides), 1):
        paths = [out / row["path"] for row in report["playback"]["frames"]
                 if row["slide_number"] == n]
        check_steps(paths, beats)


def coverage(deck, report):
    gate = gate1_record(deck, read(deck / "02_outline.json"))
    return _coverage(deck, report, gate)


def _coverage(deck, report, gate, *, packet=None, comparisons=None, contributions=None):
    from scripts import template_comparison
    from scripts.critic_packets import current_packet
    if report.get("playback"):
        require_steps(deck, report)
    elif any(s.get("choreography") for s in read(deck / "03_spec.json")["slides"]):
        raise ValueError("missing playback evidence for choreography")
    root = deck / "06_output/review/gate1"
    shown = read(root / gate["snapshot"] / "shown.json")
    rows = duties(shown["content"]["outline"])
    passed = set()
    if rows:
        if packet is None:
            packet = current_packet(deck, report)
        if packet["purpose"] != "final" or packet["packet_id"] != report["review"]["packet_id"]:
            raise ValueError("Coverage requires the current full-deck review")
        if contributions is None:
            pages = structural(deck, deck / "06_output/deck.pptx", packet["required_pages"])
        else:
            if [p["slide_number"] for p in contributions] != packet["required_pages"]:
                raise ValueError("Native contribution order differs from the approved review")
            pages = _require_structure(rows, contributions)
        eligible = {(r["duty_id"],p["slide_number"]) for p in pages
                    for r in p["duties"] if r["status"] in ("review","verified")}
        proof = {p["slide_number"]: p for p in shown["content"]["outline"]["slides"]}
        if comparisons is None:
            comparisons = template_comparison.comparison_results(deck, packet)
        for row in comparisons:
            if proof[row["slide_number"]].get("prediction_answers") and row["passed"]:
                require_timing(deck, deck/"06_output/deck.pptx", row["slide_number"], row.get("playback"))
            key = (row["duty_id"], row["slide_number"])
            if row["passed"] and key in eligible:
                passed.add(key)
    return dict(measure(rows, passed), snapshot=gate["snapshot"],
                previous=shown.get("previous_denominator"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deck", type=Path)
    args = parser.parse_args()
    deck = args.deck.resolve()
    try:
        result = coverage(deck, read(deck / "05_qa/qa_report.json"))
        print(json.dumps(result, ensure_ascii=False))
        raise SystemExit(int(not result["ready"]))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
