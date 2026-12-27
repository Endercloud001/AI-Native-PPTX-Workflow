"""T09. Inspect real DrawingML from synthetic slides through the diagnostic CLI."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from pptx import Presentation
from pptx.util import Pt

from scripts.ppt_master_runtime import convert_svgs_to_native_pptx
from test_build_pptx import make_deck, write_svg


ROOT = Path(__file__).resolve().parents[1]


def _pilot(tmp_path: Path, markup: str, width: int = 1280):
    height = width * 9 // 16
    deck, _ = make_deck(
        tmp_path, slide_count=7, create_slides=[], pilot_slides=[7],
        canvas={"width_px": width, "height_px": height, "aspect_ratio": "16:9"},
    )
    svg = write_svg(
        deck, 7,
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">{markup}</svg>',
    )
    pptx = convert_svgs_to_native_pptx([svg], deck / "06_output" / "pilot.pptx")
    return deck, svg, pptx


def _audit(deck, *options, exit_code=0):
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "scripts/native_text.py", str(deck),
         *(options or ["--pilot"]), "--json"],
        cwd=ROOT, capture_output=True, encoding="utf-8",
    )
    assert result.returncode == exit_code, (result.stdout, result.stderr)
    assert result.stdout and "Traceback" not in result.stderr, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize("width, expected_1920", [(1280, [18, 24, 36]), (1920, [12, 16, 24])])
def test_actual_point_sizes_and_same_width_projection(tmp_path, width, expected_1920):
    deck, _, _ = _pilot(tmp_path, """
        <g data-block-id="evidence">
          <text x="80" y="80" data-text-role="source" font-size="12">[S01]</text>
          <text x="80" y="160" font-size="16">未标正文</text>
          <text x="80" y="240" id="headline" data-text-role="title"
                font-size="24" font-weight="700">决策条件</text>
        </g>""", width)
    report = _audit(deck)
    assert report["errors"] == report["manual_review"] == []
    runs = report["runs"]
    assert [(r["role"], r["font_pt"], r["bold"]) for r in runs] == [
        ("source", 9, False), ("body", 12, False), ("title", 18, True)
    ]
    assert [(r["slide_number"], r["block_id"]) for r in runs] == [(7, "evidence")] * 3
    assert runs[-1]["shape_name"] == "headline"
    assert len({r["shape_id"] for r in runs}) == 3
    assert [r["projected_px_at_1920"] for r in runs] == pytest.approx(expected_1920)


def test_only_pure_sources_and_page_numbers_get_a_nine_point_floor(tmp_path):
    deck, _, _ = _pilot(tmp_path, """
        <g font-size="12">
          <text x="80" y="80" data-block-id="limit" data-text-role="required_qualifier">仍须人工授权</text>
          <text x="80" y="120" data-block-id="scale" data-text-role="axis_label">50%</text>
          <text x="80" y="160" data-block-id="default">未标注</text>
          <text x="80" y="200" data-block-id="claim" data-text-role="body">本轮结论</text>
          <text x="80" y="240" data-block-id="note" data-text-role="footnote">含关键脚注</text>
          <text x="80" y="280" data-block-id="src" data-text-role="source">[S01]</text>
          <text x="80" y="320" data-block-id="num" data-text-role="page_number">7</text>
          <text x="80" y="360" data-block-id="main" data-text-role="title" font-size="23">标题</text>
        </g>""")
    report = _audit(deck, exit_code=1)
    assert [r["min_pt"] for r in report["runs"]] == [12, 12, 12, 12, 12, 9, 9, 18]
    assert len(report["errors"]) == 6
    for block in ("limit", "scale", "default", "claim", "note", "main"):
        assert any(f"slide 7 block {block} " in e and "FM-01" in e for e in report["errors"])
    # The converter rounds 23 px to 17.2 pt in the package.
    assert "17.2 pt" in report["errors"][-1] and "18 pt" in report["errors"][-1]


def test_inline_and_positioned_tspans_track_their_own_native_objects(tmp_path):
    deck, _, _ = _pilot(tmp_path, """
        <g data-block-id="process" font-size="16">
          <text x="80" y="80" id="step">首次调用<tspan data-text-role="required_qualifier"
                data-block-id="approval" font-size="12" font-weight="700">仍须授权</tspan>后执行</text>
          <text data-block-id="refs" data-text-role="source" font-size="12">
            <tspan x="80" y="120">[S01]</tspan>
            <tspan x="80" y="160">[S02]</tspan>
          </text>
        </g>""")
    report = _audit(deck, exit_code=1)
    assert len(report["errors"]) == 1 and "approval" in report["errors"][0]
    assert report["manual_review"] == []
    first, middle, tail, a, b = report["runs"]
    assert first["shape_id"] == middle["shape_id"] == tail["shape_id"]
    assert first["block_id"] == tail["block_id"] == "process"
    assert middle["text"] == "仍须授权" and middle["bold"] and middle["run_index"] == 2
    assert a["shape_id"] != b["shape_id"] and a["block_id"] == b["block_id"] == "refs"


def test_unmatched_svg_goes_to_manual_review_and_later_run_is_still_checked(tmp_path):
    deck, _, pptx = _pilot(tmp_path, """
        <text x="80" y="120" data-block-id="approval" font-size="16">仍须人工授权</text>
        <text x="80" y="160" data-block-id="next" font-size="16">后续操作</text>
    """)
    package = Presentation(pptx)
    slide = package.slides[0]
    slide.shapes[0].text_frame.clear()
    slide.notes_slide.notes_text_frame.text = "仍须人工授权"
    run = slide.shapes[1].text_frame.paragraphs[0].runs[0]
    run.font.size = Pt(11.99)
    run.font.bold = True
    package.save(pptx)
    report = _audit(deck, exit_code=1)
    missing, = report["manual_review"]
    assert (missing["slide_number"], missing["block_id"], missing["text"]) == (
        7, "approval", "仍须人工授权"
    )
    found, = report["runs"]
    assert found["bold"] and found["font_pt"] == 11.99 and found["block_id"] == "next"
    assert "11.99 pt" in report["errors"][0] and "block next" in report["errors"][0]


def test_inherited_size_is_checked_and_unresolved_size_is_not_guessed(tmp_path):
    deck, _, pptx = _pilot(tmp_path, """
        <text x="80" y="120" data-block-id="axis" font-size="16">刻度</text>
        <text x="80" y="160" data-block-id="unknown" font-size="16">字体不明</text>
    """)
    package = Presentation(pptx)
    first, second = package.slides[0].shapes
    paragraph = first.text_frame.paragraphs[0]
    paragraph.font.size = Pt(11)
    paragraph.font.bold = True
    paragraph.runs[0].font.size = None
    second.text_frame.paragraphs[0].runs[0].font.size = None
    package.save(pptx)
    report = _audit(deck, exit_code=1)
    inherited, unresolved = report["runs"]
    assert inherited["font_pt"] == 11 and inherited["bold"]
    assert unresolved["font_pt"] is None and unresolved["projected_px_at_1920"] is None
    review, = report["manual_review"]
    assert review["block_id"] == "unknown" and review["reason"] == "unknown_native_size"
    assert len(report["errors"]) == 1 and "block axis" in report["errors"][0]


def test_duplicate_text_tracks_named_shapes_when_object_order_changes(tmp_path):
    deck, _, pptx = _pilot(tmp_path, """
        <text x="80" y="120" id="label" data-block-id="scale" font-size="16">7</text>
        <text x="80" y="160" id="folio" data-block-id="footer"
              data-text-role="page_number" font-size="12">7</text>
    """)
    package = Presentation(pptx)
    first, second = package.slides[0].shapes
    first.name, second.name = "folio", "label"
    first.text_frame.paragraphs[0].runs[0].font.size = Pt(9)
    second.text_frame.paragraphs[0].runs[0].font.size = Pt(12)
    package.save(pptx)
    report = _audit(deck)
    assert report["manual_review"] == []
    assert [(r["shape_name"], r["block_id"]) for r in report["runs"]] == [
        ("folio", "footer"), ("label", "scale")
    ]


def test_preview_uses_original_page_numbers_and_rejects_wrong_package(tmp_path):
    deck, svg, pptx = _pilot(tmp_path, '<text x="80" y="100" font-size="16">原页七</text>')
    first = write_svg(deck, 1, svg.read_text(encoding="utf-8").replace("原页七", "原页一"))
    convert_svgs_to_native_pptx([first, svg], pptx.with_name("preview.pptx"))
    report = _audit(deck, "--slides", "7,1,7")
    assert [(r["slide_number"], r["text"]) for r in report["runs"]] == [(1, "原页一"), (7, "原页七")]
    wrong = _audit(deck, "--slides", "1,7", "--pptx", str(pptx), exit_code=2)
    assert "expected 2" in wrong["errors"][0] and "found 1" in wrong["errors"][0]


def test_native_rounding_cannot_hide_a_sub_12px_source_in_the_svg(tmp_path):
    deck, _, _ = _pilot(tmp_path, """
        <text x="80" y="120" font-size="11.99" data-text-role="source">[S01]</text>
    """)
    report = _audit(deck, exit_code=1)
    assert report["runs"][0]["font_pt"] == 9
    assert any("FM-01" in e and "11.99" in e and "slide 7" in e for e in report["errors"])


def test_same_unnamed_text_cannot_borrow_a_folio_exemption_by_object_order(tmp_path):
    deck, _, pptx = _pilot(tmp_path, """
        <text x="80" y="120" data-block-id="scale" data-text-role="axis_label" font-size="12">7</text>
        <text x="80" y="650" data-block-id="footer" data-text-role="page_number" font-size="16">7</text>
    """)
    package = Presentation(pptx)
    first, second = package.slides[0].shapes
    first.top, second.top = second.top, first.top
    first.text_frame.paragraphs[0].runs[0].font.size = Pt(12)
    second.text_frame.paragraphs[0].runs[0].font.size = Pt(9)
    package.save(pptx)
    report = _audit(deck, exit_code=1)
    assert {"scale", "footer"} <= {entry["block_id"] for entry in report["manual_review"]}
    assert len(report["errors"]) == 1 and "9 pt < 12 pt" in report["errors"][0]


def test_each_run_in_a_split_title_keeps_the_title_floor(tmp_path):
    deck, _, pptx = _pilot(tmp_path, """
        <text x="80" y="120" id="main" data-block-id="headline"
              data-text-role="title" font-size="24">必须复核</text>
    """)
    package = Presentation(pptx)
    paragraph = package.slides[0].shapes[0].text_frame.paragraphs[0]
    paragraph.runs[0].text = "必须"
    tail = paragraph.add_run()
    tail.text = "复核"
    tail.font.size = Pt(17.75)
    package.save(pptx)
    report = _audit(deck, exit_code=1)
    assert report["manual_review"] == []
    assert [r["role"] for r in report["runs"]] == ["title", "title"]
    assert "block headline" in report["errors"][0] and "17.75 pt < 18 pt" in report["errors"][0]
