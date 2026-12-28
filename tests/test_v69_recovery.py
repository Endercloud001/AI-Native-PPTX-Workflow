import json
from uuid import uuid4

import pytest

from scripts import critic_packets as cp, critic_source, trusted_events, review_packet
from scripts.critic_findings import _confirms
from scripts.critic_observations import history, status
from scripts.project_io import atomic, read
from test_v6_critic_packets import actors, assign, batch, evidence, verify_signed_event
from test_v6_critic_observations import pages_for
from test_v5_01_review import review_data


def test_same_code_upgrade_requires_fresh_context_on_original_render():
    finding = dict(issue_id="Q1", slide_number=1, code="FM-04", severity="P1")
    old = dict(render_id="first", original_pngs={"1": "digest"}, context="a", findings=[finding])
    new = dict(old, context="b", findings=[dict(finding, severity="P0", page_numbers=[1])])
    assert _confirms(old, new, {})
    for change in (dict(context="A"), dict(render_id="next"), dict(original_pngs={"1": "changed"})):
        assert not _confirms(old, {**new, **change}, {})


def test_raw_diagnostic_is_read_only(batch, tmp_path):
    deck, report, _ = batch
    packet = assign(batch)
    payload = dict(packet_id=packet["packet_id"], context=packet["context"], pages=pages_for(packet))
    path = tmp_path / "public.json"
    def compare(value):
        path.write_bytes(value.encode())
        return cp.verify_raw(deck, packet["packet_id"], "observation", path)
    raw = json.dumps(payload)
    assert compare(raw)["status"] == "missing_receipt"
    cp.receive(deck, report, evidence(batch, packet, text=raw))
    assert compare(raw)["status"] == "equal"
    assert compare(raw + "\r\n")["status"] == "byte_difference"
    assert compare(json.dumps(dict(payload, context="wrong")))["status"] == "binding_error"
    payload["pages"][0]["location"] = "rewritten"
    assert compare(json.dumps(payload))["field_differences"] == ["$.pages[0].location"]
    assert read(deck / history(deck)[0]["raw_path"])["text"] == raw


def test_missing_dispatch_chain_detected_by_independent_receipt(batch):
    deck, report, _ = batch
    assert status(deck) == []
    packet = assign(batch)
    cp.receive(deck, report, evidence(batch, packet, text=json.dumps(dict(pages=pages_for(packet)))))
    root = cp.root(deck)
    (root / "dispatches.json").unlink()
    (root / "packets" / (report["render_id"] + ".json")).unlink()
    with pytest.raises(ValueError, match="HISTORY_GAP"):
        status(deck)


@pytest.fixture
def local_batch(batch, monkeypatch):
    deck, report, _ = batch
    monkeypatch.setattr(trusted_events, "verify", verify_signed_event)
    monkeypatch.setattr(trusted_events, "evidence_mode", lambda deck: "local")
    atomic(deck / ".workflow.json", dict(schema_version="1.3", evidence_mode="local"))
    # The batch fixture has no outline; use the real pin only after dispatch.
    monkeypatch.setattr(cp, "require_current", lambda _: None)
    return batch


def test_confirmed_contamination_survives_transcription_retry(local_batch, monkeypatch):
    deck, report, _ = local_batch
    packet = cp.dispatch(deck, report, actors(str(uuid4())), None, None, None, False, True)
    payload = dict(packet_id=packet["packet_id"], context=packet["context"], pages=pages_for(packet))
    path = deck / "observed.json"
    atomic(path, payload)
    def events(*args):
        yield "tool", 5, packet["issued_at"], ("read", {"file_path": "03_spec.json"})
        yield "reply", 6, packet["issued_at"], path.read_bytes().decode()
    monkeypatch.setattr(critic_source, "_dsh", events)
    item = cp.receive(deck, report, source=("dsh", packet["context"]), inspect=True)
    assert item["provenance"] == "host_extracted" and item["status"] == "reassign"
    assert cp.receive(deck, report, reply_file=path, inspect=True) == item
    assert cp.evidence_summary(deck, packet["packet_id"])["blocker"]
    with pytest.raises(ValueError, match="disqualified"):
        review_packet.validate_review(deck, report, dict(review_data(packet), observation_id=item["event_id"]))


@pytest.mark.parametrize("historical", [False, True])
def test_two_stage_correction_keeps_both_public_texts(local_batch, monkeypatch, historical):
    from scripts.critic_findings import require_organized
    from scripts.project_io import now
    deck, report, _ = local_batch
    replies = {}
    def events(session, deadline):
        for i, text in enumerate(replies[session]):
            yield "reply", i, now(), text
    monkeypatch.setattr(critic_source, "_dsh", events)
    def observe(code):
        packet = cp.dispatch(deck, report, actors(str(uuid4())), None, None, None, False, True)
        rows = pages_for(packet)
        rows[0]["issues"] = [dict(issue_id="Q1", severity="P1", code=code, description="Arrow direction unclear")]
        ctx = packet["context"]
        replies[ctx] = [json.dumps(dict(context=ctx, packet_id=packet["packet_id"], pages=rows))]
        return cp.receive(deck, report, source=("dsh", ctx), inspect=True)
    old = observe("SEMANTIC")
    correction = old["recovery_guide"]["clarifies"][0]
    correction["reason"] = "A single arrow affected this page"
    correction["reclassifications"][0].update(code="FM-06", severity="P1", reason="Direction of flow")
    amended = json.dumps(dict(packet_id=old["packet_id"], context=old["context"], first_sha256=old["event_sha256"],
                              reason="Misclassified arrow", original_pngs=old["original_pngs"],
                              reclassifications=correction["reclassifications"]))
    replies[old["context"]].append(amended)
    if historical:
        cp.follow_up(deck, old["packet_id"], "amendment", decision=amended)
        pointer = cp.root(deck) / "renders/current.json"
        atomic(pointer, {"render_id": "other-render"})
        before = pointer.read_bytes()
        ctx = str(uuid4())
        viewer = cp.historical_dispatch(deck, old["packet_id"], ctx)
        first_rows = pages_for(viewer)
        first_rows[0]["issues"] = [dict(issue_id="Q1", severity="P1", code="FM-06", description="Arrow unclear")]
        replies[ctx] = [json.dumps(dict(context=ctx, packet_id=viewer["packet_id"], pages=first_rows))]
        new = cp.historical_receive(deck, viewer["packet_id"], ("dsh", ctx))
        assert before == pointer.read_bytes()
    else:
        cp.follow_up(deck, old["packet_id"], "amendment", source=("dsh", old["context"]))
        new = observe("FM-06")
    with pytest.raises(ValueError, match="keep render"):
        require_organized(deck)
    extra = json.dumps(dict(packet_id=new["packet_id"], context=new["context"], first_sha256=new["event_sha256"],
                            clarifies=[correction]))
    replies[new["context"]].append(extra)
    cp.follow_up(deck, new["packet_id"], "supplement", source=("dsh", new["context"]))
    require_organized(deck)
    assert cp.pending(deck, {"events": []}) == {"Q1"}
    assert read(deck / new["raw_path"])["text"] == replies[new["context"]][0]
    assert read(deck / old["raw_path"])["text"] == replies[old["context"]][0]
