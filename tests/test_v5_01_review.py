"""T05. Independent pilot packet, coverage, role and time checks."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path

import pytest

from scripts import render_qa
from test_e2e_workflow import _run_cli
from test_v5_01_build import build, project
from test_render_qa import fake_export


def review_data(packet):
    return {**packet, "role": "coordinator", "inspected_pages": packet["required_pages"],
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
            "rechecked_at": datetime.now(timezone.utc).isoformat(),
            "checked_contact_sheet": True, "checked_warnings": True,
            "pages": [dict(slide_number=n, anchors=[], issues=[],
                           red_lines={k: {"result": "clear", "evidence": f"page {n} {k} checked"}
                                      for k in ("subject", "color", "axes", "cards", "template_and_claims")})
                      for n in packet["required_pages"]],
            "planned_anchors": [], "dispositions": []}


def packet_for(deck):
    result = _run_cli("review_packet.py", deck, "--critic", "Critic", "--author", "Designer",
                      "--coordinator", "Owner", "--isolation", "fresh_read_only", "--json")
    assert result.returncode == 0, result.stdout or result.stderr
    return json.loads(result.stdout)


@pytest.fixture
def review_project(tmp_path, monkeypatch):
    deck, _ = project(tmp_path)
    (deck / "01_sources").mkdir()
    (deck / "01_sources/KEY_FACTS_ANCHOR.md").write_text("No external sources.", encoding="utf8")
    path = Path(build(deck, "--pilot")["pptx_path"])
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    report = render_qa.render_qa(path, renderer="libreoffice")
    packet = packet_for(deck)
    return deck, report, review_data(packet)


def test_v5_01_review_rejects_incomplete_or_unbound_submissions(review_project):
    deck, report, review = review_project
    assert set(review["attachments"]) == {"anchor", "spec", "checklist", "images"}
    assert len(review["attachments"]["images"]) == 3
    assert review["required_pages"] == [1, 2]
    rp = deck / "05_qa/qa_report.json"
    submission = deck / "review.json"
    before = rp.read_bytes()
    for patch in [
        {"pages": []}, {"pages": review["pages"][:1]}, {"pages": [{"coverage": "10/10"}]},
        {"attachments": {}}, {"role": "author"}, {"inspected_pages": [2]},
        {"reviewed_at": "2020-01-01T00:00:00Z"}, {"render_id": "stale"},
        {"critic": "Designer"}, {"coordinator": "Designer"}, {"isolation": "same_context"},
        {"checked_warnings": False}, {"checked_contact_sheet": False},
    ]:
        submission.write_text(json.dumps({**review, **patch}), encoding="utf8")
        assert render_qa.main([str(deck), "--record-review", "--review-file", str(submission),
                               "--render-id", report["render_id"], "--json"]) != 0
        assert rp.read_bytes() == before
    submission.write_text(json.dumps(review), encoding="utf8")
    assert render_qa.main([str(deck), "--record-review", "--review-file", str(submission),
                           "--render-id", report["render_id"], "--json"]) == 0
    recorded = json.loads(rp.read_text("utf8"))
    assert recorded["review"]["pages"] == review["pages"]
    assert recorded["status"] == "pending_visual_review"


def test_bound_review_cannot_use_tampered_packet_or_summary(review_project):
    from scripts.review_packet import validate_review

    deck, report, review = review_project
    binding = deck / "06_output/review/packets" / (report["render_id"] + ".json")
    packet = json.loads(binding.read_bytes())
    for changed in [{"critic":"Designer"}, {"render_id":"old"}, {"required_pages":[]}]:
        binding.write_text(json.dumps({**packet, **changed}), encoding="utf8")
        with pytest.raises(ValueError):
            validate_review(deck, report, {**review, **changed})
    binding.write_text(json.dumps(packet), encoding="utf8")
    with pytest.raises(ValueError, match="attachments"):
        validate_review(deck, report, {})
    row = review["pages"][0]
    row["issues"] = ["unknown"]
    with pytest.raises(ValueError):
        validate_review(deck, report, review)
    row["issues"] = []
    for summary in ("已覆盖 10/10", "Coverage 10/10"):
        row["red_lines"]["color"]["evidence"] = summary
        with pytest.raises(ValueError, match="color"):
            validate_review(deck, report, review)
    for line in row["red_lines"].values():
        line.update(result="not_applicable", evidence="10/10")
    with pytest.raises(ValueError):
        validate_review(deck, report, review)


def test_packet_uses_portable_checklist_and_still_checks_legacy_bytes(review_project, monkeypatch):
    from scripts import render_evidence
    from scripts.approvals import atomic, digest, read
    from scripts.review_packet import validate_review

    deck, report, review = review_project
    assert review["attachments"]["checklist"][0] == report["checklist_ref"]
    root = deck / "06_output/review"
    name = report["render_id"] + ".json"
    packet = read(root / "packets" / name)
    old_path = str(deck.parent / "former checkout" / report["checklist_ref"])
    for doc in (packet, review):
        doc["attachments"]["checklist"][0] = old_path
    atomic(root / "packets" / name, packet)
    receipt = root / "renders" / name
    atomic(receipt, {**read(receipt), "packet_sha256": digest(packet)})
    assert validate_review(deck, report, review) == []
    changed = deck.parent / "failure-modes-checklist.md"
    changed.write_bytes(render_evidence.CHECKLIST.read_bytes() + b"changed")
    monkeypatch.setattr(render_evidence, "CHECKLIST", changed)
    with pytest.raises(ValueError, match="checklist_sha256"):
        validate_review(deck, report, review)
