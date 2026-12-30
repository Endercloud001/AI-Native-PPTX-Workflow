from copy import deepcopy
import pytest
from test_v6_build import candidate, upstream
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
    block["content"] = dict(text="得分56%", visible_conditions=["仅限实验一"])
    assert not audit_claims(tmp_path, o, s, [1,2], r)["errors"]
    block["content"] = dict(text="得分56%", category_tags=["仅限实验一"])
    assert check_claim_plan(o, s)
    for version in ("1.1", "1.2", "1.3"):
        o["schema_version"] = s["schema_version"] = version
        errors = audit_claims(tmp_path, o, s, [1,2], r)["errors"]
        assert bool(errors) == (version == "1.3")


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


@pytest.mark.parametrize("intent", ["reveal_answer", "reveal_conclusion"])
def test_only_associated_answers_are_spoilers_before_drawing(intent):
    o = dict(slides=[dict(slide_number=i, section="A", page_type="content") for i in (1,2,3)])
    o["slides"][0]["key_points"] = ["哪组先变色"]
    o["slides"][1]["key_points"] = ["受光组先变色"]
    s = deepcopy(o)
    beat = dict(beat=1, intent=intent, groups=["drawing-group"])
    s["slides"][2].update(layout_pattern="quiz", blocks=[
        dict(block_id="q", content=dict(text="哪组先变色")),
        dict(block_id="a", content=dict(text="受光组先变色"))],
        choreography=dict(stage_0_visible=["q"], beats=[beat]))
    assert not check_cross_slide_spoilers(o,s)
    beat["groups"] = ["a"]
    assert [w["spoiler_slide"] for w in check_cross_slide_spoilers(o,s)] == [2]


