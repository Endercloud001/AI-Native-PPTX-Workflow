"""T11–T12: real font measurements and pre-authoring proofs, no PPTX required."""
import json
from pathlib import Path
import subprocess
import sys

from PIL import Image
import pytest

from scripts.ppt_master_runtime import font_is_installed, get_installed_windows_fonts


ROOT = Path(__file__).resolve().parents[1]
TEXT = ["识别请求，只读用户输入", "拟定步骤，尚未执行",
        "首次调用外部工具，仍须人工授权", "汇总执行结果，保留操作记录"]
HAS_FONT = font_is_installed("Microsoft YaHei", get_installed_windows_fonts())
windows_font = pytest.mark.skipif(not HAS_FONT, reason="Requires installed Microsoft YaHei")


def cli(*args):
    result = subprocess.run([sys.executable, "-X", "utf8", ROOT / "scripts/layout_fit.py",
                             *args, "--json"], capture_output=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


@windows_font
def test_three_independent_proofs_keep_the_exact_four_stage_text(tmp_path):
    report = cli("--trials", tmp_path)
    assert report["status"] == "candidates"
    rows = {row["layout_id"]: row for row in report["candidates"] + report["rejected"]}
    assert set(rows) == {"axis", "columns", "stage_table"}
    assert "selected" not in report
    for name, row in rows.items():
        assert row["reason"] and "template_layout_ref" not in row
        assert json.loads((tmp_path / f"{name}.json").read_text("utf-8")) == row
        assert [slot["text"] for slot in row["slots"]] == TEXT
        with Image.open(tmp_path / f"{name}.png") as im:
            assert im.size == (1280, 720)
            assert im.convert("L").getextrema()[0] < 90


@windows_font
def test_true_width_rejects_only_the_third_column_and_accepts_a_full_axis_line(tmp_path):
    report = cli("--trials", tmp_path)
    assert [row["layout_id"] for row in report["rejected"]] == ["columns"]
    columns, = report["rejected"]
    assert columns["conflict_blocks"] == ["stage-3"] and columns["overflow_lines"] == 1
    third = columns["slots"][2]
    assert third["usable_width_px"] == 208
    assert (third["required_lines"], third["max_lines"], third["overflow_lines"]) == (3, 2, 1)
    assert [line["text"] for line in third["lines"]] == ["首次调用", "外部工具，", "仍须人工授权"]
    assert "LINE_OVERFLOW" in third["issues"]
    axis = next(row for row in report["candidates"] if row["layout_id"] == "axis")
    line = axis["slots"][2]["lines"][0]
    assert line["text"] == "首次调用外部工具，"
    assert line["width_px"] == axis["slots"][2]["usable_width_px"] == 252
    assert not axis["conflict_blocks"] and axis["overflow_lines"] == 0


def request(tmp_path, texts=TEXT, **style):
    source = tmp_path / "request.json"
    data = {"reading_task": "locate_events", "relation": "chronological",
            "canvas": {"width_px": 1280, "height_px": 720},
            "typography": {"family": "Microsoft YaHei", "size_px": 28, "weight": 400, **style},
            "blocks": [{"block_id": f"B{i}", "content": {"text": t, "date": str(2020 + i)}}
                       for i, t in enumerate(texts, 1)]}
    source.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return source


def test_missing_font_stays_unmeasured_instead_of_silently_substituting_a_face(tmp_path):
    source = request(tmp_path, family="MissingFooFaceForT11")
    report = cli(source, "--trials", tmp_path / "out")
    assert report["status"] == "pending_review"
    assert not report["candidates"] and not report["rejected"]
    assert len(report["pending_review"]) == 3
    for row in report["pending_review"]:
        assert row["code"] == "MISSING_FONT" and "MissingFooFaceForT11" in row["reason"]
        assert row["overflow_lines"] is None
    assert not list((tmp_path / "out").glob("*.png"))


@windows_font
def test_font_changes_remeasure_the_supplied_mixed_text_without_rewriting_it(tmp_path):
    texts = ["OpenAI API 中英", *TEXT[1:]]
    widths = []
    for size, weight in [(22, 400), (28, 400), (28, 700)]:
        source = request(tmp_path, texts, size_px=size, weight=weight)
        before = source.read_bytes()
        report = cli(source, "--trials", tmp_path / "out")
        assert source.read_bytes() == before
        table = next(row for row in report["candidates"] if row["layout_id"] == "stage_table")
        assert table["slots"][0]["lines"][0]["text"] == texts[0]
        assert table["slots"][0]["block_id"] == "B1"
        assert table["typography"]["weight"] == weight
        widths.append(table["slots"][0]["lines"][0]["width_px"])
        columns = next(row for row in report["candidates"] + report["rejected"]
                       if row["layout_id"] == "columns")
        assert columns["slots"][2]["required_lines"] == (2 if size == 22 else 3)
    assert widths[0] < widths[1] < widths[2]


def make_axis(tmp_path):
    folder = tmp_path / "templates" / "geometry"
    (folder / "layouts").mkdir(parents=True)
    (folder / "catalog.md").write_text("# Test", encoding="utf-8")
    canvas = {"width_px": 1280, "height_px": 720}
    (folder / "brand.json").write_text(json.dumps({"template_name": "geometry", "canvas": canvas}),
                                       encoding="utf-8")
    (folder / "layouts/example.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
        '<path d="M32 300H984" stroke="black"/></svg>', encoding="utf-8")
    slots = [{"slot_id": f"N{i+1}", "rect": [32 + i * 240, 320, 220, 92],
              "padding": [6, 10, 6, 10], "baseline": 330 if i == 1 else 360,
              "max_lines": 2} for i in range(4)]
    layout = {"layout_id": "local-axis", "reading_task": "locate_events", "relation": "chronological",
              "template_layout_ref": "layouts/example.svg", "slots": slots,
              "main_visual": [32, 300, 952, 2], "reserved": [[517, 340, 30, 30]]}
    (folder / "layout_capacity.json").write_text(json.dumps({"canvas": canvas, "layouts": [layout]}),
                                                encoding="utf-8")
    return folder.parent


@windows_font
def test_local_proof_reports_next_node_baseline_reserved_area_and_broken_word(tmp_path):
    root = make_axis(tmp_path)
    source = request(tmp_path, ["ExtraordinaryRequestIdentifier", "进展", "对照", "背景事\n实"])
    data = json.loads(source.read_text(encoding="utf-8"))
    data["blocks"][3]["content"]["keep_together"] = ["背景事实"]
    source.write_text(json.dumps(data), encoding="utf-8")
    report = cli(source, "--templates-root", root, "--template", "geometry")
    assert report["status"] == "reflow" and not report["candidates"]
    row, = report["rejected"]
    assert row["conflict_blocks"] == ["B1", "B2", "B3", "B4"]
    first, second, third, fourth = row["slots"]
    assert {"WORD_BREAK", "WIDTH_OVERFLOW", "NODE_COLLISION"} <= set(first["issues"])
    assert first["lines"][0]["collides_with"] == ["N2"]
    assert "BASELINE" in second["issues"]
    assert "RESERVED" in third["issues"]
    assert "WORD_BREAK" in fourth["issues"] and "背景事实" in fourth["broken_words"]


@windows_font
def test_unavailable_glyph_does_not_turn_into_an_accepted_box(tmp_path):
    source = request(tmp_path, ["\U0010ffff", *TEXT[1:]])
    report = cli(source, "--trials", tmp_path / "proof")
    assert report["status"] == "pending_review" and not report["candidates"]
    assert all(item["code"] == "MISSING_GLYPH" and item["conflict_blocks"] == ["B1"]
               for item in report["pending_review"])


@windows_font
def test_a_style_only_request_reruns_the_fixed_exercise_without_dropping_words(tmp_path):
    source = tmp_path / "style.json"
    source.write_text('{"typography": {"size_px": 22}}', encoding="utf-8")
    report = cli(source, "--trials", tmp_path / "out")
    assert len(report["candidates"]) == 3
    columns = next(r for r in report["candidates"] if r["layout_id"] == "columns")
    assert [s["text"] for s in columns["slots"]] == TEXT
    assert [line["text"] for line in columns["slots"][2]["lines"]] == [
        "首次调用外部工具，", "仍须人工授权"]


@windows_font
def test_missing_face_after_a_successful_trial_does_not_leave_old_proofs(tmp_path):
    out = tmp_path / "proof"
    cli("--trials", out)
    other = out / "other.png"
    other.write_bytes(b"unrelated")
    cli(request(tmp_path, family="NoSuchTypeFace"), "--trials", out)
    assert list(out.glob("*.png")) == [other]


@pytest.mark.parametrize("style", [None, {"size_px": None}, {"line_height_px": 0},
                                   {"weight": "bold"}, {"family": " "}])
def test_bad_style_is_rejected_before_any_proofs_are_written(tmp_path, style):
    source = tmp_path / "style.json"
    source.write_text(json.dumps({"typography": style}), encoding="utf-8")
    out = tmp_path / "proof"
    run = subprocess.run([sys.executable, "-X", "utf8", ROOT / "scripts/layout_fit.py",
                          source, "--trials", out, "--json"], capture_output=True, encoding="utf-8")
    assert run.returncode == 1 and not run.stderr
    assert "typography" in json.loads(run.stdout)["error"]
    assert not out.exists()


@windows_font
def test_date_has_its_own_width_budget_even_when_the_event_fits(tmp_path):
    root = make_axis(tmp_path)
    capacity = root / "geometry/layout_capacity.json"
    data = json.loads(capacity.read_text(encoding="utf-8"))
    layout = data["layouts"][0]
    layout["slots"][0].update(date_rect=[32, 210, 48, 70], date_baseline=254)
    layout["slots"][1]["baseline"] = 360
    layout["reserved"] = []
    capacity.write_text(json.dumps(data), encoding="utf-8")
    source = request(tmp_path, ["甲", "乙", "丙", "丁"])
    report = cli(source, "--templates-root", root, "--template", "geometry")
    assert not report["candidates"]
    row, = report["rejected"]
    assert row["conflict_blocks"] == ["B1"]
    date = row["slots"][0]["date"]
    assert date["text"] == "2021" and "WIDTH_OVERFLOW" in date["issues"]


@pytest.mark.parametrize("protected", ["操作", ["不存在"], [""], None])
def test_invalid_protected_phrases_fail_at_the_request_boundary(tmp_path, protected):
    source = request(tmp_path)
    data = json.loads(source.read_text(encoding="utf-8"))
    data["blocks"][0]["content"]["keep_together"] = protected
    source.write_text(json.dumps(data), encoding="utf-8")
    result = subprocess.run([sys.executable, "-X", "utf8", ROOT / "scripts/layout_fit.py",
                             source, "--trials", tmp_path / "out", "--json"],
                            capture_output=True, encoding="utf-8")
    assert result.returncode == 1 and not result.stderr
    assert "keep_together" in json.loads(result.stdout)["error"]


@windows_font
def test_body_and_date_on_one_node_cannot_cover_each_other(tmp_path):
    root = make_axis(tmp_path)
    capacity = root / "geometry/layout_capacity.json"
    data = json.loads(capacity.read_text(encoding="utf-8"))
    layout = data["layouts"][0]
    first = layout["slots"][0]
    first.update(date_rect=first["rect"], date_baseline=360)
    layout["slots"][1]["baseline"] = 360
    layout["reserved"] = []
    capacity.write_text(json.dumps(data), encoding="utf-8")
    source = request(tmp_path, ["Alpha", "Beta", "Gamma", "Delta"])
    report = cli(source, "--templates-root", root)
    assert not report["candidates"]
    assert "DATE_COLLISION" in report["rejected"][0]["slots"][0]["issues"]


@windows_font
def test_each_occurrence_of_a_phrase_must_survive_the_line_breaks(tmp_path):
    source = request(tmp_path, ["abc ab\nc", "bar", "baz", "qux"])
    data = json.loads(source.read_text(encoding="utf-8"))
    data["blocks"][0]["content"]["keep_together"] = ["abc"]
    source.write_text(json.dumps(data), encoding="utf-8")
    report = cli(source, "--trials", tmp_path / "out")
    assert report["status"] == "reflow" and len(report["rejected"]) == 3
    assert all(row["slots"][0]["broken_words"] == ["abc"] for row in report["rejected"])


@windows_font
def test_protecting_a_prefix_cannot_split_an_english_identifier(tmp_path):
    source = request(tmp_path, ["OpenAIRequestID", "verb", "flow", "table"])
    data = json.loads(source.read_text(encoding="utf-8"))
    data["blocks"][0]["content"]["keep_together"] = ["OpenAI"]
    source.write_text(json.dumps(data), encoding="utf-8")
    report = cli(source, "--trials", tmp_path / "out")
    columns = next(row for row in report["rejected"] if row["layout_id"] == "columns")
    assert "OpenAIRequestID" in columns["slots"][0]["broken_words"]
