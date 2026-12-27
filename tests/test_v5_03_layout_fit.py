"""T11: exercise the public CLI using only temporary geometric templates."""
import json
from pathlib import Path
import subprocess
import sys

import pytest
from pptx import Presentation


ROOT = Path(__file__).resolve().parents[1]
CANVAS = {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"}
BRAND = "几何 样张"


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def layout(name, task, relation, count):
    return {
        "layout_id": name,
        "template_layout_ref": f"layouts/{name}.svg",
        "reading_task": task,
        "relation": relation,
        "main_visual": [32, 120, 1180, 160],
        "reserved": [[32, 0, 1180, 90]],
        "slots": [
            {"slot_id": f"S{i + 1}", "rect": [32 + 240 * i, 320, 220, 90],
             "padding": [6, 10, 6, 10], "baseline": 360, "max_lines": 1}
            for i in range(count)
        ],
    }


@pytest.fixture
def brand(tmp_path):
    directory = tmp_path / "templates" / BRAND
    (directory / "layouts").mkdir(parents=True)
    (directory / "catalog.md").write_text("# Geometry", encoding="utf-8")
    write_json(directory / "brand.json", {"template_name": BRAND, "canvas": CANVAS})
    layouts = [
        layout("axis", "locate_events", "chronological", 4),
        layout("columns", "compare", "same_dimension", 3),
        layout("labels", "identify_labels", "independent", 4),
        layout("branches", "explore_aspects", "shared_center", 5),
    ]
    for entry in layouts:
        (directory / entry["template_layout_ref"]).write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
            '<rect x="32" y="120" width="1180" height="160"/></svg>', encoding="utf-8")
    write_json(directory / "layout_capacity.json", {"canvas": CANVAS, "layouts": layouts})
    return directory


def run_fit(tmp_path, request, template=BRAND, exit_code=0):
    source = tmp_path / "正文试排.json"
    write_json(source, {"canvas": CANVAS, **request})
    args = [sys.executable, "-X", "utf8", ROOT / "scripts/layout_fit.py", source,
            "--templates-root", tmp_path / "templates", "--json"]
    if template is not None:
        args.extend(["--template", template])
    result = subprocess.run(args, capture_output=True, encoding="utf-8")
    assert result.returncode == exit_code, result.stdout + result.stderr
    return json.loads(result.stdout)


def comparison(count):
    return {"reading_task": "compare", "relation": "same_dimension", "blocks": [
        {"block_id": f"area-{i}", "content": {"text": f"{i} 天", "dimension": "工期"}}
        for i in range(1, count + 1)
    ]}


def test_three_comparisons_fit_common_baseline(brand, tmp_path):
    report = run_fit(tmp_path, comparison(3))
    assert report["status"] == "candidates"
    assert [item["template_layout_ref"] for item in report["candidates"]] == ["layouts/columns.svg"]
    assert report["candidates"][0]["assignments"] == {
        "S1": "area-1", "S2": "area-2", "S3": "area-3"}


def test_comparisons_must_measure_the_same_dimension(brand, tmp_path):
    request = comparison(3)
    request["blocks"][2]["content"] = {"text": "30 元", "dimension": "成本"}
    report = run_fit(tmp_path, request)
    assert not report["candidates"]
    columns = next(row for row in report["rejected"] if row["layout_id"] == "columns")
    assert columns["code"] == "DIMENSION" and columns["conflict_blocks"] == ["area-3"]


def test_fourth_comparison_names_the_unplaced_block_and_requests_reflow(brand, tmp_path):
    report = run_fit(tmp_path, comparison(4))
    assert report["status"] == "reflow" and not report["candidates"]
    rejected = next(row for row in report["rejected"] if row["layout_id"] == "columns")
    assert rejected["code"] == "SLOT_OVERFLOW"
    assert rejected["conflict_blocks"] == ["area-4"]
    assert "3" in rejected["reason"] and "4" in rejected["reason"]


def test_axis_requires_chronological_dates_even_with_four_slots(brand, tmp_path):
    request = {"reading_task": "locate_events", "relation": "chronological", "blocks": [
        {"block_id": f"e{i}", "content": {"date": str(year), "text": text}}
        for i, (year, text) in enumerate(zip((2007, 2013, 2021, 2024), ("甲", "乙", "丙", "丁")))
    ]}
    report = run_fit(tmp_path, request)
    assert [row["layout_id"] for row in report["candidates"]] == ["axis"]
    assert report["rejected"][0]["code"] == "READING_TASK"
    request["relation"] = "independent"
    report = run_fit(tmp_path, request)
    assert not report["candidates"] and report["rejected"][0]["code"] == "RELATION"
    request["relation"] = "chronological"
    del request["blocks"][1]["content"]["date"]
    report = run_fit(tmp_path, request)
    assert not report["candidates"] and report["rejected"][0]["conflict_blocks"] == ["e1"]


