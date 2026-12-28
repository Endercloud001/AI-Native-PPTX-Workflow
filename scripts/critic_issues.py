"""Score independent reviews against the complete ledger and update dispositions."""
from scripts.project_io import now
from scripts.contract_versions import require_current
from scripts.critic_observations import history
from scripts.critic_findings import _replay, _unorganized, pending, check_reclassification
from scripts.critic_packets import approved_outline
from scripts.project_lock import critic_lock
from scripts.issue_ledger import load_ledger, issue_snapshot, parse_dispositions, save_ledger


def blockers(deck, report, data):
    messages = history(deck)
    active = _replay(messages, data["events"])
    pages = issue_snapshot(report, active)
    errors = [f"Unorganized independent observation {m['event_id']} " +
              ", ".join(f["issue_id"] for f in m["findings"]) for m in _unorganized(deck, messages)]
    current = messages[-1] if messages else None
    if current and current["event_sha256"] not in data.get("scored", []):
        errors.append(f"Unscored independent observation {current['event_id']}")
    for key, item in active.items():
        if (item["render_id"] != report["render_id"] or item["action"] != "retain"
                or not current or item["packet_id"] != current["packet_id"]
                or item["severity"] != "P1" or item["slide_number"] not in pages):
            errors.append(f"slide {item['slide_number']} {key} {item['code']} {item['severity']}: "
                          f"{item['description']}")
    if data["unresolved"] != active:
        errors.append("Unscored findings or inconsistent issue history")
    for page in report["pages"]:
        n = page["slide_number"]
        if page["issues"] != pages[n]:
            errors.append(f"slide {n}: report and issue history disagree")
    return errors


def record(deck, report, review):
    from scripts.review_packet import validate_review

    require_current(deck)
    with critic_lock(deck):
        validate_review(deck, report, review)
        path, data, pages = prepare(deck, report, review)
        save_ledger(path, data)
        return pages


def prepare(deck, report, review):
    """Replay a candidate ledger without publishing any part of the score."""
    decisions = parse_dispositions(report, review)
    path, data = load_ledger(deck)
    messages = history(deck)
    events = data["events"]
    first_new = len(events)
    for item in decisions.values():
        if any(all(e.get(k) == value for k, value in item.items()) for e in events):
            continue
        item["recorded_at"] = now()
        events.append(item)
    active = _replay(messages, events, first_new=first_new)
    scored = data.setdefault("scored", [])
    current = messages[-1]["event_sha256"]
    if len(events) > first_new or data["unresolved"] != active or current not in scored:
        if current not in scored:
            scored.append(current)
        data["unresolved"] = active
    return path, data, issue_snapshot(report, active)
