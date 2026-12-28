"""#62. A new page selection and a new critic cannot discard a project finding."""
import json
from uuid import uuid4

import pytest
from PIL import Image, ImageDraw
from pptx import Presentation

from scripts import critic_issues, critic_packets, issue_history, render_evidence, render_qa, signoff
from scripts.approvals import read
from scripts.critic_observations import history
from test_build_pptx import make_spec, write_spec, write_svg
from test_v5_01_review import review_data
from test_v6_critic_packets import assign, batch, evidence
from test_v6_critic_observations import pages_for


@pytest.fixture
def series(batch, monkeypatch):
    deck, _, events = batch
    package = deck / "06_output/pilot.pptx"
    (deck / "05_qa/qa_report.json").unlink()
    spec = make_spec(26, pilot_slides=[1, 6, 26])
    spec["schema_version"] = "1.3"
    write_spec(deck, spec)
    for n in range(1, 27):
        write_svg(deck, n)
    presentation = Presentation()
    for _ in range(3):
        presentation.slides.add_slide(presentation.slide_layouts[6])
    presentation.save(package)

    def render(numbers=(1, 6, 26), revision=0):
        build = dict(build_id=uuid4().hex, purpose="pilot", pages=list(numbers))
        monkeypatch.setattr(render_evidence, "current_build", lambda *args: build)

        def export(source, folder, width, height, timeout):
            for i, n in enumerate(numbers, 1):
                image = Image.new("RGB", (width, height), "white")
                ImageDraw.Draw(image).rectangle((10, 10, 40 + revision, 40 + n), fill="black")
                image.save(folder / f"slide_{i:02d}.png")

        monkeypatch.setattr("scripts.page_export.render_libreoffice", export)
        report = render_qa.render_qa(package, renderer="libreoffice", width=320, height=180)
        return deck, report, events
    return render


def issue(code="FM-02", severity="P0", **kwargs):
    return dict(issue_id="Q26", code=code, severity=severity, description="末页标题与刻度冲突", **kwargs)


def observe(run, *, finding=None, check=None, clarifies=None, incomplete=False, other=None):
    deck, report, events = run
    token = str(len(events))
    packet = assign(run, critic="Reader" + token, event_id="dispatch" + token, context="viewer-" + token)
    rows = pages_for(packet)
    if finding:
        rows[-1]["issues"].append(finding)
    if other:
        rows[-1]["issues"].append(other)
    if check:
        for row in rows:
            row["rechecks"] = [check]
    if incomplete:
        rows.pop(0)
    event_id = evidence(run, packet, event_id="reply" + token,
                        text=json.dumps({"pages": rows, "clarifies": clarifies or []}))
    critic_packets.receive(deck, report, event_id)
    return dict(review_data(packet), observation_id=event_id)


def decision(review, item, action="open", **kwargs):
    row = review["pages"][-1]
    row["issues"] = [item["issue_id"]]
    review["dispositions"] = [dict(item, action=action, slide_number=row["slide_number"],
                                   reason="坐标轴读法受影响", recheck="已在右下角原图核实", **kwargs)]
    return review


def apply(run, review):
    deck, report, _ = run
    pages = issue_history.record_dispositions(deck, report, review)
    for row in report["pages"]:
        row["issues"] = pages[row["slide_number"]]
    return issue_history.unresolved_blockers(deck, report)


def resolve(first, **kwargs):
    return dict(issue_id="Q26", previous_event_sha256=first["event_sha256"],
                result="resolve", observation="刻度与标题留出两行距离", **kwargs)


@pytest.mark.parametrize("graded", [True, False])
def test_removed_pilot_page_and_missing_disposition_still_block(series, graded):
    run = series()
    deck, _, _ = run
    review = decision(observe(run, finding=issue()), issue())
    if graded:
        assert "Q26" in str(apply(run, review))
    switched = series([1, 6, 25])
    updated = observe(switched)
    assert "Q26" in updated["pending_ids"]
    assert "Q26" in str(apply(switched, updated))
    assert "Q26" in str(issue_history.unresolved_blockers(deck, switched[1]))


