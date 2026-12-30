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
