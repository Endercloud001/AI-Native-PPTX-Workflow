"""T10. Exercise public diagnostics and inspect real, synthetic native packages."""
import json
from pathlib import Path
import subprocess
import sys

import pytest
from pptx import Presentation
from pptx.util import Pt

from scripts import validate
from scripts.ppt_master_runtime import convert_svgs_to_native_pptx


def _density(path: Path, *args: str) -> dict:
    result = subprocess.run(
        [sys.executable, "scripts/density.py", str(path), *args, "--json"],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    return json.loads(result.stdout)["slides"][0]


def _svg(path: Path, body: str) -> Path:
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
        f'<g font-size="16" fill="#111111">{body}</g></svg>', encoding="utf-8"
    )
    return path


def _two_encodings(folder: Path) -> list[Path]:
    rows = [f'x="42" y="{36 + i * 22}">第{i + 1}行' for i in range(29)]
    return [
        _svg(folder / "slide_01.svg", "".join(f"<text {row}</text>" for row in rows)),
        _svg(folder / "slide_02.svg",
             "<text>" + "".join(f"<tspan {row}</tspan>" for row in rows) + "</text>"),
    ]


def test_equivalent_29_line_svgs_raise_the_same_nonblocking_review(tmp_path):
    first, second = _two_encodings(tmp_path)
    messages = []
    for path in (first, second):
        assert validate.validate_svg(path) == []
        warnings = validate.collect_svg_static_warnings(path)
        messages.append([w["message"] for w in warnings if w["code"] == "FM-06"])
    assert len(messages[0]) == 1 and "29" in messages[0][0]
    assert messages[0] == messages[1]


def test_svg_counts_actual_lines_and_keeps_inline_emphasis_on_one_line(tmp_path):
    body = (
        '<defs><text>layout example</text></defs><text>   </text>'
        '<text x="10" y="30">First<tspan font-weight="bold"> inline</tspan>'
        '<tspan x="10" dy="22">Second</tspan> tail<tspan dy="0"> more</tspan>'
        '<tspan x="10" y="74">Third</tspan></text>'
    )
    page = _density(_svg(tmp_path / "slide_07.svg", body))
    assert page["positioned_lines"] == 3 and page["warnings"] == []


def test_both_native_packages_have_29_editable_text_objects(tmp_path):
    from scripts.build_pptx import inspect_pptx

    for svg in _two_encodings(tmp_path):
        package = convert_svgs_to_native_pptx([svg], svg.with_suffix(".pptx"))
        # The builder also counts native, editable frames inside groups.
        assert inspect_pptx(package)["total_text_shapes"] == 29
        page = _density(package)
        assert page["text_objects"] == 29 and page["signals"] == ["text_objects"]
        assert page["small_runs"] == 0 and not page["combined"]


