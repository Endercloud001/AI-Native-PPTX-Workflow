"""Bind four read-only attachment categories to a fresh independent review."""
import argparse
import json
from pathlib import Path
import sys
import re
from xml.etree import ElementTree as ET
from uuid import uuid4

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.project_io import atomic, digest, local, now, read, timestamp
from scripts.render_evidence import attachments, check_render

LINES = ("subject", "color", "axes", "cards", "template_and_claims")


def _required(deck, report, build):
    numbers = set(build["pages"])
    if len(numbers) <= 12 or build["purpose"] == "pilot":
        return sorted(numbers)
    spec = read(deck / "03_spec.json")
    outline = read(deck / "02_outline.json")
    pages = {w.get("slide_number") for w in report["static_warnings"]}
    pages.update(p["slide_number"] for p in report["pages"] if p.get("contrast_review"))
    pages.update(w["slide_number"] for w in build.get("manual_review", []))
    pages.update(p["slide_number"] for p in build.get("density", []) if p["warnings"])
    for plan, slide in zip(outline["slides"], spec["slides"], strict=True):
        root = ET.parse(local(deck / "04_slides" / slide["output_svg"])).getroot()
        artwork = any(node.tag.rsplit("}", 1)[-1] == "image" or node.get("data-template-ref")
                      for node in root.iter())
        if (artwork or plan.get("required_claims") or plan["density"] in ("high", "low")
                or slide.get("image_slot") or slide.get("image_slots")
                or slide.get("element_refs") or slide.get("template_layout_ref")
                or spec["theme"].get("source_type") == "user_template"):
            pages.add(plan["slide_number"])
    return sorted(numbers & pages)


def bind_review(deck, report, critic, authors, coordinator, isolation, *, event_id=None,
                supersedes=None, reason=None, binding_only=False, can_view=False):
    from scripts.contract_versions import CANDIDATE, project_version, require_current
    require_current(deck)
    if not authors or not critic or not coordinator or not isolation:
        raise ValueError("Missing author, critic, coordinator or isolation")
    people = [critic, coordinator, *authors]
    if not authors or any(not p.strip() for p in people):
        raise ValueError("Missing reviewer or author identity")
    if critic.strip().casefold() in {p.strip().casefold() for p in people[1:]}:
        raise ValueError("Critic must be independent of authors and coordinator")
    if project_version(deck) == CANDIDATE:
        from scripts.critic_packets import dispatch
        identities = dict(critic=critic, authors=sorted(set(authors)), coordinator=coordinator,
                          isolation=isolation)
        return dispatch(deck, report, identities, event_id, supersedes, reason, binding_only, can_view)
    if event_id or supersedes or reason or binding_only or can_view:
        raise ValueError("This dispatch option requires V6")
    build = check_render(deck, report)
    packet = dict(packet_id=uuid4().hex, render_id=report["render_id"], critic=critic,
                  authors=authors, coordinator=coordinator, isolation=isolation, issued_at=now(),
                  attachments=attachments(report), required_pages=_required(deck, report, build))
    atomic(deck / "06_output/review/packets" / (report["render_id"] + ".json"), packet)
    path = deck / "06_output/review/renders" / (report["render_id"] + ".json")
    atomic(path, {**read(path), "packet_sha256": digest(packet)})
    return packet


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _evidence(value):
    if not _text(value):
        return False
    return not re.fullmatch(
        r"(?:已?覆盖(?:率)?|coverage|covered|total)?[:：]?\d+/\d+[。.!！]?",
        "".join(value.split()), flags=re.IGNORECASE)


def validate_review(deck, report, review):
    """Return open red lines. Invalid or incomplete reviews cannot be recorded."""
    return _assess_review(deck, report, review)[0]


