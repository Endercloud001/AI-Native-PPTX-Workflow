"""Read original messages independently of the coordinator's score and issue ledger."""
import json
import re

from scripts import trusted_events
from scripts.project_io import digest, file_digest, local, read, timestamp, write_asset_bytes
from scripts.issue_ledger import issue_severity, severity_rules

EMPTY = re.compile(r"(?:已?覆盖(?:率)?|全部通过|已通过|通过|无问题|ok|pass(?:ed)?|allclear"
                   r"|(?:coverage|covered|total|已?覆盖(?:率)?)?[:：]?\d+/\d+)[。.!！]*", re.I)
DETAIL = re.compile(r"颜色|色差|取色|细字|小字|压线|穿字|对比度|color|contrast|fine print|overlap", re.I)


def root(deck):
    return local(deck / "06_output/review")


def _verified(deck, request, event_id):
    event = trusted_events.verify(deck, "reviewer", event_id, request)
    creators = set(request["authors"]) | {request["coordinator"]}
    contexts = event.get("creator_contexts")
    context = event.get("context")
    if (event["actor"] != request["critic"] or event.get("can_view") is not True
            or request["isolation"] != "fresh_read_only"
            or not isinstance(contexts, dict) or set(contexts) != creators
            or not all(isinstance(c, str) and c.strip() for c in [context, *contexts.values()])
            or context.strip().casefold() in {v.strip().casefold() for v in contexts.values()}
            or event["actor"].casefold() in {p.strip().casefold() for p in creators}
            or timestamp(event["at"]) < timestamp(request["rendered_at"])):
        raise ValueError("Pending independent visual review: invalid identity, context, or viewing capability")
    return dict(**request, packet_id=digest(event)[:32], reviewer_event=event_id,
                event_sha256=digest(event), issued_at=event["at"], context=context)


def observation_binding(packet):
    return dict(packet_id=packet["packet_id"], packet_sha256=digest(packet),
                render_id=packet["render_id"], build_id=packet["build_id"],
                context=packet["context"], critic=packet["critic"])


def observation_event(deck, packet, event_id):
    event = trusted_events.verify(deck, "observation", event_id, observation_binding(packet))
    if (event.get("context") != packet["context"] or event["actor"] != packet["critic"]
            or event.get("can_view") is not True or timestamp(event["at"]) < timestamp(packet["issued_at"])):
        raise ValueError("Unrelated critic receipt")
    return event


def receipt_path(deck, packet):
    if packet.get("historical_for"):
        return local(root(deck) / "historical" / packet["historical_for"] / "first.json")
    return local(root(deck) / "observations" / (packet["packet_id"] + ".json"))


def _receipt(deck, packet):
    path = receipt_path(deck, packet)
    if not path.exists():
        return None
    saved = read(path)
    if saved != observation_event(deck, packet, saved["id"]):
        raise ValueError("Changed critic receipt")
    return saved


def _check_references(deck, rows):
    """A binding or an orphan reviewer event alone does not prove a committed dispatch."""
    archive = root(deck)
    ids = {row["packet"]["packet_id"] for row in rows}
    for folder, pattern in (("packets", "*.json"), ("observations", "*.json"),
                            ("reviews", "*.json"), ("gate2", "*/packet.json")):
        for path in local(archive / folder).glob(pattern):
            if folder == "observations":
                key = path.stem
            else:
                key = read(path).get("packet_id")
            if key and key not in ids:
                raise ValueError(f"HISTORY_GAP: Missing review dispatch history for {key}")


def _history(deck, *, receipts=None):
    """Verify the chain. Optionally retain prior receipts for this traversal only."""
    path = local(root(deck) / "dispatches.json")
    if not path.exists():
        _check_references(deck, [])
        return []
    rows = read(path)
    if not isinstance(rows, list) or not rows:
        raise ValueError("Invalid review dispatch history")
    _check_references(deck, rows)
    previous = None
    for row in rows:
        request, packet = row["request"], row["packet"]
        if (_verified(deck, request, packet["reviewer_event"]) != packet
                or request["previous"] != (digest(previous) if previous else None)):
            raise ValueError("Invalid review dispatch history")
        if previous:
            if timestamp(packet["issued_at"]) < timestamp(previous["issued_at"]):
                raise ValueError("Review assignments out of order")
            if request["supersedes"] is not None:
                if request["supersedes"] != previous["packet_id"] or not request["reason"].strip():
                    raise ValueError("Invalid review revocation")
            else:
                receipt = _receipt(deck, previous)
                if not receipt:
                    raise ValueError("Missing receipt or explicit revocation")
                if receipts is not None:
                    receipts[previous["packet_id"]] = receipt
        previous = packet
    return rows


