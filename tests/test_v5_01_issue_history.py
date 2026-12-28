"""T05. Track decisions on synthetic registered images by original page and issue ID."""

import json
import shutil

import pytest

from scripts import render_qa
from test_render_qa import fake_export
from test_v5_01_build import build, project
from test_v5_01_review import review_project
from test_e2e_workflow import _run_cli


@pytest.fixture(scope="module")
def pilot(tmp_path_factory):
    deck, _ = project(tmp_path_factory.mktemp("history"), 7, [7, 1])
    build(deck, "--pilot")
    return deck


def _render(deck):
    return render_qa.render_qa(deck / "06_output/pilot.pptx", renderer="libreoffice",
                               width=320, height=180)


@pytest.fixture
def rendered(tmp_path, pilot, monkeypatch):
    deck = shutil.copytree(pilot, tmp_path / "project")
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    return deck, _render(deck)


def _issue(**changes):
    return {"issue_id": "Q7", "slide_number": 7, "code": "FM-06", "action": "open",
            "description": "右侧装饰线穿过表格", "reason": "线条和表头容易混淆",
            "recheck": "已打开第七页右侧区域，交叉仍在", **changes}


def _review(report, *items, **changes):
    return {"render_id": report["render_id"], "role": "coordinator", "coordinator": "Alex",
            "inspected_pages": [1, 7], "dispositions": list(items), **changes}


def _history(deck):
    return deck / "06_output/review/issue_history.json"


def test_retry_is_idempotent_and_keeps_distinct_issue_ids_on_the_same_original_page(rendered):
    from scripts.issue_history import record_dispositions

    deck, report = rendered
    review = _review(report, _issue(), _issue(issue_id="Q8"))
    first = record_dispositions(deck, report, review)
    assert first[1] == []
    assert [(i["issue_id"], i["severity"]) for i in first[7]] == [("Q7", "P1"), ("Q8", "P1")]
    before = _history(deck).read_bytes()
    assert record_dispositions(deck, report, review) == first
    assert _history(deck).read_bytes() == before
    ledger = json.loads(before)
    assert set(ledger["unresolved"]) == {"Q7", "Q8"} and len(ledger["events"]) == 2
    event = ledger["events"][0]
    assert event["render_id"] == report["render_id"] and event["slide_number"] == 7
    assert event["coordinator"] == "Alex" and event["recheck"] == _issue()["recheck"]
    assert event["reason"] == _issue()["reason"]


@pytest.mark.parametrize(("change", "expected"), [
    ({"role": "critic"}, "coordinator"),
    ({"coordinator": "  "}, "coordinator"),
    ({"render_id": "0" * 32}, "render_id"),
    ({"inspected_pages": [1]}, "inspected_pages"),
    ({"inspected_pages": [1, 2, 7]}, "inspected_pages"),
    ({"dispositions": None}, "dispositions"),
    ({"dispositions": [_issue(), _issue(reason="")]}, "reason"),
    ({"dispositions": [_issue(recheck=" ")]}, "recheck"),
    ({"dispositions": [_issue(issue_id=None)]}, "issue_id"),
    ({"dispositions": [_issue(slide_number=2)]}, "slide_number"),
    ({"dispositions": [_issue(action="drop")]}, "action"),
    ({"pages": [{"slide_number": 7, "issues": ["Q8"]}]}, "Q8"),
])
def test_rejects_incomplete_or_unauthorized_batch_without_a_partial_write(rendered, change, expected):
    from scripts.issue_history import record_dispositions

    deck, report = rendered
    with pytest.raises(ValueError, match=expected):
        record_dispositions(deck, report, _review(report, _issue(), **change))
    assert not _history(deck).exists()


@pytest.mark.parametrize("code", ["FM-01", "FM-02", "FM-03", "FM-04", "FM-08"])
def test_fixed_blocker_severities_cannot_be_downgraded(rendered, code):
    from scripts.issue_history import record_dispositions

    deck, report = rendered
    with pytest.raises(ValueError, match="P0"):
        record_dispositions(deck, report, _review(report, _issue(code=code, severity="P1")))
    assert not _history(deck).exists()
    issue, = record_dispositions(deck, report, _review(report, _issue(code=code)))[7]
    assert issue["severity"] == "P0"


