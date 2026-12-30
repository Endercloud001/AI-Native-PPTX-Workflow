import json
import pytest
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
