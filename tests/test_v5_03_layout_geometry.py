"""T13. Compare real SVG rectangles with the registered #31 capacity table."""

import json
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
BRAND = "谢拉格风"
# Sample 09, captured independently of the CLI's catalog reader.
COLUMNS = [(165.85, 529.03, 224.12, 61.39), (530.59, 529.03, 224.12, 113.09),
           (905, 529.02, 224.12, 113.1)]


@pytest.fixture
def project(tmp_path):
    # Only the registered data ships in Git. The temporary template contains
    # geometric placeholders for the local, separately imported artwork.
    template = tmp_path / "templates" / BRAND
    (template / "layouts").mkdir(parents=True)
    data = (ROOT / "templates" / BRAND / "layout_capacity.json").read_bytes()
    (template / "layout_capacity.json").write_bytes(data)
    catalog = json.loads(data)
    (template / "brand.json").write_text(
        json.dumps({"template_name": BRAND, "canvas": catalog["canvas"]}), encoding="utf-8")
    (template / "catalog.md").write_text("# Test", encoding="utf-8")
    for layout in catalog["layouts"]:
        (template / layout["template_layout_ref"]).write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"/>', encoding="utf-8")
    deck = tmp_path / "合成项目"
    (deck / "04_slides").mkdir(parents=True)
    return deck


def _page(deck, number, task="compare", *, rects=COLUMNS, scale=1):
    filename = f"slide_{number:02}.svg"
    shapes = "".join(
        f'<rect data-block-id="p{number}-{i}" x="{x*scale}" y="{y*scale}" '
        f'width="{w*scale}" height="{h*scale}" fill="#{number * 32153:06x}"/>'
        for i, (x, y, w, h) in enumerate(rects, 1)
    )
    (deck / "04_slides" / filename).write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {1280*scale:g} {720*scale:g}">'
        f'<rect width="100%" height="100%" fill="white"/>{shapes}</svg>', encoding="utf-8")
    return {"slide_number": number, "output_svg": filename, "reading_task": task,
            "layout_id": "09", "layout_pattern": f"pattern-{number}",
            "template_layout_ref": "layouts/layout_09.svg",
            "assignments": {f"column{i}": f"p{number}-{i}" for i in (1, 2, 3)}}


def _check(deck, pages, *, code=0):
    request = deck / "layout_geometry.json"
    request.write_text(json.dumps({"template_dir": BRAND, "slides": pages}), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "scripts/layout_geometry.py", request,
         "--templates-root", deck.parent / "templates", "--json"],
        cwd=ROOT, capture_output=True, encoding="utf-8")
    assert result.returncode == code, result.stdout + result.stderr
    assert "Traceback" not in result.stderr and result.stdout
    return json.loads(result.stdout)


def test_proportional_scaling_matches_registered_geometry_on_both_canvases(project):
    report = _check(project, [_page(project, 7), _page(project, 8, scale=1.5)])
    assert [p["slide_number"] for p in report["pages"]] == [7, 8]
    assert all(p["layout_id"] == "09" and p["matches"] and not p["deviations"]
               for p in report["pages"])
    assert report["warnings"] == []


def test_moving_one_column_and_shrinking_another_locates_both_deviations(project):
    moved = [COLUMNS[0], (658.59, 457.03, 224.12, 113.09), (905, 529.02, 112.06, 113.1)]
    page, = _check(project, [_page(project, 17, rects=moved)])["pages"]
    assert not page["matches"] and page["slide_number"] == 17 and page["layout_id"] == "09"
    left, right = page["deviations"]
    assert (left["slot_id"], left["block_id"]) == ("column2", "p17-2")
    assert left["delta"] == pytest.approx({"x": 0.1, "y": -0.1})
    assert right["block_id"] == "p17-3"
    assert right["actual"]["area"] == pytest.approx(right["expected"]["area"] / 2)
    assert right["delta"]["area"] == pytest.approx(-0.013752155)


def test_three_adjacent_distinct_tasks_warn_despite_new_colors_names_and_order(project):
    pages = [_page(project, 9, "identify_labels"), _page(project, 7, "locate_events"),
             _page(project, 8, "compare", scale=1.5)]
    report = _check(project, pages)
    assert report["ok"] and all(p["matches"] for p in report["pages"])
    warning, = report["warnings"]
    assert warning["code"] == "REPEATED_LAYOUT" and warning["slide_numbers"] == [7, 8, 9]
    assert warning["reading_tasks"] == ["locate_events", "compare", "identify_labels"]


@pytest.mark.parametrize("case", ["two_pages", "gap", "interrupted", "same_task", "table_series"])
def test_repetition_requires_three_consecutive_different_tasks_and_same_geometry(project, case):
    pages = [_page(project, 7, "locate_events"), _page(project, 8, "compare"),
             _page(project, 9, "identify_labels")]
    if case == "two_pages":
        pages.pop()
    elif case == "gap":
        pages[-1] = _page(project, 10, "identify_labels")
    elif case == "interrupted":
        pages[1] = _page(project, 8, "compare", rects=[(32, 100, 500, 200), *COLUMNS[1:]])
        pages.append(_page(project, 10, "explore_aspects"))
    elif case == "same_task":
        pages[-1]["reading_task"] = "compare"
    elif case == "table_series":
        for page in pages:
            page["series_id"] = "monthly-comparison"
    assert _check(project, pages)["warnings"] == []


