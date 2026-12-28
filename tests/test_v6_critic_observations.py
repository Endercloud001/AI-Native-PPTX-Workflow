"""#61. Exercise raw receipt, actual pixel validation and the coordinator's QA writer."""
from copy import deepcopy
import json

import pytest

from scripts import critic_packets, render_qa, review_packet, validate
from scripts.approvals import atomic, read
from test_v5_01_review import review_data
from test_v6_critic_packets import assign, batch, evidence


def pages_for(packet):
    return [dict(slide_number=p["slide_number"], png_sha256=p["png_sha256"],
                 viewed_px=[p["width"], p["height"]], object="章节编号", location="页首左侧",
                 observation="章节编号与标题左边缘齐平", issues=[]) for p in packet["page_facts"]]


def submit(batch, packet, text):
    deck, report, _ = batch
    event_id = evidence(batch, packet, text=text)
    original = critic_packets.receive(deck, report, event_id)
    assert original["text"] == text
    assert original == critic_packets.receive(deck, report, event_id)
    return dict(review_data(packet), observation_id=event_id)


@pytest.mark.parametrize("invalid", ["ok", "已覆盖", "全部通过", "coverage:2/2", "wrong_png",
                                     "missing_page", "duplicate", "thumbnail", "missing_object"])
def test_missing_evidence_and_empty_praise_fail_before_signoff(batch, invalid):
    deck, report, _ = batch
    packet = assign(batch)
    pages = pages_for(packet)
    if invalid == "wrong_png":
        pages[0]["png_sha256"] = "0" * 64
    elif invalid == "missing_page":
        pages.pop()
    elif invalid == "duplicate":
        pages.append(pages[0])
    elif invalid == "thumbnail":
        pages[0].update(viewed_px=[160, 90], observation="细字和图注之间有压线争议")
    elif invalid == "missing_object":
        pages[0].pop("object")
    else:
        pages[0]["observation"] = invalid
    review = submit(batch, packet, json.dumps(dict(pages=pages), ensure_ascii=False))
    with pytest.raises(ValueError, match="observation"):
        review_packet.validate_review(deck, report, review)


def test_unparseable_reply_is_available_and_pending(batch):
    from scripts.critic_observations import history
    deck, report, _ = batch
    packet = assign(batch)
    review = submit(batch, packet, "第 3 页左上角发现压线，消息中途断开 {")
    item, = history(deck)
    assert item["status"] == "pending_organization" and item["errors"]
    assert read(deck / item["raw_path"])["text"].endswith("断开 {")
    with pytest.raises(ValueError, match="observation"):
        review_packet.validate_review(deck, report, review)


def test_receipt_commit_failure_requires_replay_of_the_same_event(batch, monkeypatch):
    from scripts.critic_observations import history
    deck, report, _ = batch
    packet = assign(batch)
    text = json.dumps({"pages": pages_for(packet)})
    event_id = evidence(batch, packet, text=text)

    def interrupt(path, data):
        if path.name == "dispatches.json":
            raise OSError("simulated interruption")
        atomic(path, data)

    with monkeypatch.context() as patch:
        patch.setattr(critic_packets, "atomic", interrupt)
        with pytest.raises(OSError):
            critic_packets.receive(deck, report, event_id)
    assert len(history(deck)) == 1
    review = dict(review_data(packet), observation_id=event_id)
    with pytest.raises(ValueError, match="receipt"):
        review_packet.validate_review(deck, report, review)
    critic_packets.receive(deck, report, event_id)
    assert not review_packet.validate_review(deck, report, review)
    assert len(history(deck)) == 1


@pytest.mark.parametrize("batch", ["collisions"], indirect=True)
def test_two_findings_survive_invalid_color_then_round_trip_without_duplicates(batch):
    from scripts.critic_observations import history
    deck, report, _ = batch
    packet = assign(batch)
    pages = pages_for(packet)
    for page in pages:
        n = page["slide_number"]
        page.update(observation="实线穿过章名右下角", issues=[
            dict(issue_id=f"Q{n}", code="FM-02", severity="P0", description=f"第 {n} 页章名压线")])
    pages[0]["contrast"] = [dict(issue_id="sample-17", text="5", png_sha256=pages[0]["png_sha256"],
                                 risk="左边缘", recheck="相邻像素", result="pass",
                                 samples=[dict(fg=[30, 10], bg=[318, 10])])]
    raw = json.dumps(dict(pages=pages), ensure_ascii=False)
    review = submit(batch, packet, raw)
    for row, page in zip(review["pages"], pages):
        issue, = page["issues"]
        row["issues"].append(issue["issue_id"])
        review["dispositions"].append(dict(issue, slide_number=row["slide_number"],
                                           action="open", reason="标题压线", recheck="复看章名右下角"))
    review["pages"][0]["contrast"] = deepcopy(pages[0]["contrast"])

    def record():
        path = deck / "score.json"
        atomic(path, review)
        return render_qa.record_visual_review(deck, render_id=packet["render_id"], review_file=path)

    with pytest.raises(ValueError, match="contrast"):
        record()
    item, = history(deck)
    assert item["status"] == "ready"
    assert [f["issue_id"] for f in item["findings"]] == ["Q17", "Q26"]
    assert read(deck / item["raw_path"])["text"] == raw
    review["pages"][0]["contrast"][0]["samples"][0]["bg"] = [31, 10]
    missing = review["dispositions"].pop()
    review["pages"][1]["issues"].clear()
    with pytest.raises(ValueError, match="Q26"):
        record()
    review["dispositions"].append(missing)
    review["pages"][1]["issues"].append("Q26")
    for _ in range(2):
        result = record()
        assert result["p0_count"] == 2 and result["status"] == "needs_fix"
        assert not validate.validate_qa(deck, allow_pending=True)
    assert len(read(deck / "06_output/review/issue_history.json")["events"]) == 2
    assert history(deck) == [item]
    (deck / item["raw_path"]).unlink()
    with pytest.raises(ValueError, match="receipt"):
        review_packet.validate_review(deck, report, review)


