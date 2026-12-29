"""#60. Isolated upstream event adapter and synthetic rendering, real attachment checks."""
from copy import deepcopy
from uuid import uuid4

import pytest
from pptx import Presentation

from scripts import render_evidence, render_qa, review_packet, trusted_events
from scripts.approvals import atomic, digest, now, read
from test_build_pptx import make_deck, write_spec
from test_render_qa import fake_export


verify_signed_event = trusted_events.verify


def test_dispatch_and_reconciliation_share_the_existing_project_lock(tmp_path):
    from scripts import critic_issues, critic_packets, project_lock

    assert critic_packets.exclusive is critic_issues.critic_lock is project_lock.critic_lock
    with critic_packets.exclusive(tmp_path):
        assert (tmp_path / "06_output/review/critic.lock").is_file()


@pytest.fixture
def batch(tmp_path, monkeypatch, request):
    purpose = getattr(request, "param", "pilot")
    collisions = purpose == "collisions"
    pages = [17, 26] if collisions else [3, 1]
    if collisions:
        purpose = "pilot"
    deck, spec = make_deck(tmp_path, slide_count=max(pages), pilot_slides=pages)
    spec["schema_version"] = "1.3"
    write_spec(deck, spec)
    (deck / "01_sources").mkdir()
    (deck / "01_sources/KEY_FACTS_ANCHOR.md").write_text("Synthetic", encoding="utf8")
    (deck / "06_output/review/builds").mkdir(parents=True)
    document = Presentation()
    for _ in range(2):
        document.slides.add_slide(document.slide_layouts[6])
    package = deck / "06_output" / ("pilot.pptx" if purpose == "pilot" else "deck.pptx")
    document.save(package)
    build = dict(build_id=uuid4().hex, purpose=purpose, pages=pages)
    if collisions:
        build["contrast_review"] = [dict(slide_number=17, issue_id="sample-17", text="5",
                                         glyphs=[[.07, .04, .14, .14]], minimum=4.5,
                                         foreground=[0, 0, 0])]
    monkeypatch.setattr(render_evidence, "current_build", lambda *args: build)
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    report = render_qa.render_qa(package, renderer="libreoffice", width=320, height=180)
    events = {}

    def verify(project, kind, event_id, binding):
        event = events.get(event_id)
        if project != deck or not event or kind != event["kind"] or digest(event["binding"]) != digest(binding):
            raise ValueError("Unverified event or binding")
        return deepcopy(event)

    monkeypatch.setattr(trusted_events, "verify", verify)
    return deck, report, events


def actors(critic="Reader"):
    return dict(critic=critic, authors=["Maker"], coordinator="Owner", isolation="fresh_read_only")


def assign(batch, critic="Reader", event_id="dispatch", *, replace=None, **updates):
    deck, report, events = batch
    options = actors(critic)
    if replace:
        options.update(supersedes=replace, reason="重新分配给另一位独审")
    binding = review_packet.bind_review(deck, report, **options, binding_only=True)
    event = dict(id=event_id, kind="reviewer", text="Dedicated visual reviewer", at=now(),
                 actor=critic, context="viewer-02", can_view=True, binding=binding,
                 creator_contexts={"Maker": "creator-01", "Owner": "owner-01"})
    events[event_id] = {**event, **updates}
    return review_packet.bind_review(deck, report, **options, event_id=event_id)


def test_unverified_self_report_never_issues_packet(batch):
    deck, report, _ = batch
    with pytest.raises(ValueError):
        review_packet.bind_review(deck, report, **actors())
    assert not (deck / "06_output/review/packets").exists()
    assert read(deck / "05_qa/qa_report.json")["status"] == "pending_visual_review"


