"""T07/T08. Compare source-backed quantities with real SVG and native slide output."""
from copy import deepcopy
import json

import pytest

from test_v5_02_claim_evidence import plan


REPORTED = "通报 10.8%"
RECOUNT = "336 ÷ 3,016 ≈ 11.1%"
UNRESOLVED = "计数与比例不符，原始口径待核"


def _ratio():
    _, source = plan()
    page = source["slides"][0]
    page["slide_number"] = 7
    page["output_svg"] = "slide_07.svg"
    block, = page["blocks"]
    block.update(kind="text_card", content={"text": "首周 " + "，".join((REPORTED, RECOUNT, UNRESOLVED))})
    return {"slides": [page]}


def _errors(spec):
    from scripts.numeric_evidence import check_numeric_plan
    return check_numeric_plan(spec)


@pytest.mark.parametrize("fault", ["reported_only", "recount_only", "no_status", "no_warning",
                                    "wrong_precision", "wrong_recount", "blame", "false_clear"])
def test_unresolved_counts_need_all_three_visible_terms_on_original_page(fault):
    spec = _ratio()
    page = spec["slides"][0]
    block = page["blocks"][0]
    original = page["speaker_notes"] = block["content"]["text"]
    block["content"]["text"] = {
        "reported_only": REPORTED,
        "recount_only": RECOUNT + UNRESOLVED,
        "no_status": REPORTED + RECOUNT,
        "no_warning": REPORTED + RECOUNT + "原始口径待核",
        "wrong_precision": original.replace("11.1%", "11.10%"),
        "wrong_recount": original.replace("11.1%", "10.8%"),
        "blame": original + "。显然是分母错误。",
        "false_clear": original,
    }[fault]
    if fault == "false_clear":
        block["evidence"][0]["conflict_status"] = "consistent"
    errors = _errors(spec)
    assert any("slide 7" in e and "rate" in e and "K01" in e for e in errors), errors


def test_declared_precision_uses_decimal_half_up_and_never_silently_repairs_values():
    spec = _ratio()
    assert not _errors(spec)
    block = spec["slides"][0]["blocks"][0]
    block["evidence"][0].update(numerator=1, denominator=32, reported_value=3.12, precision=2,
                                 computed_value=3.13, numbers=["1", "32", "3.12%"],
                                 statement="通报 3.12%", locator="1 / 32，通报 3.12%")
    block["content"]["text"] = f"首周 通报 3.12% 对照 1 ÷ 32 ≈ 3.13%，{UNRESOLVED}"
    assert not _errors(spec)
    block["evidence"][0]["computed_value"] = 3.12
    old = deepcopy(spec)
    assert any("computed_value" in e for e in _errors(spec))
    assert spec == old


def _comparison(kind, label):
    spec = _ratio()
    block = spec["slides"][0]["blocks"][0]
    statement = "从 53.5% 升至 63.8%"
    block["content"] = {"text": statement + "，" + label}
    block["evidence"] = [dict(claim_id="K03", source_id="S01", locator=statement,
                              statement=statement, unit="%", numbers=["53.5%", "63.8%"],
                              time_range="", limitations=[], comparison=kind, precision=1)]
    return spec


@pytest.mark.parametrize(("kind", "good", "bad"), [
    ("percentage_points", "+10.3 pp", "+10.3%"),
    ("relative_change", "+19.3%", "+10.3 pp"),
])
def test_percentage_points_and_relative_change_have_different_denominators(kind, good, bad):
    assert not _errors(_comparison(kind, good))
    for label in (bad, "+10.30 pp", "-10.3 pp", "增长", "+19.25%", good + "，+10.3%"):
        assert any("K03" in e for e in _errors(_comparison(kind, label))), label
    broken = _comparison(kind, good)
    broken["slides"][0]["blocks"][0]["content"]["text"] = good
    assert _errors(broken)


def _qualitative(kind="qualitative"):
    spec = _ratio()
    block = spec["slides"][0]["blocks"][0]
    block["kind"] = "table"
    block["content"] = {"columns": ["研究对象", "对照", "结论", "限制"],
                        "rows": [["流程甲", "流程乙", "显著退化", "未披露幅度"]]}
    block["evidence"] = [dict(claim_id="K04", source_id="S01", statement="显著退化",
                              locator="流程甲较流程乙显著退化，未披露幅度", numbers=[], unit="",
                              time_range="", limitations=["未披露幅度"], comparison=kind)]
    return spec


