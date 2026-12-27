"""T21 synthetic CLI checks only. No host render or human reading is claimed."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.util import Pt
import pytest


CLI = Path(__file__).resolve().parents[1] / "scripts/density_holdout.py"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return sha(path)


def run(root, study, *args, code=0):
    path = root / "judgments.json"
    write(path, study)
    result = subprocess.run([sys.executable, "-X", "utf8", CLI, path, "--json", *args],
                            capture_output=True, encoding="utf-8")
    assert result.returncode == code and not result.stderr, result.stdout + result.stderr
    return json.loads(result.stdout)


@pytest.fixture
def study(tmp_path):
    """Construct four different signal/reading pairs, including a single-signal table."""
    talk = Presentation()
    pages = []
    (tmp_path / "pages").mkdir()
    for number, (objects, length, size, judgment, feedback) in enumerate([
        (30, 20, 11, "crowded", "正文挤进页脚"),
        (35, 2, 14, "readable_table", "六行共用表头，按列对齐"),
        (3, 10, 14, "crowded", "三段说明挤在同一角落"),
        (1, 8, 20, "readable", "只有一条标题"),
    ], 1):
        slide = talk.slides.add_slide(talk.slide_layouts[6])
        for i in range(objects):
            shape = slide.shapes.add_textbox(Pt(i % 5 * 130), Pt(i // 5 * 60), Pt(124), Pt(54))
            run = shape.text_frame.paragraphs[0].add_run()
            run.text = "甲" * length
            run.font.size = Pt(size)
        image = f"pages/slide_{number:02d}.png"
        png = Image.new("RGB", (160, 90), "white")
        ImageDraw.Draw(png).rectangle((1, 1, number * 12, 10), fill="black")
        png.save(tmp_path / image)
        pages.append(dict(slide_number=number, image=image, image_sha256=sha(tmp_path / image),
                          judgment=judgment, feedback=feedback))
    package = tmp_path / "讲稿.pptx"
    talk.save(package)
    return dict(study_id="T21-fixture", source="synthetic CLI regression", held_out=True,
                independent=True, reviewer=dict(id="fixture", kind="agent"), renderer="wps",
                package=package.name, package_sha256=sha(package), pages=pages)


def test_original_pages_show_both_review_rules_and_all_four_outcomes(tmp_path, study):
    output = tmp_path / "counts.json"
    report = run(tmp_path, study, "--output", output)
    assert report == json.loads(output.read_text(encoding="utf-8"))
    assert report["study_id"] == "T21-fixture" and report["source"] == study["source"]
    assert report["judgments_sha256"] == sha(tmp_path / "judgments.json")
    assert report["package_sha256"] == sha(tmp_path / "讲稿.pptx")
    assert report["advisory_only"] and not report["release_authority"]
    assert not report["human_attested"] and report["reviewer"] == study["reviewer"]
    assert report["host_evidence"] == "declared_only"
    assert not {"status", "passed", "groups", "accuracy", "recommendation"} & report.keys()
    assert report["summary"]["any_signal"] == {
        "hit": {"count": 1, "slides": [1]}, "false_positive": {"count": 1, "slides": [2]},
        "missed": {"count": 1, "slides": [3]}, "true_negative": {"count": 1, "slides": [4]},
    }
    combined = report["summary"]["combined"]
    assert combined["false_positive"] == {"count": 0, "slides": []}
    assert combined["true_negative"] == {"count": 2, "slides": [2, 4]}
    first, table, missed, last = report["pages"]
    assert first["native"]["combined"] and first["native"]["non_whitespace_chars"] == 600
    assert first["native"]["small_runs"] == 30 and first["native"]["unknown_size_runs"] == 0
    assert table["native"]["signals"] == ["text_objects"] and table["native"]["text_objects"] == 35
    assert table["any_signal"] == "false_positive" and table["combined"] == "true_negative"
    assert table["feedback"] == "六行共用表头，按列对齐"
    assert missed["any_signal"] == "missed" and last["any_signal"] == "true_negative"
    assert missed["image_sha256"] == sha(tmp_path / "pages/slide_03.png")
    assert missed["display_px"] == [160, 90]


@pytest.mark.parametrize(("field", "bad"), [
    ("held_out", False), ("independent", 1), ("study_id", "  "), ("source", ""),
    ("renderer", "mock"), ("groups", {"axis": []}), ("accuracy", 1),
    ("reviewer", {"id": "", "kind": "agent"}),
    ("reviewer", {"id": "fixture", "kind": "human"}),
    ("reviewer", {"id": "fixture", "kind": "agent", "attestation": "mislabelled"}),
])
def test_requires_independent_provenance_and_rejects_trial_fields(tmp_path, study, field, bad):
    study[field] = bad
    error = run(tmp_path, study, code=2)
    assert field in error["error"] and "summary" not in error


@pytest.mark.parametrize(("field", "bad"), [
    ("slide_number", True), ("slide_number", 2), ("slide_number", 0),
    ("judgment", "fine"), ("feedback", " \t"), ("correct_ms", 50),
])
def test_each_original_page_has_one_specific_reading(tmp_path, study, field, bad):
    study["pages"][0][field] = bad
    assert field in run(tmp_path, study, code=2)["error"]


@pytest.mark.parametrize("missing", ["crowded", "readable_table"])
def test_needs_crowded_pages_and_readable_tables(tmp_path, study, missing):
    for page in study["pages"]:
        if page["judgment"] == missing:
            page["judgment"] = "readable"
    assert missing in run(tmp_path, study, code=2)["error"]


def test_omitted_slide_cannot_hide_a_miss(tmp_path, study):
    study["pages"].pop()
    assert "pages" in run(tmp_path, study, code=2)["error"]


@pytest.mark.parametrize("field", ["package", "image"])
def test_replacing_an_evidence_file_invalidates_the_reading(tmp_path, study, field):
    path = tmp_path / (study["package"] if field == "package" else study["pages"][1]["image"])
    path.write_bytes(path.read_bytes() + b"changed")
    output = tmp_path / "report.json"
    assert f"{field}_sha256" in run(tmp_path, study, "--output", output, code=2)["error"]
    assert not output.exists()


def test_page_two_cannot_borrow_page_one_even_with_its_hash(tmp_path, study):
    first, second = study["pages"][:2]
    second.update(image=first["image"], image_sha256=first["image_sha256"])
    assert "slide_02.png" in run(tmp_path, study, code=2)["error"]


@pytest.mark.parametrize("invalid", ["outside", "not_png", "blank", "wrong_size"])
def test_requires_local_nonblank_projection_at_a_consistent_size(tmp_path, study, invalid):
    page = study["pages"][-1]
    path = tmp_path / page["image"]
    if invalid == "outside":
        page["image"] = "../pages/slide_04.png"
    elif invalid == "not_png":
        path.write_bytes(b"example")
    elif invalid == "blank":
        Image.new("RGB", (160, 90), "white").save(path)
    else:
        with Image.open(tmp_path / study["pages"][0]["image"]) as png:
            png.resize((80, 45)).save(path)
    page["image_sha256"] = sha(path)
    error = run(tmp_path, study, code=2)["error"]
    assert "slide_04.png" in error
    assert {"outside": "relative", "not_png": "PNG", "blank": "blank", "wrong_size": "size"}[invalid] in error


def test_protects_the_reading_when_output_aliases_input(tmp_path, study):
    path = tmp_path / "judgments.json"
    assert "output" in run(tmp_path, study, "--output", path, code=2)["error"]
    assert json.loads(path.read_text(encoding="utf-8")) == study


@pytest.fixture
def qa(study):
    return dict(schema_version="1.1", purpose="diagnostic", render_id="a" * 32, renderer="wps_com",
                pptx_path=study["package"], pptx_sha256=study["package_sha256"], slide_count=4,
                fallback_warning="Synthetic WPS fixture", rendered_at="2026-01-01T00:00:00+00:00",
                contact_sheet_path="contact_sheet.png", status="pending_visual_review",
                p0_count=0, p1_count=0, checklist_ref="references/failure-modes-checklist.md",
                pages=[dict(slide_number=p["slide_number"], png_path=p["image"], issues=[],
                            png_sha256=p["image_sha256"], width=160, height=90, non_blank=True)
                       for p in study["pages"]])


def bind_qa(tmp_path, study, qa):
    study["qa_report"] = "qa_report.json"
    study["qa_report_sha256"] = write(tmp_path / "qa_report.json", qa)


@pytest.mark.parametrize("missing", ["schema_version", "rendered_at", "pptx_path", "issues"])
def test_a_partial_manifest_is_not_a_render_report(tmp_path, study, qa, missing):
    record = qa["pages"][0] if missing == "issues" else qa
    del record[missing]
    bind_qa(tmp_path, study, qa)
    assert missing in run(tmp_path, study, code=2)["error"]


def test_a_consistently_rehashed_4_3_export_cannot_come_from_render_qa(tmp_path, study, qa):
    for page, record in zip(study["pages"], qa["pages"], strict=True):
        path = tmp_path / page["image"]
        with Image.open(path) as png:
            resized = png.resize((160, 120))
        resized.save(path)
        page["image_sha256"] = record["png_sha256"] = sha(path)
        record["height"] = 120
    bind_qa(tmp_path, study, qa)
    assert "16:9" in run(tmp_path, study, code=2)["error"]


def test_matching_render_report_records_the_host_and_render_identity(tmp_path, study, qa):
    bind_qa(tmp_path, study, qa)
    report = run(tmp_path, study)
    assert report["host_evidence"] == "matched_qa_report"
    assert report["render_id"] == qa["render_id"] and report["renderer"] == "wps_com"
    assert report["qa_report_sha256"] == sha(tmp_path / "qa_report.json")
    assert not report["release_authority"] and "status" not in report


@pytest.mark.parametrize(("field", "bad"), [
    ("pptx_sha256", "0" * 64), ("renderer", "powerpoint_com"), ("render_id", " "),
    ("pptx_path", "other.pptx"), ("rendered_at", "not-a-time"),
    ("purpose", "pilot"), ("slide_count", 3), ("slide_number", True), ("width", 80),
    ("png_sha256", "0" * 64), ("png_path", "pages/slide_02.png"),
])
def test_even_a_rehashed_report_must_match_the_original_export(tmp_path, study, qa, field, bad):
    record = qa if field in qa else qa["pages"][0]
    record[field] = bad
    bind_qa(tmp_path, study, qa)
    assert field in run(tmp_path, study, code=2)["error"]


def test_custom_export_must_preserve_the_actual_package_snapshot(tmp_path, study, qa):
    out = tmp_path / "render"
    out.mkdir()
    for page, record in zip(study["pages"], qa["pages"], strict=True):
        page["image"] = "render/" + record["png_path"]
    (tmp_path / "pages").rename(out / "pages")
    snapshot = out / f"qa_input_{study['package_sha256'][:16]}.pptx"
    snapshot.write_bytes((tmp_path / study["package"]).read_bytes())
    qa["pptx_path"] = snapshot.name
    study["qa_report"] = "render/qa_report.json"
    study["qa_report_sha256"] = write(out / "qa_report.json", qa)
    assert run(tmp_path, study)["host_evidence"] == "matched_qa_report"
    snapshot.write_bytes(b"changed")
    assert "pptx_path" in run(tmp_path, study, code=2)["error"]


def test_changed_report_cannot_be_silently_replaced(tmp_path, study, qa):
    bind_qa(tmp_path, study, qa)
    qa["render_id"] = "b" * 32
    write(tmp_path / "qa_report.json", qa)
    assert "qa_report_sha256 mismatch" in run(tmp_path, study, code=2)["error"]


def test_duplicate_declarations_cannot_override_a_disqualifying_answer(tmp_path, study):
    entry = tmp_path / "ambiguous.json"
    entry.write_text('{"held_out": false, ' + json.dumps(study)[1:], encoding="utf-8")
    result = subprocess.run([sys.executable, "-X", "utf8", CLI, entry, "--json"],
                            capture_output=True, encoding="utf-8")
    assert result.returncode == 2 and not result.stderr
    assert "held_out" in json.loads(result.stdout)["error"]
