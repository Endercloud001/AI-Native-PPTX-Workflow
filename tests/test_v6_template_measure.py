"""#68. Approved copy and real font files through the public V6 fit and selection CLI."""
import json
from pathlib import Path
import shutil

import pytest

from scripts import approvals as a, layout_decision, layout_fit, typeset, validate
from scripts.ppt_master_runtime import font_is_installed, get_installed_windows_fonts
from test_v6_duties import prepare_duties, display
from test_v6_events import upstream, outline, spec
from test_validate import write

TITLES = ["氧从哪里来", "光能的转化", "碳的去向", "光合速率"]
HEADING = "沿四个问题理解光合作用"
LONG = "释放的氧气究竟来自哪一种反应物"


def make_toc(deck, outline, spec, upstream, capsys, names=None, *, prepare=None):
    plan_toc(deck, outline, spec, names, prepare=prepare)
    write(deck / "02_outline.json", outline)
    write(deck / "03_spec.json", spec)
    display(deck, upstream, "tocApproval", capsys)
    return deck


def plan_toc(deck, outline, spec, names=None, *, prepare=None):
    names = names or TITLES
    outline["slides"] = outline["slides"][:3]
    outline["target_slide_count"] = 3
    outline["approved_by_user"] = False
    spec["slides"] = spec["slides"][:3]
    spec["theme"]["fonts"].update(body="Microsoft YaHei", heading="Microsoft YaHei")
    for number, (page, source) in enumerate(zip(spec["slides"], outline["slides"]), 1):
        title = ["四章试排样本", HEADING, "本次试排结束"][number - 1]
        points = list(names) if number == 2 else [title]
        source.update(action_title=title, page_type=["cover", "toc", "ending"][number - 1],
                      key_points=points, source_refs=[])
        page.update(action_title=title, template_layout_ref="", layout_decision={
            "mode": "manual", "reason": "固定封面或结尾", "layout_id": "grid"},
            blocks=[dict(block_id=f"b{i}", kind="text_card", content={"text": text})
                    for i, text in enumerate(points, 1)])
    prepare_duties(deck, outline, spec, mode="strict_template")
    page = outline["slides"][1]
    page["key_points"] = list(names)
    for field in ["must_show", "prediction_answers", "speaker_notes_hint"]:
        page.pop(field)
    spec["slides"][1].pop("layout_decision")
    spec["slides"][1]["blocks"][0]["content"].pop("answer")
    calibration = deck / "01_sources/toc.json"
    geo = a.read(calibration)
    for slot in geo["layout"]["slots"]:
        slot["rect"][2] = 310
        slot["padding"] = [0, 9.6, 0, 9.6]
    write(calibration, geo)
    if prepare:
        prepare(deck, outline, spec)


def run(module, args, capsys, expected=0):
    status = module.main([*map(str, args), "--json"])
    stdout = capsys.readouterr().out
    assert status == expected, stdout
    return json.loads(stdout)


def fit(deck, capsys, style=None):
    directory = deck / "04_slides/measurements"
    directory.mkdir(parents=True, exist_ok=True)
    args = ["measure", deck, "--slide", 2, "--output", directory / "fit.json"]
    if style:
        args += ["--style", write(deck / "style.json", style)]
    return run(layout_fit, args, capsys)


def select(deck, capsys, expected=0):
    return run(layout_decision, [deck, "--slide", 2, "--select", "15", "--report",
                                 deck / "04_slides/measurements/fit.json", "--reason", "四章依次落版"],
               capsys, expected)


def handoff(deck, capsys, expected=0):
    return run(layout_decision, [deck, "--slide", 2, "--handoff"], capsys, expected)


@pytest.fixture
def toc(tmp_path, outline, spec, upstream, capsys):
    return make_toc(tmp_path, outline, spec, upstream, capsys)


def test_no_assignment_only_handoff(toc, capsys):
    report = toc / "04_slides/measurements/fit.json"
    report.parent.mkdir(parents=True, exist_ok=True)
    write(report, {"status": "candidates", "candidates": [{"layout_id": "15",
                   "assignments": {f"s{i}": f"b{i}" for i in range(1, 5)},
                   "template_layout_ref": "layouts/layout_15.svg"}], "rejected": []})
    before = (toc / "03_spec.json").read_bytes()
    select(toc, capsys, expected=1)
    assert (toc / "03_spec.json").read_bytes() == before
    handoff(toc, capsys, expected=1)


def test_measure_select_and_reopen_each_slot(toc, capsys):
    report = fit(toc, capsys)
    row = report["candidates"][0]
    assert row["title_slot"]["text"] == HEADING
    assert [slot["text"] for slot in row["slots"]] == TITLES
    assert row["overflow_lines"] == 0
    select(toc, capsys)
    assert not validate.validate_spec(toc / "03_spec.json")
    packet = handoff(toc, capsys)
    assert packet["measurement"]["slots"] == row["slots"]
    assert len(packet["layout_decision"]["assignments"]) == 4


@pytest.mark.parametrize(("names", "code"), [(TITLES[:3], "SLOT_UNFILLED"),
                           (TITLES + ["课堂练习"], "SLOT_OVERFLOW"),
                           (TITLES + [HEADING], "SLOT_OVERFLOW"),
                           ([LONG, *TITLES[1:]], "TYPESET"),
                           (["氧从哪里来\U0010ffff", *TITLES[1:]], "MISSING_GLYPH")])