@pytest.mark.parametrize("code", ["SEMANTIC", "TEMPLATE"])
def test_non_fm_red_lines_need_fresh_group_recheck(series, code):
    run = series([14, 15, 16])
    deck, _, _ = run
    item = issue(code, page_numbers=[14, 15, 16])
    assert code in str(apply(run, decision(observe(run, finding=item), item)))
    first, = history(deck)
    before = read(deck / "06_output/review/issue_history.json")
    for revision, check in [(1, None), (0, resolve(first)), (2, resolve(dict(first, event_sha256="0"*64)))]:
        attempt = series([14, 15, 16], revision)
        with pytest.raises(ValueError, match="Q26"):
            apply(attempt, decision(observe(attempt, check=check), item, "resolve"))
    assert read(deck / "06_output/review/issue_history.json") == before
    repaired = series([14, 15, 16], 3)
    review = decision(observe(repaired, check=resolve(first)), item, "resolve")
    assert apply(repaired, review) == apply(repaired, review) == []
    ledger = read(deck / "06_output/review/issue_history.json")
    assert [e["action"] for e in ledger["events"]] == ["open", "resolve"]
    assert ledger["events"][-1]["previous_event_sha256"] == first["event_sha256"]
    assert ledger["events"][-1]["page_numbers"] == [14, 15, 16]


def test_p1_retention_needs_concrete_evidence_and_cannot_hide_p0(series):
    run = series()
    item = issue("FM-06", "P1")
    review = decision(observe(run, finding=item), item, "retain")
    with pytest.raises(ValueError, match="evidence"):
        apply(run, review)
    review["dispositions"][0]["evidence"] = "刻度和灰线之间可见两个像素的空白"
    assert not apply(run, review)
    review["dispositions"][0].update(action="escalate", severity="P0")
    assert "P0" in str(apply(run, review))
    later = series(revision=2)
    with pytest.raises(ValueError, match="P0"):
        apply(later, decision(observe(later, finding=item), item, "retain", evidence="灰线仍清晰"))


@pytest.mark.parametrize("withdraw", [False, True])
def test_remap_or_withdraw_needs_new_approval_and_explicit_signed_mapping(series, monkeypatch, withdraw):
    basis = {"snapshot": "old", "titles": {"1": "intro", "6": "chapter", "26": "diagram"}}
    monkeypatch.setattr(critic_packets, "approved_outline", lambda deck: basis)
    first = series()
    deck, report, _ = first
    prior = decision(observe(first, finding=issue()), issue())
    apply(first, prior)
    source, = history(deck)
    mapping = {"26": None if withdraw else 25}
    action = "withdraw" if withdraw else "resolve"
    check = dict(resolve(source, page_mapping=mapping), result=action)
    copy = series([1, 6, 25], 1)
    review = decision(observe(copy, check=check), issue(), action, page_mapping=mapping, evidence="逐页撤销依据")
    with pytest.raises(ValueError, match="Gate 1"):
        apply(copy, review)
    basis = dict(snapshot="new", titles={"1": "intro", "6": "chapter"})
    if not withdraw:
        basis["titles"]["25"] = "diagram"
    new = series([1, 6, 25], 2)
    recheck = observe(new, check=check)
    with pytest.raises(ValueError, match="Q26"):
        apply(new, decision(recheck, issue(), action, page_mapping=mapping))
    if withdraw:
        recheck["dispositions"][0]["evidence"] = "新大纲删除了原第 26 页，未保留同名页面"
    else:
        recheck["dispositions"][0]["evidence"] = "原第 26 页的标题在新第 25 页"
    assert apply(new, recheck) == []
    record = read(deck / "06_output/review/issue_history.json")
    assert record["events"][-1]["page_mapping"] == mapping
    with pytest.raises(ValueError):
        apply(first, prior)


