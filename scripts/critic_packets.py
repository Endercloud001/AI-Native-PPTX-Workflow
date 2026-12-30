"""Review dispatch. Replay the original assignment chain on every read."""
from hashlib import sha256
from scripts import trusted_events, critic_source
from scripts.project_lock import critic_lock as exclusive
from scripts.project_io import atomic, digest, file_digest, local, read, timestamp
from scripts.contract_versions import CANDIDATE, project_version, require_current
from scripts.issue_ledger import load_ledger, classification_prompt
from scripts.render_evidence import CHECKLIST, attachments, check_render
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


def _facts(deck, report, *, prepare=False, build=None, prepared=None):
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
    design = CHECKLIST.with_name("design-review-checklist.md")
    return dict(build_id=build["build_id"], pptx_sha256=report["pptx_sha256"], render_id=report["render_id"], purpose=build["purpose"],
                design_checklist=["references/" + design.name, file_digest(design)],
                rendered_at=report["rendered_at"], attachments=attachments(report),
                reference_sha256=reference_digest(deck, report, prepare=prepare, prepared=prepared),
                required_pages=sorted(build["pages"]), page_facts=facts, approval=approved_outline(deck))


def _matches(packet, expected):
    # Only called after _history has verified the original event chain.
    # 653238f shipped the companion with LF or Windows CRLF. Pin both exact
    # byte streams without changing the event, packet ID or new dispatches.
    if packet.get("design_checklist") in (
        ["references/design-review-checklist.md", "e9ca7fd4cc77e997794105b50a70260cdfe344102f388525dc3a229f7e1fd08a"],
        ["references/design-review-checklist.md", "19290ed2fff96acc99b516dde9a33ae7d7c16b7b8fb43930a4a0cfaca1e30617"],
    ):
        expected = dict(expected, design_checklist=packet["design_checklist"])
    # Authenticated pre-companion 1.3 assignments keep their original signed shape.
    return all(k in packet and packet[k] == value for k, value in expected.items()
               if k != "design_checklist" or k in packet)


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
    if "allsteps" in files:
        viewer["attachments"]["allsteps"] = files["allsteps"]
    path, _ = _paths(deck, packet)
    if "design_checklist" in packet:
        viewer["attachments"]["design_checklist"] = packet["design_checklist"]
    instructions = (classification_prompt() +
                    " 可选顶层字符串 overall_visual_friction：从目标受众第一眼看，指出最影响美感或阅读的"
                    "一两处整体障碍，如色块压迫、版式单调或多余文本框。无则留空。")
    return dict(viewer=viewer, instructions=instructions, coordinator=dict(
        packet_path=path.relative_to(deck).as_posix(), render_id=packet["render_id"],
        pending_ids=packet["pending_ids"], reference_sha256=packet["reference_sha256"]))


def dispatch(deck, report, identities, event_id, supersedes, reason, binding_only, can_view=False):
    require_current(deck)
    if identities["isolation"] != "fresh_read_only":
        raise ValueError("Pending independent visual review")
    from contextlib import nullcontext
    from scripts.comparison_evidence import prepare_references
    from scripts.project_io import file_digest
    prepare = binding_only or can_view
    if prepare:
        with exclusive(deck):
            check_render(deck, report)
            index = local(root(deck) / "references" / report["render_id"] / "index.json")
            previous = file_digest(index) if index.exists() else None
            head = digest(_history(deck))
    stage = prepare_references(deck, report) if prepare else nullcontext()
    with stage as prepared, exclusive(deck):
        require_current(deck)
        rows = _history(deck)
        if prepare and (digest(rows) != head or (file_digest(index) if index.exists() else None) != previous):
            raise ValueError("STALE_ATTEMPT: review dispatch changed during reference preparation")
        is_local = trusted_events.evidence_mode(deck) == "local"
        if is_local and not can_view:
            raise ValueError("Confirm a fresh viewer with --can-view and actual session IDs")
        if can_view and (event_id or binding_only or not is_local):
            raise ValueError("Local dispatch requires a local project and actual viewer context IDs")
        facts = _facts(deck, report, prepare=prepare, prepared=prepared)
        last = rows[-1]["packet"] if rows else None
        if can_view:
            expected = dict(**identities, **facts, supersedes=supersedes, reason=reason)
            if last and _matches(last, expected):
                return _publish(deck, last)
            if any(r["packet"]["context"].strip().casefold() == identities["critic"].strip().casefold()
                   for r in rows):
                raise ValueError("Use a fresh independent context for each assignment")
        if event_id and any(r["packet"]["reviewer_event"] == event_id for r in rows):
            expected = dict(**identities, **facts, supersedes=supersedes, reason=reason)
            if last["reviewer_event"] != event_id or not _matches(last, expected):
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
    if "evidence_summary" in review and review["evidence_summary"] != evidence_summary(deck, review["packet_id"]):
        raise ValueError("Changed independent evidence summary")
    return batch["packet"]


