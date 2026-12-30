import json
import pytest
from test_v6_critic_packets import batch, actors, assign
from scripts.critic_observations import _inspect
from scripts.critic_packets import viewer_brief


@pytest.mark.parametrize("value", [None, "", "横板切断主图"])
def test_optional_friction(tmp_path, value):
    packet = dict(packet_id="a", render_id="r", context="fresh", approval=None, build_id="b",
                  pending_ids=[], reference_sha256="none", page_facts=[],
                  attachments=dict(anchor=[], checklist=[], spec=["spec","digest"], images=[["sheet","hash"]]))
    assert "overall_visual_friction" in viewer_brief(tmp_path, packet)["instructions"]
    body = dict(pages=[])
    if value is not None:
        body["overall_visual_friction"] = value
    result = _inspect(tmp_path, packet, dict(id="test", text=json.dumps(body), provenance="transcribed"))
    assert result["status"] == "ready" and result["provenance"] == "transcribed"
    assert result.get("overall_visual_friction") == value
    assert not result["findings"]


@pytest.mark.parametrize("checksum", [
    "e9ca7fd4cc77e997794105b50a70260cdfe344102f388525dc3a229f7e1fd08a",
    "19290ed2fff96acc99b516dde9a33ae7d7c16b7b8fb43930a4a0cfaca1e30617",
    "f" * 64,
])
def test_replay_only_authenticated_v70_checklists(batch, monkeypatch, checksum):
    from scripts import critic_packets, review_packet
    from scripts.project_io import file_digest, atomic, read

    deck, report, _ = batch
    with monkeypatch.context() as patch:
        patch.setattr(critic_packets, "file_digest", lambda path:
                      checksum if path.name == "design-review-checklist.md" else file_digest(path))
        packet = assign(batch)
    if checksum == "f" * 64:
        with pytest.raises(ValueError, match="Stale review"):
            critic_packets.current_packet(deck, report)
        return
    assert critic_packets.current_packet(deck, report) == packet
    assert review_packet.bind_review(deck, report, **actors(), event_id="dispatch") == packet
    path = deck / "06_output/review/packets" / (report["render_id"] + ".json")
    atomic(path, dict(read(path), design_checklist=["references/design-review-checklist.md", "0" * 64]))
    with pytest.raises(ValueError, match="Stale review"):
        critic_packets.current_packet(deck, report)
