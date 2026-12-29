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


def test_overlapping_exports_keep_report_and_render_pointer_together(candidate, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    pilot = build_deck(candidate, pilot=True)
    entered, second_done = Event(), Event()

    def export(*args):
        if not entered.is_set():
            entered.set()
            # Let a competing writer finish first if publication is unprotected.
            second_done.wait(2)
        fake_export(*args)

    monkeypatch.setattr("scripts.page_export.render_libreoffice", export)
    with ThreadPoolExecutor(max_workers=2) as pool:
        def start():
            return pool.submit(render_qa.render_qa, pilot["pptx_path"], renderer="libreoffice",
                               width=320, height=180)

        first = start()
        assert entered.wait(10)
        second = start()
        second.add_done_callback(lambda _: second_done.set())
        first.result()
        latest = second.result()
    report = a.read(candidate / "05_qa/qa_report.json")
    assert report["render_id"] == latest["render_id"]
    render_qa.render_evidence.check_render(candidate, report)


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
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    pilot = build_deck(deck, pilot=True)
    rendered = render_qa.render_qa(pilot["pptx_path"], renderer="libreoffice", width=320, height=180)
    review(deck, rendered, upstream)
    approve(deck, upstream, 2, "second")
    build_deck(deck)
    monkeypatch.setattr("scripts.page_export.render_libreoffice", export_three)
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
    for path in (deck / "06_output/deck.pptx", deck / "05_qa" / signed["pages"][0]["png_path"],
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


def test_recovery_replays_once_per_inspection_and_never_trusts_the_previous_one(released, monkeypatch):
    import os
    import pptx
    from unittest.mock import Mock
    from scripts import native_delivery, pilot_approval, plan_validation, release_evidence, render_evidence

    deck, report = released
    opened = Mock(wraps=pptx.Presentation)
    monkeypatch.setattr(pptx, "Presentation", opened)
    monkeypatch.setattr(native_delivery, "Presentation", opened)
    gate = Mock(wraps=release_evidence._gate2_record)
    render = Mock(wraps=render_evidence._immutable)
    spec = Mock(wraps=plan_validation.load_spec)
    first = Mock(wraps=release_evidence.gate1_record)
    monkeypatch.setattr(release_evidence, "gate1_record", first)
    monkeypatch.setattr(pilot_approval, "gate1_record", first)
    monkeypatch.setattr(release_evidence, "_gate2_record", gate)
    monkeypatch.setattr(render_evidence, "_immutable", render)
    monkeypatch.setattr(plan_validation, "load_spec", spec)
    assert inspect_delivery(deck)["next_step"] == "deliver"
    assert (gate.call_count, render.call_count, spec.call_count) == (1, 1, 1)
    assert opened.call_count == 1  # Native text and pictures read the same presentation.
    assert first.call_count == 1  # Publication and pilot share the first verified snapshot.
    assert pilot_approval.gate2_record(deck)
    release_evidence.build_inputs(deck, a.read(deck / "03_spec.json"), [1, 2, 3])
    assert first.call_count == 3  # Neither public entry accepts a pre-checked approval.

    archive = deck / "06_output/review/gate2"
    pilot = archive / a.read(archive / "current.json")["snapshot"] / "pilot.pptx"
    data, stat = pilot.read_bytes(), pilot.stat()
    pilot.write_bytes(bytes([data[0] ^ 1]) + data[1:])
    os.utime(pilot, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    result = inspect_delivery(deck)
    assert result["next_step"] == "gate2" and "Damaged pilot archive" in str(result)
    assert gate.call_count == 2
    assert validate.validate_qa(deck) and signoff.final_errors(deck, report)
    pilot.write_bytes(data)
    assert inspect_delivery(deck)["next_step"] == "deliver"


def test_recovery_rejects_gate1_switch_before_pilot_verification(released, monkeypatch):
    from scripts import release_evidence
    deck, _ = released
    original = release_evidence._published_build

    def switch(*args):
        build = original(*args)
        a.atomic(deck / "06_output/review/gate1/current.json", {"snapshot": "0" * 32})
        return build

    monkeypatch.setattr(release_evidence, "_published_build", switch)
    result = inspect_delivery(deck)
    assert result["next_step"] == "gate1"
    assert "Gate 1 changed" in str(result)


def test_recovery_cannot_splice_a_second_report_into_verified_render(released, monkeypatch):
    deck, _ = released
    load = validate._load

    def switched(path, errors, kind=None):
        value = load(path, errors, kind)
        if kind == "qa_report":
            value["render_id"] = "0" * 32
        return value

    monkeypatch.setattr(validate, "_load", switched)
    result = inspect_delivery(deck)
    assert result["next_step"] == "review"
    assert "QA report changed during inspection" in str(result)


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
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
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
    monkeypatch.setattr("scripts.page_export.render_libreoffice", corrected)
    page = deck / "04_slides/slide_01.svg"
    page.write_text(page.read_text(encoding="utf8").replace('y="80"', 'y="85"'), encoding="utf8")
    check = dict(issue_id="collision", result="resolve", observation="标题与刻度已有间距",
                 previous_event_sha256=history(deck)[0]["event_sha256"])
    good = review(deck, pilot(), upstream, inspect=lambda rows: rows[0].update(rechecks=[check]),
                  grade=lambda row: grade(row, "resolve"))
    assert not unresolved_blockers(deck, good)
    approve(deck, upstream, 2, "second")
    build_deck(deck)
    monkeypatch.setattr("scripts.page_export.render_libreoffice", export_three)
    final = render_qa.render_qa(deck, renderer="libreoffice", width=320, height=180)
    review(deck, final, upstream, finalize=True)
    assert inspect_delivery(deck)["next_step"] == "deliver"
    events = a.read(deck / "06_output/review/issue_history.json")["events"]
    assert [e["action"] for e in events] == ["open", "resolve"]