def test_four_labels_fit_but_a_multiline_argument_does_not(brand, tmp_path):
    request = {"reading_task": "identify_labels", "relation": "independent", "blocks": [
        {"block_id": name, "content": {"text": name}} for name in ("分区", "水位", "温度", "湿度")
    ]}
    report = run_fit(tmp_path, request)
    assert [row["layout_id"] for row in report["candidates"]] == ["labels"]
    request["blocks"][1]["content"]["text"] = "水位\n水位变化受上游影响\n须先排除降雨"
    report = run_fit(tmp_path, request)
    assert not report["candidates"]
    labels = next(row for row in report["rejected"] if row["layout_id"] == "labels")
    assert labels["code"] == "LINE_OVERFLOW" and labels["conflict_blocks"] == ["水位"]
    assert labels["overflow_lines"] == 2


def test_five_branches_require_one_center_and_cannot_express_a_procedure(brand, tmp_path):
    request = {"reading_task": "explore_aspects", "relation": "shared_center", "blocks": [
        {"block_id": name, "content": {"text": name, "center": "项目"}}
        for name in ("人力", "工期", "成本", "质量", "风险")
    ]}
    report = run_fit(tmp_path, request)
    assert [row["layout_id"] for row in report["candidates"]] == ["branches"]
    request["relation"] = "directed"
    report = run_fit(tmp_path, request)
    assert not report["candidates"] and report["rejected"][-1]["code"] == "RELATION"
    request["relation"] = "shared_center"
    request["blocks"][3]["content"]["center"] = "试验组"
    report = run_fit(tmp_path, request)
    assert not report["candidates"] and report["rejected"][-1]["conflict_blocks"] == ["质量"]
    request["blocks"].pop(3)
    report = run_fit(tmp_path, request)
    assert not report["candidates"] and report["rejected"][-1]["code"] == "SLOT_UNFILLED"


@pytest.mark.parametrize(("fault", "error"), [
    ("missing_brand", "TEMPLATE_DIR"), ("wrong_brand", "TEMPLATE_METADATA"),
    ("missing_layout", "LAYOUT_REF"), ("outside", "LAYOUT_REF"),
    ("brand_canvas", "CANVAS"), ("capacity_canvas", "CANVAS"), ("svg_canvas", "CANVAS"),
])
def test_entire_catalog_is_checked_before_listing_candidates(brand, tmp_path, fault, error):
    table = brand / "layout_capacity.json"
    data = json.loads(table.read_text(encoding="utf-8"))
    # Break a different task's reference. Filtering first would hide a stale catalog.
    axis = brand / "layouts/axis.svg"
    if fault == "wrong_brand":
        write_json(brand / "brand.json", {"template_name": "别的品牌", "canvas": CANVAS})
    elif fault == "missing_layout":
        axis.unlink()
    elif fault == "outside":
        (brand.parent / "outside.svg").write_bytes(axis.read_bytes())
        data["layouts"][0]["template_layout_ref"] = "../outside.svg"
    elif fault == "brand_canvas":
        write_json(brand / "brand.json", {"template_name": BRAND,
                                          "canvas": {"width_px": 1920, "height_px": 1080}})
    elif fault == "capacity_canvas":
        data["canvas"] = {"width_px": 1920, "height_px": 1080}
    elif fault == "svg_canvas":
        axis.write_text('<svg viewBox="0 0 1920 1080"/>', encoding="utf-8")
    write_json(table, data)
    report = run_fit(tmp_path, comparison(3), template="不存在" if fault == "missing_brand" else BRAND,
                     exit_code=1)
    assert error in report["error"] and not report.get("candidates")


def test_missing_library_permits_manual_matching_but_never_substitutes_for_a_brand(tmp_path):
    report = run_fit(tmp_path, comparison(3), template=None)
    assert report["status"] == "manual" and report["code"] == "NO_LIBRARY"
    assert not report["candidates"] and not (tmp_path / "templates").exists()
    assert "TEMPLATE_DIR" in run_fit(tmp_path, comparison(3), exit_code=1)["error"]