@pytest.mark.parametrize("kind", ["qualitative", "incomparable"])
def test_no_comparable_measurement_requires_four_columns_and_forbids_invented_bars(kind):
    spec = _qualitative(kind)
    assert not _errors(spec)
    block = spec["slides"][0]["blocks"][0]
    block["content"]["rows"][0][2] += " -12%"
    assert _errors(spec)
    block["content"]["rows"][0][2] = "显著退化"
    block["content"]["columns"].pop()
    assert _errors(spec)
    block["kind"] = "svg_chart"
    block["content"]["columns"].append("限制")
    assert _errors(spec)
    if kind == "qualitative":
        del block["evidence"][0]["comparison"]
        assert _errors(spec)


@pytest.mark.parametrize(("key", "value"), [("unit", "人"), ("magnitude", "万人"), ("task", "另一任务")])
def test_axis_cannot_mix_units_scales_or_unrelated_tasks(key, value):
    spec = _ratio()
    block = spec["slides"][0]["blocks"][0]
    block["kind"] = "svg_chart"
    first = {"claim_id": "K05", "source_id": "S01", "statement": "本轮人数",
             "unit": "万人", "magnitude": "亿人", "task": "注册", "axis_id": "left"}
    block["evidence"] = [first, {**first, "claim_id": "K06", key: value}]
    assert any("left" in e and "K06" in e for e in _errors(spec))
    block["evidence"][1]["axis_id"] = "right"
    assert not _errors(spec)


def _artifact(tmp_path, *, equation=RECOUNT, marks="", texts=None):
    from scripts.native_text import audit_native_text
    from scripts.ppt_master_runtime import convert_svgs_to_native_pptx

    folder = tmp_path / "04_slides"
    folder.mkdir()
    svg = folder / "slide_07.svg"
    if texts is None:
        texts = [(72, 130, "首周数据"), (72, 285, REPORTED), (540, 285, equation), (72, 480, UNRESOLVED)]
    body = "".join(f'<text id="term{i}" x="{x}" y="{y}" font-size="34">{label}</text>'
                   for i, (x, y, label) in enumerate(texts))
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">'
        '<rect width="1280" height="720" fill="#FAF8F1"/>'
        '<g data-block-id="rate" font-family="Microsoft YaHei" fill="#152F40">'
        + body + marks + '</g></svg>', encoding="utf-8")
    package = convert_svgs_to_native_pptx([svg], tmp_path / "fixture.pptx")
    return svg, package, audit_native_text(package, [(7, svg)])


def _audit(tmp_path, spec, package, native):
    from scripts.numeric_evidence import audit_numeric_evidence
    return audit_numeric_evidence(tmp_path, spec, [7], native, package)


def test_real_package_and_host_png_keep_the_original_page_and_open_visual_check(tmp_path):
    from PIL import Image
    from scripts.render_qa import render_qa

    svg, package, native = _artifact(tmp_path)
    result = _audit(tmp_path, _ratio(), package, native)
    assert not result["errors"]
    check, = result["checks"]
    assert (check["slide_number"], check["claim_id"], check["computed_value"]) == (7, "K01", "11.1")
    assert result["manual_review"][0]["block_id"] == "rate"
    # The isolated package is diagnostic. It cannot earn a production sign-off.
    report = render_qa(package, out_dir=tmp_path / "render", renderer="auto", width=1280, height=720)
    assert report["pages"][0]["non_blank"] and report["status"] == "pending_visual_review"
    with Image.open(tmp_path / "render" / report["pages"][0]["png_path"]) as page:
        for box in [(68, 240, 460, 305), (530, 240, 1170, 305), (68, 430, 1150, 495)]:
            dark, light = page.convert("L").crop(box).getextrema()
            assert light - dark > 80


@pytest.mark.parametrize("fault", ["svg_only", "native_only", "svg_bar", "native_bar"])
def test_the_plan_or_notes_cannot_conceal_wrong_graphics_or_numbers(tmp_path, fault):
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Pt

    svg, package, native = _artifact(tmp_path)
    if fault.startswith("svg"):
        original = svg.read_text(encoding="utf-8")
        if fault == "svg_only":
            original = original.replace(RECOUNT, "见备注")
        else:
            original = original.replace("</svg>", '<rect x="70" y="330" width="108" height="14" '
                                        'fill="#CC2020"/></svg>')
        svg.write_text(original, encoding="utf-8")
    else:
        prs = Presentation(str(package))
        slide = prs.slides[0]
        if fault == "native_only":
            for sp in slide.shapes:
                shapes = getattr(sp, "shapes", [sp])
                for child in shapes:
                    if child.has_text_frame and RECOUNT in child.text:
                        child.text = "见备注"
            slide.notes_slide.notes_text_frame.text = RECOUNT
        else:
            bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Pt(45), Pt(240), Pt(108), Pt(14))
            bar.fill.solid()
            bar.fill.fore_color.rgb = RGBColor.from_string("CC2020")
        prs.save(package)
    errors = _audit(tmp_path, _ratio(), package, native)["errors"]
    assert any(("SVG" if fault.startswith("svg") else "native") in err and
               "slide 7" in err and "K01" in err for err in errors), errors