def test_report_pinpoints_unusable_copy(tmp_path, outline, spec, upstream, capsys, names, code):
    deck = make_toc(tmp_path, outline, spec, upstream, capsys, names)
    row = fit(deck, capsys)["rejected"][0]
    assert row["code"] == code
    if code == "SLOT_OVERFLOW":
        assert row["conflict_blocks"] == ["b5"]
    if code == "TYPESET":
        assert row["conflict_blocks"] == ["b1"] and row["slots"][0]["overflow_lines"] == 2
    select(deck, capsys, expected=1)


def test_alias_weight_and_fallback_are_explicit(toc, capsys):
    if not font_is_installed("思源宋体 CN Heavy", get_installed_windows_fonts()):
        pytest.skip("Optional localized Source Han Serif CN Heavy face absent")
    reports = []
    for name in ("思源宋体 CN Heavy", "Source Han Serif CN Heavy"):
        style = {"body": {"family": name, "weight": 900}, "substitution_reason": "指定同一份对照字体"}
        result = fit(toc, capsys, style)
        reports.append(result["fonts"]["body"])
        assert result["request"]["substitution_reason"] == "指定同一份对照字体"
    assert reports[0]["sha256"] == reports[1]["sha256"] and reports[1]["weight"] == 900
    style["body"]["weight"] = 400
    assert fit(toc, capsys, style)["rejected"][0]["code"] == "FONT_WEIGHT"


@pytest.mark.parametrize(("name", "code"), [("Unknown-X-404", "MISSING_FONT"), ("msyh", "FONT_UNRESOLVED")])
def test_missing_vs_unresolved(toc, capsys, name, code):
    result = fit(toc, capsys, {"body": {"family": name}, "substitution_reason": "显式替代测试"})
    assert result["rejected"][0]["code"] == code


@pytest.mark.parametrize("field", ["title", "body", "canvas", "source", "font", "media", "report"])
def test_changed_inputs_cannot_reach_handoff(toc, capsys, field, monkeypatch):
    path = toc / "03_spec.json"
    if field == "font":
        copy = toc / "face.ttc"
        shutil.copyfile(next(iter(typeset._font_paths("Microsoft YaHei"))), copy)
        monkeypatch.setattr(typeset, "_font_paths", lambda _: [copy])
    fit(toc, capsys)
    select(toc, capsys)
    design = a.read(path)
    page = design["slides"][1]
    if field == "title":
        page["action_title"] += "更改标题"
    elif field == "body":
        page["blocks"][0]["content"]["text"] = LONG
    elif field == "canvas":
        design["canvas"].update(width_px=1920, height_px=1080)
    elif field == "source":
        original = toc / "01_sources/templates/试点/layouts/layout_15.svg"
        original.write_bytes(original.read_bytes() + b"\n")
    elif field == "font":
        copy.write_bytes(copy.read_bytes() + b"\n")
    elif field == "media":
        image = toc / "01_sources/templates/试点/assets/logo.png"
        image.write_bytes(image.read_bytes() + b"\n")
    else:
        stored = toc / "04_slides/measurements" / (page["layout_decision"]["report_sha256"] + ".json")
        write(stored, {"status": "candidates"})
    write(path, design)
    handoff(toc, capsys, expected=1)
    assert validate.validate_spec(path)


def test_explicit_substitution_and_independent_title_overflow(toc, capsys):
    row = fit(toc, capsys, {"body": {"family": "Arial"}})["rejected"][0]
    assert row["code"] == "FONT_SUBSTITUTION"
    row = fit(toc, capsys, {"title": {"size_px": 76}})["rejected"][0]
    assert row["code"] == "TYPESET" and row["conflict_blocks"] == ["title"]
    assert not any(slot["issues"] for slot in row["slots"])


def test_payload_cannot_hide_old_chapter_in_an_unrelated_property(toc, capsys):
    path = toc / "03_spec.json"
    plan = a.read(path)
    content = plan["slides"][1]["blocks"][0]["content"]
    content.update(text="另填的章名", extra=content["text"])
    write(path, plan)
    result = run(layout_fit, ["measure", toc, "--slide", 2], capsys, expected=1)
    assert "b1" in result["error"]


def test_manual_cannot_bypass_measured_selection(toc, capsys):
    run(layout_decision, [toc, "--slide", 2, "--manual", "15", "--reason", "结构已配齐"],
        capsys, expected=1)


def test_stale_fit_cannot_be_reused_after_media_changes(toc, capsys):
    from PIL import Image
    from scripts import media_slots
    from hashlib import sha256
    path = toc / "03_spec.json"
    image = toc / "04_slides/assets/photo.png"
    image.parent.mkdir(parents=True, exist_ok=True)
    design = a.read(path)
    for color in ["navy", "red"]:
        Image.new("RGB", (500, 320), color).save(image)
        key = sha256(image.read_bytes()).hexdigest()
        slot = dict(slot_id="img", acquisition_mode="local_asset", aspect_ratio="16:9",
                    fallback_mode="vector_only", raw_sha256=key, final_sha256=key,
                    resolved_asset_path="04_slides/assets/photo.png", cache_key=key)
        design["slides"][1]["image_slots"] = [slot]
        write(path, design)
        media_slots.save_records(toc, "media", [
            dict(slide_number=2, slot_id="img", source_type="local", source="sample.png",
                 relative_path=slot["resolved_asset_path"], raw_sha256=key, final_sha256=key, cache_key=key)])
        if color == "navy":
            fit(toc, capsys)
    select(toc, capsys, expected=1)
    fit(toc, capsys)
    select(toc, capsys)
    assert handoff(toc, capsys)["image_slots"][0]["final_sha256"] == key