def test_missing_visible_blocks_are_located_and_do_not_make_an_empty_layout_repeat(project):
    pages = [_page(project, n, f"task-{n}", rects=[]) for n in (1, 2, 3)]
    for page in pages:
        path = project / "04_slides" / page["output_svg"]
        block = f'p{page["slide_number"]}-1'
        dummy = f'<rect data-block-id="{block}" x="165.85" y="529.03" width="224.12" height="61.39"/>'
        path.write_text(path.read_text(encoding="utf-8").replace("</svg>",
            f'<defs>{dummy}</defs><g display="none">{dummy}</g></svg>'), encoding="utf-8")
    report = _check(project, pages)
    assert report["warnings"] == []
    assert all(not p["matches"] and p["rectangles"] == {} for p in report["pages"])
    assert [d["block_id"] for d in report["pages"][1]["deviations"]
            if d["code"] == "MISSING_BLOCK"] == ["p2-1", "p2-2", "p2-3"]


def test_ancestor_scale_and_local_shift_are_measured_in_final_canvas_units(project):
    page = _page(project, 1)
    path = project / "04_slides" / page["output_svg"]
    xml = path.read_text(encoding="utf-8").replace("1280 720", "1920 1080")
    xml = xml.replace('<rect width="100%"', '<g transform="scale(1.5)"><rect width="100%"')
    xml = xml.replace("</svg>", "</g></svg>").replace('data-block-id="p1-2"',
        'transform="translate(128, 0)" data-block-id="p1-2"')
    path.write_text(xml, encoding="utf-8")
    deviation, = _check(project, [page])["pages"][0]["deviations"]
    assert deviation["block_id"] == "p1-2" and deviation["delta"] == pytest.approx({"x": 0.1})


@pytest.mark.parametrize(("fault", "field"), [
    ("stale_ref", "template_layout_ref"), ("unknown", "layout_id"),
    ("assignment", "assignments"), ("task", "reading_task"), ("outside", "output_svg"),
    ("duplicate_page", "slide_number"), ("duplicate_rect", "p7-1"), ("nonfinite", "p7-1"),
])
def test_invalid_geometry_input_is_rejected_before_a_successful_report(project, fault, field):
    row = _page(project, 7)
    pages = [row]
    if fault == "stale_ref":
        row["template_layout_ref"] = "layouts/layout_18.svg"
    elif fault == "unknown":
        row["layout_id"] = "missing"
    elif fault == "assignment":
        row["assignments"]["column2"] = "p7-1"
    elif fault == "task":
        row["reading_task"] = " "
    elif fault == "outside":
        row["output_svg"] = "../outside.svg"
    elif fault == "duplicate_page":
        pages.append(row)
    else:
        path = project / "04_slides" / row["output_svg"]
        text = path.read_text(encoding="utf-8")
        if fault == "duplicate_rect":
            text = text.replace("p7-2", "p7-1")
        else:
            text = text.replace('x="165.85"', 'x="NaN"')
        path.write_text(text, encoding="utf-8")
    error = _check(project, pages, code=1)
    assert not error["ok"] and field in error["error"] and not error.get("pages")


def test_inherited_block_marker_uses_visible_shape_and_ignores_invisible_decoys(project):
    row = _page(project, 7)
    path = project / "04_slides" / row["output_svg"]
    xml = path.read_text(encoding="utf-8").replace('<rect data-block-id="p7-1"',
        '<g data-block-id="p7-1"><rect width="11" height="22" style="opacity:0.00"/><rect')
    xml = xml.replace('<rect data-block-id="p7-2"', '</g><rect data-block-id="p7-2"')
    path.write_text(xml, encoding="utf-8")
    report = _check(project, [row])
    assert report["pages"][0]["matches"]


@pytest.mark.parametrize("paint", [
    'fill-opacity="0" stroke="none"',
    'style="fill: none; stroke: #111; stroke-opacity: 0%"',
    'style="fill:transparent;stroke:#444;stroke-width:0px"',
])
def test_a_block_without_visible_fill_or_stroke_is_missing(project, paint):
    row = _page(project, 7)
    path = project / "04_slides" / row["output_svg"]
    text = path.read_text(encoding="utf-8").replace('data-block-id="p7-1"',
                                                     f'data-block-id="p7-1" {paint}')
    path.write_text(text, encoding="utf-8")
    page, = _check(project, [row])["pages"]
    assert not page["matches"] and page["deviations"][0]["code"] == "MISSING_BLOCK"


def test_inline_transform_overrides_presentation_attribute(project):
    page = _page(project, 7)
    path = project / "04_slides" / page["output_svg"]
    xml = path.read_text(encoding="utf-8").replace('data-block-id="p7-1"',
        'data-block-id="p7-1" transform="translate(0)" style="transform:translate(100px,0px)"')
    path.write_text(xml, encoding="utf-8")
    drift, = _check(project, [page])["pages"][0]["deviations"]
    assert drift["block_id"] == "p7-1" and drift["delta"] == pytest.approx({"x": 0.078125})


def test_tiny_horizontal_rounding_does_not_reorder_a_stack_of_three_rectangles(project):
    pages = [
        _page(project, n, task, rects=[
            (40, 130, 300, 80), (39.99 if n == 2 else 40, 245, 300, 80), (40, 400, 300, 80)])
        for n, task in enumerate(("compare", "locate_events", "identify_labels"), 1)
    ]
    warning, = _check(project, pages)["warnings"]
    assert warning["slide_numbers"] == [1, 2, 3]
