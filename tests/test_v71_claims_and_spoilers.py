from copy import deepcopy
import pytest
from scripts.claim_evidence import audit_claims, check_claim_plan
from scripts.plan_validation import check_cross_slide_spoilers


def sample(tmp_path):
    outline, spec, native = dict(slides=[]), dict(slides=[]), dict(runs=[], manual_review=[])
    folder = tmp_path / "04_slides"
    folder.mkdir()
    for n in (1, 2):
        claim = dict(claim_id=f"K0{n}", source_id="S01", locator="实验一", statement="得分",
                     numbers=["56"], unit="%", time_range="", limitations=["教学方法"],
                     category_tags=["教学方法","课堂提问"], visible_conditions=["不推断新题迁移"],
                     condition_scope="section_once")
        outline["slides"].append(dict(slide_number=n, section="A", required_claims=[claim]))
        text = "得分56%" + ("不推断新题迁移" if n == 2 else "")
        path = folder / f"slide_{n:02}.svg"
        path.write_text(f'<svg><text data-block-id="body">{text}</text></svg>', "utf8")
        spec["slides"].append(dict(slide_number=n, output_svg=path.name, blocks=[
            dict(block_id="body", content=dict(text=text), evidence=[deepcopy(claim)])]))
        native["runs"].append(dict(slide_number=n, shape_id=1, run_index=1, block_id="body",
                                   text=text, font_pt=20))
    return outline, spec, native


def test_shared_condition_needs_rendered_proof(tmp_path):
    o, s, r = sample(tmp_path)
    assert not audit_claims(tmp_path,o,s,[1,2],r)["errors"]
    assert audit_claims(tmp_path,o,s,[1],r)["errors"]
    r["runs"][1]["text"] = "得分56%推断新题迁移"
    assert audit_claims(tmp_path,o,s,[1,2],r)["errors"]
    o["slides"][1]["section"] = "B"
    assert check_claim_plan(o,s)


@pytest.mark.parametrize("change", ["empty", "number", "scope", "negation"])
def test_no_bypass(tmp_path, change):
    o,s,_ = sample(tmp_path)
    b = s["slides"][0]["blocks"][0]
    if change == "empty":
        o["slides"][0]["required_claims"][0]["visible_conditions"] = []
        b["evidence"][0]["visible_conditions"] = []
    elif change == "number":
        b["content"]["text"] = "得分%"
    elif change == "scope":
        b["evidence"][0]["condition_scope"] = "deck_once"
    else:
        s["slides"][1]["blocks"][0]["content"]["text"] = "得分56%推断新题迁移"
    assert check_claim_plan(o,s)


def test_prediction():
    o = dict(slides=[dict(slide_number=n, page_type="content", section="A") for n in range(8,15)])
    s = deepcopy(o)
    for page in s["slides"][:-1]:
        page["blocks"] = [dict(content=dict(footer="不推断新题迁移"))]
    o["slides"][-1]["prediction_answers"] = ["结论：不推断新题迁移"]
    s["slides"][-1]["layout_pattern"] = "prediction"
    warnings = check_cross_slide_spoilers(o,s)
    assert [w["spoiler_slide"] for w in warnings] == list(range(9,14))
    assert all(w["code"] == "CROSS_SLIDE_SPOILER_WARNING" and w["quiz_slide"] == 14 for w in warnings)


def test_legacy_limitations_in_visible_block_content(tmp_path):
    o, s, r = sample(tmp_path)
    for page, slide, run in zip(o["slides"], s["slides"], r["runs"]):
        block = slide["blocks"][0]
        for claim in (page["required_claims"][0], block["evidence"][0]):
            for field in ("visible_conditions", "condition_scope", "category_tags"):
                del claim[field]
            claim["limitations"] = ["仅限实验一"]
        block["content"] = dict(text="得分56%", limitations=["仅限实验一"])
        run["text"] = "得分56%仅限实验一"
        (tmp_path / "04_slides" / slide["output_svg"]).write_text(
            '<svg><text data-block-id="body">得分56%仅限实验一</text></svg>', "utf8")
    assert not audit_claims(tmp_path, o, s, [1,2], r)["errors"]
    block["content"] = dict(text="得分56%", category_tags=["仅限实验一"])
    assert check_claim_plan(o, s)


