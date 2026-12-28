"""Replay independent findings for both new assignments and coordinator scoring."""
from collections import defaultdict

from scripts.project_io import file_digest
from scripts.critic_observations import classification, concrete, history


def _identity(message, numbers):
    by_page = {p["slide_number"]: p["png_sha256"] for p in message["pages"]}
    if (not isinstance(numbers, list) or not numbers
            or any(type(n) is not int or n not in by_page for n in numbers)
            or len(set(numbers)) != len(numbers)):
        raise ValueError("Finding must identify distinct original pages in its review packet")
    return dict(page_numbers=numbers, image_hashes={str(n): by_page[n] for n in numbers},
                observation_sha256=message["event_sha256"], observation_id=message["event_id"],
                packet_id=message["packet_id"], build_id=message["build_id"], render_id=message["render_id"])


def _finding(message, raw):
    number, code = raw["slide_number"], raw["code"]
    scope, severity = classification(raw, {p["slide_number"] for p in message["pages"]})
    identity = _identity(message, scope)
    return dict(**identity, issue_id=raw["issue_id"], code=code, slide_number=number,
                png_sha256=raw["png_sha256"], description=raw["description"], action="pending",
                severity=severity)


def _recheck(previous, event, source, message):
    """Only a later reviewer may close a particular earlier observation on fresh images."""
    key, action = event["issue_id"], event["action"]
    if (previous["build_id"] == message["build_id"] or previous["render_id"] == message["render_id"]
            or source["packet_id"] == message["packet_id"]):
        raise ValueError(f"{key}: rebuild, rerender and recheck independently")
    old = previous["page_numbers"]
    mapping = event.get("page_mapping", {str(n): n for n in old})
    if (not isinstance(mapping, dict) or set(mapping) != {str(n) for n in old}
            or any(v is not None and (type(v) is not int or v < 1) for v in mapping.values())):
        raise ValueError(f"{key}: incomplete page mapping")
    targets = [mapping[str(n)] for n in old]
    before, after = source["approval"], message["approval"]
    if old != targets:
        if not before or not after or before["snapshot"] == after["snapshot"]:
            raise ValueError(f"{key}: fresh Gate 1 approval required for page mapping")
        if not concrete(event.get("evidence")):
            raise ValueError(f"{key}: missing mapping evidence")
        for n, target in zip(old, targets):
            title = before["titles"][str(n)]
            if target is None:
                if title in after["titles"].values() or len(after["titles"]) >= len(before["titles"]):
                    raise ValueError(f"{key}: old content still present")
            elif after["titles"].get(str(target)) != title:
                raise ValueError(f"{key}: mapped page changed identity")
    if action == "withdraw":
        if any(target is not None for target in targets) or not concrete(event.get("evidence")):
            raise ValueError(f"{key}: withdrawal requires deletion and evidence")
        targets = [event["slide_number"]]
    elif None in targets or event["slide_number"] != mapping[str(previous["slide_number"])]:
        raise ValueError(f"{key}: wrong destination page")
    identity = _identity(message, targets)
    if action == "resolve" and all(previous["image_hashes"][str(n)] == identity["image_hashes"][str(target)]
                                   for n, target in zip(old, targets)):
        raise ValueError(f"{key}: recheck requires a changed image")
    for page in message["pages"]:
        if page["slide_number"] not in targets:
            continue
        checks = [c for c in page.get("rechecks", []) if isinstance(c, dict) and c.get("issue_id") == key]
        if (len(checks) != 1 or checks[0].get("previous_event_sha256") != previous["observation_sha256"]
                or checks[0].get("result") != action or not concrete(checks[0].get("observation"))
                or checks[0].get("page_mapping") != event.get("page_mapping")):
            raise ValueError(f"{key}: missing independent recheck on page {page['slide_number']}")
    return dict(**identity, previous_event_sha256=previous["observation_sha256"])


def _replay(messages, events, *, first_new=None):
    """Reconstruct the active set. Neither a replaced QA file nor an edited projection can clear it."""
    grouped, sources, active, closed = defaultdict(list), {}, {}, set()
    for i, event in enumerate(events):
        grouped[event["packet_id"]].append((i, event))
    for message in messages:
        packet = message["packet_id"]
        sources[packet] = message
        if message["errors"]:
            continue
        for raw in message["findings"]:
            current = _finding(message, raw)
            key = current["issue_id"]
            previous = active.get(key)
            if key in closed or previous and any(previous[k] != current[k] for k in (
                    "slide_number", "code", "page_numbers")):
                raise ValueError(f"{key}: changed or reused issue identity")
            if previous and previous["severity"] == "P0":
                current["severity"] = "P0"
            active[key] = current
        for i, event in grouped.pop(packet, []):
            key, action = event["issue_id"], event["action"]
            prior = active.get(key)
            if not prior or prior["code"] != event["code"]:
                raise ValueError(f"{key}: missing or mismatched original observation")
            if prior["severity"] == "P0" and event["severity"] != "P0":
                raise ValueError(f"{key}: cannot downgrade P0")
            if action in ("resolve", "withdraw"):
                proof = _recheck(prior, event, sources[prior["packet_id"]], message)
                del active[key]
                closed.add(key)
            else:
                if (action not in ("open", "retain", "escalate") or prior["packet_id"] != packet
                        or event["slide_number"] != prior["slide_number"]):
                    raise ValueError(f"{key}: missing fresh observation on the original page")
                if action == "retain" and (event["severity"] != "P1" or not concrete(event.get("evidence"))
                                            or not concrete(event.get("reason"))):
                    raise ValueError(f"{key}: retaining P1 requires evidence and reason")
                proof = _identity(message, prior["page_numbers"])
                active[key] = event
            if first_new is not None and i >= first_new:
                event.update(proof)
            elif any(event.get(k) != value for k, value in proof.items()):
                raise ValueError(f"{key}: disposition differs from archived observations")
    if grouped:
        raise ValueError("Disposition without archived independent receipt")
    return active