def status(deck):
    rows = _history(deck)
    result = []
    for i, row in enumerate(rows):
        packet = row["packet"]
        successor = rows[i+1]["request"] if i+1 < len(rows) else {}
        # A non-revoking successor already required this verified receipt.
        state = "revoked" if successor.get("supersedes") else (
            "received" if successor or _receipt(deck, packet) else "pending")
        result.append(dict(packet_id=packet["packet_id"], build_id=packet["build_id"],
                           render_id=packet["render_id"], critic=packet["critic"],
                           required_pages=packet["required_pages"], state=state,
                           reason=successor.get("reason")))
    return result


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
    return scope, issue_severity(issue, code, "open", candidate=True)


def _violation(issue, reason):
    n, code, level = issue["slide_number"], issue["code"], issue["severity"]
    row = dict(issue_id=issue["issue_id"], slide_number=n, current_code=code,
               current_severity=level, error_reason=reason, allowed_codes=[], required_severity=None)
    if code == "SEMANTIC" and level == "P1" and issue.get("page_numbers", [n]) == [n]:
        # Corrections of single-page SEMANTIC follow the original three-code protocol.
        row["allowed_codes"] = [k for k, v in severity_rules().items() if v == "P1"]
    elif reason == f"{code}: requires P0":
        row.update(allowed_codes=[code], required_severity="P0")
    return row


def _guide(item, violations):
    changes = [dict(packet_id=item["packet_id"], context=item["context"],
                    issue_id=v["issue_id"], slide_number=v["slide_number"],
                    original_code=v["current_code"], code=None, severity=None, reason=None)
               for v in violations if len(v["allowed_codes"]) > 1]
    return dict(keep_current_render=True, render_id=item["render_id"], violations=violations,
                pending_ids=sorted(i["issue_id"] for i in item["findings"]),
                originals={n: dict(sha256=h, path=f"06_output/review/originals/{h}.png")
                           for n, h in item["original_pngs"].items()},
                next_action="obtain_amendment" if changes else
                            "confirm_classification" if violations else "supplement_evidence",
                clarifies=[dict(event_sha256=item["event_sha256"], original_pngs=item["original_pngs"],
                                reason=None, reclassifications=changes)])


def followup_binding(packet, event):
    return dict(**observation_binding(packet), first_sha256=digest(event),
                original_pngs={str(p["slide_number"]): p["png_sha256"] for p in packet["page_facts"]})


def followup(deck, packet, event, stage):
    path = local(root(deck) / "followups" / packet["packet_id"] / (stage + ".json"))
    if not path.exists():
        return None
    saved = read(path)
    if saved["kind"] not in (("amendment", "manual_adjudication") if stage == "amendment" else ("supplement",)):
        raise ValueError("Wrong follow-up stage")
    binding = followup_binding(packet, event)
    actual = trusted_events.verify(deck, saved["kind"], saved["id"], binding)
    if saved != actual or timestamp(actual["at"]) < timestamp(event["at"]):
        raise ValueError("Changed follow-up or stale confirmation")
    if actual["kind"] == "manual_adjudication":
        if actual.get("actor") != "user":
            raise ValueError("Manual adjudication requires a user decision")
    elif (actual.get("actor") != packet["critic"] or actual.get("context") != packet["context"]
          or actual.get("source_session_id") != packet["context"]):
        raise ValueError("Wrong follow-up reviewer")
    return json.loads(actual["text"], object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)


