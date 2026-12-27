import pytest
from scripts import approvals as a
from test_v6_events import gate, project, spec, outline, upstream

BOTH = "通过 通过。 同意 同意！ 同意👍".split() + ["I approve."]
FIRST = "通过大纲 大纲通过 批准大纲 同意大纲 通过大纲，请继续制作样张。".split()
SECOND = "同意样稿。 批准样页 同意样页 通过样页 样张通过，继续制作。".split()
OTHER = dict(zip("同意？ 同意，但先修改 不通过 批准，但改图 可以，继续吧 没问题".split(),
                 ("clarify", "modify", "reject", "modify", "clarify", "clarify")))


@pytest.mark.parametrize("gate_no", [1, 2])
@pytest.mark.parametrize("phrase", BOTH + FIRST + SECOND + list(OTHER))
def test_matrix(phrase, gate_no):
    expected = "approve" if phrase in BOTH + (FIRST if gate_no == 1 else SECOND) else OTHER.get(phrase, "clarify")
    assert a.interpret(phrase, gate_no) == expected


@pytest.mark.parametrize("phrase", ["他说通过", "通过？", "如果改了就通过", "通过，但第六页换图", "通过大纲与样张"])
def test_not_approved(phrase):
    assert a.interpret(phrase, 1) != "approve"


@pytest.mark.parametrize("text", ["通过大纲，请继续制作样张。", "同意，但先修改", "不通过", "同意？"])
def test_buttons(gate, upstream, text):
    deck, shown = gate
    assert "同意" in shown["buttons"]
    event = upstream(deck, "decision", "one", shown["binding"], text, input="button")
    assert not a.main(["approve-1", str(deck), "--snapshot", shown["snapshot"], "--event", "one"])
    root = deck / "06_output/review/gate1" / shown["snapshot"]
    record = a.read(root / "approval.json")
    assert record["reply"] == text and record["event"] == event and record["parser"] == "1.3"
    assert record["decision"] == a.interpret(text, 1)
    assert a.read(deck / "02_outline.json")["approved_by_user"] == (record["decision"] == "approve")
