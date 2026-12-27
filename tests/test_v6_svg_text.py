"""Issue #64. Exercise the public SVG gate and the real native converter."""
import json

import pytest

from scripts import validate
from scripts.native_text import audit_native_text
from scripts.ppt_master_runtime import convert_svgs_to_native_pptx


def slide(tmp_path, markup, attrs=""):
    path = tmp_path / "slide_24.svg"
    path.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" {attrs}>'
        f'{markup}</svg>', encoding="utf-8")
    return path


@pytest.mark.parametrize("wrapper,attrs", [
    ('<text id="claim" text-anchor="Calibri">正文</text>', ""),
    ('<text id="claim" style="text-anchor:Calibri">正文</text>', ""),
    ('<g text-anchor="Calibri"><text id="claim">正文</text></g>', ""),
    ('<g style="font-family:Arial; text-anchor: Calibri"><text id="claim">正文</text></g>', ""),
    ('<text id="claim">正文</text>', 'text-anchor="Calibri"'),
    ('<style>.wrong { text-anchor: Calibri }</style><g class="wrong"><text id="claim">正文</text></g>', ""),
    ('<style>#claim {text-anchor:Calibri}</style><text id="claim">正文</text>', ""),
    ('<text id="claim">正<tspan style="text-anchor:Calibri">文</tspan></text>', ""),
])
def test_reject_invalid_anchor_before_export(tmp_path, capsys, wrapper, attrs):
    path = slide(tmp_path, wrapper, attrs)
    before = path.read_bytes()
    assert validate.main(["svg", str(path), "--json"]) == 1
    error, = json.loads(capsys.readouterr().out)["errors"]
    assert (error["slide_number"], error["code"]) == (24, "TEXT_ANCHOR")
    assert "/text" in error["path"]
    assert "claim" in error["message"] and "Calibri" in error["message"]
    assert path.read_bytes() == before


@pytest.mark.parametrize("position", ['x="125"', 'y="160"', 'dy="10"'])
def test_reject_nested_repositioning_not_legal_breaks(tmp_path, position):
    path = slide(tmp_path, f"""
        <text id="warning" x="120" y="80" font-size="18">
          <tspan>第一句<tspan {position}>后一段</tspan></tspan>
        </text>""")
    issue, = validate.validate_svg(path)
    assert (issue.code, issue.slide_number) == ("TEXT_SEGMENT", 24)
    assert "warning" in issue.message and position.split("=")[0] in issue.message
    assert issue.path.endswith("text/tspan/tspan")


def test_compare_content_across_text_objects_only_when_spec_proves_split(tmp_path):
    path = slide(tmp_path, """
        <g data-block-id="dose" font-size="18">
          <text id="a" x="250" y="100">升温后</text>
          <text id="b" x="250" y="126">保持恒温</text>
        </g>""")
    spec = dict(canvas=dict(width_px=1280, height_px=720), slides=[dict(
        slide_number=24, blocks=[dict(block_id="dose", kind="text_card",
                                      content=dict(body="升温后保持恒温"))])])
    assert validate.validate_svg(path) == []
    issue, = validate.validate_svg(path, spec=spec)
    assert issue.code == "TEXT_SEGMENT" and "dose" in issue.message
    assert "a" in issue.message and "b" in issue.message
    spec["slides"][0]["blocks"][0]["content"] = dict(lines=["升温后", "保持恒温"])
    assert validate.validate_svg(path, spec=spec) == []


def test_readability_is_a_hint_and_citation_retains_its_own_floor(tmp_path):
    path = slide(tmp_path, """
        <g data-text-role="body" font-size="16">
          <text id="limit" x="100" y="80">条件<tspan font-size="14">仍然有效</tspan></text>
          <text id="ref" x="100" y="120" data-text-role="source" font-size="12">[S01]</text>
        </g>""")
    assert validate.validate_svg(path) == []
    hint, = validate.collect_svg_static_warnings(path)
    assert hint["code"] == "FM-01" and hint["slide_number"] == 24
    assert "limit" in hint["message"] and "12 pt" in hint["message"]
    assert hint["path"].endswith("/tspan")


def test_editable_lines_chemistry_unit_and_leader_survive_export(tmp_path):
    path = slide(tmp_path, """
      <line x1="200" y1="295" x2="280" y2="295" stroke="#000000"/>
      <g text-anchor="start" font-size="20" data-text-role="body">
        <text id="body" x="100" y="80">第一行<tspan x="100" dy="30">第二行</tspan></text>
        <text id="formula" x="400" y="180" style="text-anchor:middle">H<tspan baseline-shift="sub">2</tspan>O</text>
        <text id="amount" x="320" y="300" text-anchor="end">40<tspan font-weight="bold">mL</tspan></text>
      </g>""")
    assert validate.validate_svg(path) == []
    pptx = convert_svgs_to_native_pptx([path], tmp_path / "native.pptx")
    audit = audit_native_text(pptx, [(24, path)])
    assert audit["errors"] == audit["manual_review"] == []
    assert "".join(r["text"] for r in audit["runs"]) == "第一行第二行H2O40mL"
    assert len({r["shape_id"] for r in audit["runs"]}) >= 3


def test_unrelated_css_and_frozen_template_readback(tmp_path):
    path = slide(tmp_path, """
        <style>.leader { text-anchor: Calibri }</style>
        <line class="leader" x1="30" y1="80" x2="60" y2="80" stroke="#080808"/>
        <text id="caption" x="100" y="80">说明</text>""")
    assert validate.validate_svg(path) == []
    archived = slide(tmp_path, '<text id="claim" text-anchor="end" font-size="10">旧证据</text>')
    before = archived.read_bytes()
    assert validate.validate_svg(archived, allow_small_fonts=True) == []
    assert archived.read_bytes() == before
