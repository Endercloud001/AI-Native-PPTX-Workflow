"""#87 Native package truth and external V6.9 replay."""
import json
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from pptx import Presentation

from scripts import build_pptx, motion_audit, validate
from scripts.template_skeleton import generate
from test_v6_skeleton import selected_toc, plain_page, outline, spec, upstream
from v7_replay import replay


def build(root, names, *, prefix="", **fields):
    generate(root, 2)
    plain_page(root, 1)
    spec = json.loads((root / "03_spec.json").read_bytes())
    spec["slides"][0].update(fields)
    (root / "03_spec.json").write_text(json.dumps(spec), encoding="utf8")
    folder = root / "04_slides"
    path = folder / spec["slides"][0]["output_svg"]
    art = "".join(f'<g id="{name}"><text x="120" y="{185+i*55}" font-size="26" '
                  f'fill="#112233">{name}</text></g>' for i, name in enumerate(names))
    path.write_text(path.read_text(encoding="utf8").replace("</svg>", prefix + art + "</svg>"), encoding="utf8")
    result = build_pptx.build_deck(root, backup=False, pilot=True)
    with ZipFile(result["pptx_path"]) as package:
        xml = ET.fromstring(package.read("ppt/slides/slide1.xml"))
    return xml, result["motion_audit"]


def events(xml):
    names = {x.get("id"): x.get("name") for x in xml.findall(".//{*}cNvPr")}
    return [(names[x.find(".//{*}spTgt").get("spid")], x.get("presetClass"), x.get("nodeType"))
            for x in xml.findall(".//{*}cTn[@presetClass]")]


def test_native_effect_sequence(selected_toc):
    xml, _ = build(selected_toc, ["second", "first"], group_animations={
        "first": {"effects": [
            dict(effect="entrance_wipe", order=1, trigger="on-click", effect_options={"direction": "up"}),
            dict(effect="emphasis_spin", order=3, trigger="on-click", effect_options={"amount": 90}),
            dict(effect="exit_fade", order=4, trigger="on-click")]},
        "second": dict(effect="entrance_fade", order=2, trigger="on-click",
                       after_effect={"type": "dim", "color": "#94A3B8"})})
    assert events(xml) == [("first", "entr", "clickEffect"), ("second", "entr", "clickEffect"),
                           ("first", "emph", "clickEffect"), ("first", "exit", "clickEffect")]
    assert xml.find(".//{*}animEffect[@filter='wipe(up)']") is not None
    assert xml.find(".//{*}animRot[@by='5400000']") is not None
    assert xml.find(".//{*}srgbClr[@val='94A3B8']") is not None


def test_clicks_override_dom_and_swap_on_one_click(selected_toc):
    xml, report = build(selected_toc, ["new", "label", "old", "prompt"], choreography={
        "stage_0_visible": ["prompt"],
        "beats": [{"beat": 1, "groups": ["old", "label"], "intent": "show_question"},
                  {"beat": 2, "swap_in_place": {"out": "old", "in": "new"}}]})
    assert events(xml) == [("old", "entr", "clickEffect"), ("label", "entr", "withEffect"),
                           ("old", "exit", "clickEffect"), ("new", "entr", "withEffect")]
    assert report["pages"][0]["clicks"] == 2


def test_native_replay(tmp_path):
    with replay(tmp_path) as rounds:
        if "CI" in rounds:
            pytest.skip("Set PPT_V7_REPLAY for the read-only V6.9 corpus")
        def hits(label):
            deck = rounds[label]
            slides = Presentation(deck / "06_output/deck.pptx").slides
            report = motion_audit.native_summary(
                json.loads((deck / "03_spec.json").read_bytes()),
                json.loads((deck / "02_outline.json").read_bytes()), range(1, len(slides)+1),
                (motion_audit.native_motion(s.element) for s in slides))
            result = {}
            for item in report["warnings"]:
                result.setdefault(item["code"], []).extend(item["pages"])
            return result

        first, revised = hits("T1"), hits("T2")
        print(first, revised)
        assert first.get("ASYMMETRIC_CLICK0_PEER_WARNING") == [3, 4, 7, 9, 11, 12, 13]
        assert first.get("GRAPHIC_CAPTION_SPLIT_WARNING") == [5, 17]
        assert first.get("BULK_QUIZ_REVEAL_ERROR") == [14]
        assert revised.get("BLANK_QUIZ_STAGE0_WARNING") == [14]
        assert revised.get("MICRO_CLICK_FRAGMENTATION_WARNING") == [7, 9]


