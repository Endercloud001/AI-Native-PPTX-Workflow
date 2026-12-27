import pytest
from scripts.trials import evaluate, sample, union, gain


@pytest.mark.parametrize("count",[24,72,120])
def test_plan(count):
    report = evaluate(sample(count))
    assert report["attempts"] == count and report["long_plan"] == 30
    assert all(report["criteria"].values()) and not report["rollout"]
    assert union([[0,8],[4,10]]) == 10
    assert gain(0, 0) is None and gain(10, 11) < 0


def test_empty_or_failed_stays():
    records = sample()
    records[0].update(status="timeout", first_image=False, answers=[], red_line=True)
    report = evaluate(records)
    assert report["attempts"] == 24 and report["completed"] == 23
    assert report["missing_questions"] == 10 and not any(report["criteria"].values())
    assert report["cells"]["weak:0:0"]["coverage"] == pytest.approx(.6*2/3)


@pytest.mark.parametrize("field,value", [("model","weak"),("candidate","other"),("first_view",200)])
def test_wrong_design(field,value):
    records = sample()
    records[-1][field]=value
    with pytest.raises(ValueError):
        evaluate(records)


def test_disagreement_and_thresholds():
    rows = sample()
    for r in rows:
        if r["cards"] and not r["early"]:
            r["answers"] = [False]*10
    assert not evaluate(rows)["criteria"]["cards"]
    rows = sample()
    rows[0]["verdicts"] = ["yes","no"]
    assert not evaluate(rows)["complete_evidence"]
    rows[0]["arbitration"] = "yes"
    assert evaluate(rows)["complete_evidence"]
    rows[-1]["layout"] = None
    assert not evaluate(rows)["complete_evidence"]


def test_high_baseline_and_weak_effect():
    rows = sample()
    for r in rows:
        r["coverage"] = .9
    assert evaluate(rows, pretest=.9)["criteria"]["early"]
    assert not evaluate(rows, pretest=.899)["criteria"]["early"]
    for row in rows:
        if row["early"]:
            row["selection"] = 81
    assert not evaluate(rows, pretest=.9)["criteria"]["early"]
