"""#78 Fixed pilot and warm cache. No data reuse outside a submission."""
import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import pytest
from scripts import render_qa, approvals as a
from scripts.build_pptx import build_deck
from test_v6_release import candidate, upstream, review, fake_export


@pytest.fixture
def batch(candidate, monkeypatch, upstream):
    deck = candidate
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    pilot = build_deck(deck, pilot=True)
    rendered = render_qa.render_qa(pilot["pptx_path"], renderer="libreoffice", width=320, height=180)
    review(deck, rendered, upstream)
    return deck, dict(render_id=rendered["render_id"], review_file=deck / "coordinator.json")


def test_paired_measurement(batch, tmp_path):
    from review_cost import paired
    deck, args = batch
    result = paired(deck, args)
    assert len(result["pairs"]) == 5 and not result["speedup_proven"]
    assert all(x["bytes"] > 0 and x["wall_ns"] >= x["read_ns"] > 0
               and x["repeat_reads"] > 0 for row in result["pairs"] for x in row)
    a.atomic(tmp_path / "read-cost.json", result)
    print(json.dumps(result))


def test_recheck_after_pixel_swap(batch, monkeypatch):
    from scripts import signoff
    deck, args = batch
    path = deck / "05_qa" / a.read(deck / "05_qa/qa_report.json")["pages"][0]["png_path"]
    original = signoff.decide
    def change(*params):
        original(*params)
        path.write_bytes(path.read_bytes()+b"changed")
    before = (deck / "05_qa/qa_report.json").read_bytes()
    monkeypatch.setattr(signoff,"decide", change)
    with pytest.raises(ValueError):
        render_qa.record_visual_review(deck, **args)
    assert (deck / "05_qa/qa_report.json").read_bytes() == before


def test_serial_rechecks_and_old_batch(batch):
    deck, args = batch
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: render_qa.record_visual_review(deck, **args), range(2)))
    assert results[0] == results[1]
    with pytest.raises(ValueError):
        render_qa.record_visual_review(deck, **dict(args, render_id="stale"))