@pytest.mark.parametrize("batch", ["pilot", "final"], indirect=True)
def test_idempotent_assignment_and_replacement(batch):
    from scripts.critic_packets import current_packet, status
    deck, report, _ = batch
    packet = assign(batch)
    assert packet == review_packet.bind_review(deck, report, **actors(), event_id="dispatch")
    assert packet == current_packet(deck, report)
    assert packet["build_id"] == report["build_id"] and packet["render_id"] == report["render_id"]
    assert [p["slide_number"] for p in packet["page_facts"]] == [3, 1]
    assert "anchors" in packet["page_facts"][0] and "pending_ids" in packet
    assert not {"reviewed_at", "observations", "red_lines", "dispositions", "result"} & packet.keys()
    assert status(deck)[-1]["state"] == "pending"
    with pytest.raises(ValueError):
        assign(batch, "Other", "unsigned-swap")
    second = assign(batch, "Other", "swap", replace=packet["packet_id"], context="viewer-03")
    assert second["packet_id"] != packet["packet_id"]
    assert [s["state"] for s in status(deck)] == ["revoked", "pending"]
    with pytest.raises(ValueError):
        review_packet.bind_review(deck, report, **actors(), event_id="dispatch")
    assert current_packet(deck, report) == second
    with pytest.raises(ValueError):
        review_packet.validate_review(deck, report, packet)
    path = deck / "05_qa" / report["pages"][0]["png_path"]
    path.write_bytes(path.read_bytes() + b"wrong")
    with pytest.raises(ValueError, match="Changed render"):
        current_packet(deck, report)


@pytest.mark.parametrize("forged", [
    {"actor": "Maker"}, {"actor": "Other"}, {"can_view": False}, {"can_view": 1},
    {"context": ""}, {"context": "creator-01"}, {"context": "owner-01"}, {"creator_contexts": {}},
])
def test_isolation_needs_trusted_identity_and_viewing_capability(batch, forged):
    with pytest.raises(ValueError):
        assign(batch, **forged)
    assert not (batch[0] / "06_output/review/packets").exists()


def test_changed_or_missing_signed_event_and_rolled_back_packet_fail_closed(batch):
    from scripts.critic_packets import current_packet
    deck, report, events = batch
    first = assign(batch)
    second = assign(batch, "New", "dispatch2", replace=first["packet_id"])
    path = deck / "06_output/review/packets" / (report["render_id"] + ".json")
    atomic(path, first)
    with pytest.raises(ValueError):
        current_packet(deck, report)
    atomic(path, second)
    events["dispatch2"]["text"] = "different event"
    with pytest.raises(ValueError):
        current_packet(deck, report)
    del events["dispatch2"]
    with pytest.raises(ValueError):
        current_packet(deck, report)


def evidence(batch, packet, *, text="第 3 页和第 1 页的标题在画面上方", event_id="receipt"):
    from scripts.critic_packets import observation_binding
    batch[2][event_id] = dict(id=event_id, kind="observation", actor=packet["critic"],
                              context=packet["context"], can_view=True, at=now(), text=text,
                              binding=observation_binding(packet))
    return event_id


def test_only_active_signed_reviewer_can_return_receipt(batch):
    from scripts.critic_packets import receive, status
    deck, report, _ = batch
    old = assign(batch)
    reply = evidence(batch, old)
    with pytest.raises(ValueError, match="receipt"):
        review_packet.validate_review(deck, report, old)
    packet = assign(batch, "Second", "new", replace=old["packet_id"])
    with pytest.raises(ValueError):
        receive(deck, report, reply)
    new = evidence(batch, packet, event_id="second-receipt")
    assert receive(deck, report, new) == receive(deck, report, new)
    assert [s["state"] for s in status(deck)] == ["revoked", "received"]
    (deck / "06_output/review/observations" / (packet["packet_id"] + ".json")).unlink()
    assert status(deck)[-1]["state"] == "pending"


def test_retry_after_dispatch_committed_before_derived_pointers(batch, monkeypatch):
    from scripts import critic_packets
    deck, report, _ = batch
    publish = critic_packets._publish

    def fail(*args):
        raise OSError("power loss")

    monkeypatch.setattr(critic_packets, "_publish", fail)
    with pytest.raises(OSError):
        assign(batch)
    monkeypatch.setattr(critic_packets, "_publish", publish)
    issued = review_packet.bind_review(deck, report, **actors(), event_id="dispatch")
    assert len(critic_packets.status(deck)) == 1
    assert critic_packets.current_packet(deck, report) == issued