def test_repair_limit_and_round_reset_keep_cumulative_evidence(series, monkeypatch):
    run = series()
    deck, report, _ = run
    apply(run, decision(observe(run, finding=issue()), issue()))
    prior = read(deck / "06_output/review/issue_history.json")
    monkeypatch.setattr(signoff, "gate2_record", lambda _: {"snapshot": "gate-id"})
    path, state = signoff.repair_state(deck)
    from scripts.approvals import atomic
    atomic(path.parent / "builds/latest-final.json", {"build_id": report["build_id"]})
    for attempt in [1, 2, 3]:
        state.update(blockers=["Q26"], build_id=report["build_id"], render_id=report["render_id"])
        signoff.save_repair_state(path, state)
        if attempt < 3:
            assert signoff.start_repair(deck) == attempt
            path, state = signoff.repair_state(deck)
        else:
            with pytest.raises(ValueError, match="limit"):
                signoff.start_repair(deck)
    later = series(revision=1)
    review = decision(observe(later, check=resolve(history(deck)[0])), issue(), "resolve")
    assert apply(later, review) == []
    # Exercise only the counter transition. No production approval or sign-off is created.
    signoff.save_repair_state(path, dict(state, round=0, blockers=[]))
    assert signoff.repair_state(deck)[1]["round"] == 0
    assert read(deck / "06_output/review/issue_history.json")["events"][:1] == prior["events"]


def test_signed_clarification_cannot_drop_parseable_observations(series):
    run = series()
    deck, report, _ = run
    observe(run, incomplete=True, finding=issue())
    original, = history(deck)
    assert "Q26" in str(issue_history.unresolved_blockers(deck, report))
    correction = [{"event_sha256": original["event_sha256"], "reason": "原消息漏发第一页，重新逐页核对",
                   "original_pngs": original["original_pngs"]}]
    stale = observe(run, clarifies=correction)
    assert "Q26" in str(apply(run, stale))
    updated = observe(run, finding=issue(), clarifies=correction)
    blockers = apply(run, decision(updated, issue()))
    assert len(blockers) == 1 and "Q26" in blockers[0]
    assert read(deck / original["raw_path"])["id"] == original["event_id"]
    later = series(revision=3)
    previous = history(deck)[-1]
    assert not apply(later, decision(observe(later, check=resolve(previous)), issue(), "resolve"))


def test_single_page_classification_recovery_keeps_original_and_requires_new_images(series):
    run = series()
    deck, report, _ = run
    bad = issue("SEMANTIC", "P1")
    first = observe(run, finding=bad)
    original, = history(deck)
    raw = deck / original["raw_path"]
    saved = raw.read_bytes()
    assert critic_issues.pending(deck, {"events": []}) == {"Q26"}
    assert original["status"] == "pending_organization" and "Q26" in str(original["errors"])
    assert "Q26" in str(issue_history.unresolved_blockers(deck, report))
    with pytest.raises(ValueError, match="Pending observation"):
        apply(run, decision(first, issue("FM-06", "P1")))
    images = deck / "06_output/review/originals"
    for sha in original["original_pngs"].values():
        assert (images / (sha + ".png")).is_file()
    corrected = issue("FM-06", "P1")
    note = dict(packet_id=original["packet_id"], context=original["context"], issue_id="Q26",
                slide_number=26, original_code="SEMANTIC", code="FM-06", severity="P1",
                reason="只涉及本页四个节点间的阅读方向")
    clarification = dict(event_sha256=original["event_sha256"], original_pngs=original["original_pngs"],
                         reason="原图复读确认装饰性引线没有标出时间方向", reclassifications=[note])
    review = observe(run, finding=corrected, clarifies=[clarification])
    assert "Q26" in review["pending_ids"]
    blockers = apply(run, decision(review, corrected))
    assert len(blockers) == 1 and "FM-06" in blockers[0] and "Q26" in blockers[0]
    revised = history(deck)[-1]
    assert revised["status"] == "ready" and revised["event_sha256"] != original["event_sha256"]
    same = series()
    with pytest.raises(ValueError, match="changed image"):
        apply(same, decision(observe(same, check=resolve(revised)), corrected, "resolve"))
    new = series(revision=3)
    with pytest.raises(ValueError, match="missing independent recheck"):
        apply(new, decision(observe(new, check=resolve(original)), corrected, "resolve"))
    assert not apply(new, decision(observe(new, check=resolve(revised)), corrected, "resolve"))
    assert raw.read_bytes() == saved and history(deck)[0]["findings"][0]["code"] == "SEMANTIC"


