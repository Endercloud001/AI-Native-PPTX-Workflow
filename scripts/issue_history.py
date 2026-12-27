"""Keep issue decisions across renders, independently of the replaceable QA report."""
from __future__ import annotations

from pathlib import Path

from scripts.approvals import atomic, digest, local, now, read
from scripts.render_evidence import check_render


def _severity(item, code, action, *, candidate=False):
    defaults = {f"FM-{n:02}": "P1" if n in (5, 6, 7) else "P0" for n in range(1, 9)}
    if candidate:
        defaults.update(SEMANTIC="P0", TEMPLATE="P0")
    if code not in defaults:
        raise ValueError(f"Invalid failure code {code}")
    severity = item.get("severity", "P0" if action == "escalate" else defaults[code])
    if severity not in ("P0", "P1"):
        raise ValueError(f"{code}: severity must be P0 or P1")
    if (defaults[code] == "P0" or action == "escalate") and severity != "P0":
        raise ValueError(f"{code}: requires P0")
    if action == "retain" and severity != "P1":
        raise ValueError(f"{code}: cannot retain a P0 blocker")
    return severity


def _text(item, field):
    value = item.get(field) if isinstance(item, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}: expected nonblank text")
    return value.strip()


def _submission(report, review):
    candidate = report.get("schema_version") == "1.3"
    if not isinstance(review, dict) or review.get("role") != "coordinator":
        raise ValueError("Only the coordinator may record dispositions")
    coordinator = _text(review, "coordinator")
    if review.get("render_id") != report["render_id"]:
        raise ValueError("Stale or missing render_id")
    pages = {p["slide_number"]: p for p in report["pages"]}
    inspected = review.get("inspected_pages")
    if (not isinstance(inspected, list) or not inspected or
            any(type(n) is not int or n not in pages for n in inspected) or
            len(set(inspected)) != len(inspected)):
        raise ValueError("inspected_pages must identify original pages in this render")
    if not isinstance(review.get("dispositions"), list):
        raise ValueError("dispositions must be an array")
    decisions = {}
    for item in review["dispositions"]:
        event = {k: _text(item, k) for k in
                 ("issue_id", "code", "description", "action", "reason", "recheck")}
        key = event["issue_id"]
        n = item.get("slide_number")
        if type(n) is not int or n not in pages:
            raise ValueError(f"{key}: unknown original slide_number {n}")
        if n not in inspected:
            raise ValueError(f"{key}: page {n} missing from inspected_pages")
        if (event["action"] not in {"open", "retain", "escalate", "resolve"}
                and not (candidate and event["action"] == "withdraw")):
            raise ValueError(f"{key}: invalid action")
        event.update(slide_number=n, severity=_severity(item, event["code"], event["action"], candidate=candidate),
                     coordinator=coordinator,
                     render_id=report["render_id"], build_id=report["build_id"],
                     png_sha256=pages[n]["png_sha256"])
        for field in ("packet_id", "rechecked_at"):
            if field in review:
                event[field] = _text(review, field)
        for field in ("location", "evidence", "fix"):
            if field in item:
                event[field] = _text(item, field)
        if candidate:
            event["observation_id"] = _text(review, "observation_id")
            if "page_mapping" in item:
                event["page_mapping"] = item["page_mapping"]
        if key in decisions and decisions[key] != event:
            raise ValueError(f"Conflicting dispositions for issue_id {key}")
        decisions[key] = event
    for page in review.get("pages", []):
        for key in page["issues"]:
            if key not in decisions or decisions[key]["slide_number"] != page["slide_number"]:
                raise ValueError(f"Missing or mismatched disposition for issue_id {key}")
    return decisions


def _ledger(deck):
    path = local(Path(deck).resolve() / "06_output/review/issue_history.json")
    head = local(path.with_name("issue_history_head.json"))
    if not path.exists() and not head.exists():
        return path, {"events": [], "unresolved": {}}
    try:
        data, current = read(path), read(head)
    except (ValueError, OSError) as exc:
        raise ValueError(f"Cannot read issue history: {exc}") from exc
    if not isinstance(data, dict) or current != {"sha256": digest(data)}:
        raise ValueError("Issue history is incomplete or changed")
    return path, data


def _snapshot(report, active):
    pages = {p["slide_number"]: [] for p in report["pages"]}
    for _, event in sorted(active.items()):
        n = event["slide_number"]
        if n in pages and event["render_id"] == report["render_id"]:
            pages[n].append({k: event[k] for k in ("issue_id", "code", "severity", "description")})
    return pages


def unresolved_blockers(deck, report: dict) -> list[str]:
    """Check every original page on 1.3, retaining the legacy scope for old reports."""
    try:
        _, history = _ledger(deck)
        if report.get("schema_version") == "1.3":
            from scripts.critic_issues import blockers
            return blockers(Path(deck).resolve(), report, history)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        return [f"Invalid issue history: {exc}"]
    active = history["unresolved"]
    pages = _snapshot(report, active)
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
        decisions = _submission(report, review)
    except (OSError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Invalid review evidence: {exc}") from exc
    path, data = _ledger(deck)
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
        atomic(path, data)
        atomic(path.with_name("issue_history_head.json"), {"sha256": digest(data)})
    return _snapshot(report, active)
