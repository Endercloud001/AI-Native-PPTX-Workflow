"""T01/T05. A pilot remains auditable after cleanup but cannot approve a changed image."""
import json
from pathlib import Path
import shutil

import pytest
from PIL import Image

from scripts import render_qa
from test_render_qa import fake_export
from test_v5_01_build import project, build
from test_v5_01_gate1 import cli
from test_v5_01_review import packet_for, review_data


def pilot_review(deck, report, *, defect=False):
    review = review_data(packet_for(deck))
    if defect:
        review["pages"][0]["red_lines"]["axes"].update(
            result="issue", evidence="Wrong scale", location="chart center", fix="Use one unit")
    path = deck / "review.json"
    path.write_text(json.dumps(review), encoding="utf8")
    return render_qa.record_visual_review(deck, render_id=report["render_id"], review_file=path)


@pytest.fixture
def reviewed(tmp_path, monkeypatch):
    deck, spec = project(tmp_path)
    sources = deck / "01_sources"
    sources.mkdir()
    (sources / "KEY_FACTS_ANCHOR.md").write_text("Synthetic test", encoding="utf8")
    svg = deck / "04_slides/slide_01.svg"
    Image.new("RGB", (80, 80), "red").save(svg.parent / "photo.png")
    svg.write_text(svg.read_text("utf8").replace("</svg>",
        '<image x="50" y="400" width="80" height="80" href="photo.png"/></svg>'), encoding="utf8")
    package = build(deck, "--pilot")
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    report = render_qa.render_qa(package["pptx_path"], renderer="libreoffice")
    pilot_review(deck, report)
    return deck


def approve_pilot(deck):
    token = cli(deck, "show-2")["snapshot"]
    cli(deck, "approve-2", "--snapshot", token, "--reply", "批准样稿")
    return token


def test_v5_01_gate2_archive_and_scope(reviewed):
    from scripts.approvals import gate2_record
    deck = reviewed
    sp = deck / "03_spec.json"
    token = approve_pilot(deck)
    assert json.loads(sp.read_bytes())["pilot_approved_by_user"]
    assert gate2_record(deck)["snapshot"] == token
    shutil.rmtree(deck / "05_qa")
    (deck / "06_output/pilot.pptx").unlink()
    other = deck / "04_slides/slide_03.svg"
    other.write_bytes(other.read_bytes() + b"\n")
    assert gate2_record(deck)["snapshot"] == token
    for file in ("03_spec.json", "04_slides/slide_02.svg", "04_slides/photo.png", "02_outline.json"):
        p = deck / file
        original = p.read_bytes()
        if file.endswith("json"):
            data = json.loads(original)
            if file == "03_spec.json":
                data["theme"]["name"] = "Changed"
            else:
                data["slides"][0]["action_title"] = "改动原页标题"
            p.write_text(json.dumps(data), encoding="utf8")
        else:
            p.write_bytes(original+b"!")
        with pytest.raises(ValueError, match="Gate 1" if "outline" in file else "Gate 2"):
            gate2_record(deck)
        p.write_bytes(original)
    root = deck / "06_output/review/gate2" / token
    (root / "pilot.pptx").unlink()
    with pytest.raises(ValueError, match="Gate 2"):
        gate2_record(deck)


def test_v5_01_reply_requires_exact_presentation(reviewed):
    deck = reviewed
    shown = cli(deck, "show-2")
    token = shown["snapshot"]
    assert len(shown["pages"]) == 2
    for reply in ["拒绝", "批准，但改图", "批准大纲"]:
        cli(deck, "approve-2", "--snapshot", token, "--reply", reply, ok=False)
    Image.new("RGB", (80, 80), "blue").save(deck / "04_slides/photo.png")
    cli(deck, "approve-2", "--snapshot", token, "--reply", "同意", ok=False)
    assert not json.loads((deck / "03_spec.json").read_bytes())["pilot_approved_by_user"]


def test_v5_01_red_line_blocks_display_even_without_p0(reviewed):
    deck = reviewed
    report = json.loads((deck / "05_qa/qa_report.json").read_bytes())
    updated = pilot_review(deck, report, defect=True)
    assert updated["p0_count"] == 0 and updated["status"] == "needs_fix"
    cli(deck, "show-2", ok=False)


def test_v5_01_recheck_unsampled_title_after_presentation(reviewed):
    token = cli(reviewed, "show-2")["snapshot"]
    path = reviewed / "03_spec.json"
    data = json.loads(path.read_bytes())
    data["slides"][2]["action_title"] = "擅改非样页主张"
    path.write_text(json.dumps(data), encoding="utf8")
    result = cli(reviewed, "approve-2", "--snapshot", token, "--reply", "同意", ok=False)
    assert "Gate 1" in str(result["errors"])


def test_v5_01_red_line_requires_new_build(reviewed):
    deck = reviewed
    report = json.loads((deck / "05_qa/qa_report.json").read_bytes())
    pilot_review(deck, report, defect=True)
    with pytest.raises(ValueError, match="rebuild"):
        pilot_review(deck, report)
    cli(deck, "show-2", ok=False)


def test_v5_01_new_red_line_revokes_shown_pilot(reviewed):
    token = cli(reviewed, "show-2")["snapshot"]
    report = json.loads((reviewed / "05_qa/qa_report.json").read_bytes())
    pilot_review(reviewed, report, defect=True)
    cli(reviewed, "approve-2", "--snapshot", token, "--reply", "同意", ok=False)
    assert not json.loads((reviewed / "03_spec.json").read_bytes())["pilot_approved_by_user"]
