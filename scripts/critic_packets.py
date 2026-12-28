"""Review dispatch. Replay the original assignment chain on every read."""
from scripts import trusted_events
from scripts.project_lock import critic_lock as exclusive
from scripts.project_io import atomic, digest, local, read, timestamp
from scripts.contract_versions import CANDIDATE, project_version, require_current
from scripts.issue_ledger import load_ledger
from scripts.render_evidence import attachments, check_render
from scripts.comparison_evidence import reference_digest
from scripts.critic_findings import check_reclassification, pending
from scripts.critic_observations import (
    _history, _inspect, _receipt, _require_committed_receipt, _unique_keys, _verified, keep_unparsed_images,
    observation_binding, observation_event, require_receipt, root, status,
)
from scripts.outline_approval import gate1_record


def approved_outline(deck):
    path = deck / "02_outline.json"
    if not path.is_file():
        return None
    outline = read(path)
    receipt = gate1_record(deck, outline)
    return dict(snapshot=receipt["snapshot"], titles={
        str(p["slide_number"]): digest(p["action_title"]) for p in outline["slides"]})


def _facts(deck, report, *, prepare=False, build=None):
    if project_version(deck) != CANDIDATE or report.get("schema_version") != CANDIDATE:
        raise ValueError("Expected a candidate review")
    if build is None:
        build = check_render(deck, report)
    slides = {s["slide_number"]: s for s in read(deck / "03_spec.json")["slides"]}
    facts = []
    for p in report["pages"]:
        n = p["slide_number"]
        anchors = [{"claim_id": item["claim_id"], "block_id": block["block_id"]}
                   for block in slides[n]["blocks"] for item in block.get("evidence", [])]
        facts.append(dict(slide_number=n, png_sha256=p["png_sha256"], png_path=p["png_path"],
                          width=p["width"], height=p["height"], anchors=anchors))
    return dict(build_id=build["build_id"], pptx_sha256=report["pptx_sha256"], render_id=report["render_id"], purpose=build["purpose"],
                rendered_at=report["rendered_at"], attachments=attachments(report),
                reference_sha256=reference_digest(deck, report, prepare=prepare),
                required_pages=sorted(build["pages"]), page_facts=facts, approval=approved_outline(deck))


def _paths(deck, packet):
    name = packet["render_id"] + ".json"
    return root(deck) / "packets" / name, root(deck) / "renders" / name


def _publish(deck, packet):
    target, render = _paths(deck, packet)
    saved = read(render)
    if not target.exists() or read(target) != packet:
        atomic(target, packet)
    if saved.get("packet_sha256") != digest(packet):
        atomic(render, dict(saved, packet_sha256=digest(packet)))
    return packet


def viewer_brief(deck, packet):
    """Only the viewer section is suitable for the first, isolated reading."""
    files = packet["attachments"]
    pages = [dict(slide_number=p["slide_number"], png_path=path, png_sha256=sha,
                  width=p["width"], height=p["height"], anchors=p["anchors"])
             for p, (path, sha) in zip(packet["page_facts"], files["images"][1:], strict=True)]
    viewer = dict(packet_id=packet["packet_id"], context=packet["context"],
                  attachments=dict(anchor=files["anchor"], checklist=files["checklist"],
                                   spec_sha256=files["spec"][1], contact_sheet=files["images"][0]),
                  page_facts=pages)
    path, _ = _paths(deck, packet)
    return dict(viewer=viewer, coordinator=dict(
        packet_path=path.relative_to(deck).as_posix(), render_id=packet["render_id"],
        pending_ids=packet["pending_ids"], reference_sha256=packet["reference_sha256"]))


