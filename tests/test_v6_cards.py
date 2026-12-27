from scripts import handoff
from test_v6_ready import candidate, task, upstream


def test_cards_only_change_author_guidance(candidate):
    record = task()
    first = handoff.assign(candidate, record)
    assert first["cards"] == []
    record["design_cards"] = True
    record["complexity"] = {"1": "hierarchy", "2": "hierarchy"}
    next_ = handoff.assign(candidate, record, first["id"])
    assert len(next_["cards"]) == 1 and next_["cards"][0]["slide"] == 1
    for field in ("spec", "gate1", "gate2", "owners", "review", "pending"):
        assert first[field] == next_[field]


def test_examples_and_separation():
    from scripts.design_cards import advice
    pages = [dict(slide_number=i, action_title="原因？" if i==3 else "结论") for i in range(1,5)]
    result = advice(pages, {"1":"hierarchy", "2":"comparison", "3":"prediction"})
    assert [item["title"] for item in result] == ["statement","statement","question"]
    for item in result:
        assert item["example"] != item["counterexample"] and item["check"]
        assert item["review"] == "internal"
        assert "holdout" not in str(item)
    for risk in ("overflow", "legend_changed", "subject_cropped"):
        assert advice(pages, {"1": risk})[0]["review"] == "coordinator_reflow"

