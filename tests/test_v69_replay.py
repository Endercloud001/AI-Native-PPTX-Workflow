"""Synthetic counts and messages, not copies of a production project."""
import json
from pathlib import Path

import pytest

from scripts import critic_packets as cp, critic_findings as cf
from scripts.critic_source import differences
from scripts.critic_observations import history
from scripts.project_io import read
from test_v6_critic_packets import batch, assign, evidence
from test_v6_critic_observations import pages_for

FIXTURE = read(Path(__file__).parent / "fixtures/v69/replay.json")


def test_r01_differences_include_all_pages_but_no_issues():
    pages = [dict(object="diagram", location="bottom", observation="arrow", issues=[],
                  rechecks=[{"observation": "ok"}]) for _ in range(17)]
    counts = []
    for n in FIXTURE["observation_differences"]:
        if n is None:
            continue
        archived = json.loads(json.dumps(pages))
        for i in range(n):
            if i < 51:
                archived[i//3][("object", "location", "observation")[i % 3]] = "paraphrase"
            else:
                archived[i-51]["rechecks"][0]["observation"] = "edited"
        diff = differences(pages, archived)
        assert all("issues" not in path for path in diff)
        counts.append(len(diff))
    assert counts.count(0) == 6 and [n for n in counts if n] == [1, 53, 16, 51]


def test_r03_full_batch_first_confirms_then_opens(batch):
    deck, report, _ = batch
    packet = assign(batch)
    rows = pages_for(packet)
    issues = rows[0]["issues"]
    for i, (code, level) in enumerate(FIXTURE["pilot_findings"], 1):
        issues.append(dict(issue_id=f"Q{i}", code=code, severity=level, description="Arrow covers a label"))
    raw = json.dumps(dict(pages=rows))
    item = cp.receive(deck, report, evidence(batch, packet, text=raw), inspect=True)
    guide = item["recovery_guide"]
    assert len(guide["violations"]) == 5 and len(guide["pending_ids"]) == 7
    with pytest.raises(ValueError, match="keep render"):
        cf.require_organized(deck)
    for issue in issues:
        if issue["code"] == "SEMANTIC":
            issue.update(code="FM-06")
        elif issue["code"] in {"FM-02", "FM-04"}:
            issue.update(severity="P0")
        issue["page_numbers"] = [rows[0]["slide_number"]]
    for note in guide["clarifies"][0]["reclassifications"]:
        note.update(code="FM-06", severity="P1", reason="Direction of a decorative arrow is unclear")
    guide["clarifies"][0]["reason"] = "Confirmed the original arrow on the same slide"
    second = assign(batch, "Other", "next", context="another")
    text = json.dumps(dict(pages=rows, clarifies=guide["clarifies"]))
    cp.receive(deck, report, evidence(batch, second, text=text, event_id="second"))
    cf.require_organized(deck)
    assert cf.pending(deck, {"events": []}) == set(guide["pending_ids"])
    before, after = history(deck)
    assert not cf._confirms(before, dict(after, render_id="changed"), after["clarifies"][0])
    assert read(deck / before["raw_path"])["text"] == raw


def test_r08_unchanged_page_still_requires_review_and_recheck(batch):
    deck, report, _ = batch
    packet = assign(batch)
    rows = pages_for(packet)
    cp.receive(deck, report, evidence(batch, packet, text=json.dumps({"pages": rows})))
    second = assign(batch, "Other", "next", context="another")
    assert packet["page_facts"] == second["page_facts"]
    rows[0]["issues"] = [dict(issue_id="Q1", severity="P0", code="FM-02", description="Arrow overlaps label")]
    cp.receive(deck, report, evidence(batch, second, text=json.dumps({"pages": rows}), event_id="second"))
    assert cf.pending(deck, {"events": []}) == {"Q1"}
    third = assign(batch, "Third", "last", context="third")
    assert third["required_pages"] == packet["required_pages"] and third["pending_ids"] == ["Q1"]