def _assess_review(deck, report, review, *, build=None):
    """Also return the authenticated assignment and comparisons for final coverage."""
    if not isinstance(review, dict):
        raise ValueError("Expected review object")
    from scripts.contract_versions import CANDIDATE, project_version
    if project_version(deck) == CANDIDATE:
        from scripts.critic_packets import _reviewed_packet
        packet = _reviewed_packet(deck, report, review, build)
        build = dict(pages=[p["slide_number"] for p in packet["page_facts"]])
        expected_pages = sorted(build["pages"])
    else:
        if build is None:
            build = check_render(deck, report)
        packet = read(deck / "06_output/review/packets" / (report["render_id"] + ".json"))
        expected_pages = _required(deck, report, build)
    errors, open_lines, comparisons = [], [], []
    if packet.get("reference_sha256"):
        from scripts.comparison_evidence import comparison_results
        comparisons = comparison_results(deck, packet)
        for pair in comparisons:
            if timestamp(review.get("reviewed_at", "")) < timestamp(pair["compared_at"]):
                raise ValueError("Coordinator review predates independent comparison")
            if pair["required"] and not pair["passed"]:
                open_lines.append(f"slide {pair['slide_number']}: template gap {pair['duty_id']}")
    saved = read(deck / "06_output/review/renders" / (report["render_id"] + ".json"))
    if (saved.get("packet_sha256") != digest(packet) or packet["render_id"] != report["render_id"]
            or packet["required_pages"] != expected_pages
            or packet["critic"].strip().casefold() in {
                p.strip().casefold() for p in [packet["coordinator"], *packet["authors"]]}):
        raise ValueError("Review binding changed or author self-review")
    for field, value in packet.items():
        if review.get(field) != value:
            errors.append(f"Missing or changed {field}")
    expected_files = attachments(report)
    # Early 1.1 packets stored the absolute location of the tool checkout.
    # check_render already verified the current checklist bytes. Never read the old path.
    checklist_path = packet["attachments"]["checklist"][0]
    if Path(checklist_path).is_absolute() and Path(checklist_path).match(report["checklist_ref"]):
        expected_files["checklist"][0] = checklist_path
    if packet["attachments"] != expected_files:
        errors.append("Stale attachments")
    if review.get("role") != "coordinator" or packet["isolation"] != "fresh_read_only":
        errors.append("Independent review and coordinator submission required")
    try:
        if not (timestamp(report["rendered_at"]) <= timestamp(packet["issued_at"])
                <= timestamp(review.get("reviewed_at", "")) <= timestamp(review.get("rechecked_at", ""))):
            errors.append("Review must follow rendering and precede coordinator recheck")
    except (ValueError, TypeError):
        errors.append("Missing or invalid reviewed_at or rechecked_at")
    for key in ("checked_contact_sheet", "checked_warnings"):
        if review.get(key) is not True:
            errors.append(f"Missing {key}")
    required = set(expected_pages)
    inspected = review.get("inspected_pages", [])
    if (not isinstance(inspected, list) or any(type(n) is not int for n in inspected)
            or not required <= set(inspected) <= set(build["pages"])):
        errors.append(f"Coordinator must inspect original pages {sorted(required)}")
    spec = read(deck / "03_spec.json")
    expected = {s["slide_number"]: {(item["claim_id"], b["block_id"])
                for b in s["blocks"] for item in b.get("evidence", [])} for s in spec["slides"]}
    seen = set()
    for row in review.get("pages", []):
        n = row.get("slide_number")
        if type(n) is not int or n not in build["pages"] or n in seen:
            errors.append(f"Invalid or duplicate original page {n}")
            continue
        seen.add(n)
        actions = {d.get("issue_id") for d in review.get("dispositions", []) if d.get("slide_number") == n}
        for issue in row.get("issues", []):
            if not _text(issue) or issue not in actions:
                errors.append(f"slide {n}: missing disposition {issue}")
        for key in LINES:
            check = row.get("red_lines", {}).get(key, {})
            if check.get("result") not in ("clear", "issue", "not_applicable") or not _evidence(check.get("evidence")):
                errors.append(f"slide {n}: missing {key} result or evidence")
            if key == "template_and_claims" and check.get("result") == "not_applicable":
                errors.append(f"slide {n}: inspect {key} directly")
            if check.get("result") == "issue":
                open_lines.append(f"slide {n}: {key}")
                if not all(_text(check.get(k)) for k in ("location", "fix")):
                    errors.append(f"slide {n}: missing {key} location or fix")
        if not isinstance(row.get("issues"), list) or not isinstance(row.get("anchors"), list):
            errors.append(f"slide {n}: missing issues or anchors")
        found = set()
        for anchor in row.get("anchors", []):
            pair = anchor.get("claim_id"), anchor.get("block_id")
            if pair in found or not all(_evidence(anchor.get(k)) for k in ("location", "evidence")):
                errors.append(f"slide {n}: incomplete anchor {pair}")
            found.add(pair)
            if anchor.get("visible") is not True:
                open_lines.append(f"slide {n}: unseen anchor {pair}")
        if found != expected[n]:
            errors.append(f"slide {n}: anchor locations differ: {found ^ expected[n]}")
    if seen != set(build["pages"]):
        errors.append(f"Missing independent pages {sorted(set(build['pages']) - seen)}")
    unselected = {(n, *pair) for n, pairs in expected.items() if n not in build["pages"] for pair in pairs}
    planned = {(item.get("slide_number"), item.get("claim_id"), item.get("block_id"))
               for item in review.get("planned_anchors", []) if _evidence(item.get("evidence"))}
    if planned != unselected:
        errors.append(f"Missing or incorrect spec-only anchor locations {planned ^ unselected}")
    if errors:
        raise ValueError(" | ".join(errors))
    if any(p.get("contrast_review") for p in report["pages"]):
        from scripts.contrast import validate_contrast_review
        validate_contrast_review(deck, report, review)
    return open_lines, packet, comparisons


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deck", type=Path)
    parser.add_argument("--author", action="append")
    parser.add_argument("--critic")
    parser.add_argument("--coordinator")
    parser.add_argument("--isolation", choices=["fresh_read_only", "same_context"])
    command = parser.add_mutually_exclusive_group()
    command.add_argument("--can-view", action="store_true",
                         help="Dispatch to a fresh local image viewer. Use session IDs as identities.")
    command.add_argument("--observe-file", type=Path, help="Verbatim independent JSON with packet_id and context")
    command.add_argument("--compare-file", type=Path, help="Verbatim comparison JSON also echoing opened_at")
    command.add_argument("--observe-session")
    command.add_argument("--compare-session")
    command.add_argument("--verify-raw", type=Path)
    command.add_argument("--historical-viewer")
    command.add_argument("--historical-observe-session")
    command.add_argument("--amend-session")
    command.add_argument("--supplement-session")
    command.add_argument("--manual-adjudication", help="Verbatim local user decision JSON")
    parser.add_argument("--packet-id")
    parser.add_argument("--kind", choices=["observation", "comparison"])
    parser.add_argument("--host", choices=["dsh", "orca"])
    parser.add_argument("--provenance", choices=["transcribed"])
    command.add_argument("--binding", action="store_true", help="Prepare the trusted reviewer event binding")
    command.add_argument("--event", help="Verified reviewer assignment ID")
    command.add_argument("--status", action="store_true", help="List review dispatch history")
    command.add_argument("--observations", action="store_true", help="Read originals before scoring")
    command.add_argument("--observation-binding", action="store_true")
    command.add_argument("--observe", help="Archive a verified independent observation event")
    command.add_argument("--select-pilot", action="store_true")
    command.add_argument("--comparison-binding", action="store_true")
    command.add_argument("--compare", help="Verify the second-pass comparison event")
    parser.add_argument("--inspect", action="store_true",
                        help="Return the checked observation for this receipt instead of the raw event")
    parser.add_argument("--viewer-brief", action="store_true",
                        help="Separate first-pass viewer inputs from coordinator details at dispatch")
    parser.add_argument("--supersedes", help="Explicitly revoke an active packet by ID")
    parser.add_argument("--reason", help="Revocation reason")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    deck = args.deck.resolve()
    try:
        session = (args.observe_session or args.compare_session or args.amend_session
                   or args.supplement_session or args.historical_observe_session)
        if bool(session) != bool(args.host):
            raise ValueError("Supply --host with a session source only")
        if args.provenance and not (args.observe_file or args.compare_file):
            raise ValueError("Transcription applies to file receipts only")
        if args.inspect and not (args.observe or args.observe_file or args.observe_session):
            raise ValueError("--inspect requires --observe or --observe-file")
        if args.viewer_brief and not (args.can_view or args.event):
            raise ValueError("--viewer-brief requires --can-view or --event")
        source = (args.host, session) if session else None
        if args.historical_viewer:
            from scripts.critic_packets import historical_dispatch
            result = historical_dispatch(deck, args.packet_id, args.historical_viewer)
        elif args.historical_observe_session:
            from scripts.critic_packets import historical_receive
            result = historical_receive(deck, args.packet_id, source)
        elif args.amend_session or args.supplement_session or args.manual_adjudication:
            from scripts.critic_packets import follow_up
            result = follow_up(deck, args.packet_id, "supplement" if args.supplement_session else "amendment",
                               source=source, decision=args.manual_adjudication)
        elif args.verify_raw:
            from scripts.critic_packets import verify_raw
            result = verify_raw(deck, args.packet_id, args.kind, args.verify_raw)
        elif args.select_pilot:
            from scripts.template_duties import select_pilot
            result = select_pilot(read(deck / "02_outline.json"), deck=deck)
        elif args.status:
            from scripts.critic_observations import status
            result = status(deck)
            if args.packet_id:
                result = [p for p in result if p["packet_id"] == args.packet_id]
        elif args.observations:
            from scripts.critic_observations import history
            result = history(deck)
        else:
            from scripts import critic_packets
            report = read(deck / "05_qa/qa_report.json")
            if args.observation_binding:
                result = critic_packets.observation_binding(critic_packets.current_packet(deck, report))
            elif args.comparison_binding:
                from scripts.template_comparison import open_comparison
                result = open_comparison(deck, report)
            elif args.compare or args.compare_file or args.compare_session:
                from scripts.template_comparison import receive_comparison
                result = receive_comparison(deck, report, args.compare, reply_file=args.compare_file, source=source)
            elif args.observe or args.observe_file or args.observe_session:
                result = critic_packets.receive(deck, report, args.observe, reply_file=args.observe_file,
                                                inspect=args.inspect, source=source)
            else:
                result = bind_review(deck, report, args.critic, args.author,
                                     args.coordinator, args.isolation, event_id=args.event,
                                     supersedes=args.supersedes, reason=args.reason, binding_only=args.binding,
                                     can_view=args.can_view)
                if args.viewer_brief:
                    result = critic_packets.viewer_brief(deck, result)
    except (ValueError, OSError, TypeError, KeyError, RuntimeError) as exc:
        print(json.dumps({"ok": False, "errors": [str(exc)]}))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=None if args.viewer_brief else 2))
    return int(args.select_pilot and result["next_step"] != "prepare_pilot")


if __name__ == "__main__":
    raise SystemExit(main())