@pytest.mark.parametrize("scope", ["section_once", "deck_once"])
def test_conditions_across_blocks_need_one_complete_rendered_page(tmp_path, scope):
    o, s, r = sample(tmp_path)
    for page, slide in zip(o["slides"], s["slides"]):
        for claim in (page["required_claims"][0], slide["blocks"][0]["evidence"][0]):
            claim.update(condition_scope=scope, visible_conditions=["仅限实验一", "不推断新题迁移"])
    foot = dict(block_id="foot", content=dict(text="仅限实验一"))
    slide["blocks"].append(foot)
    path = tmp_path / "04_slides" / slide["output_svg"]
    saved = path.read_text("utf8")
    path.write_text(saved.replace("</svg>", '<text data-block-id="foot">仅限实验一</text></svg>'), "utf8")
    r["runs"].append(dict(r["runs"][1], shape_id=2, block_id="foot", text="仅限实验一"))
    result = audit_claims(tmp_path, o, s, [1,2], r)
    assert not result["errors"]
    assert {obj["block_id"] for obj in result["landings"][0]["condition_objects"]} == {"body", "foot"}
    assert audit_claims(tmp_path, o, s, [1], r)["errors"]
    r["runs"][-1]["text"] = "实验一"
    assert audit_claims(tmp_path, o, s, [1,2], r)["errors"]
    r["runs"][-1]["text"] = "仅限实验一"
    path.write_text(saved, "utf8")
    assert audit_claims(tmp_path, o, s, [1,2], r)["errors"]
    s["slides"][0]["blocks"].append(slide["blocks"].pop())
    assert check_claim_plan(o, s)


@pytest.mark.parametrize("mode", ["quiz", "swap", "svg_group", "overlap"])
def test_reveals_are_advisory_even_without_prediction_answers(mode):
    o = dict(slides=[dict(slide_number=i, section="A", page_type="content") for i in (1, 2)])
    s = deepcopy(o)
    o["slides"][0]["key_points"] = ["不推断新题迁移"]
    slide = s["slides"][1]
    slide["layout_pattern"] = "quiz" if mode == "quiz" else "prediction"
    answer = "实验不能推断新题迁移" if mode == "overlap" else "不推断新题迁移"
    content = dict(reveal=answer)
    if mode in ("swap", "svg_group"):
        content = dict(text=answer)
        beat = dict(beat=1, intent="reveal_answer")
        if mode == "swap":
            beat["swap_in_place"] = {"out": "question", "in": "answer"}
        else:
            beat["groups"] = ["drawing-group"]
        slide["choreography"] = dict(stage_0_visible=["question"], beats=[beat])
    slide["blocks"] = [dict(block_id="answer", content=content)]
    warning, = check_cross_slide_spoilers(o, s)
    assert warning["matched_phrase"] in "不推断新题迁移" and len(warning["matched_phrase"]) >= 4
    o["slides"][1]["section"] = "B"
    assert not check_cross_slide_spoilers(o, s)


def test_reveal_group_uses_visible_svg_text_not_unrelated_question(tmp_path):
    o = dict(slides=[dict(slide_number=i, section="A", page_type="content") for i in (1, 2, 3)])
    o["slides"][0]["key_points"] = ["问题示例文字"]
    o["slides"][1]["key_points"] = ["不推断新题迁移"]
    s = deepcopy(o)
    s["slides"][-1].update(layout_pattern="quiz", output_svg="slide_03.svg",
        blocks=[dict(block_id="q", content=dict(text="问题示例文字")),
                dict(block_id="a", content=dict(text="不推断新题迁移"))],
        choreography=dict(stage_0_visible=["question"],
                          beats=[dict(beat=1, groups=["drawing-group"], intent="reveal_answer")]))
    (tmp_path / "slide_03.svg").write_text(
        '<svg><text id="question">问题示例文字</text><g id="drawing-group">'
        '<text data-block-id="a">不推断新题迁移</text></g></svg>', "utf8")
    warnings = check_cross_slide_spoilers(o, s, slides_dir=tmp_path)
    assert [w["spoiler_slide"] for w in warnings] == [2]