def _misclassified(item):
    """A single-page P1 cannot name the cross-page SEMANTIC red line."""
    return (item["code"] == "SEMANTIC" and item["severity"] == "P1"
            and item.get("page_numbers", [item["slide_number"]]) == [item["slide_number"]])


def _confirms(earlier, message, correction):
    found = {issue["issue_id"]: issue for issue in message["findings"]}
    notes = correction.get("reclassifications", [])
    if not isinstance(notes, list) or not all(isinstance(note, dict) for note in notes):
        return False
    if message.get("audit_blocked"):
        return False
    if notes and earlier.get("provenance") in ("host_extracted", "coordinator_transcribed"):
        if (earlier.get("amendment", {}).get("reclassifications") != notes
                or not message.get("supplement_sha256")):
            return False
    changed = 0
    for old in earlier["findings"]:
        new = found.get(old["issue_id"])
        if (not new or new["slide_number"] != old["slide_number"]
                or sorted(old.get("page_numbers", [old["slide_number"]])) !=
                   sorted(new.get("page_numbers", [new["slide_number"]]))
                or old["severity"] == "P0" and new["severity"] != "P0"):
            return False
        if old["severity"] != new["severity"] and (
                earlier["original_pngs"] != message["original_pngs"]
                or earlier["render_id"] != message["render_id"]
                or earlier["context"].strip().casefold() == message["context"].strip().casefold()):
            return False
        if old["code"] == new["code"]:
            continue
        # The original critic's amendment and a second reading of the very same
        # images must agree. A correction can never close or downgrade an issue.
        if (not _misclassified(old) or new["code"] not in ("FM-05", "FM-06", "FM-07")
                or earlier["original_pngs"] != message["original_pngs"]
                or earlier["render_id"] != message["render_id"]
                or earlier["context"].strip().casefold() == message["context"].strip().casefold()):
            return False
        matches = [note for note in notes if note.get("issue_id") == old["issue_id"]]
        if len(matches) != 1:
            return False
        note, = matches
        if (not concrete(note.get("reason")) or note.get("original_code") != old["code"]
                or any(note.get(k) != earlier[k] for k in ("packet_id", "context"))
                or type(note.get("slide_number")) is not int
                or any(note.get(k) != new[k] for k in ("slide_number", "code", "severity"))):
            return False
        changed += 1
    return changed == len(notes)


def _unorganized(deck, messages):
    awaiting = {}
    for message in messages:
        if message["errors"]:
            awaiting[message["event_sha256"]] = message
            continue
        for correction in message["clarifies"]:
            earlier = awaiting.get(correction.get("event_sha256"))
            if (not earlier or not concrete(correction.get("reason"))
                    or correction.get("original_pngs") != earlier["original_pngs"]
                    or not earlier["original_pngs"].keys() <= message["original_pngs"].keys()):
                continue
            if not _confirms(earlier, message, correction):
                continue
            for sha in earlier["original_pngs"].values():
                if file_digest(deck / "06_output/review/originals" / (sha + ".png")) != sha:
                    raise ValueError("Changed clarification evidence")
            del awaiting[earlier["event_sha256"]]
    return awaiting.values()


def check_reclassification(deck, incoming):
    """Reject a conflicting replacement before it can occupy an issue ID in replay."""
    if (incoming["errors"] or not incoming["findings"]
            or incoming.get("provenance") == "host_extracted" and not incoming["clarifies"]):
        return
    found = {f["issue_id"] for f in incoming["findings"]}
    for earlier in _unorganized(deck, history(deck)):
        if not any(_misclassified(f) and f["issue_id"] in found for f in earlier["findings"]):
            continue
        if _unorganized(deck, [earlier, incoming]):
            raise ValueError("Conflicting classification. Recheck the original images, "
                             "all findings and the original critic's amendment.")


def require_organized(deck):
    """Before replacing the current images, require clarification of broken receipts."""
    from scripts.contract_versions import CANDIDATE, project_version
    if project_version(deck) != CANDIDATE:
        return
    for item in _unorganized(deck, history(deck)):
        raise ValueError(f"Pending observation {item['packet_id']}: keep render {item['render_id']} "
                         "and clarify original evidence before rebuilding or rerendering")


def pending(deck, data):
    messages = history(deck)
    active = set(_replay(messages, data["events"]))
    active.update(f["issue_id"] for item in _unorganized(deck, messages) for f in item["findings"])
    return active
