"""Public render, reviewer and issue contracts, with a synthetic export host."""
from jsonschema import Draft202012Validator

from scripts import render_qa, validate
from scripts.contract_versions import schema_dir
from scripts.project_io import read
from test_v6_critic_packets import batch
from test_v7_steps import animated, candidate, simulated, upstream


def test_duplicate_icon_remains_diagnostic_outside_closed_qa_enum(batch):
    deck, report, _ = batch
    svg = deck / "04_slides" / read(deck / "03_spec.json")["slides"][0]["output_svg"]
    icon = '<g data-icon="chunk-filled/plug"><rect x="5" y="4" width="5" height="5"/></g>'
    svg.write_text(svg.read_text(encoding="utf8").replace("</svg>", icon * 2 + "</svg>"), encoding="utf8")
    assert "DUPLICATE_ICON_IN_SLIDE_WARNING" in {w["code"] for w in validate.collect_svg_static_warnings(svg)}
    result = render_qa.render_qa(deck / "06_output/pilot.pptx", renderer="libreoffice", width=320, height=180)
    schema = read(schema_dir("1.3") / "qa_report.schema.json")
    errors = list(Draft202012Validator(schema).iter_errors(result))
    assert not errors, [e.message for e in errors]


def test_design_findings_round_trip_through_review_and_qa(batch):
    from scripts import issue_ledger
    from test_v6_critic_issues import apply, decision, issue, observe
    deck, report, _ = batch
    codes = ["FM-09", "FM-10", "FM-11", "FM-12"]
    for code in codes:
        assert issue_ledger.issue_severity({}, code, "open", candidate=True) == "P1"
        assert issue_ledger.issue_severity({}, code, "escalate", candidate=True) == "P0"
        assert code in issue_ledger.classification_prompt()
    finding = issue("FM-11", "P1")
    review = observe(batch, finding=finding)
    order = [p["slide_number"] for p in report["pages"]]
    review["pages"].sort(key=lambda p: order.index(p["slide_number"]))
    apply(batch, decision(review, finding))
    assert report["pages"][-1]["issues"][0]["code"] == "FM-11"
    schema = read(schema_dir("1.3") / "qa_report.schema.json")
    for code in codes:
        report["pages"][-1]["issues"][0]["code"] = code
        Draft202012Validator(schema).validate(report)


def test_dispatch_allows_only_current_design_evidence(batch):
    from pathlib import Path
    from scripts import critic_packets, critic_source
    from scripts.project_io import file_digest
    from test_v6_critic_packets import assign
    deck, report, _ = batch
    root = deck / "05_qa"
    old = root / "old" / "allsteps.png"
    old.parent.mkdir()
    old.write_bytes(b"stale")
    folder = root / report["render_id"]
    folder.mkdir(exist_ok=True)
    steps = folder / "allsteps.png"
    steps.write_bytes((root / report["contact_sheet_path"]).read_bytes())
    packet = assign(batch)
    files = critic_packets.viewer_brief(deck, packet)["viewer"]["attachments"]
    checklist = Path("references/design-review-checklist.md")
    assert files["design_checklist"] == [checklist.as_posix(), file_digest(checklist)]
    assert files["contact_sheet"] == ["05_qa/" + report["contact_sheet_path"], report["contact_sheet_sha256"]]
    assert "allsteps" not in files  # Presence on disk cannot establish capture provenance.
    assert critic_source.audit(deck, packet, [(1, str(checklist.resolve()))], True)["status"] == "clean"
    assert critic_source.audit(deck, packet, [(2, str(steps))], True)["status"] == "contaminated"
    assert critic_source.audit(deck, packet, [(3, str(old))], True)["status"] == "contaminated"


def test_authenticated_playback_in_design_brief(animated, upstream, simulated):
    import pytest
    from scripts import critic_packets, critic_source
    from scripts.project_io import file_digest
    from test_v6_release import review

    def capture():
        return render_qa.render_qa(animated / "06_output/pilot.pptx", renderer="wps",
                                   capture_steps=True, width=320, height=180)

    old = animated / "05_qa" / capture()["playback"]["path"]
    report = review(animated, capture(), upstream)
    packet = critic_packets.current_packet(animated, report)
    files = critic_packets.viewer_brief(animated, packet)["viewer"]["attachments"]
    current = animated / "05_qa" / report["playback"]["path"]
    assert files["allsteps"] == [current.relative_to(animated).as_posix(), file_digest(current)]
    assert critic_source.audit(animated, packet, [(1, str(current))], True)["status"] == "clean"
    assert critic_source.audit(animated, packet, [(2, str(old))], True)["status"] == "contaminated"
    current.write_bytes(b"substitution")
    with pytest.raises(ValueError, match="Changed render file"):
        critic_packets.current_packet(animated, report)


def test_pre_design_signed_packet_can_still_be_read_and_republished(batch):
    from scripts import critic_packets, review_packet
    from scripts.project_io import atomic, digest
    from test_v6_critic_packets import actors, assign
    deck, report, events = batch
    assign(batch)
    # Reproduce the signed 1.3 request shape from before the companion existed.
    root = deck / "06_output/review"
    rows = read(root / "dispatches.json")
    event = events["dispatch"]
    del event["binding"]["design_checklist"]
    packet = rows[0]["packet"]
    del packet["design_checklist"]
    del rows[0]["request"]["design_checklist"]
    packet.update(event_sha256=digest(event), packet_id=digest(event)[:32])
    atomic(root / "dispatches.json", rows)
    atomic(root / "packets" / (report["render_id"] + ".json"), packet)
    render = root / "renders" / (report["render_id"] + ".json")
    atomic(render, dict(read(render), packet_sha256=digest(packet)))
    assert critic_packets.current_packet(deck, report) == packet
    assert review_packet.bind_review(deck, report, **actors(), event_id="dispatch") == packet