def test_spec_cli_handles_comments_and_tails_in_answer_group(candidate, capsys):
    import json
    from scripts import validate
    from scripts.project_io import read, atomic

    path = candidate / "03_spec.json"
    data = read(path)
    data["slides"][0]["blocks"][0]["content"]["footer"] = "受光组先变色"
    slide = data["slides"][1]
    slide["choreography"] = dict(stage_0_visible=[], beats=[
        dict(beat=1, groups=["drawing-group"], intent="reveal_answer")])
    atomic(path, data)
    (candidate / "04_slides" / slide["output_svg"]).write_text(
        '<svg><g id="drawing-group"><!--说明--><text>受光<!--注释-->组先变色</text></g></svg>', "utf8")
    capsys.readouterr()
    assert validate.main(["spec",str(path),"--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"]
    assert any(w["code"] == "CROSS_SLIDE_SPOILER_WARNING" and w["matched_phrase"] == "受光组先变色"
               for w in report["warnings"])


@pytest.mark.parametrize("invalid", ["slides", "blocks"])
def test_invalid_container_keeps_cli_schema_diagnostics(tmp_path, capsys, invalid):
    import json
    from scripts import validate
    data = dict(schema_version="1.3", slides=[dict(slide_number=1, blocks=1 if invalid=="blocks" else [])])
    path = tmp_path / "03_spec.json"
    path.write_text(json.dumps(data), "utf8")
    outline = dict(slides=1 if invalid=="slides" else [dict(slide_number=1,section="A")])
    (tmp_path / "02_outline.json").write_text(json.dumps(outline), "utf8")
    assert validate.main(["spec", str(path), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert not payload["ok"] and payload["errors"]


@pytest.mark.parametrize("value", ["98.6℃", "300毫秒", "75 mg", "120公里", "42%"])
def test_spoiler_numeric_assertions_keep_value_and_unit(value):
    o = dict(slides=[dict(slide_number=i, section="A", page_type="content") for i in (1,2)])
    s = deepcopy(o)
    o["slides"][1]["prediction_answers"] = [value]
    footer = dict(footer=value)
    s["slides"][0]["blocks"] = [dict(content=footer)]
    assert check_cross_slide_spoilers(o,s)
    footer["footer"] = "1" + value
    assert not check_cross_slide_spoilers(o,s)
    import re
    footer["footer"] = re.match(r"[0-9.]+", value)[0] + "千克"
    assert not check_cross_slide_spoilers(o,s)


def test_missing_shared_proof_is_never_recorded_as_mapped(tmp_path):
    outline, spec, native = sample(tmp_path)
    result = audit_claims(tmp_path, outline, spec, [1], native)
    assert result["errors"]
    assert [row["status"] for row in result["landings"]] == ["missing", "planned"]


@pytest.mark.parametrize("answer", ["用时300毫秒左右", "答案为300毫秒", "300毫秒后完成"])
def test_numeric_spoiler_phrase_ends_at_the_unit(answer):
    o = dict(slides=[dict(slide_number=i, section="A", page_type="content") for i in (1,2)])
    o["slides"][1]["prediction_answers"] = [answer]
    s = deepcopy(o)
    for footer, expected in [("用时300毫秒", True), ("300毫秒内", True), ("300毫克", False),
                             ("1300毫秒", False), ("-300毫秒", False)]:
        s["slides"][0]["blocks"] = [dict(content=dict(footer=footer))]
        warnings = check_cross_slide_spoilers(o,s)
        assert bool(warnings) == expected
        if expected:
            assert warnings[0]["matched_phrase"] == "300毫秒"


@pytest.mark.parametrize("unit", ["米","秒","克","天","毫秒","平方米","个百分点","km","°C"])
def test_units_match_across_different_following_prose(unit):
    o = dict(slides=[dict(slide_number=i, section="A", page_type="content") for i in (1,2)])
    s = deepcopy(o)
    o["slides"][1]["prediction_answers"] = [f"300{unit}后完成"]
    for tail in ("", "左右"):
        s["slides"][0]["blocks"] = [dict(content=dict(footer=f"约300{unit}{tail}"))]
        warning, = check_cross_slide_spoilers(o,s)
        assert warning["matched_phrase"] == "300"+unit


@pytest.mark.parametrize("answer", ["0.125", "-0.125", "42"])
def test_dimensionless_answer_preserves_number_boundaries_and_units(answer):
    o = dict(slides=[dict(slide_number=i, section="A", page_type="content") for i in (1,2)])
    s = deepcopy(o)
    o["slides"][1]["prediction_answers"] = [answer]
    for value, expected in ((answer,True), (answer+"%",False), (answer+"米",False),
                            (answer+"5",False), ("1"+answer,False)):
        s["slides"][0]["blocks"] = [dict(content=dict(footer="命中率="+value))]
        assert bool(check_cross_slide_spoilers(o,s)) == expected


@pytest.mark.parametrize("answer", ["0.125","42","-3.5"])
def test_dimensionless_spoiler_survives_surrounding_prose(answer):
    o = dict(slides=[dict(slide_number=i, section="A", page_type="content") for i in (1,2)])
    s = deepcopy(o)
    for ending in ("左右","才正确","，符合预期",""):
        for planned, visible in ((answer,"系数为"+answer+ending), (answer+ending,answer)):
            o["slides"][1]["prediction_answers"] = [planned]
            s["slides"][0]["blocks"] = [dict(content=dict(footer=visible))]
            warning, = check_cross_slide_spoilers(o,s)
            assert warning["matched_phrase"] == answer
        for unit in ("%","米","毫秒","kg","人"):
            o["slides"][1]["prediction_answers"] = [answer]
            s["slides"][0]["blocks"] = [dict(content=dict(footer=answer+unit+ending))]
            assert not check_cross_slide_spoilers(o,s)


@pytest.mark.parametrize("version", ["1.1", "1.2", "1.3"])
def test_numeric_plan_observes_the_same_metadata_boundary_as_claims(version):
    from scripts.numeric_evidence import audit_numeric_evidence, check_numeric_plan
    claim = dict(claim_id="K01", source_id="S01", statement="得分", locator="表一",
                 numbers=["12%","17%"], unit="%", time_range="", limitations=[])
    content = dict(text="得分从12%到17%", group=dict(category_tags=["涨幅+5pp"]))
    block = dict(block_id="a", kind="text_card", content=content, evidence=[claim])
    spec = dict(schema_version=version, slides=[dict(slide_number=1, blocks=[block])])
    outline = dict(schema_version=version, slides=[dict(slide_number=1, required_claims=[claim])])
    assert not check_claim_plan(outline,spec)
    assert bool(check_numeric_plan(spec)) == (version != "1.3")
    assert bool(audit_numeric_evidence(None,spec,[],{},None)["errors"]) == (version != "1.3")
    content["text"] += "，涨幅+5pp"
    assert check_numeric_plan(spec)


@pytest.mark.parametrize("answer", ["受光组先变色", "0.125"])
def test_reveal_field_in_prompt_block_does_not_cancel_the_answer(answer):
    o = dict(slides=[dict(slide_number=i, section="A", page_type="content") for i in (1,2,3)])
    s = deepcopy(o)
    prompt = "哪组先变色"
    s["slides"][0]["blocks"] = [dict(content=dict(footer=answer))]
    s["slides"][1]["blocks"] = [dict(content=dict(footer=prompt))]
    s["slides"][2].update(layout_pattern="quiz", blocks=[
        dict(block_id="q",content=dict(text=prompt, reveal=answer)),
        dict(block_id="a",content=dict(text=answer))],
        choreography=dict(stage_0_visible=["q"], beats=[dict(beat=1,groups=["a"],intent="reveal_answer")]))
    assert [w["spoiler_slide"] for w in check_cross_slide_spoilers(o,s)] == [1]