def test_legacy_cli_cannot_downgrade_fm01_or_change_the_report(rendered):
    deck, _ = rendered
    path = deck / "05_qa/qa_report.json"
    before = path.read_bytes()
    result = _run_cli("render_qa.py", deck, "--record-review", "--issue",
                      "7:FM-01:P1:Overflow", "--json")
    assert result.returncode != 0 and "P0" in result.stdout + result.stderr
    assert before == path.read_bytes()


def _apply(deck, report, *items):
    from scripts.issue_history import record_dispositions

    by_page = record_dispositions(deck, report, _review(report, *items))
    for page in report["pages"]:
        page["issues"] = by_page[page["slide_number"]]
    return by_page


def test_p1_must_be_explained_and_can_be_escalated_but_cannot_disappear(rendered):
    from scripts.issue_history import unresolved_blockers

    deck, report = rendered
    _apply(deck, report, _issue())
    assert "Q7" in str(unresolved_blockers(deck, report))
    with pytest.raises(ValueError, match="Q7"):
        _apply(deck, report)
    with pytest.raises(ValueError, match="reason"):
        _apply(deck, report, _issue(action="retain", reason=" "))
    kept = _apply(deck, report, _issue(action="retain", reason="确认六行表头均能对读"))
    assert kept[7][0]["severity"] == "P1" and unresolved_blockers(deck, report) == []
    raised = _apply(deck, report, _issue(action="escalate", reason="复核确认横线贯穿第三行数值"))
    assert raised[7][0]["severity"] == "P0"
    assert "P0" in str(unresolved_blockers(deck, report))
    with pytest.raises(ValueError, match="P0"):
        _apply(deck, report, _issue(action="retain"))
    ledger = json.loads(_history(deck).read_bytes())
    assert [e["action"] for e in ledger["events"]] == ["open", "retain", "escalate"]
    assert list(ledger["unresolved"]) == ["Q7"]


def test_clear_and_rerender_cannot_erase_disputes_and_resolution_is_idempotent(rendered):
    from scripts.issue_history import unresolved_blockers

    deck, first = rendered
    _apply(deck, first, _issue(code="FM-04"))
    first["p0_count"] = 1
    (deck / "05_qa/qa_report.json").write_text(json.dumps(first), encoding="utf-8")
    with pytest.raises(ValueError):
        render_qa.record_visual_review(deck, clear_slides=[7])
    assert "Q7" in str(unresolved_blockers(deck, first))
    again = _render(deck)
    assert again["pages"][1]["issues"] == [] and again["p0_count"] == 0
    assert "Q7" in str(unresolved_blockers(deck, again))
    with pytest.raises(ValueError, match="render_id"):
        _apply(deck, first, _issue(code="FM-04"))
    with pytest.raises(ValueError, match="Q7"):
        _apply(deck, again)
    resolved = _issue(code="FM-04", action="resolve", recheck="已核对新包，轴标恢复对比度")
    with pytest.raises(ValueError, match="P0"):
        _apply(deck, again, resolved)
    build(deck, "--pilot")
    last = _render(deck)
    assert _apply(deck, last, resolved)[7] == []
    assert _apply(deck, last, resolved)[7] == []
    ledger = json.loads(_history(deck).read_bytes())
    assert [e["render_id"] for e in ledger["events"]] == [first["render_id"], last["render_id"]]
    assert not ledger["unresolved"] and not unresolved_blockers(deck, last)


def test_issue_cannot_move_pages_change_failure_mode_or_close_before_it_is_logged(rendered):
    deck, report = rendered
    with pytest.raises(ValueError, match="Q7"):
        _apply(deck, report, _issue(action="resolve"))
    _apply(deck, report, _issue())
    before = _history(deck).read_bytes()
    for change in ({"slide_number": 1}, {"code": "FM-07"}):
        with pytest.raises(ValueError, match="Q7"):
            _apply(deck, report, _issue(**change))
    assert before == _history(deck).read_bytes()