def test_classification_correction_is_bound_and_cannot_erase_other_issues(series):
    run = series()
    deck, report, _ = run
    sibling = dict(issue(), issue_id="Q25")
    observe(run, finding=issue("SEMANTIC", "P1"), other=sibling)
    old, = history(deck)
    assert critic_issues.pending(deck, {"events": []}) == {"Q25", "Q26"}
    corrected = issue("FM-06", "P1")
    note = dict(packet_id=old["packet_id"], context=old["context"], issue_id="Q26",
                slide_number=26, original_code="SEMANTIC", code="FM-06", severity="P1",
                reason="引线没有指出阅读方向")
    info = dict(event_sha256=old["event_sha256"], original_pngs=old["original_pngs"],
                reason="同图独立核验", reclassifications=[note])
    packet = assign(run, critic="Other", event_id="next", context="another-viewer")
    def submit(item, event_id):
        pages = pages_for(packet)
        pages[-1]["issues"] = [item, sibling]
        event = evidence(run, packet, event_id=event_id, text=json.dumps(dict(pages=pages, clarifies=[info])))
        critic_packets.receive(deck, report, event)
    with pytest.raises(ValueError, match="classification"):
        submit(issue("FM-07", "P1"), "conflicting")
    assert len(history(deck)) == 1
    submit(corrected, "confirmed")
    new = history(deck)[-1]
    assert not list(critic_issues._unorganized(deck, [old, new]))
    def blocked(message):
        assert list(critic_issues._unorganized(deck, [old, message])) == [old]
    for field in ("packet_id", "context", "issue_id", "slide_number", "original_code", "code",
                  "severity", "reason"):
        blocked(dict(new, clarifies=[dict(info, reclassifications=[dict(note, **{field: ""})])]))
    blocked(dict(new, clarifies=[dict(info, reclassifications=[])]))
    blocked(dict(new, original_pngs={**new["original_pngs"], "26": "0"*64}))
    blocked(dict(new, context=old["context"]))
    blocked(dict(new, findings=new["findings"][:1]))
    for change in ({"severity": "P1", "code": "FM-07"}, {"code": "FM-04"}):
        blocked(dict(new, findings=[new["findings"][0], dict(new["findings"][1], **change)]))
    assert "Q25" in str(issue_history.unresolved_blockers(deck, report))


@pytest.mark.parametrize("item", [
    issue("SEMANTIC", "P1", page_numbers=[6, 26]), issue("TEMPLATE", "P1"),
    issue("SEMANTIC", "P0"), issue("FM-04", "P1"), issue("UNKNOWN", "P0"),
    issue("FM-06", "P1", page_numbers=[26, 26]), issue("FM-06", "P1", page_numbers=[99]),
])
def test_invalid_classification_is_pending_not_a_dispatch_dead_end(series, item):
    run = series()
    observe(run, finding=item)
    original, = history(run[0])
    assert original["status"] == "pending_organization" and original["findings"][0]["issue_id"] == "Q26"
    assert "Q26" in observe(run)["pending_ids"]
    assert "Q26" in str(issue_history.unresolved_blockers(run[0], run[1]))


def test_invalid_classification_returns_same_render_instructions(series):
    run = series()
    deck, report, _ = run
    observe(run, finding=issue("SEMANTIC", "P1"),
            other=dict(issue("FM-04", "P1"), issue_id="Q25"))
    original, = history(deck)
    guide = original["recovery_guide"]
    assert guide["keep_current_render"] is True
    assert guide["render_id"] == report["render_id"]
    errors = {v["issue_id"]: v for v in guide["violations"]}
    assert set(errors) == {"Q25", "Q26"}
    assert set(errors["Q26"]["allowed_codes"]) == {"FM-05", "FM-06", "FM-07"}
    assert errors["Q25"]["required_severity"] == "P0"
    assert critic_issues.pending(deck, {"events": []}) == {"Q25", "Q26"}
    assert (deck / original["raw_path"]).is_file()
