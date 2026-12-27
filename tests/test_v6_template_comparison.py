"""#70. Original PNGs become available only after a signed first observation."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from scripts import approvals as a, build_pptx, critic_packets, render_qa, review_packet
from test_render_qa import fake_export
from test_v5_01_review import review_data
from test_v6_critic_observations import pages_for
from test_v6_events import upstream, outline, spec
from test_v6_skeleton import selected_toc, plain_page


def test_representative_uses_shared_pages_and_shows_exact_gap():
    from scripts.template_comparison import select_pilot
    duties = [dict(duty_id=str(i), required=True, target_slides=[i]) for i in range(1, 5)]
    plan = dict(slides=[dict(slide_number=n) for n in range(1, 7)],
                visual_strategy=dict(template_duties=duties))
    result = select_pilot(plan)
    assert len(result["pilot_slides"]) == 3 and result["missing"] == ["4"]
    duties[3]["target_slides"].append(2)
    result = select_pilot(plan)
    assert not result["missing"] and result["pilot_slides"] == [1, 2, 3]
    duties[2]["target_slides"].append(1)
    assert select_pilot(plan)["pilot_slides"] == [1, 2]


def synthetic_original(deck, source_path, target_png):
    assert "原版目录示例" in source_path.read_text("utf8")
    image = Image.new("RGB", (320, 180), "white")
    draw = ImageDraw.Draw(image)
    draw.line((0, 90, 319, 90), "navy", 2)
    draw.line((160, 0, 160, 179), "navy", 2)
    image.save(target_png)
    return "fixture"


@pytest.fixture
def issued(selected_toc, upstream, monkeypatch):
    from scripts import template_comparison as tc, template_skeleton
    deck = selected_toc
    template_skeleton.generate(deck, 2)
    plain_page(deck, 1)
    (deck / "01_sources/KEY_FACTS_ANCHOR.md").write_text("四区目录测试", encoding="utf8")
    monkeypatch.setattr(render_qa, "render_libreoffice", fake_export)
    monkeypatch.setattr(tc, "render_original", synthetic_original)
    pilot = build_pptx.build_deck(deck, pilot=True)
    report = render_qa.render_qa(pilot["pptx_path"], renderer="libreoffice", width=320, height=180)
    roles = dict(critic="viewer", authors=["maker"], coordinator="owner", isolation="fresh_read_only")
    binding = review_packet.bind_review(deck, report, **roles, binding_only=True)
    upstream(deck, "reviewer", "reviewer70", binding, "Isolated", actor="viewer",
             creator_contexts={"maker": "c1", "owner": "c2"})
    packet = review_packet.bind_review(deck, report, **roles, event_id="reviewer70")
    return deck, report, packet


def first(issued, upstream):
    deck, report, packet = issued
    upstream(deck, "observation", "first70", critic_packets.observation_binding(packet),
             json.dumps(dict(pages=pages_for(packet)), ensure_ascii=False), actor="viewer")
    return critic_packets.receive(deck, report, "first70")


def compare(issued, upstream, *, gap=False):
    from scripts import template_comparison as tc
    deck, report, packet = issued
    binding = tc.open_comparison(deck, report)
    assert binding["first_sha256"] == a.digest(a.read(
        deck / "06_output/review/observations" / (packet["packet_id"] + ".json")))
    comparisons = [dict(duty_id=p["duty_id"], slide_number=p["slide_number"],
                        features=[dict(feature=f, result="gap" if gap else "pass",
                                       location="画布正中", observation="中心十字将画布分成四区")
                                  for f in p["required_features"]]) for p in binding["pairs"]]
    upstream(deck, "comparison", "compare70", binding, json.dumps(dict(comparisons=comparisons)),
             actor="viewer")
    tc.receive_comparison(deck, report, "compare70")
    return binding


def score(issued):
    deck, report, packet = issued
    path = deck / "review.json"
    a.atomic(path, dict(review_data(packet), observation_id="first70"))
    return render_qa.record_visual_review(deck, review_file=path, render_id=report["render_id"])


def test_first_pass_then_comparison_then_archive(issued, upstream):
    from scripts import template_comparison as tc
    deck, report, packet = issued
    assert packet["reference_sha256"] and "original_png" not in json.dumps(packet)
    with pytest.raises(ValueError, match="first"):
        tc.open_comparison(deck, report)
    first(issued, upstream)
    with pytest.raises(ValueError, match="comparison"):
        score(issued)
    binding = compare(issued, upstream)
    pair, = binding["pairs"]
    assert pair["slide_number"] == 2 and pair["duty_id"] == "toc"
    assert (deck / pair["original_png"]).exists()
    assert tc.comparison_results(deck, packet)[0]["passed"]
    score(issued)
    result = a.present(deck, SimpleNamespace(action="show-2"), 2)
    archive = deck / "06_output/review/gate2" / result["snapshot"]
    assert result["comparisons"][0]["slide_number"] == 2
    assert (archive / "first.json").exists() and (archive / "comparison.json").exists()
    assert a.gate2_record(deck, pending=result["snapshot"])
    (archive / "comparisons/01.png").write_bytes(b"wrong")
    with pytest.raises(ValueError):
        a.gate2_record(deck, pending=result["snapshot"])


def test_original_change_or_early_attachment_rejected(issued, upstream):
    from scripts import template_comparison as tc
    deck, report, packet = issued
    root = deck / "06_output/review"
    path = root / "packets" / (report["render_id"] + ".json")
    leaked = deepcopy(packet)
    leaked["attachments"]["references"] = ["early.png"]
    a.atomic(path, leaked)
    with pytest.raises(ValueError):
        first(issued, upstream)
    a.atomic(path, packet)
    first(issued, upstream)
    binding = tc.open_comparison(deck, report)
    (deck / binding["pairs"][0]["original_png"]).write_bytes(b"replacement")
    with pytest.raises(ValueError):
        tc.open_comparison(deck, report)


def test_feature_gap_cannot_present(issued, upstream):
    first(issued, upstream)
    compare(issued, upstream, gap=True)
    deck, _, _ = issued
    assert score(issued)["status"] == "needs_fix"
    with pytest.raises(ValueError):
        a.present(deck, SimpleNamespace(action="show-2"), 2)


def test_reject_unrelated_or_incomplete_second_reply(issued, upstream):
    from scripts import template_comparison as tc
    deck, report, packet = issued
    first(issued, upstream)
    binding = tc.open_comparison(deck, report)
    for i, (change, context) in enumerate([({"first_sha256": "0"*64}, "separate"),
                                           ({}, "changed-context"), ({}, "separate")]):
        uid = f"invalid{i}"
        upstream(deck, "comparison", uid, dict(binding, **change),
                 json.dumps({"comparisons": []}), actor="viewer", context=context)
        with pytest.raises(ValueError):
            tc.receive_comparison(deck, report, uid)
    with pytest.raises(ValueError, match="Missing comparison receipt"):
        tc.comparison_results(deck, packet)
    compare(issued, upstream)
    data = dict(review_data(packet), observation_id="first70", reviewed_at=packet["issued_at"])
    with pytest.raises(ValueError):
        review_packet.validate_review(deck, report, data)