def _comparison_table(tmp_path, objects: int, chars: int, small: int) -> Path:
    """Five columns including one header and six data rows, grouped by row."""
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    table = slide.shapes.add_group_shape()
    lengths = [chars // objects + (i < chars % objects) for i in range(objects)]
    for i, length in enumerate(lengths):
        if i % 5 == 0:
            row = table.shapes.add_group_shape()
        box = row.shapes.add_textbox(Pt(i % 5 * 138), Pt(i // 5 * 58), Pt(135), Pt(56))
        run = box.text_frame.paragraphs[0].add_run()
        run.text = " \u3000" + "甲" * length + "  "
        run.font.size = Pt(11.99 if i < small else 12)
    table.shapes.add_textbox(0, 0, Pt(3), Pt(3)).text = "  \u3000  "
    path = tmp_path / "comparison.pptx"
    prs.save(path)
    return path


@pytest.mark.parametrize(("objects", "chars", "small", "expected"), [
    (28, 550, 25, ["non_whitespace_chars", "small_runs"]),
    (29, 549, 25, ["text_objects", "small_runs"]),
    (29, 550, 24, ["text_objects", "non_whitespace_chars"]),
    (29, 550, 25, ["text_objects", "non_whitespace_chars", "small_runs"]),
    (35, 560, 25, ["text_objects", "non_whitespace_chars", "small_runs"]),
])
def test_live_talk_thresholds_are_review_only_even_for_six_data_rows(
    tmp_path, objects, chars, small, expected
):
    page = _density(_comparison_table(tmp_path, objects, chars, small), "--scenario", "live_talk")
    assert (page["text_objects"], page["non_whitespace_chars"], page["small_runs"]) == (
        objects, chars, small
    )
    assert page["signals"] == expected
    assert page["combined"] is (len(expected) == 3)
    assert page["warnings"]


def test_multiple_runs_in_one_object_count_individually_with_inherited_size(tmp_path):
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    frame = slide.shapes.add_textbox(0, 0, Pt(500), Pt(100)).text_frame
    paragraph = frame.paragraphs[0]
    paragraph.font.size = Pt(11)
    for _ in range(25):
        paragraph.add_run().text = "x"
    regular = paragraph.add_run()
    regular.text = "y"
    regular.font.size = Pt(12)
    paragraph.add_run().text = "  "
    frame.add_paragraph().add_run().text = "z"
    package = tmp_path / "runs.pptx"
    prs.save(package)
    page = _density(package)
    assert page["text_objects"] == 1
    assert page["non_whitespace_chars"] == 27
    assert page["small_runs"] == 25 and page["unknown_size_runs"] == 1
    assert page["signals"] == ["small_runs"] and not page["combined"]


def test_read_only_document_keeps_counts_without_live_talk_signals(tmp_path):
    page = _density(_comparison_table(tmp_path, 35, 560, 25), "--scenario", "read_only_doc")
    assert page["non_whitespace_chars"] == 560 and page["text_objects"] == 35
    assert page["small_runs"] == 25
    assert not page["combined"] and not page["signals"] and not page["warnings"]


def test_native_comparison_table_counts_once_and_retains_every_cell(tmp_path):
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    table = slide.shapes.add_table(7, 5, 0, 0, Pt(680), Pt(360)).table
    for row in range(7):
        for column in range(5):
            cell = table.cell(row, column)
            cell.text = "项目甲乙丙"[column] if row == 0 else "示例"
            cell.text_frame.paragraphs[0].font.size = Pt(12)
    package = tmp_path / "table.pptx"
    prs.save(package)
    page = _density(package)
    assert page["text_objects"] == 1
    assert page["non_whitespace_chars"] == 65
    assert not page["warnings"] and page["unknown_size_runs"] == 0


def test_invalid_package_returns_a_structured_diagnostic(tmp_path):
    path = tmp_path / "broken.pptx"
    path.write_bytes(b"not a package")
    result = subprocess.run(
        [sys.executable, "scripts/density.py", str(path), "--json"],
        capture_output=True, text=True,
    )
    assert result.returncode == 2 and not result.stderr
    assert "broken.pptx" in json.loads(result.stdout)["error"]


def test_pilot_reports_density_on_original_page_and_retains_other_checks(tmp_path):
    from test_build_pptx import build_cli, make_deck

    deck, _ = make_deck(tmp_path, slide_count=7, pilot_slides=[7], create_slides=[])
    path = deck / "04_slides" / "slide_07.svg"
    rows = "".join(f'<tspan x="40" y="{30 + i * 22}">Item {i}</tspan>' for i in range(29))
    _svg(path, f"<text>{rows}</text>")
    report = json.loads(build_cli(deck, "--pilot", "--allow-unapproved", "--json").stdout)
    page, = report["density"]
    assert page["slide_number"] == 7 and page["text_objects"] == 29
    assert page["warnings"] and not page["combined"]

    # Reducing the count cannot waive actual text or decoration checks.
    lines = '<line x1="4" y1="4" x2="20" y2="16" stroke="#000000"/>' * 41
    _svg(path, '<rect width="1280" height="720" fill="#ffffff"/>'
         '<text x="30" y="80" fill="#eeeeee" font-size="11">Still too faint</text>' + lines)
    assert _density(path)["positioned_lines"] == 1
    assert {e.code for e in validate.validate_svg(path)} >= {"FM-01", "FM-04"}
    assert any(w["code"] == "FM-06" and "41" in w["message"]
               for w in validate.collect_svg_static_warnings(path))


def test_missing_presentation_scenario_is_actionable(tmp_path):
    from test_build_pptx import build_cli, make_deck

    deck, _ = make_deck(tmp_path)
    (deck / "02_outline.json").write_text('{"schema_version":"1.1"}', encoding="utf8")
    result = build_cli(deck, "--pilot", "--allow-unapproved", "--json", check=False)
    assert result.returncode and "scenario" in result.stderr and "Traceback" not in result.stderr
    assert not list((deck / "06_output").glob("*.pptx"))
