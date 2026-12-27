import os
import pytest
from scripts import approvals as a, template_story
from test_v6_story import make_story, finish_story, synthetic_comparison
from test_v6_pilot import cycle, upstream, outline, spec


def test_fraction_and_empty():
    from scripts.fulfillment import measure
    duties = [dict(duty_id=k, required=True, target_slides=ns) for k,ns in
              [("toc",[1]),("nav",[2,3,4,5]),("experiment",[6])]]
    passed = {("toc",1),("nav",2),("experiment",6),("nav",9)}
    result = measure(duties, passed)
    assert result["pairs"] == [3,6] and result["duties"] == [2,3]
    assert result["missing"] == [["nav",3],["nav",4],["nav",5]]
    assert not result["ready"]
    assert measure([], passed)["pairs"] is None
    assert measure(duties, passed | {("nav",n) for n in (3,4,5)})["ready"]


def test_six_pages(tmp_path, outline, spec, upstream, capsys, monkeypatch):
    from scripts.fulfillment import coverage
    from scripts.recover_delivery import inspect_delivery
    from scripts import signoff, validate
    deck = make_story(tmp_path, outline, spec, upstream, capsys)
    package = cycle(deck, upstream, monkeypatch, finish_story, compare_func=synthetic_comparison,
                    live=os.getenv("V6_TEST_HOST") == "1")
    report = a.read(deck / "05_qa/qa_report.json")
    result = coverage(deck, report)
    assert result["pairs"] == [6,6] and result["duties"] == [3,3]
    assert result["ready"] and result["snapshot"] == report["review"]["approval"]["snapshot"]
    native = template_story.audit(deck, package)
    a.atomic(deck / "coverage.json", dict(result, native=native))
    assert native["prediction"]["native_click"]
    assert [n["completed"] for n in native["navigation"]] == [0,1,2,3]
    assert coverage(deck, report)["ready"]
    marker = deck / "06_output/review/rejected" / (report["build_id"]+".json")
    assert not marker.exists()
    a.atomic(marker,
             dict(open_red_lines=["跨页图例换义"],render_id=report["render_id"]))
    assert validate.validate_qa(deck)
    assert inspect_delivery(deck)["next_step"] != "deliver"

    marker.unlink()
    assert not validate.validate_qa(deck)


def test_partial_first_draft_then_repair(tmp_path, outline, spec, upstream, capsys, monkeypatch):
    import json
    from scripts import render_qa, template_comparison, validate, signoff
    from scripts.fulfillment import coverage
    from scripts.build_pptx import build_deck
    from scripts.recover_delivery import inspect_delivery
    from test_v6_release import review, approve
    from test_v6_pilot import reference, export
    deck = make_story(tmp_path, outline, spec, upstream, capsys)
    monkeypatch.setattr(render_qa, "render_libreoffice", export)
    monkeypatch.setattr(template_comparison, "render_original", reference)
    def render(pilot):
        built = build_deck(deck, pilot=pilot)
        return render_qa.render_qa(built["pptx_path"], renderer="libreoffice", width=320, height=180)
    review(deck, render(True), upstream, compare=synthetic_comparison)
    approve(deck, upstream, 2, "pilot-approved")
    finish_story(deck)
    def gap(deck, kind, token, binding, text, **kw):
        data = json.loads(text)
        for row in data["comparisons"]:
            if row["slide_number"] in (3,4,5):
                row["features"][0].update(result="gap", observation="原页中的导航未在该位置辨认出来")
        return upstream(deck, kind, token, binding, json.dumps(data), **kw)
    def incomplete(deck, report, packet, event, send):
        synthetic_comparison(deck, report, packet, event, gap)
    failed = review(deck, render(False), upstream, compare=incomplete, finalize=True)
    result = coverage(deck, failed)
    assert result["pairs"] == [3,6] and result["duties"] == [2,3]
    assert failed["status"] == "needs_fix" and signoff.final_errors(deck, failed)
    assert validate.validate_qa(deck) and inspect_delivery(deck)["next_step"] != "deliver"
    a.atomic(deck/"first-draft.json", result)
    corrected = review(deck, render(False), upstream, compare=synthetic_comparison, finalize=True)
    assert corrected["build_id"] != failed["build_id"]
    assert coverage(deck, corrected)["ready"] and not validate.validate_qa(deck)
    assert inspect_delivery(deck)["next_step"] == "deliver"


def test_static_image_cannot_verify_prediction():
    from scripts.fulfillment import require_timing
    with pytest.raises(ValueError, match="playback"):
        require_timing(None, None, 6, {})