@pytest.mark.parametrize("local", [True, False])
def test_viewer_brief_shares_only_first_pass_inputs(batch, monkeypatch, capsys, local):
    import json
    import sys

    deck, report, _ = batch
    if local:
        monkeypatch.setattr(trusted_events, "verify", verify_signed_event)
        monkeypatch.setattr(trusted_events, "evidence_mode", lambda deck: "local")
        args = ["--can-view"]
    else:
        assign(batch)
        args = ["--event", "dispatch"]
    command = ["review_packet.py", str(deck), "--author", "Maker", "--critic", "Reader",
               "--coordinator", "Owner", "--isolation", "fresh_read_only", *args, "--json"]
    monkeypatch.setattr(sys, "argv", [*command, "--viewer-brief"])
    capsys.readouterr()
    assert review_packet.main() == 0
    result = json.loads(capsys.readouterr().out)
    owner, viewer = result["coordinator"], result["viewer"]
    packet = read(deck / owner["packet_path"])
    assert owner["render_id"] == report["render_id"]
    for key in ("pending_ids", "reference_sha256"):
        assert owner[key] == packet[key]
    assert set(viewer) == {"packet_id", "context", "page_facts", "attachments"}
    for key in ("packet_id", "context"):
        assert viewer[key] == packet[key]
    files = packet["attachments"]
    assert viewer["attachments"] == dict(anchor=files["anchor"], checklist=files["checklist"],
                                         design_checklist=packet["design_checklist"],
                                         spec_sha256=files["spec"][1], contact_sheet=files["images"][0])
    assert viewer["page_facts"] == [dict(p, png_path="05_qa/" + p["png_path"])
                                     for p in packet["page_facts"]]
    assert [p["slide_number"] for p in viewer["page_facts"]] == [3, 1]
    monkeypatch.setattr(sys, "argv", command)
    assert review_packet.main() == 0
    assert json.loads(capsys.readouterr().out) == packet
    monkeypatch.setattr(sys, "argv", ["review_packet.py", str(deck), "--status", "--viewer-brief"])
    assert review_packet.main() == 1


def test_signer_must_attest_actual_creator_and_reviewer_contexts(batch):
    deck, _, _ = batch
    with pytest.raises(ValueError, match="independent"):
        assign(batch, critic="maker")
    with pytest.raises(ValueError):
        assign(batch, actor="Reader", creator_contexts={"Other": "creator", "Owner": "owner"})
    assert not (deck / "06_output/review/dispatches.json").exists()


def test_signed_adapter_real_dispatch_and_wrong_channel(batch, monkeypatch):
    import subprocess
    from scripts.critic_packets import current_packet
    deck, report, _ = batch
    box = deck.parent / "signer"
    box.mkdir()
    monkeypatch.setattr(trusted_events, "verify", verify_signed_event)
    monkeypatch.setattr(trusted_events, "INBOX", box)
    monkeypatch.setattr(trusted_events, "CHANNEL", "fixture")
    key = box / "key"
    subprocess.run([trusted_events.KEYGEN, "-t", "ed25519", "-q", "-N", "", "-f", key], check=True)
    principal = trusted_events.project(deck) + ".reviewer.Reader"
    (box / "allowed_signers").write_text(principal + " " + key.with_suffix(".pub").read_text("utf8"),
                                         encoding="utf8")
    request = review_packet.bind_review(deck, report, **actors(), binding_only=True)
    event = dict(channel="fixture", project=trusted_events.project(deck), id="r1", actor="Reader",
                 kind="reviewer", text="Review assignment", at=now(), binding=request,
                 context="read-only", creator_contexts={"Maker": "a", "Owner": "b"}, can_view=True)
    path = box / "r1.json"
    atomic(path, event)
    subprocess.run([trusted_events.KEYGEN, "-Y", "sign", "-f", key,
                    "-n", "ppt-workflow-fixture", path], check=True)
    packet = review_packet.bind_review(deck, report, **actors(), event_id="r1")
    assert current_packet(deck, report) == packet
    monkeypatch.setattr(trusted_events, "CHANNEL", "production")
    with pytest.raises(ValueError):
        current_packet(deck, report)