def test_legacy_elements_remain_searchable_without_a_capacity_table_or_index(brand, tmp_path):
    (brand / "layout_capacity.json").unlink()
    (brand / "elements").mkdir()
    (brand / "elements/decor_09_1.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"><rect width="32" height="32"/></svg>',
        encoding="utf-8")
    report = run_fit(tmp_path, comparison(3))
    assert report["status"] == "manual" and report["code"] == "LEGACY_LIBRARY"
    assert not report["candidates"]
    assert report["elements"][0]["sample_element_path"] == BRAND + "/elements/decor_09_1.svg"
    assert not (brand / "elements_index.json").exists()


def test_implicit_selection_finds_the_calibrated_template(brand, tmp_path):
    report = run_fit(tmp_path, comparison(3), template=None)
    assert [row["template_dir"] for row in report["candidates"]] == [BRAND]


def test_plain_output_names_the_reason_and_the_extra_block(brand, tmp_path):
    path = tmp_path / "input.json"
    write_json(path, {"canvas": CANVAS, **comparison(4)})
    result = subprocess.run([sys.executable, "-X", "utf8", ROOT / "scripts/layout_fit.py", path,
                             "--templates-root", brand.parent, "--template", BRAND],
                            capture_output=True, encoding="utf-8", check=True)
    assert "淘汰" in result.stdout and "area-4" in result.stdout and "3 个槽位" in result.stdout


@pytest.mark.parametrize(("key", "value"), [
    ("baseline", 365), ("rect", [1200, 320, 220, 90]), ("padding", [6, 110, 6, 110]),
    ("slot_id", "S1"), ("max_lines", 0),
])
def test_invalid_slot_geometry_never_reaches_the_shortlist(brand, tmp_path, key, value):
    path = brand / "layout_capacity.json"
    table = json.loads(path.read_text(encoding="utf-8"))
    table["layouts"][1]["slots"][1][key] = value
    write_json(path, table)
    report = run_fit(tmp_path, comparison(3), exit_code=1)
    assert "columns" in report["error"] and key in report["error"]


def test_event_date_and_description_each_need_a_valid_rectangle(brand, tmp_path):
    path = brand / "layout_capacity.json"
    table = json.loads(path.read_text(encoding="utf-8"))
    table["layouts"][0]["slots"][0].update(date_rect=[32, 250, 220, 40], date_baseline=310)
    write_json(path, table)
    report = run_fit(tmp_path, comparison(3), exit_code=1)
    assert "date_baseline" in report["error"]


@pytest.mark.parametrize("field", ["block_id", "dimension", "text", "canvas"])
def test_invalid_request_is_a_structured_cli_error(brand, tmp_path, field):
    request = comparison(3)
    if field == "canvas":
        request["canvas"] = {"width_px": 1920, "height_px": 1080}
    elif field == "block_id":
        request["blocks"][1]["block_id"] = "area-1"
    else:
        request["blocks"][1]["content"][field] = None
    report = run_fit(tmp_path, request, exit_code=1)
    assert field in report["error"].lower() and not report.get("candidates")


def test_import_and_force_preserve_a_tracked_capacity_file_and_check_it_before_swap(tmp_path):
    source = tmp_path / "geometry.pptx"
    presentation = Presentation()
    for text in ("Title", "Comparison"):
        slide = presentation.slides.add_slide(presentation.slide_layouts[0])
        slide.shapes.title.text = text
        presentation.save(source)
        if text == "Title":
            short_version = source.read_bytes()
    directory = tmp_path / "templates" / BRAND
    directory.mkdir(parents=True)
    capacity = directory / "layout_capacity.json"
    write_json(capacity, {"canvas": CANVAS, "layouts": [
        layout("layout_02", "compare", "same_dimension", 3)]})
    original = capacity.read_bytes()
    args = [sys.executable, "-X", "utf8", ROOT / "scripts/template_onboard.py", source,
            "--templates-root", directory.parent, "--name", BRAND]
    for flags in ([], ["--force"]):
        result = subprocess.run([*args, *flags], capture_output=True, encoding="utf-8")
        assert result.returncode == 0, result.stderr
        assert capacity.read_bytes() == original
    source.write_bytes(short_version)
    result = subprocess.run([*args, "--force"], capture_output=True, encoding="utf-8")
    assert result.returncode == 1 and "LAYOUT_REF" in result.stderr
    assert capacity.read_bytes() == original
    assert run_fit(tmp_path, comparison(3))["status"] == "candidates"
