"""Read original messages independently of the coordinator's score and issue ledger."""
import json
import re

from scripts.approvals import digest
from scripts.critic_packets import _history, _receipt, root
from scripts.issue_history import _severity

EMPTY = re.compile(r"(?:已?覆盖(?:率)?|全部通过|已通过|通过|无问题|ok|pass(?:ed)?|allclear"
                   r"|(?:coverage|covered|total|已?覆盖(?:率)?)?[:：]?\d+/\d+)[。.!！]*", re.I)
DETAIL = re.compile(r"颜色|色差|取色|细字|小字|压线|穿字|对比度|color|contrast|fine print|overlap", re.I)


def concrete(value):
    return (isinstance(value, str) and bool(value.strip())
            and not EMPTY.fullmatch("".join(value.split())))


def _unique_keys(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate key in independent reply")
    return data


def _invalid_constant(token):
    raise ValueError(f"Unexpected number {token}")


def classification(issue, pages):
    """Use the ledger's page and severity rules before calling an observation ready."""
    n, code = issue["slide_number"], issue["code"]
    scope = issue.get("page_numbers", [n])
    if (not isinstance(scope, list) or n not in scope
            or any(type(p) is not int or p not in pages for p in scope)
            or len(set(scope)) != len(scope) or (code == "SEMANTIC" and len(scope) < 2)):
        raise ValueError("invalid page group")
    return scope, _severity(issue, code, "open", candidate=True)


def _inspect(deck, packet, event):
    path = root(deck) / "observations" / (packet["packet_id"] + ".json")
    errors, pages, findings, clarifies = [], [], [], []
    try:
        body = json.loads(event["text"], object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)
        if not isinstance(body, dict) or not isinstance(body.get("pages"), list):
            raise ValueError("Expected an array of original pages")
        pages = body["pages"]
        clarifies = body.get("clarifies", [])
        if not isinstance(clarifies, list) or not all(
                isinstance(c, dict) and isinstance(c.get("event_sha256"), str) for c in clarifies):
            raise ValueError("Expected clarification references")
    except (ValueError, RecursionError) as exc:
        errors.append(str(exc))
    expected = {p["slide_number"]: p for p in packet["page_facts"]}
    seen, issue_ids = set(), set()
    for row in pages:
        n = row.get("slide_number") if isinstance(row, dict) else None
        if type(n) is not int or n not in expected or n in seen:
            errors.append(f"Unknown or repeated original page {n}")
            continue
        seen.add(n)
        original = expected[n]
        if not all(concrete(row.get(k)) for k in ("object", "location", "observation")):
            errors.append(f"Page {n} needs a specific object, location and observation")
        if row.get("png_sha256") != original["png_sha256"]:
            errors.append(f"Page {n} does not match the original PNG")
        size = row.get("viewed_px")
        if (not isinstance(size, list) or len(size) != 2
                or any(type(v) is not int or v <= 0 for v in size)):
            errors.append(f"Page {n} needs the actual viewed dimensions")
        issues = row.get("issues")
        if not isinstance(issues, list):
            errors.append(f"Page {n} needs an explicit issues array")
            continue
        if issues or row.get("rechecks") or row.get("contrast") or DETAIL.search(str(row.get("observation", ""))):
            if size != [original["width"], original["height"]]:
                errors.append(f"Page {n} requires inspection at original PNG dimensions")
        for issue in issues:
            if (not isinstance(issue, dict) or not all(concrete(issue.get(k)) for k in
                    ("issue_id", "code", "description")) or issue.get("severity") not in ("P0", "P1")
                    or issue["issue_id"] in issue_ids):
                errors.append(f"Page {n} has an invalid or duplicated finding")
                continue
            issue_ids.add(issue["issue_id"])
            findings.append({**issue, **{k: row.get(k) for k in
                             ("slide_number", "object", "location", "observation", "viewed_px", "png_sha256")}})
            try:
                classification(findings[-1], expected)
            except ValueError as exc:
                # Preserve the finding and its ID even when the classification is invalid.
                errors.append(f"{issue['issue_id']}: {exc}")
    if missing := expected.keys() - seen:
        errors.append(f"Missing original pages {sorted(missing)}")
    return dict(packet_id=packet["packet_id"], context=packet["context"],
                render_id=packet["render_id"], approval=packet["approval"],
                build_id=packet["build_id"], event_id=event["id"], event_sha256=digest(event),
                original_pngs={str(n): page["png_sha256"] for n, page in expected.items()}, clarifies=clarifies,
                raw_path=path.relative_to(deck).as_posix(), pages=pages, findings=findings,
                errors=errors, status="pending_organization" if errors else "ready")


def keep_unparsed_images(deck, packet, event):
    """Retain the originals a later isolated reviewer needs to clarify a broken reply."""
    if not _inspect(deck, packet, event)["errors"]:
        return
    from scripts.approvals import local
    from scripts.fetch_media import _atomic_write_bytes
    from scripts.release_evidence import file_digest
    for page in packet["page_facts"]:
        target = local(root(deck) / "originals" / (page["png_sha256"] + ".png"))
        if not target.exists():
            source = local(deck / "05_qa" / page["png_path"])
            _atomic_write_bytes(target, source.read_bytes())
        if file_digest(target) != page["png_sha256"]:
            raise ValueError("Changed original PNG during observation archive")


def history(deck):
    """All received messages, including unscored, replaced and unparseable replies."""
    result = []
    for entry in _history(deck):
        packet = entry["packet"]
        event = _receipt(deck, packet)
        if entry.get("observation_sha256") and digest(event) != entry["observation_sha256"]:
            raise ValueError(f"Missing or changed observation receipt {packet['packet_id']}")
        if event:
            result.append(_inspect(deck, packet, event))
    return result


def validate_submission(deck, packet, event, review):
    item = _inspect(deck, packet, event)
    if item["errors"]:
        raise ValueError("Pending observation: " + " | ".join(item["errors"]))
    rows = {p["slide_number"]: p for p in review.get("pages", [])}
    actions = {d["issue_id"]: d for d in review.get("dispositions", [])}
    for issue in item["findings"]:
        key, n = issue["issue_id"], issue["slide_number"]
        action = actions.get(key)
        if (key not in rows.get(n, {}).get("issues", []) or not action
                or action.get("slide_number") != n or action.get("code") != issue["code"]
                or action.get("action") not in ("open", "escalate", "retain")
                or issue["severity"] == "P0" and (
                    action.get("severity") != "P0" or action.get("action") == "retain")):
            raise ValueError(f"Independent observation {key} requires a matching disposition on page {n}")
    for row in rows.values():
        for check in row.get("red_lines", {}).values():
            if not concrete(check.get("evidence")):
                raise ValueError(f"Unsubstantiated observation on page {row['slide_number']}")
