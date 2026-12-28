"""Keep issue decisions across renders, independently of the replaceable QA report."""
from __future__ import annotations

from pathlib import Path

from scripts.project_io import digest, local, now, read
from scripts.issue_ledger import load_ledger, issue_snapshot, parse_dispositions, save_ledger
from scripts.render_evidence import check_render


def unresolved_blockers(deck, report: dict, *, candidate=None) -> list[str]:
    """Check every original page on 1.3, retaining the legacy scope for old reports."""
    try:
        history = load_ledger(deck)[1] if candidate is None else candidate
        if report.get("schema_version") == "1.3":
            from scripts.critic_issues import blockers
            return blockers(Path(deck).resolve(), report, history)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        return [f"Invalid issue history: {exc}"]
    active = history["unresolved"]
    pages = issue_snapshot(report, active)
    blockers = []
    for key, item in active.items():
        number = item["slide_number"]
        if number not in pages:
            continue
        label = f"slide {number} issue {key} {item['severity']}"
        if item["render_id"] != report["render_id"]:
            blockers.append(f"{label}: recheck on current render required")
        elif item["severity"] == "P0" or item["action"] != "retain":
            blockers.append(f"{label}: {item['description']}")
    for page in report["pages"]:
        n = page["slide_number"]
        if page["issues"] != pages[n]:
            blockers.append(f"slide {n}: report and issue history disagree")
    return blockers


def record_dispositions(deck, report: dict, review: dict) -> dict[int, list[dict]]:
    """Commit one coordinator submission and return current issues by original page."""
    deck = Path(deck).resolve()
    from scripts.contract_versions import CANDIDATE, project_version
    if project_version(deck) == CANDIDATE:
        from scripts.critic_issues import record
        return record(deck, report, review)
    try:
        check_render(deck, report)
        archive = deck / "06_output/review"
        filename = report["render_id"] + ".json"
        packet = local(archive / "packets" / filename)
        bound = "packet_sha256" in read(archive / "renders" / filename)
        if bound or packet.exists() or (isinstance(review, dict) and "packet_id" in review):
            from scripts.review_packet import validate_review
            validate_review(deck, report, review)
        decisions = parse_dispositions(report, review)
    except (OSError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Invalid review evidence: {exc}") from exc
    path, data = load_ledger(deck)
    events, active = data["events"], data["unresolved"]
    numbers = {page["slide_number"] for page in report["pages"]}
    missing = [key for key, event in active.items()
               if event["slide_number"] in numbers and key not in decisions]
    if missing:
        raise ValueError("Missing disposition for " + ", ".join(missing))
    before = len(events)
    last = {entry["issue_id"]: entry for entry in events}
    submitted = {digest({k: v for k, v in entry.items() if k != "recorded_at"}) for entry in events}
    for key, event in decisions.items():
        previous = last.get(key)
        if digest(event) in submitted:
            continue
        if previous and any(previous[k] != event[k] for k in ("slide_number", "code")):
            raise ValueError(f"{key}: issue identity cannot change page or code")
        if key in active and active[key]["severity"] == "P0" and event["severity"] != "P0":
            raise ValueError(f"{key}: cannot downgrade P0")
        if event["action"] == "resolve":
            if key not in active:
                raise ValueError(f"{key}: cannot resolve an unknown or closed issue")
            if previous["severity"] == "P0" and previous["build_id"] == report["build_id"]:
                raise ValueError(f"{key}: resolving a P0 requires rebuilding and rerendering")
            del active[key]
        else:
            active[key] = event
        event["recorded_at"] = now()
        events.append(event)
    if len(events) != before:
        save_ledger(path, data)
    return issue_snapshot(report, active)