@pytest.mark.parametrize("width", (108, 111))
def test_changing_a_proportional_bar_color_cannot_make_uncertain_counts_exact(tmp_path, width):
    marks = ('<rect x="70" y="330" width="1000" height="14" fill="#DDDDDD"/>'
             f'<rect x="70" y="330" width="{width}" height="14" fill="#004488"/>')
    _, package, native = _artifact(tmp_path, marks=marks)
    errors = _audit(tmp_path, _ratio(), package, native)["errors"]
    assert any("SVG" in e and "bar" in e for e in errors)
    assert any("native" in e and "bar" in e for e in errors)


def test_conflict_cannot_be_deliberately_assigned_a_quantitative_chart():
    spec = _ratio()
    spec["slides"][0]["blocks"][0]["kind"] = "svg_chart"
    assert any("chart" in e for e in _errors(spec))


def test_qualitative_effect_may_not_become_a_negative_bar_on_either_layer(tmp_path):
    spec = _qualitative()
    texts = [(70 + 250 * i, y, word) for y, line in [
        (140, ["研究对象", "对照", "结论", "限制"]),
        (240, ["流程甲", "流程乙", "显著退化", "未披露幅度"])]
             for i, word in enumerate(line)]
    marks = '<rect id="negative-bar" x="10" y="345" width="153" height="10" fill="#004488"/>'
    _, package, native = _artifact(tmp_path, texts=texts, marks=marks)
    errors = _audit(tmp_path, spec, package, native)["errors"]
    assert any("SVG" in e and "K04" in e for e in errors)
    assert any("native" in e and "K04" in e for e in errors)


def test_spec_cli_reports_original_slide_and_claim_even_without_an_outline(tmp_path):
    from test_build_pptx import make_spec, write_spec
    from test_e2e_workflow import _run_cli

    design = make_spec(7)
    design["slides"][6]["blocks"] = _comparison("percentage_points", "+10.3%")["slides"][0]["blocks"]
    write_spec(tmp_path, design)
    result = _run_cli("validate.py", "spec", tmp_path / "03_spec.json", "--json")
    assert result.returncode == 1 and not result.stderr
    errors = json.loads(result.stdout)["errors"]
    assert any(e["code"] == "NUMERIC_EVIDENCE" and "slide 7" in e["message"]
               and "K03" in e["message"] for e in errors), errors


def test_matching_ratio_still_requires_the_exact_visible_percentage_and_unit():
    spec = _ratio()
    block = spec["slides"][0]["blocks"][0]
    block["evidence"][0].update(numerator=1, denominator=8, reported_value=12.5, precision=1,
                                 conflict_status="consistent", numbers=["1", "8", "12.5%"],
                                 statement="通报 12.5%", locator="1 / 8，通报 12.5%")
    block["content"]["text"] = "首周通报 12.5%"
    assert not _errors(spec)
    for alternative in ("首周通报 12.5 人", "首周通报 112.5%", "首周通报 12.50%"):
        block["content"]["text"] = alternative
        assert _errors(spec)


def test_uncertainty_about_the_denominator_is_not_an_accusation():
    spec = _ratio()
    spec["slides"][0]["blocks"][0]["content"]["text"] += "，尚不能认定分母有误。"
    assert not _errors(spec)


def test_reversing_the_two_rates_cannot_keep_a_positive_delta():
    spec = _comparison("percentage_points", "+10.3 pp")
    spec["slides"][0]["blocks"][0]["content"]["text"] = "63.8% → 53.5%, +10.3 pp"
    assert any("endpoints" in e for e in _errors(spec))


def test_unmeasured_incomparable_tasks_cannot_gain_a_negative_percentage():
    spec = _qualitative("incomparable")
    block = spec["slides"][0]["blocks"][0]
    block["evidence"][0]["statement"] = "not comparable"
    block["content"]["rows"][0][2] = "not comparable -12%"
    assert any("unsupported quantitative" in e for e in _errors(spec))


def test_full_width_red_decorative_rule_is_not_a_proportional_chart(tmp_path):
    marks = '<rect x="0" y="10" width="1280" height="5" fill="#CC2020"/>'
    _, package, native = _artifact(tmp_path, marks=marks)
    assert not _audit(tmp_path, _ratio(), package, native)["errors"]