def _current_dispatch(deck, report, build=None):
    facts = _facts(deck, report, build=build)
    rows = _history(deck)
    if not rows:
        raise ValueError("Pending independent assignment")
    packet = rows[-1]["packet"]
    target, render = _paths(deck, packet)
    if (not _matches(packet, facts) or read(target) != packet
            or read(render).get("packet_sha256") != digest(packet)):
        raise ValueError("Stale review packet or changed attachments")
    return rows


def _packet_by_id(deck, packet_id):
    from scripts.critic_observations import historical_packet
    rows = _history(deck)
    for row in rows:
        if row["packet"]["packet_id"] == packet_id:
            return row["packet"]
    for row in rows:
        archived = historical_packet(deck, row["packet"])
        if archived and archived["packet_id"] == packet_id:
            return archived
    raise ValueError("Unknown packet ID")


def historical_dispatch(deck, packet_id, viewer):
    """Create a clarification-only dispatch. Its ID cannot be submitted to the QA writer."""
    from scripts.critic_observations import historical_packet
    from scripts.project_io import file_digest
    require_current(deck)
    with exclusive(deck):
        if trusted_events.evidence_mode(deck) != "local":
            raise ValueError("Historical local recovery cannot replace signed evidence")
        old = _packet_by_id(deck, packet_id)
        first = _receipt(deck, old)
        if old.get("historical_for") or not first or not _inspect(deck, old, first)["errors"]:
            raise ValueError("Expected a pending original batch")
        if archived := historical_packet(deck, old):
            if archived["context"] != viewer:
                raise ValueError("Different historical viewer already assigned")
            return viewer_brief(deck, archived)["viewer"]
        if any(r["packet"]["context"].casefold() == viewer.casefold() for r in _history(deck)):
            raise ValueError("Use a fresh independent context")
        files = []
        for p in old["page_facts"]:
            sha = p["png_sha256"]
            path = root(deck) / "originals" / (sha + ".png")
            if file_digest(path) != sha:
                raise ValueError(f"Changed historical original {sha}")
            files.append([path.relative_to(deck).as_posix(), sha])
        request = {k: old[k] for k in ("build_id", "render_id", "rendered_at", "page_facts", "required_pages",
                                       "authors", "coordinator", "approval", "isolation")}
        request.update(historical_for=packet_id, first_sha256=digest(first), critic=viewer,
                       pending_ids=[], reference_sha256=None,
                       attachments=dict(old["attachments"], images=[None, *files]))
        request["attachments"].pop("allsteps", None)  # Only archived originals are available here.
        _pin_host(deck)
        creators = [*old["authors"], old["coordinator"]]
        eid = trusted_events.record(deck, "reviewer", request, old["isolation"], actor=viewer, context=viewer,
                                    can_view=True, creator_contexts={p: p for p in creators})
        archived = _verified(deck, request, eid)
        atomic(root(deck) / "historical" / packet_id / "assignment.json", dict(request=request, event_id=eid))
        return viewer_brief(deck, archived)["viewer"]