@pytest.mark.parametrize("valid", [True, False])
def test_inspect_receipt_matches_committed_history(batch, valid, monkeypatch, capsys):
    import sys
    from scripts.critic_observations import history

    deck, report, _ = batch
    packet = assign(batch)
    raw = json.dumps({"pages": pages_for(packet)}) if valid else "incomplete {"
    event_id = evidence(batch, packet, text=raw)
    monkeypatch.setattr(sys, "argv", ["review_packet.py", str(deck), "--observe", event_id, "--inspect"])
    capsys.readouterr()
    assert review_packet.main() == 0
    item = json.loads(capsys.readouterr().out)
    assert [item] == history(deck)
    assert item["status"] == ("ready" if valid else "pending_organization")
    assert read(deck / item["raw_path"])["text"] == raw
    assert critic_packets.receive(deck, report, event_id)["text"] == raw
    monkeypatch.setattr(sys, "argv", ["review_packet.py", str(deck), "--status", "--inspect"])
    assert review_packet.main() == 1


def test_replay_verifies_once_per_read_and_again_after_commit(batch, monkeypatch):
    from collections import Counter
    from scripts import critic_observations, trusted_events

    deck, report, events = batch
    for i in range(3):
        packet = assign(batch, f"Reader{i}", f"dispatch{i}", context=f"viewer-{i}")
        event_id = evidence(batch, packet, event_id=f"reply{i}",
                            text=json.dumps({"pages": pages_for(packet)}))
        critic_packets.receive(deck, report, event_id)
    calls = Counter()
    verify = trusted_events.verify

    def track(deck, kind, event_id, binding):
        calls[event_id] += 1
        return verify(deck, kind, event_id, binding)

    monkeypatch.setattr(trusted_events, "verify", track)
    for read_all in (critic_observations.history, critic_observations.status):
        calls.clear()
        assert len(read_all(deck)) == 3
        assert calls == Counter(events.keys())
    calls.clear()
    review = dict(review_data(packet), observation_id=event_id)
    assert not review_packet.validate_review(deck, report, review)
    assert calls == Counter(events.keys())
    calls.clear()
    assert critic_packets.receive(deck, report, event_id, inspect=True)["status"] == "ready"
    assert calls == Counter({key: 2 for key in events})
    events["reply0"]["text"] = "changed original"
    with pytest.raises(ValueError, match="Changed critic receipt"):
        critic_packets.receive(deck, report, event_id, inspect=True)


def test_inspect_replays_committed_history_even_if_preflight_passed(batch, monkeypatch):
    deck, report, events = batch
    packet = assign(batch)
    event_id = evidence(batch, packet, text=json.dumps({"pages": pages_for(packet)}))

    def damage(path, data):
        atomic(path, data)
        if path.name == "dispatches.json":
            events["dispatch"]["text"] = "changed after write"

    monkeypatch.setattr(critic_packets, "atomic", damage)
    with pytest.raises(ValueError, match="Invalid review dispatch history"):
        critic_packets.receive(deck, report, event_id, inspect=True)


def test_receipt_never_overwrites_a_changed_assignment(batch, monkeypatch):
    from scripts import trusted_events

    deck, report, _ = batch
    packet = assign(batch)
    event_id = evidence(batch, packet, text=json.dumps({"pages": pages_for(packet)}))
    dispatches = deck / "06_output/review/dispatches.json"
    verify = trusted_events.verify

    def external_change(deck, kind, event_id, binding):
        if kind == "observation":
            # Python considers 1 and True equal, but they have different JSON types.
            rows = read(dispatches)
            rows[-1]["request"]["required_pages"][0] = True
            atomic(dispatches, rows)
        return verify(deck, kind, event_id, binding)

    monkeypatch.setattr(trusted_events, "verify", external_change)
    with pytest.raises(ValueError, match="dispatch changed"):
        critic_packets.receive(deck, report, event_id)
    assert read(dispatches)[-1]["request"]["required_pages"][0] is True
    assert not (dispatches.parent / "observations").exists()