def test_replaying_an_older_disposition_cannot_reopen_a_closed_issue(rendered):
    from scripts.issue_history import unresolved_blockers

    deck, report = rendered
    _apply(deck, report, _issue())
    _apply(deck, report, _issue(action="resolve", reason="独审误将表格分隔线认作装饰线",
                                recheck="复看交叉处，数值完整可读"))
    before = _history(deck).read_bytes()
    assert not _apply(deck, report, _issue())[7]
    assert not unresolved_blockers(deck, report)
    assert _history(deck).read_bytes() == before


def test_edited_history_is_not_trusted_even_if_report_issues_are_also_removed(rendered):
    from scripts.issue_history import unresolved_blockers

    deck, report = rendered
    _apply(deck, report, _issue())
    ledger = json.loads(_history(deck).read_bytes())
    ledger["unresolved"].clear()
    _history(deck).write_text(json.dumps(ledger), encoding="utf-8")
    report["pages"][1]["issues"].clear()
    assert "history" in str(unresolved_blockers(deck, report))
    with pytest.raises(ValueError, match="history"):
        _apply(deck, report)


def test_bound_coordinator_cli_keeps_counts_and_history_after_retry_or_clear(review_project):
    deck, report, review = review_project
    review["pages"][1]["issues"] = ["Q7"]
    review["dispositions"] = [_issue(slide_number=2, action="retain", severity="P1",
                                      recheck="第 2 页六行数据可逐行对读")]
    source = deck / "review.json"
    source.write_text(json.dumps(review), encoding="utf-8")
    args = ("render_qa.py", deck, "--record-review", "--review-file", source,
            "--render-id", report["render_id"], "--json")
    for _ in range(2):
        result = _run_cli(*args)
        assert result.returncode == 0, result.stdout + result.stderr
        snapshot = json.loads(result.stdout)
        assert (snapshot["p1_count"], snapshot["p0_count"]) == (1, 0)
        assert snapshot["pages"][1]["issues"][0]["issue_id"] == "Q7"
    assert len(json.loads(_history(deck).read_bytes())["events"]) == 1
    before = _history(deck).read_bytes()
    review["pages"][1]["issues"].clear()
    review["dispositions"].clear()
    source.write_text(json.dumps(review), encoding="utf-8")
    rejected = _run_cli(*args)
    assert rejected.returncode != 0 and "Q7" in rejected.stdout
    clear = _run_cli("render_qa.py", deck, "--record-review", "--clear-slide", "2", "--json")
    assert clear.returncode != 0 and before == _history(deck).read_bytes()
    assert json.loads((deck / "05_qa/qa_report.json").read_bytes())["p1_count"] == 1


def test_packet_coordinator_and_packet_id_cannot_be_impersonated_on_the_api(review_project):
    from scripts.issue_history import record_dispositions

    deck, report, review = review_project
    review["dispositions"] = [_issue(slide_number=2)]
    for field, value in (("coordinator", "Wrong person"), ("packet_id", "stale")):
        with pytest.raises(ValueError, match=field):
            record_dispositions(deck, report, {**review, field: value})
    assert not _history(deck).exists()


def test_removing_a_bound_review_packet_cannot_reenable_an_unbound_submission(review_project):
    from scripts.issue_history import record_dispositions

    deck, report, _ = review_project
    packet = deck / "06_output/review/packets" / (report["render_id"] + ".json")
    packet.unlink()
    submission = _review(report, _issue(slide_number=2), inspected_pages=[1, 2])
    with pytest.raises(ValueError, match="packet"):
        record_dispositions(deck, report, submission)
    assert not _history(deck).exists()


@pytest.mark.parametrize("restore_old", [True, False])
def test_missing_or_rolled_back_history_cannot_clear_a_p0_on_rerender(rendered, restore_old):
    from scripts.issue_history import unresolved_blockers

    deck, report = rendered
    _apply(deck, report, _issue(action="retain"))
    previous = _history(deck).read_bytes()
    _apply(deck, report, _issue(action="escalate"))
    fresh = _render(deck)
    if restore_old:
        _history(deck).write_bytes(previous)
    else:
        _history(deck).unlink()
    assert "history" in str(unresolved_blockers(deck, fresh))
    with pytest.raises(ValueError, match="history"):
        _apply(deck, fresh, _issue(action="retain"))