def historical_receive(deck, packet_id, source):
    from scripts.critic_observations import receipt_path
    require_current(deck)
    packet = _packet_by_id(deck, packet_id)
    if not packet.get("historical_for"):
        raise ValueError("Expected a historical clarification packet")
    original = _prepare_reply(deck, packet, "observation", source)
    with exclusive(deck):
        require_current(deck)
        if packet != _packet_by_id(deck, packet_id):
            raise ValueError("Changed historical review")
        eid = local_reply(deck, packet, "observation", observation_binding(packet), None, _receipt(deck, packet),
                          original=original)
        event = observation_event(deck, packet, eid)
        item = _inspect(deck, packet, event)
        if item["status"] != "ready":
            raise ValueError("Historical reading requires valid independent observations")
        atomic(receipt_path(deck, packet), event)
        return item


def verify_raw(deck, packet_id, kind, path):
    """Compare a supplied public text with the checked archive. No attribution inferred."""
    packet = _packet_by_id(deck, packet_id)
    raw = path.read_bytes()
    body = critic_source.parse(raw.decode("utf-8-sig"))
    if kind == "observation":
        event = _receipt(deck, packet)
        binding = observation_binding(packet)
    elif kind == "comparison":
        from scripts.comparison_evidence import _path, comparison_results
        receipt = _path(deck, packet, "receipt.json")
        event = read(receipt) if receipt.exists() else None
        if event:
            comparison_results(deck, packet)
        binding = read(_path(deck, packet, "opened.json"))
    else:
        raise ValueError("Expected observation or comparison")
    fields = ("packet_id", "context") if kind == "observation" else ("packet_id", "context", "opened_at")
    result = dict(packet_id=packet_id, kind=kind, raw_sha256=sha256(raw).hexdigest())
    if not isinstance(body, dict) or any(body.get(k) != binding[k] for k in fields):
        return dict(result, status="binding_error")
    if not event:
        return dict(result, status="missing_receipt")
    archived = event["text"].encode()
    diff = critic_source.differences(critic_source.parse(event["text"]), body)
    return dict(result, status="field_difference" if diff else "byte_difference" if archived != raw else "equal",
                archived_sha256=sha256(archived).hexdigest(), field_differences=diff, difference_count=len(diff))


def _quarantine(deck, packet):
    return local(root(deck) / "audit" / (packet["packet_id"] + ".json"))


def evidence_summary(deck, packet_id):
    packet = _packet_by_id(deck, packet_id)
    first = _receipt(deck, packet)
    result = {}
    for kind, expected in (("observation", True), ("comparison", bool(packet["reference_sha256"]))):
        event = first
        if kind == "comparison":
            from scripts.comparison_evidence import _path, comparison_results
            path = _path(deck, packet, "receipt.json")
            event = None
            if expected and path.exists():
                comparison_results(deck, packet)
                event = read(path)
        status = "pending" if expected else "not_required"
        if event:
            status = event.get("provenance", "legacy_unverified" if event.get("channel") == "local" else "signed")
        checked = int(status in ("host_extracted", "signed"))
        result[kind] = dict(total=int(expected), checked=checked, unverified=int(expected)-checked,
                            differences=0 if checked else None, provenance=status, blind_status=(event or {}).get("read_audit", {}).get("status", "unknown"))
    path = _quarantine(deck, packet)
    if path.exists():
        rejected = read(path)
        result["blocker"] = rejected["reason"]
        if rejected["reason"] == "Archived receipt differs from the host reply":
            result[rejected["kind"]]["differences"] = 1
    return result


def _pin_host(deck):
    pin = local(deck / ".workflow.json")
    policy = read(pin)
    if "review_protocol" not in policy:
        atomic(pin, dict(policy, review_protocol="host-v1"))


