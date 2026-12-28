"""Review dispatch. Replay the original assignment chain on every read."""
from scripts import project_lock, trusted_events
from scripts.approvals import atomic, digest, local, read, timestamp
from scripts.contract_versions import CANDIDATE, project_version, require_current
from scripts.issue_history import _ledger
from scripts.render_evidence import check_render


def root(deck):
    return local(deck / "06_output/review")


def exclusive(deck):
    return project_lock.exclusive(root(deck) / "critic.lock")


def _facts(deck, report, *, prepare=False):
    from scripts.review_packet import _attachments
    from scripts.critic_issues import approved_outline
    from scripts.template_comparison import reference_digest

    if project_version(deck) != CANDIDATE or report.get("schema_version") != CANDIDATE:
        raise ValueError("Expected a candidate review")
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
                rendered_at=report["rendered_at"], attachments=_attachments(deck, report),
                reference_sha256=reference_digest(deck, report, prepare=prepare),
                required_pages=sorted(build["pages"]), page_facts=facts, approval=approved_outline(deck))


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


def _receipt(deck, packet):
    path = local(root(deck) / "observations" / (packet["packet_id"] + ".json"))
    if not path.exists():
        return None
    saved = read(path)
    if saved != observation_event(deck, packet, saved["id"]):
        raise ValueError("Changed critic receipt")
    return saved


def _history(deck):
    path = local(root(deck) / "dispatches.json")
    if not path.exists():
        if any((root(deck) / "packets").glob("*.json")):
            raise ValueError("Missing review dispatch history")
        return []
    rows = read(path)
    if not isinstance(rows, list) or not rows:
        raise ValueError("Invalid review dispatch history")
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
            elif not _receipt(deck, previous):
                raise ValueError("Missing receipt or explicit revocation")
        previous = packet
    return rows


def status(deck):
    rows = _history(deck)
    result = []
    for i, row in enumerate(rows):
        packet = row["packet"]
        successor = rows[i+1]["request"] if i+1 < len(rows) else {}
        state = "revoked" if successor.get("supersedes") else (
            "received" if _receipt(deck, packet) else "pending")
        result.append(dict(packet_id=packet["packet_id"], build_id=packet["build_id"],
                           render_id=packet["render_id"], critic=packet["critic"],
                           required_pages=packet["required_pages"], state=state,
                           reason=successor.get("reason")))
    return result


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
        from scripts.critic_issues import pending
        request = dict(**facts, **identities, pending_ids=sorted(pending(deck, _ledger(deck)[1])),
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
    facts = _facts(deck, report)
    rows = _history(deck)
    if not rows:
        raise ValueError("Pending independent assignment")
    packet = rows[-1]["packet"]
    target, render = _paths(deck, packet)
    if (any(packet[k] != v for k, v in facts.items()) or read(target) != packet
            or read(render).get("packet_sha256") != digest(packet)):
        raise ValueError("Stale review packet or changed attachments")
    return packet


def local_reply(deck, packet, kind, binding, path, prior):
    """Require the critic's own packet and context echoes before attaching a reply."""
    import json
    from scripts.critic_observations import _unique_keys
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


def receive(deck, report, event_id=None, *, reply_file=None):
    require_current(deck)
    with exclusive(deck):
        packet = current_packet(deck, report)
        old = _receipt(deck, packet)
        if reply_file:
            event_id = local_reply(deck, packet, "observation", observation_binding(packet), reply_file, old)
        elif trusted_events.evidence_mode(deck) == "local":
            raise ValueError("Use --observe-file with the original independent reply")
        event = observation_event(deck, packet, event_id)
        if old is not None and old != event:
            raise ValueError("Already received a different independent reply")
        rows = _history(deck)
        saved = rows[-1].get("observation_sha256")
        if saved and saved != digest(event):
            raise ValueError("Conflicting independent reply")
        if old is None:
            from scripts.critic_issues import check_reclassification
            from scripts.critic_observations import _inspect
            check_reclassification(deck, _inspect(deck, packet, event))
            atomic(root(deck) / "observations" / (packet["packet_id"] + ".json"), event)
        if not saved:
            rows[-1]["observation_sha256"] = digest(event)
            atomic(root(deck) / "dispatches.json", rows)
        from scripts.critic_observations import keep_unparsed_images
        keep_unparsed_images(deck, packet, event)
        return event


def require_receipt(deck, packet, review):
    from scripts.critic_observations import validate_submission
    event = _receipt(deck, packet)
    batch = next((r for r in _history(deck) if r["packet"] == packet), None)
    if (not event or not batch or review.get("observation_id") != event["id"]
            or batch.get("observation_sha256") != digest(event)):
        raise ValueError("Missing independent review receipt")
    if timestamp(review["reviewed_at"]) < timestamp(event["at"]):
        raise ValueError("Review predates independent reply")
    validate_submission(deck, packet, event, review)