def test_four_prompts_then_one_answer_per_click(selected_toc):
    prompts = ["question1", "question2", "question3", "question4"]
    answers = ["answer1", "answer2", "answer3", "answer4"]
    plan = dict(stage_0_visible=prompts,
                beats=[dict(beat=i, groups=[a], intent="reveal_answer")
                       for i, a in enumerate(answers, 1)])
    xml, report = build(selected_toc, prompts + answers[::-1], choreography=plan)
    assert events(xml) == [(a, "entr", "clickEffect") for a in answers]
    assert report["errors"] == report["warnings"] == []
    slide = Presentation(selected_toc / "06_output/pilot.pptx").slides[0]
    result = motion_audit.native_summary(
        {"slides": [{"slide_number": 23, "choreography": plan}]},
        {"slides": [{"slide_number": 23, "prediction_answers": answers}]},
        [23], [motion_audit.native_motion(slide.element)])
    assert result["errors"] == result["warnings"] == []


def test_policy_blocks_static_peer_before_publication(selected_toc):
    with pytest.raises(build_pptx.BuildError, match="ASYMMETRIC_CLICK0_PEER_WARNING"):
        build(selected_toc, ["unit1", "unit2"], choreography={
            "stage_0_visible": ["unit1"], "policy": "all_units_on_click",
            "beats": [{"beat": 1, "groups": ["unit2"]}]})
    assert not (selected_toc / "06_output/pilot.pptx").exists()


@pytest.mark.parametrize("beat", [
    {"beat": 2, "groups": ["later"]},
    {"beat": 1, "groups": ["visible"]},
    {"beat": 1, "swap_in_place": {"out": "missing", "in": "later"}},
])
def test_invalid_beats_rejected_by_spec(tmp_path, beat):
    data = json.loads((Path(__file__).parent / "fixtures/v7/spec.json").read_bytes())
    data["slides"][0]["choreography"] = dict(stage_0_visible=["visible"], beats=[beat])
    path = tmp_path / "03_spec.json"
    path.write_text(json.dumps(data), encoding="utf8")
    assert "CHOREOGRAPHY" in {e.code for e in validate.validate_spec(path)}


def test_missing_native_beat_fails_closed():
    result = motion_audit.native_summary(
        {"slides": [{"slide_number": 31, "choreography": {
            "stage_0_visible": ["title"], "beats": [{"beat": 1, "groups": ["subject"]}]}}]},
        {}, [31], [{"transition": "none", "automatic_entrances": 0, "direction": None}])
    assert [e["code"] for e in result["errors"]] == ["CHOREOGRAPHY_MISMATCH"]


def test_bulk_answers_fail_before_publication(selected_toc):
    with pytest.raises(build_pptx.BuildError, match="BULK_QUIZ_REVEAL_ERROR"):
        build(selected_toc, ["q1", "q2", "a1", "a2"], choreography={
            "stage_0_visible": ["q1", "q2"],
            "beats": [{"beat": 1, "groups": ["a1", "a2"], "intent": "reveal_answer"}]})
    assert not (selected_toc / "06_output/pilot.pptx").exists()


def test_planned_counts_exclude_emphasis_and_exit():
    slide = {"slide_number": 8, "group_animations": {
        "alpha": {"effects": [{"effect": "entrance_fade"}, {"effect": "emphasis_spin"},
                              {"effect": "exit_fade"}]},
        "beta": {"effect": "exit_fade"}, "gamma": {"effect": "emphasis_spin"}}}
    summary = motion_audit.native_summary({"slides": [slide]}, {}, [8], [
        {"transition": "none", "automatic_entrances": 1, "direction": None}])
    assert summary["pages"][0]["planned_automatic_entrances"] == 1


def test_synthetic_caption_and_isolated_click(selected_toc):
    _, report = build(selected_toc, ["caption"],
                      prefix='<circle cx="170" cy="110" r="46" fill="#ADBBCC"/>',
                      group_animations={"caption": {"effect": "entrance_fade", "trigger": "on-click"}})
    assert {i["code"] for i in report["warnings"]} == {
        "GRAPHIC_CAPTION_SPLIT_WARNING", "MICRO_CLICK_FRAGMENTATION_WARNING"}


def test_synthetic_quiz_without_prompt(selected_toc):
    build(selected_toc, ["question", "yes", "no"], group_animations={
        "question": dict(effect="entrance_fade", trigger="on-click"),
        "yes": dict(effect="entrance_fade", trigger="with-previous"),
        "no": dict(effect="entrance_fade", trigger="with-previous")})
    slide = Presentation(selected_toc / "06_output/pilot.pptx").slides[0]
    report = motion_audit.native_summary(
        {"slides": [{"slide_number": 41}]},
        {"slides": [{"slide_number": 41, "prediction_answers": ["yes", "no"]}]},
        [41], [motion_audit.native_motion(slide.element)])
    assert {i["code"] for i in report["warnings"]} == {
        "BULK_QUIZ_REVEAL_ERROR", "BLANK_QUIZ_STAGE0_WARNING"}
