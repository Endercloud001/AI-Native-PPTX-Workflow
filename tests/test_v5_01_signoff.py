"""T03/T06. Only an explicit review of current complete final images can pass."""
import json
from pathlib import Path
import shutil

import pytest
from scripts import render_qa, validate
from test_v5_01_gate2 import reviewed, approve_pilot
from test_v5_01_review import packet_for, review_data
from test_v5_01_build import build
from test_render_qa import fake_export


def export_three(source, pages, width, height, timeout):
    fake_export(source, pages, width, height, timeout)
    shutil.copyfile(pages / "slide_01.png", pages / "slide_03.png")


@pytest.fixture
def final(reviewed, monkeypatch):
    approve_pilot(reviewed)
    monkeypatch.setattr("scripts.page_export.render_libreoffice", export_three)
    build(reviewed)
    return reviewed


def sign(deck, *, red=False, explicit=True):
    report = render_qa.render_qa(deck, renderer="libreoffice", width=320, height=180)
    review = review_data(packet_for(deck))
    if red:
        review["pages"][2]["red_lines"]["axes"].update(
            result="issue", evidence="Wrong units", location="x axis", fix="Separate the two axes")
    review["pages"].reverse()
    source = deck / "final-review.json"
    source.write_text(json.dumps(review), encoding="utf8")
    return render_qa.record_visual_review(deck, render_id=report["render_id"],
                                         review_file=source, status="passed" if explicit else None)


def test_v5_01_final_is_bound_to_every_artifact_and_attempt(final):
    deck = final
    assert sign(deck, explicit=False)["status"] == "pending_visual_review"
    assert validate.validate_qa(deck)
    assert sign(deck)["status"] == "passed"
    assert not validate.validate_qa(deck)
    report = deck / "05_qa/qa_report.json"
    approved = report.read_bytes()
    for name in ["05_qa/pages/slide_03.png", "05_qa/contact_sheet.png",
                 "06_output/deck.pptx", "04_slides/slide_03.svg", "04_slides/photo.png"]:
        path = deck / name
        original = path.read_bytes()
        path.write_bytes(original+b"\n")
        assert validate.validate_qa(deck), name
        path.write_bytes(original)
    modified = json.loads(approved)
    modified["pages"].reverse()
    report.write_text(json.dumps(modified), encoding="utf8")
    assert validate.validate_qa(deck)
    report.write_bytes(approved)
    assert not validate.validate_qa(deck)
    with pytest.raises(ValueError):
        render_qa.render_qa(deck, width=1)
    assert validate.validate_qa(deck)
    assert sign(deck)["status"] == "passed"
    current = report.read_bytes()
    report.write_bytes(approved)
    assert validate.validate_qa(deck)
    report.write_bytes(current)
    svg = deck / "04_slides/slide_03.svg"
    original = svg.read_bytes()
    svg.write_bytes(b"<bad/>")
    build(deck, ok=False)
    svg.write_bytes(original)
    assert validate.validate_qa(deck)


def test_v5_01_no_third_automatic_repair(final):
    deck = final
    first = sign(deck, red=True)
    assert first["status"] == "needs_fix" and first["p0_count"] == 0
    for round_number in (1, 2):
        assert build(deck, "--auto-repair")["repair_round"] == round_number
        assert sign(deck, red=True)["status"] == "needs_fix"
    errors = str(build(deck, "--auto-repair", ok=False)["errors"])
    assert "slide 3" in errors and "limit" in errors
    (deck / "06_output/review/repairs.json").unlink()
    with pytest.raises(ValueError, match="repair history"):
        sign(deck, red=True)
    assert validate.validate_qa(deck)


def test_v5_01_corrected_rerender_can_be_accepted(final):
    sign(final, red=True)
    build(final, "--auto-repair")
    assert sign(final)["status"] == "passed"
    assert not validate.validate_qa(final)


def test_v5_01_old_repairs_do_not_survive_a_new_review(final):
    sign(final, red=True)
    build(final)
    assert sign(final, explicit=False)["status"] == "pending_visual_review"
    assert "repair" in str(build(final, "--auto-repair", ok=False)["errors"])