def follow_up(deck, packet_id, stage, *, source=None, decision=None):
    """Bind amended classifications and later rechecks to immutable first-pass bytes."""
    from scripts.critic_observations import followup_binding
    from scripts.critic_findings import _confirms
    from scripts.project_io import file_digest
    require_current(deck)
    if trusted_events.evidence_mode(deck) != "local" or stage not in ("amendment", "supplement"):
        raise ValueError("Expected a local second-stage reply")
    packet = _packet_by_id(deck, packet_id)
    first = _receipt(deck, packet)
    if not first:
        raise ValueError("Missing first reading")
    binding = followup_binding(packet, first)
    if decision is not None:
        if stage != "amendment" or source:
            raise ValueError("A user may only adjudicate original classification changes")
        fields = dict(actor="user")
        kind, text = "manual_adjudication", decision
    else:
        data = _prepare_reply(deck, packet, stage, source, opened_at=first["at"])
        kind, text = stage, data.pop("text")
        fields = dict(data, actor=packet["critic"], context=packet["context"])
    body = critic_source.parse(text)
    if any(body.get(k) != binding[k] for k in ("packet_id", "context", "first_sha256")):
        raise ValueError("Follow-up must identify the exact first reading")
    with exclusive(deck):
        require_current(deck)
        if _packet_by_id(deck, packet_id) != packet or _receipt(deck, packet) != first:
            raise ValueError("Changed first reading")
        target = local(root(deck) / "followups" / packet_id / (stage + ".json"))
        if target.exists():
            existing = read(target)
            if existing["text"] != text or existing["kind"] != kind:
                raise ValueError("Conflicting follow-up")
            return trusted_events.verify(deck, kind, existing["id"], binding)
        item = _inspect(deck, packet, first)
        if stage == "amendment":
            notes = body.get("reclassifications", [])
            if (not notes or not body.get("reason", "").strip()
                    or body.get("original_pngs") != binding["original_pngs"]
                    or set(body) - {"packet_id", "context", "first_sha256", "reason",
                                    "original_pngs", "reclassifications"}):
                raise ValueError("Missing or out-of-scope adjudication evidence")
            expected = {v["issue_id"]: v for v in item["recovery_guide"]["violations"]
                        if len(v["allowed_codes"]) > 1}
            if len(notes) != len(expected) or {n["issue_id"] for n in notes} != set(expected):
                raise ValueError("Wrong adjudication scope")
            for note in notes:
                v = expected[note["issue_id"]]
                if (note.get("code") not in v["allowed_codes"] or note.get("severity") not in ("P0", "P1")
                        or note.get("original_code") != v["current_code"] or not note.get("reason", "").strip()
                        or note.get("slide_number") != v["slide_number"]
                        or any(note.get(k) != packet[k] for k in ("packet_id", "context"))):
                    raise ValueError("Invalid original amendment")
            for sha in binding["original_pngs"].values():
                if file_digest(root(deck) / "originals" / (sha + ".png")) != sha:
                    raise ValueError("Changed original PNG for adjudication")
        else:
            if item["status"] != "ready" or item["clarifies"] or any(p.get("rechecks") for p in item["pages"]):
                raise ValueError("First reading must be sealed without previous findings")
            if not (body.get("clarifies") or body.get("rechecks")):
                raise ValueError("Missing separate recheck evidence")
            from scripts.critic_observations import history
            messages = history(deck)
            if packet.get("historical_for"):
                if not body.get("clarifies") or body.get("rechecks") or any(
                        c["event_sha256"] != packet["first_sha256"] for c in body["clarifies"]):
                    raise ValueError("Historical confirmation can only clarify its original batch")
            elif messages[-1]["packet_id"] != packet_id or _history(deck)[-1]["packet"] != packet:
                raise ValueError("Stale supplement")
            for correction in body.get("clarifies", []):
                old = next((m for m in messages[:-1] if m["event_sha256"] == correction["event_sha256"]), None)
                if (not old or not old["errors"] or old["original_pngs"] != correction.get("original_pngs")
                        or not correction.get("reason", "").strip()
                        or not _confirms(old, dict(item, supplement_sha256=digest(body)), correction)):
                    raise ValueError("Unconfirmed classification or missing original amendment")
            pages = {str(p["slide_number"]): p for p in item["pages"]}
            for n, checks in body.get("rechecks", {}).items():
                original = next(p for p in packet["page_facts"] if str(p["slide_number"]) == n)
                if (not isinstance(checks, list) or not all(isinstance(c, dict) for c in checks)
                        or pages[n]["viewed_px"] != [original["width"], original["height"]]):
                    raise ValueError("Recheck must use an original-size first reading")
        _pin_host(deck)
        eid = trusted_events.record(deck, kind, binding, text, **fields)
        saved = trusted_events.verify(deck, kind, eid, binding)
        atomic(target, saved)
        return saved


