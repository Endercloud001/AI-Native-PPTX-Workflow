"""#66. CLI regression for selecting original pages before an outline exists."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
CANVAS = {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"}
REF = "layouts/layout_15.svg"
REQUEST = {"reading_task": "directory", "relation": "independent", "estimated_blocks": 4,
           "canvas": CANVAS, "required_terms": [{"block": 1, "text": "氧气"}]}


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return path


def command(folder, verb, payload, *options, expected=0):
    path = write(folder / "输入.json", payload)
    args = [sys.executable, "-X", "utf8", ROOT / "scripts/template_onboard.py", verb, path,
            "--templates-root", folder / "库", *options, "--json"]
    proc = subprocess.run(args, capture_output=True, encoding="utf-8", cwd=folder)
    assert proc.returncode == expected, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


def slot(name, x, y, limit=9):
    return {"slot_id": name, "rect": [x, y, 470, 72], "padding": [4, 8, 4, 8],
            "baseline": y + 54, "max_lines": 1, "max_term_chars": limit}


def library(folder, name):
    template = folder / "库" / name
    (template / "layouts").mkdir(parents=True)
    (template / "assets").mkdir()
    Image.new("RGB", (16, 16), "red").save(template / "assets/logo.png")
    write(template / "brand.json", {"template_name": name, "canvas": CANVAS})
    (template / REF).write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
        '<image href="../assets/logo.png" x="32" y="600" width="16" height="16"/>'
        '<path d="M640 0V720 M0 360H1280" stroke="black"/>'
        f'<text x="80" y="45">{name}</text></svg>', encoding="utf-8")
    # Unrelated pages and decoration catalogs must not be parsed.
    (template / "layouts/layout_99.svg").write_text("unrelated", encoding="utf-8")
    (template / "elements_index.json").write_text("unrelated", encoding="utf-8")
    return template


def layout():
    return {"layout_id": "15", "template_layout_ref": REF, "reading_task": "directory",
            "relation": "independent", "main_visual": [0, 0, 1280, 720],
            "reserved": [[638, 0, 4, 720], [0, 358, 1280, 4]],
            "title_slot": slot("title", 48, 8),
            "slots": [slot(f"s{i}", x, y) for i, (x, y) in enumerate(
                [(70, 150), (710, 150), (70, 480), (710, 480)], 1)]}


def calibrate(folder, name, **changes):
    out = folder / f"{name}.json"
    reply = command(folder, "calibrate", layout() | changes, "--template", name, "--output", out)
    result = json.loads(out.read_text(encoding="utf-8"))
    assert reply["source"] == result["source"]
    return result


def shortlist(folder, names, bindings=(), **changes):
    args = [opt for name in bindings for opt in ("--calibration", folder / f"{name}.json")]
    return command(folder, "preselect", REQUEST | {"sources": [{"template_id": n} for n in names]}
                   | changes, *args)


def inventory(path):
    return {item.relative_to(path): hashlib.sha256(item.read_bytes()).hexdigest()
            for item in path.rglob("*") if item.is_file()}


def test_only_named_templates_are_read_and_key_order_is_irrelevant(tmp_path):
    names = ["甲", "乙"]
    for name in names:
        library(tmp_path, name)
    before = inventory(tmp_path / "库")
    wrong = calibrate(tmp_path, names[0], reading_task="navigation")
    right = calibrate(tmp_path, names[1])
    assert right["source"]["revision_sha256"] != wrong["source"]["revision_sha256"]
    assert right["layout"]["title_slot"]["slot_id"] == "title"
    assert len(right["layout"]["slots"]) == 4
    for order in (names, names[::-1]):
        report = shortlist(tmp_path, order, order)
        assert report["status"] == "ready_for_trial"
        assert report["preferred"]["source"] == right["source"]
        assert report["rejected"][0]["code"] == "READING_TASK"
        assert not report["alternative"]
        assert not ({"assignments", "measured", "selected"} & report["preferred"].keys())
    report = shortlist(tmp_path, ["甲"], names)
    assert report["status"] == "no_match" and not report["preferred"]
    assert inventory(tmp_path / "库") == before
    assert not (tmp_path / "03_spec.json").exists()
    assert not (tmp_path / "04_slides").exists()


def test_qualified_source_beats_library_order_and_does_not_fall_back(tmp_path):
    names = ["甲", "乙"]
    for name in names:
        library(tmp_path, name)
        calibrate(tmp_path, name)
    r1 = shortlist(tmp_path, names, names)
    r2 = shortlist(tmp_path, names[::-1], names[::-1])
    assert r1 == r2 and r1["alternative"]
    key = r1["alternative"]["source"]
    result = shortlist(tmp_path, names, names, sources=[key])
    assert result["preferred"]["source"] == key and not result["alternative"]
    other = r1["preferred"]["source"]
    bad = key | {"revision_sha256": other["revision_sha256"]}
    result = shortlist(tmp_path, names, names, sources=[bad])
    assert result["status"] == "no_match" and result["rejected"][0]["code"] == "SOURCE_MISMATCH"


@pytest.mark.parametrize("replace", ("svg", "media"))
def test_same_name_replacement_invalidates_calibration(tmp_path, replace):
    folder = library(tmp_path, "试点")
    before = calibrate(tmp_path, "试点")
    if replace == "svg":
        path = folder / REF
        path.write_bytes(path.read_bytes() + b"\n")
    else:
        Image.new("RGB", (16, 16), "blue").save(folder / "assets/logo.png")
    report = shortlist(tmp_path, ["试点"], ["试点"])
    assert report["status"] == "uncalibrated" and not report["preferred"]
    candidate = report["manual"][0]
    assert candidate["source"]["template_layout_ref"] == REF
    assert candidate["source"]["revision_sha256"] != before["source"]["revision_sha256"]
    assert candidate["code"] == "STALE_CALIBRATION" and candidate["reason"]


def test_no_template_skips_missing_library_and_missing_calibrations(tmp_path):
    report = command(tmp_path, "preselect", {}, "--calibration", tmp_path / "missing.json")
    assert report["status"] == "skipped" and not (tmp_path / "库").exists()


def test_legacy_library_offers_a_traceable_original_not_elements_or_trials(tmp_path):
    library(tmp_path, "原稿")
    report = shortlist(tmp_path, ["原稿"])
    assert report["status"] == "uncalibrated" and not report["preferred"]
    assert report["manual"][0]["source"]["template_layout_ref"] == REF
    assert report["manual"][0]["reason"] and "elements" not in report
    assert "trials" not in json.dumps(report)


def test_named_uncalibrated_page_retains_its_original_reference(tmp_path):
    library(tmp_path, "原稿")
    selector = {"template_id": "原稿", "layout_id": "15", "template_layout_ref": REF}
    report = shortlist(tmp_path, [], sources=[selector])
    assert report["status"] == "uncalibrated"
    assert report["manual"][0]["source"]["layout_id"] == "15"
    assert report["manual"][0]["source"]["template_layout_ref"] == REF


@pytest.mark.parametrize(("field", "value", "code"), [
    ("estimated_blocks", 3, "SLOT_UNFILLED"), ("estimated_blocks", 5, "SLOT_OVERFLOW"),
    ("relation", "directed", "RELATION"), ("reading_task", "compare", "READING_TASK"),
    ("canvas", {"width_px": 1920, "height_px": 1080}, "CANVAS"),
    ("required_terms", [{"block": 3, "text": "必须保留不可截短的短语"}], "REQUIRED_TERM"),
])
def test_estimates_filter_candidates_without_actual_copy(tmp_path, field, value, code):
    library(tmp_path, "库一")
    calibrate(tmp_path, "库一")
    report = shortlist(tmp_path, ["库一"], ["库一"], **{field: value})
    assert report["status"] == "no_match" and report["rejected"][0]["code"] == code
    assert not report["preferred"] and report["rejected"][0]["reason"]


@pytest.mark.parametrize("change", [
    {"title_slot": None}, {"title_slot": slot("s1", 30, 10)},
    {"reserved": [[10, 10, 200, 20]]}, {"template_layout_ref": "layouts/../outside.svg"},
    {"title_slot": slot("t", 900, 10)}, {"title_slot": slot("t", 60, 115)},
])
def test_invalid_calibration_never_written(tmp_path, change):
    library(tmp_path, "样本")
    out = tmp_path / "invalid.json"
    result = command(tmp_path, "calibrate", layout() | change, "--template", "样本",
                     "--output", out, expected=1)
    assert result["error"] and not out.exists()


def test_library_is_read_only_even_when_chosen_as_output(tmp_path):
    folder = library(tmp_path, "样本")
    before = inventory(folder)
    result = command(tmp_path, "calibrate", layout(), "--template", "样本",
                     "--output", folder / "brand.json", expected=1)
    assert "READ_ONLY" in result["error"] and before == inventory(folder)


def test_narrow_selector_does_not_open_a_different_original(tmp_path):
    library(tmp_path, "试点")
    key = calibrate(tmp_path, "试点")["source"]
    unused = {"source": dict(key, layout_id="99", template_layout_ref="layouts/layout_99.svg")}
    write(tmp_path / "other.json", unused)
    report = shortlist(tmp_path, [], ["试点", "other"],
                       sources=[{"template_id": "试点", "layout_id": "15"}])
    assert report["preferred"]["source"] == key


def test_builtin_trial_is_never_substituted_for_a_missing_original(tmp_path):
    folder = library(tmp_path, "试点")
    for path in (folder / "layouts").glob("*.svg"):
        path.unlink()
    report = shortlist(tmp_path, ["试点"])
    assert report["status"] == "no_match" and not report["preferred"]
    assert not report["manual"]


def test_content_dependent_checks_are_explicitly_pending(tmp_path):
    library(tmp_path, "试点")
    calibrate(tmp_path, "试点", reading_task="events", relation="chronological")
    report = shortlist(tmp_path, ["试点"], ["试点"], reading_task="events", relation="chronological")
    assert report["status"] == "ready_for_trial"
    assert "日期" in report["preferred"]["pending"][0]
    assert report["preferred"]["required_terms"] == REQUEST["required_terms"]


def test_probe_directory_and_reject_forged_kind(tmp_path):
    library(tmp_path, "样例")
    calibrate(tmp_path, "样例")
    result = command(tmp_path, "preselect", dict(REQUEST, sources=[{"template_id": "样例"}]),
                     "--calibration", tmp_path / "样例.json", "--probe-convert")
    assert result["preferred"]["skeleton_kind"] == "cross_quadrant"
    assert result["preferred"]["conversion_compatible"]
    calibrate(tmp_path, "样例", skeleton_kind="generic")
    result = shortlist(tmp_path, ["样例"], ["样例"])
    assert result["rejected"][0]["code"] == "TOC_GEOMETRY"



def test_damaged_cross_cannot_fall_back_to_generic(tmp_path):
    folder = library(tmp_path, "损坏")
    original = folder / REF
    original.write_text(original.read_text("utf8").replace("M0 360H1280", ""), encoding="utf8")
    calibrate(tmp_path, "损坏")
    result = shortlist(tmp_path, ["损坏"], ["损坏"])
    assert result["status"] == "no_match"
    assert "toc-horizontal" in result["rejected"][0]["reason"]
