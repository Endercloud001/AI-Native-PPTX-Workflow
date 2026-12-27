"""Gate 1 fixes the denominator. Final comparison and package evidence supply the numerator."""
import argparse
import json
from pathlib import Path

if not __package__:
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.approvals import gate1_record, read
from scripts.template_duties import duties
from scripts.template_contribution import audit_contributions


def measure(rows, passed):
    wanted = {(d["duty_id"], n) for d in rows if d["required"] for n in d["target_slides"]}
    missing = wanted - set(passed)
    keys = {key for key, _ in wanted}
    incomplete = {key for key, _ in missing}
    return dict(pairs=[len(wanted)-len(missing),len(wanted)] if wanted else None,
                duties=[len(keys)-len(incomplete),len(keys)] if keys else None,
                missing=[list(pair) for pair in sorted(missing)], ready=not missing)


def structural(deck, package, numbers):
    report = audit_contributions(deck, package=package, numbers=numbers)
    required = {row["duty_id"] for row in duties(read(deck / "02_outline.json")) if row["required"]}
    errors = list(report["errors"])
    for page in report["pages"]:
        for row in page["duties"]:
            if row["duty_id"] in required and row["status"] == "none":
                errors.append(f"slide {page['slide_number']} {row['duty_id']}: {row['reason']}")
    if errors:
        raise ValueError(" | ".join(errors))
    return report["pages"]


def require_timing(deck, package, number, proof):
    from scripts.template_story import _playback
    if not proof or proof.get("first_answer_visible") is not False or proof.get("revealed_together") is not True:
        raise ValueError(f"slide {number}: missing independent playback observation")
    if _playback(deck, package, number, proof) != "reported_not_verified":
        raise ValueError(f"slide {number}: missing playback frames")


def coverage(deck, report):
    from scripts import template_comparison
    from scripts.critic_packets import current_packet
    gate = gate1_record(deck, read(deck / "02_outline.json"))
    root = deck / "06_output/review/gate1"
    shown = read(root / gate["snapshot"] / "shown.json")
    rows = duties(shown["content"]["outline"])
    passed = set()
    if rows:
        packet = current_packet(deck, report)
        if packet["purpose"] != "final" or packet["packet_id"] != report["review"]["packet_id"]:
            raise ValueError("Coverage requires the current full-deck review")
        pages = structural(deck, deck / "06_output/deck.pptx", packet["required_pages"])
        eligible = {(r["duty_id"],p["slide_number"]) for p in pages
                    for r in p["duties"] if r["status"] in ("review","verified")}
        proof = {p["slide_number"]: p for p in shown["content"]["outline"]["slides"]}
        for row in template_comparison.comparison_results(deck, packet):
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
