"""End-to-end candidate evidence. Test identities live only in the isolated upstream."""
import json
from pathlib import Path
import pytest
from scripts import approvals as a, render_qa, review_packet, critic_packets, validate, signoff
from scripts.build_pptx import build_deck
from scripts.recover_delivery import inspect_delivery
from test_v6_build import approve, candidate, upstream
from test_v5_01_review import review_data
from test_v5_01_signoff import export_three
from test_render_qa import fake_export
from test_v6_critic_observations import pages_for


def review(deck, report, send, *, finalize=False, inspect=None, compare=None, grade=None):
    rid = report["render_id"]
    ids = dict(critic="viewer", authors=["maker"], coordinator="owner", isolation="fresh_read_only")
    binding = review_packet.bind_review(deck, report, **ids, binding_only=True)
    send(deck, "reviewer", "r"+rid, binding, "Isolated assignment", actor="viewer",
         creator_contexts={"maker":"ctx1", "owner":"ctx2"})
    packet = review_packet.bind_review(deck, report, **ids, event_id="r"+rid)
    rows = pages_for(packet)
    if inspect:
        inspect(rows)
    send(deck, "observation", "o"+rid, critic_packets.observation_binding(packet),
         json.dumps(dict(pages=rows), ensure_ascii=False), actor="viewer")
    event = critic_packets.receive(deck, report, "o"+rid)
    if compare:
        compare(deck, report, packet, event, send)
    data = dict(review_data(packet), observation_id=event["id"])
    if grade:
        grade(data)
    path = deck / "coordinator.json"
    a.atomic(path, data)
    return render_qa.record_visual_review(deck, render_id=rid, review_file=path,
                                          status="passed" if finalize else None)


@pytest.fixture
def released(candidate, upstream, monkeypatch):
    deck = candidate
    monkeypatch.setattr(render_qa, "render_libreoffice", fake_export)
    pilot = build_deck(deck, pilot=True)
    rendered = render_qa.render_qa(pilot["pptx_path"], renderer="libreoffice", width=320, height=180)
    review(deck, rendered, upstream)
    approve(deck, upstream, 2, "second")
    build_deck(deck)
    monkeypatch.setattr(render_qa, "render_libreoffice", export_three)
    rendered = render_qa.render_qa(deck, renderer="libreoffice", width=320, height=180)
    assert inspect_delivery(deck)["next_step"] != "deliver"
    signed = review(deck, rendered, upstream, finalize=True)
    assert not validate.validate_qa(deck)
    assert inspect_delivery(deck)["next_step"] == "deliver"
    return deck, signed


def test_all_release_consumers(released):
    deck, signed = released
    rid = signed["render_id"]
    root = deck / "06_output/review"
    receipt = root / "reviews" / f"{rid}.json"
    original = receipt.read_bytes()
    for path in (deck / "06_output/deck.pptx", deck / "05_qa/pages/slide_01.png",
                 deck / "01_sources/KEY_FACTS_ANCHOR.md", deck / "04_slides/slide_03.svg",
                 root / "packets" / f"{rid}.json", root / "gate1/current.json", root / "gate2/current.json"):
        data = path.read_bytes()
        path.write_bytes(b"{}" if path.suffix == ".json" else data+b"x")
        assert signoff.final_errors(deck, signed), path
        assert validate.validate_qa(deck), path
        assert inspect_delivery(deck)["next_step"] != "deliver", path
        assert original == receipt.read_bytes()
        path.write_bytes(data)
    assert not validate.validate_qa(deck)
    with pytest.raises(ValueError):
        render_qa.record_visual_review(deck, render_id=rid, review_file=deck / "coordinator.json")
    assert original == receipt.read_bytes()


def test_revision_needs_fresh_review(released, upstream, monkeypatch):
    deck, report = released
    root = deck / "06_output/review"
    receipt = root / "reviews" / (report["render_id"] + ".json")
    original = receipt.read_bytes()
    path = deck / "04_slides/slide_03.svg"
    path.write_text(path.read_text(encoding="utf8").replace('y="240"', 'y="255"'), encoding="utf8")
    assert a.gate2_record(deck)
    assert validate.validate_qa(deck)
    revised = build_deck(deck)
    assert revised["build_id"] != report["build_id"] and inspect_delivery(deck)["next_step"] != "deliver"
    rendered = render_qa.render_qa(deck, renderer="libreoffice", width=320, height=180)
    with pytest.raises(ValueError):
        render_qa.record_visual_review(deck, render_id=report["render_id"], review_file=deck/"coordinator.json")
    assert not signoff.final_errors(deck, review(deck, rendered, upstream, finalize=True))
    assert receipt.read_bytes() == original
    assert inspect_delivery(deck)["next_step"] == "deliver"
    monkeypatch.setenv("PPT_DISABLE_13_WRITES", "1")
    assert not validate.validate_qa(deck)
    assert inspect_delivery(deck)["next_step"] == "deliver"
    from scripts import trusted_events
    monkeypatch.setattr(trusted_events, "CHANNEL", "production")
    assert validate.validate_qa(deck)
    assert inspect_delivery(deck)["next_step"] != "deliver"

def test_issue_history_survives_real_rebuild(candidate, upstream, monkeypatch):
    from scripts.critic_observations import history
    from scripts.issue_history import unresolved_blockers
    from PIL import Image
    deck = candidate
    item = dict(issue_id="collision", code="FM-02", severity="P0", description="章节标题紧贴刻度")
    def grade(data, action):
        data["pages"][0]["issues"] = ["collision"]
        data["dispositions"] = [dict(item, slide_number=1, action=action,
                                    reason="标题需要留白", recheck="核对首行标题与刻度边缘")]
    monkeypatch.setattr(render_qa, "render_libreoffice", fake_export)
    def pilot():
        package = build_deck(deck, pilot=True)["pptx_path"]
        return render_qa.render_qa(package, renderer="libreoffice", width=320, height=180)
    bad = review(deck, pilot(), upstream, inspect=lambda pages: pages[0]["issues"].append(item),
                 grade=lambda row: grade(row, "open"))
    assert unresolved_blockers(deck, bad)
    with pytest.raises(ValueError):
        approve(deck, upstream, 2, "early")
    def corrected(source, pages, width, height, timeout):
        fake_export(source, pages, width, height, timeout)
        path = pages / "slide_01.png"
        with Image.open(path) as im:
            im.load()
            im.putpixel((0,0), (255,255,255))
            im.save(path)
    monkeypatch.setattr(render_qa, "render_libreoffice", corrected)
    page = deck / "04_slides/slide_01.svg"
    page.write_text(page.read_text(encoding="utf8").replace('y="80"', 'y="85"'), encoding="utf8")
    check = dict(issue_id="collision", result="resolve", observation="标题与刻度已有间距",
                 previous_event_sha256=history(deck)[0]["event_sha256"])
    good = review(deck, pilot(), upstream, inspect=lambda rows: rows[0].update(rechecks=[check]),
                  grade=lambda row: grade(row, "resolve"))
    assert not unresolved_blockers(deck, good)
    approve(deck, upstream, 2, "second")
    build_deck(deck)
    monkeypatch.setattr(render_qa, "render_libreoffice", export_three)
    final = render_qa.render_qa(deck, renderer="libreoffice", width=320, height=180)
    review(deck, final, upstream, finalize=True)
    assert inspect_delivery(deck)["next_step"] == "deliver"
    events = a.read(deck / "06_output/review/issue_history.json")["events"]
    assert [e["action"] for e in events] == ["open", "resolve"]