def _inspect(deck, packet, event):
    path = receipt_path(deck, packet)
    friction = None
    errors, pages, findings, clarifies, violations = [], [], [], [], []
    try:
        body = json.loads(event["text"], object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)
        if not isinstance(body, dict) or not isinstance(body.get("pages"), list):
            raise ValueError("Expected an array of original pages")
        friction = body.get("overall_visual_friction")
        if friction is not None and not isinstance(friction, str):
            raise ValueError("overall_visual_friction must be a string")
        pages = body["pages"]
        clarifies = body.get("clarifies", [])
        if not isinstance(clarifies, list) or not all(
                isinstance(c, dict) and isinstance(c.get("event_sha256"), str) for c in clarifies):
            raise ValueError("Expected clarification references")
    except (ValueError, RecursionError) as exc:
        errors.append(str(exc))
    amendment = followup(deck, packet, event, "amendment")
    supplement = followup(deck, packet, event, "supplement")
    if supplement:
        if clarifies or any(p.get("rechecks") for p in pages):
            raise ValueError("Separate follow-up requires a sealed first reading")
        clarifies = supplement.get("clarifies", [])
        for p in pages:
            if checks := supplement.get("rechecks", {}).get(str(p["slide_number"])):
                p["rechecks"] = checks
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
                violations.append(_violation(findings[-1], str(exc)))
                # Preserve the finding and its ID even when the classification is invalid.
                errors.append(f"{issue['issue_id']}: {exc}")
    if missing := expected.keys() - seen:
        errors.append(f"Missing original pages {sorted(missing)}")
    result = dict(packet_id=packet["packet_id"], context=packet["context"],
                render_id=packet["render_id"], approval=packet["approval"],
                build_id=packet["build_id"], event_id=event["id"], event_sha256=digest(event),
                original_pngs={str(n): page["png_sha256"] for n, page in expected.items()}, clarifies=clarifies,
                raw_path=path.relative_to(deck).as_posix(), pages=pages, findings=findings,
                errors=errors, status="pending_organization" if errors else "ready")
    if isinstance(friction, str):
        result["overall_visual_friction"] = friction
    result["provenance"] = event.get("provenance", "legacy_unverified"
                                     if event.get("channel") == "local" else "signed")
    result["read_audit"] = event.get("read_audit", {"status": "unknown"})
    if amendment:
        result["amendment"] = amendment
    if supplement:
        result["supplement_sha256"] = digest(supplement)
    if (event.get("provenance") == "host_extracted" and not supplement
            and (clarifies or any(isinstance(p, dict) and p.get("rechecks") for p in pages))):
        result.update(audit_blocked=True, status="reassign")
    quarantine = local(root(deck) / "audit" / (packet["packet_id"] + ".json"))
    if quarantine.exists() or result["read_audit"]["status"] == "contaminated":
        result.update(audit_blocked=True, status="reassign")
    if errors:
        result["recovery_guide"] = _guide(result, violations)
    return result


def keep_unparsed_images(deck, packet, event):
    """Retain the originals a later isolated reviewer needs to clarify a broken reply."""
    if not _inspect(deck, packet, event)["errors"]:
        return
    for page in packet["page_facts"]:
        target = local(root(deck) / "originals" / (page["png_sha256"] + ".png"))
        if not target.exists():
            source = local(deck / "05_qa" / page["png_path"])
            write_asset_bytes(target, source.read_bytes())
        if file_digest(target) != page["png_sha256"]:
            raise ValueError("Changed original PNG during observation archive")


def historical_packet(deck, packet):
    """Verify a separate assignment on archived PNGs. Never changes the active dispatch."""
    old = packet["packet_id"]
    path = local(root(deck) / "historical" / old / "assignment.json")
    if not path.exists():
        return None
    assignment = read(path)
    original = _receipt(deck, packet)
    request = assignment["request"]
    result = _verified(deck, request, assignment["event_id"])
    if (not original or request["historical_for"] != old or request["first_sha256"] != digest(original)
            or result["context"].casefold() == packet["context"].casefold()
            or any(packet[k] != result[k] for k in ("build_id", "render_id", "page_facts", "required_pages",
                                                     "authors", "coordinator", "approval"))):
        raise ValueError("Changed historical review assignment")
    for p in packet["page_facts"]:
        sha = p["png_sha256"]
        if file_digest(root(deck) / "originals" / (sha + ".png")) != sha:
            raise ValueError(f"Changed historical original {sha}")
    return result


def history(deck):
    """All received messages, including unscored, replaced and unparseable replies."""
    result, receipts = [], {}
    for entry in _history(deck, receipts=receipts):
        packet = entry["packet"]
        event = receipts.pop(packet["packet_id"], None) or _receipt(deck, packet)
        if entry.get("observation_sha256") and digest(event) != entry["observation_sha256"]:
            raise ValueError(f"Missing or changed observation receipt {packet['packet_id']}")
        if event:
            result.append(_inspect(deck, packet, event))
            if archived := historical_packet(deck, packet):
                if confirmation := _receipt(deck, archived):
                    result.append(_inspect(deck, archived, confirmation))
    return result


def validate_submission(deck, packet, event, review):
    item = _inspect(deck, packet, event)
    if item.get("audit_blocked"):
        raise ValueError("Independent reading disqualified by source audit. Reassign to a fresh viewer.")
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


def require_receipt(deck, packet, review):
    batch = next((r for r in _history(deck) if r["packet"] == packet), None)
    if not batch:
        raise ValueError("Missing independent review receipt")
    _require_committed_receipt(deck, batch, review)


def _require_committed_receipt(deck, batch, review):
    packet = batch["packet"]
    event = _receipt(deck, packet)
    if (not event or review.get("observation_id") != event["id"]
            or batch.get("observation_sha256") != digest(event)):
        raise ValueError("Missing independent review receipt")
    if timestamp(review["reviewed_at"]) < timestamp(event["at"]):
        raise ValueError("Review predates independent reply")
    validate_submission(deck, packet, event, review)
