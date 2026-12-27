"""Authoring directions come from the current approved page, without exposing sibling content."""
import json

import pytest

from test_build_pptx import write_spec
from test_e2e_workflow import _run_cli
from test_v5_01_build import project
from test_v5_01_gate1 import cli as approval
from test_v5_03_layout_decision import decide
from test_v5_03_typeset import windows_font


def approve_changes(deck, spec):
    path = deck / "02_outline.json"
    outline = json.loads(path.read_bytes())
    outline.update(schema_version=spec["schema_version"], approved_by_user=False)
    outline["slides"][1]["action_title"] = spec["slides"][1]["action_title"]
    path.write_text(json.dumps(outline), encoding="utf-8")
    write_spec(deck, spec)
    token = approval(deck, "show-1")["snapshot"]
    approval(deck, "approve-1", "--snapshot", token, "--reply", "同意")


def test_handoff_has_the_actual_canvas_fonts_and_own_media_but_no_other_page(tmp_path):
    deck, spec = project(tmp_path)
    path = deck / "03_spec.json"
    slot = dict(acquisition_mode="local_asset", aspect_ratio="16:9", prompt="Own visual",
                fallback_mode="vector_only", resolved_asset_path="04_slides/assets/panel.png")
    spec["slides"][1].update(image_slot=slot, layout_pattern="split_media",
                             element_refs=["elements/own.svg"])
    spec["slides"][2].update(element_refs=["elements/other.svg"], image_slot=dict(slot, prompt="other visual"))
    spec["slides"][2]["speaker_notes"] = "another author only"
    path.write_text(json.dumps(spec), encoding="utf-8")
    before = {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()}
    run = _run_cli("layout_decision.py", deck, "--slide", "2", "--handoff", "--json")
    assert run.returncode == 0, run.stdout
    result = json.loads(run.stdout)
    assert result["canvas"] == spec["canvas"]
    assert result["theme"] == spec["theme"]
    assert result["image_slots"] == [dict(slot, slot_id="main")]
    assert result["element_refs"] == ["elements/own.svg"]
    assert "other visual" not in run.stdout and "elements/other.svg" not in run.stdout
    assert "another author only" not in run.stdout and "slide_03.svg" not in run.stdout
    assert "slides" not in result and "candidates" not in result
    assert {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("fault,code,private", [
    ("content", "Gate 1", "保留第 3 项限制"),
    ("schema", "SCHEMA_enum", "another-author-kind"),
])
def test_failed_handoff_reports_the_original_page_without_leaking_its_text(tmp_path, fault, code, private):
    deck, spec = project(tmp_path)
    block = spec["slides"][2]["blocks"][0]
    if fault == "content":
        block["content"]["text"] = "原文被替换"
    else:
        block["kind"] = private
    write_spec(deck, spec)
    error = decide(deck, "--handoff", ok=False)["error"]
    assert code in error and "slide 3" in error and private not in error
    full = decide(deck, "--manual", "wide", "--reason", "需要宽列", ok=False)["error"]
    assert private in full


@windows_font
@pytest.mark.parametrize("width,height,size,usable", [(1280, 720, 36, 1136), (1920, 1080, 54, 1704)])
def test_narrow_glyphs_fit_one_line_in_the_primary_heading_face(tmp_path, width, height, size, usable):
    deck, spec = project(tmp_path)
    spec["theme"]["fonts"]["heading"] = "Microsoft YaHei, Segoe UI, Arial"
    spec["canvas"].update(width_px=width, height_px=height)
    spec["slides"][1]["action_title"] = "i" * 40
    approve_changes(deck, spec)
    result = decide(deck, "--handoff")
    hint = result["title_suggestion"]
    assert hint["status"] == "suggested"
    assert hint["typography"]["family"] == "Microsoft YaHei"
    assert hint["typography"]["weight"] == 700 and hint["typography"]["size_px"] == size
    assert hint["usable_width_px"] == usable
    line, = hint["lines"]
    assert line["text"] == result["action_title"]
    assert 0 < line["width_px"] < usable


@pytest.mark.parametrize("heading", ["MissingHeadingForTrial, Microsoft YaHei", ""])
def test_missing_primary_heading_returns_control_to_author_without_substituting(tmp_path, heading):
    deck, spec = project(tmp_path)
    spec["theme"]["fonts"]["heading"] = heading
    write_spec(deck, spec)
    hint = decide(deck, "--handoff")["title_suggestion"]
    assert hint["status"] == "manual" and hint["code"] == "MISSING_FONT"
    assert hint["reason"] and "lines" not in hint


def test_template_handoff_keeps_multiple_slots_without_guessing_a_title_region(tmp_path):
    deck, spec = project(tmp_path)
    spec["schema_version"] = "1.2"
    slots = [dict(slot_id=name, acquisition_mode="local_asset", aspect_ratio="4:3",
                  fallback_mode="vector_only") for name in ("before", "after")]
    spec["slides"][1].update(template_layout_ref="layouts/two-up.svg", image_slots=slots)
    approve_changes(deck, spec)
    result = decide(deck, "--handoff")
    assert result["image_slots"] == slots
    assert result["template_layout_ref"] == "layouts/two-up.svg"
    hint = result["title_suggestion"]
    assert hint["status"] == "manual" and hint["code"] == "TEMPLATE_GEOMETRY"
    assert hint["reason"] and "lines" not in hint and "usable_width_px" not in hint


@windows_font
def test_two_line_title_balances_the_measured_rows_without_moving_the_comma(tmp_path):
    deck, spec = project(tmp_path)
    rows = ["季度新增订单已经超过上年同期水平，", "交付周期缩短仍需各仓完成系统升级"]
    spec["slides"][1]["action_title"] = "".join(rows)
    approve_changes(deck, spec)
    result = decide(deck, "--handoff")
    hint = result["title_suggestion"]
    assert [line["text"] for line in hint["lines"]] == rows
    first, second = (line["width_px"] for line in hint["lines"])
    assert max(first, second) <= hint["usable_width_px"]
    assert abs(first - second) <= hint["typography"]["size_px"]
    assert result["action_title"] == "".join(rows)


@windows_font
@pytest.mark.parametrize("title,protected", [
    ("全年重点客户的合同续签率提高了12.5 个百分点，新方案仍需两周才能完成部署", "12.5 个百分点，"),
    ("上季度各城市的门店销售额合计增加了1,250.6 万元，新增收入集中在两个沿海地区", "1,250.6 万元，"),
    ("新采购的仓储设备已经全面投入使用（试运行期间仍须保留全部人工巡检记录）", "（试"),
    ("试点连锁门店平均交付时间从最初的18 个月大幅缩短，供应商仍需完成首轮验收", "18 个月"),
    *(("上季度合同续签产生的新收入合计超过" + token + "新增业务主要集中在南方的多个沿海城市", token)
      for token in ("12,500", "2030Q1", "5G-A")),
], ids=["percentage-points", "currency", "open-parenthesis", "months", "grouped-number", "quarter", "hyphen"])
def test_nearest_midpoint_cannot_separate_a_number_from_its_unit_or_detach_punctuation(
        tmp_path, title, protected):
    deck, spec = project(tmp_path)
    spec["slides"][1]["action_title"] = title
    approve_changes(deck, spec)
    lines = [r["text"] for r in decide(deck, "--handoff")["title_suggestion"]["lines"]]
    assert len(lines) == 2 and "".join(lines) == title
    assert any(protected in line for line in lines)


@windows_font
@pytest.mark.parametrize("title,code", [
    ("W" * 40, "TITLE_REFLOW"),
    ("原题有换行\n必须原样保留", "EXPLICIT_BREAK"),
    ("核对缺失字形\U0010ffff", "MISSING_GLYPH"),
], ids=["oversize-word", "author-break", "glyph"])
def test_manual_title_review_preserves_the_approved_text_and_selection(tmp_path, title, code):
    deck, spec = project(tmp_path)
    page = spec["slides"][1]
    page["action_title"] = title
    approve_changes(deck, spec)
    result = decide(deck, "--handoff")
    assert result["action_title"] == title
    assert result["layout_decision"] == page["layout_decision"]
    hint = result["title_suggestion"]
    assert hint["status"] == "manual" and hint["code"] == code
    assert hint["reason"] and "lines" not in hint
