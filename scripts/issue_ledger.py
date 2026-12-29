"""Issue identity, severity and checked history storage for every review generation."""
from pathlib import Path
from scripts.project_io import atomic, digest, local, read

FAILURE_MODE_SEVERITIES = {
    "FM-01": "P0",
    "FM-02": "P0",
    "FM-03": "P0",
    "FM-04": "P0",
    "FM-05": "P1",
    "FM-06": "P1",
    "FM-07": "P1",
    "FM-08": "P0",
}


def severity_rules(candidate=False):
    defaults = FAILURE_MODE_SEVERITIES.copy()
    if candidate:
        defaults.update(dict.fromkeys(("FM-09", "FM-10", "FM-11", "FM-12"), "P1"))
        defaults.update(SEMANTIC="P0", TEMPLATE="P0")
    return defaults


def classification_prompt():
    rules = severity_rules(True)
    forced = ", ".join(code for code, value in rules.items() if value == "P0")
    flexible = ", ".join(code for code, value in rules.items() if value == "P1")
    return (f"{forced} require P0. SEMANTIC requires at least two distinct original pages. "
            f"{flexible} permit P1 or P0. FM-09 through FM-12 default to P1. Use P0 for "
            "severe loss of legibility or violation of an explicit user instruction. "
            "Inspect the contact sheet and any attached allsteps before scoring the sequence. "
            "Report actual viewed_px for each original PNG.")


def issue_severity(item, code, action, *, candidate=False):
    defaults = severity_rules(candidate)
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


def parse_dispositions(report, review):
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
        event.update(slide_number=n, severity=issue_severity(item, event["code"], event["action"], candidate=candidate),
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


def load_ledger(deck):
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


def issue_snapshot(report, active):
    pages = {p["slide_number"]: [] for p in report["pages"]}
    for _, event in sorted(active.items()):
        n = event["slide_number"]
        if n in pages and event["render_id"] == report["render_id"]:
            pages[n].append({k: event[k] for k in ("issue_id", "code", "severity", "description")})
    return pages


def save_ledger(path, data):
    atomic(path, data)
    atomic(path.with_name("issue_history_head.json"), {"sha256": digest(data)})
