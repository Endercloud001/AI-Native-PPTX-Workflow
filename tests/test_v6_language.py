import pytest
from scripts import approvals as a
from test_v6_events import gate, project, spec, outline, upstream

BOTH = "通过 通过。 同意 同意！ 同意👍 好的 可以，继续吧 没问题 这版不错，可以继续了 就这么定".split() + [
    "I approve.", "挺好的，就这么做吧", "没问题，可以按这个来", "不用改了，继续吧", "按你说的办"]
FIRST = "通过大纲 大纲通过 批准大纲 同意大纲 通过大纲，请继续制作样张。 大纲没问题，按这个做吧".split() + [
    "我觉得这份提纲挺好的，接着做样页", "我觉得提纲挺好，继续做样页吧", "按这个方案继续制作样页"]
SECOND = "同意样稿。 批准样页 同意样页 通过样页 样张通过，继续制作。 样页挺好，就这样继续吧".split() + [
    "样张不错，请继续制作完整的 PPT", "样张没问题，请制作全稿", "样页效果不错，继续制作整套 PPT"]
OTHER = dict(zip("同意？ 同意，但先修改 不通过 批准，但改图".split(),
                 ("clarify", "modify", "reject", "modify")))


@pytest.mark.parametrize("gate_no", [1, 2])
@pytest.mark.parametrize("phrase", BOTH + FIRST + SECOND + list(OTHER))
def test_matrix(phrase, gate_no):
    expected = "approve" if phrase in BOTH + (FIRST if gate_no == 1 else SECOND) else OTHER.get(phrase, "clarify")
    assert a.interpret(phrase, gate_no) == expected


@pytest.mark.parametrize("phrase", [
    "他说通过", "通过？", "如果改了就通过", "通过，但第六页换图", "通过大纲与样张",
    "大纲没问题吗，按这个做吧", "样页挺好，先别继续", "样页挺好，先把标题改了再继续吧",
    "大纲不太行，按这个做吧", "大纲没问题的话再做", "样页挺好，只要换图就继续",
    "难道这样就通过了", "可以，等我确认", "『通过样页』", "不要继续", "不同意",
    "上版大纲通过", "没问题才怪", "本次不批准", "大纲没问题，样张也通过",
    "不用改了，先停下", "好的，不能继续", "这版不错，不过先改两处", "已确认收到",
    "大纲没问题吧", "样页通过了吧", "他说按你说的办",
])
def test_not_approved(phrase):
    assert all(a.interpret(phrase, gate) != "approve" for gate in (1, 2))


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