def dispatch(deck, report, identities, event_id, supersedes, reason, binding_only, can_view=False):
    require_current(deck)
    if identities["isolation"] != "fresh_read_only":
        raise ValueError("Pending independent visual review")
    with exclusive(deck):
        rows = _history(deck)
        is_local = trusted_events.evidence_mode(deck) == "local"
        if is_local and not can_view:
            raise ValueError("Confirm a fresh viewer with --can-view and actual session IDs")
        if can_view and (event_id or binding_only or not is_local):
            raise ValueError("Local dispatch requires a local project and actual viewer context IDs")
        facts = _facts(deck, report, prepare=binding_only or can_view)
        last = rows[-1]["packet"] if rows else None
        if can_view:
            expected = dict(**identities, **facts, supersedes=supersedes, reason=reason)
            if last and all(last[k] == v for k, v in expected.items()):
                return _publish(deck, last)
            if any(r["packet"]["context"].strip().casefold() == identities["critic"].strip().casefold()
                   for r in rows):
                raise ValueError("Use a fresh independent context for each assignment")
        if event_id and any(r["packet"]["reviewer_event"] == event_id for r in rows):
            expected = dict(**identities, **facts, supersedes=supersedes, reason=reason)
            if last["reviewer_event"] != event_id or any(last[k] != v for k, v in expected.items()):
                raise ValueError("Revoked, replayed, or conflicting review event")
            return _publish(deck, last)
        if supersedes is not None:
            if not last or last["packet_id"] != supersedes or not reason or not reason.strip():
                raise ValueError("Expected active packet and explicit revocation reason")
        elif reason or (last and not _receipt(deck, last)):
            raise ValueError("Pending receipt: use --supersedes with --reason for reassignment")
        request = dict(**facts, **identities, pending_ids=sorted(pending(deck, load_ledger(deck)[1])),
                       previous=digest(last) if last else None, supersedes=supersedes, reason=reason)
        if binding_only:
            return request
        if can_view:
            # Local identities are actual session IDs, not display names.
            creators = [*identities["authors"], identities["coordinator"]]
            event_id = trusted_events.record(deck, "reviewer", request, identities["isolation"],
                actor=identities["critic"], context=identities["critic"], can_view=can_view,
                creator_contexts={person: person for person in creators})
        packet = _verified(deck, request, event_id)
        if last and timestamp(packet["issued_at"]) < timestamp(last["issued_at"]):
            raise ValueError("Stale reviewer assignment")
        rows.append(dict(request=request, packet=packet))
        atomic(root(deck) / "dispatches.json", rows)
        return _publish(deck, packet)


def current_packet(deck, report):
    return _current_dispatch(deck, report)[-1]["packet"]


def _reviewed_packet(deck, report, review, build):
    batch = _current_dispatch(deck, report, build)[-1]
    if batch["packet"]["packet_id"] != review.get("packet_id"):
        raise ValueError("Revoked or missing packet")
    _require_committed_receipt(deck, batch, review)
    return batch["packet"]


def _current_dispatch(deck, report, build=None):
    facts = _facts(deck, report, build=build)
    rows = _history(deck)
    if not rows:
        raise ValueError("Pending independent assignment")
    packet = rows[-1]["packet"]
    target, render = _paths(deck, packet)
    if (any(packet[k] != v for k, v in facts.items()) or read(target) != packet
            or read(render).get("packet_sha256") != digest(packet)):
        raise ValueError("Stale review packet or changed attachments")
    return rows


def local_reply(deck, packet, kind, binding, path, prior):
    """Require the critic's own packet and context echoes before attaching a reply."""
    import json
    if trusted_events.evidence_mode(deck) != "local":
        raise ValueError("Signed projects require signed critic events")
    if not path.resolve().is_relative_to(deck.resolve()):
        raise ValueError("Independent reply must be archived inside the project")
    text = local(path.absolute()).read_bytes().decode("utf-8-sig")
    body = json.loads(text, object_pairs_hook=_unique_keys)
    keys = ("packet_id", "context", "opened_at") if kind == "comparison" else ("packet_id", "context")
    if not isinstance(body, dict) or any(body.get(k) != binding[k] for k in keys):
        raise ValueError("Wrong or missing packet, reviewer context or comparison opening")
    if prior and prior["text"] == text:
        return prior["id"]
    return trusted_events.record(deck, kind, binding, text, actor=packet["critic"],
                                 context=packet["context"], can_view=True)


def receive(deck, report, event_id=None, *, reply_file=None, inspect=False):
    require_current(deck)
    with exclusive(deck):
        rows = _current_dispatch(deck, report)
        packet = rows[-1]["packet"]
        old = _receipt(deck, packet)
        if reply_file:
            event_id = local_reply(deck, packet, "observation", observation_binding(packet), reply_file, old)
        elif trusted_events.evidence_mode(deck) == "local":
            raise ValueError("Use --observe-file with the original independent reply")
        event = old if old and event_id == old["id"] else observation_event(deck, packet, event_id)
        if old is not None and old != event:
            raise ValueError("Already received a different independent reply")
        saved = rows[-1].get("observation_sha256")
        if saved and saved != digest(event):
            raise ValueError("Conflicting independent reply")
        item = _inspect(deck, packet, event)
        if old is None:
            check_reclassification(deck, item)
        path = root(deck) / "dispatches.json"
        if digest(read(path)) != digest(rows):
            raise ValueError("Review dispatch changed during receipt")
        if old is None:
            atomic(root(deck) / "observations" / (packet["packet_id"] + ".json"), event)
        if not saved:
            rows[-1]["observation_sha256"] = digest(event)
            atomic(path, rows)
        if item["errors"]:
            keep_unparsed_images(deck, packet, event)
        if inspect:
            # Read back the committed chain under the same lock, including prior receipts.
            from scripts.critic_observations import history
            messages = history(deck)
            if not messages or messages[-1] != item:
                raise ValueError("Observation changed during receipt")
            return item
        return event
