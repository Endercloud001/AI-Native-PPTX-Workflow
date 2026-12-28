"""Score publication fails closed through every durable boundary."""
import subprocess
import sys

import pytest
from scripts import render_qa, validate, project_io
from scripts.build_pptx import build_deck
from scripts.recover_delivery import inspect_delivery
from test_v6_release import approve, candidate, upstream, review, fake_export, export_three


@pytest.fixture
def final(candidate, upstream, monkeypatch):
    deck = candidate
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    pilot = build_deck(deck, pilot=True)
    rendered = render_qa.render_qa(pilot["pptx_path"], renderer="libreoffice", width=320, height=180)
    review(deck, rendered, upstream)
    approve(deck, upstream, 2, "second")
    build_deck(deck)
    monkeypatch.setattr("scripts.page_export.render_libreoffice", export_three)
    rendered = render_qa.render_qa(deck, renderer="libreoffice", width=320, height=180)
    return deck, rendered


def crash_score_process(deck, rid):
    """Exercise kernel release and durable retry with the fixture-only event adapter."""
    from scripts import trusted_events
    assert trusted_events.CHANNEL == "fixture"
    code = """
import os, sys
from pathlib import Path
from scripts import project_io, render_qa, trusted_events
deck = Path(sys.argv[1])
trusted_events.CHANNEL = "fixture"
trusted_events.INBOX = Path(sys.argv[3])
trusted_events.authenticate = lambda *_: None
replace = project_io.replace_with_retry
def crash(src, dst):
    replace(src, dst)
    if dst == deck / "05_qa/qa_report.json":
        os._exit(83)
project_io.replace_with_retry = crash
render_qa.record_visual_review(deck, render_id=sys.argv[2],
    review_file=deck / "coordinator.json", status="passed")
"""
    result = subprocess.run([sys.executable, "-B", "-c", code, str(deck), rid, str(trusted_events.INBOX)],
                            timeout=60, capture_output=True, text=True, encoding="utf8", errors="replace")
    assert result.returncode == 83, result.stderr


@pytest.mark.parametrize("fault", ["score-intent.json", "issue_history.json", "issue_history_head.json",
                                  "repairs.json", "qa_report.json", "receipt"])
def test_c05_resume_score_after_crash(final, upstream, monkeypatch, fault):
    deck, report = final
    rid = report["render_id"]
    root = deck / "06_output/review"
    receipt = root / "reviews" / (rid + ".json")
    original = project_io.replace_with_retry
    def crash(src, dst):
        original(src, dst)
        if dst.name == fault or (fault == "receipt" and dst == receipt):
            raise InterruptedError(fault)
    with monkeypatch.context() as m:
        if fault == "qa_report.json":
            m.setattr(render_qa, "record_visual_review", lambda *a, **kw: crash_score_process(deck, rid))
            review(deck, report, upstream, finalize=True)
        else:
            m.setattr(project_io, "replace_with_retry", crash)
            with pytest.raises(InterruptedError):
                review(deck, report, upstream, finalize=True)
    assert inspect_delivery(deck)["next_step"] != "deliver"
    assert validate.validate_qa(deck)
    args = dict(render_id=rid, review_file=deck / "coordinator.json", status="passed")
    with pytest.raises(ValueError):
        render_qa.record_visual_review(deck, **dict(args, status="needs_fix"))
    resumed = render_qa.record_visual_review(deck, **args)
    assert resumed["status"] == "passed"
    assert inspect_delivery(deck)["next_step"] == "deliver"
    before = [p.read_bytes() for p in (receipt, root / "issue_history.json")]
    assert render_qa.record_visual_review(deck, **args) == resumed
    assert before == [p.read_bytes() for p in (receipt, root / "issue_history.json")]
    assert not (root / "score-intent.json").exists()


def test_c05_third_value_blocks_recovery_before_more_writes(final, upstream, monkeypatch):
    deck, report = final
    root = deck / "06_output/review"
    original = project_io.replace_with_retry
    def crash(src, dst):
        original(src, dst)
        if dst.name == "score-intent.json":
            raise InterruptedError()
    with monkeypatch.context() as m:
        m.setattr(project_io, "replace_with_retry", crash)
        with pytest.raises(InterruptedError):
            review(deck, report, upstream, finalize=True)
    before = (root / "issue_history.json").read_bytes()
    project_io.atomic(root / "repairs.json", {"unrelated": "external edit"})
    with pytest.raises(ValueError, match="conflict"):
        render_qa.record_visual_review(deck, render_id=report["render_id"],
                                       review_file=deck / "coordinator.json", status="passed")
    assert (root / "issue_history.json").read_bytes() == before
    assert (root / "score-intent.json").exists()
    assert inspect_delivery(deck)["next_step"] != "deliver"