def _prepare_reply(deck, packet, kind, source, **kwargs):
    if trusted_events.evidence_mode(deck) != "local":
        raise ValueError("Signed projects require signed critic events")
    try:
        return critic_source.read_reply(source, dict(deck=deck, packet=packet, kind=kind, **kwargs))
    except critic_source.RejectedReply as exc:
        with exclusive(deck):
            require_current(deck)
            if packet != _packet_by_id(deck, packet["packet_id"]):
                raise ValueError("Changed review assignment") from exc
            _pin_host(deck)
            target = _quarantine(deck, packet)
            if not target.exists():
                atomic(target, dict(packet_id=packet["packet_id"], reason=str(exc), kind=kind,
                                    source=source, candidates=exc.candidates))
        raise


def local_reply(deck, packet, kind, binding, path, prior, *, original=None):
    """Require the critic's own packet and context echoes before attaching a reply."""
    if trusted_events.evidence_mode(deck) != "local":
        raise ValueError("Signed projects require signed critic events")
    if original is None:
        if not path.resolve().is_relative_to(deck.resolve()):
            raise ValueError("Independent reply must be archived inside the project")
        text = local(path.absolute()).read_bytes().decode("utf-8-sig")
        fields = dict(provenance="coordinator_transcribed", raw_sha256=sha256(text.encode()).hexdigest(),
                      read_audit=dict(status="unknown"))
    else:
        text = original["text"]
        fields = {k: v for k, v in original.items() if k != "text"}
        _pin_host(deck)
        reason = None
        if prior and prior["text"] != text:
            reason = "Archived receipt differs from the host reply"
        elif fields["read_audit"]["status"] == "contaminated":
            reason = "Contaminated first reading"
        if reason:
            target = _quarantine(deck, packet)
            if not target.exists():
                atomic(target, dict(packet_id=packet["packet_id"], reason=reason, kind=kind, reply=original))
    body = critic_source.parse(text)
    keys = ("packet_id", "context", "opened_at") if kind == "comparison" else ("packet_id", "context")
    if not isinstance(body, dict) or any(body.get(k) != binding[k] for k in keys):
        raise ValueError("Wrong or missing packet, reviewer context or comparison opening")
    if prior:
        if prior["text"] != text:
            raise ValueError("Already received a different independent reply")
        return prior["id"]
    return trusted_events.record(deck, kind, binding, text, actor=packet["critic"],
                                 context=packet["context"], can_view=True, **fields)


def receive(deck, report, event_id=None, *, reply_file=None, inspect=False, source=None):
    require_current(deck)
    original = None
    if source:
        if reply_file or event_id:
            raise ValueError("Only one independent source is allowed")
        prepared = current_packet(deck, report)
        original = _prepare_reply(deck, prepared, "observation", source)
    with exclusive(deck):
        rows = _current_dispatch(deck, report)
        packet = rows[-1]["packet"]
        old = _receipt(deck, packet)
        if source and prepared != packet:
            raise ValueError("Review changed during host extraction")
        if reply_file or source:
            event_id = local_reply(deck, packet, "observation", observation_binding(packet), reply_file, old,
                                   original=original)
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
        if item["errors"]:
            keep_unparsed_images(deck, packet, event)
        if old is None:
            atomic(root(deck) / "observations" / (packet["packet_id"] + ".json"), event)
        if not saved:
            rows[-1]["observation_sha256"] = digest(event)
            atomic(path, rows)
        if inspect:
            # Read back the committed chain under the same lock, including prior receipts.
            from scripts.critic_observations import history
            messages = history(deck)
            if not messages or messages[-1] != item:
                raise ValueError("Observation changed during receipt")
            return item
        return event
