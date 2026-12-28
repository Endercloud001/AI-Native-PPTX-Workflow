"""T03/T04. Bind a real host export to its source pages and exact package."""
import json
from pathlib import Path

from PIL import Image
import pytest

from scripts import render_qa, validate
from test_v5_01_build import build, project
from test_e2e_workflow import _run_cli


def ready(deck, ok):
    result = _run_cli("validate.py", "qa", deck, "--for-review", "--json")
    assert (result.returncode == 0) == ok, result.stdout
    return json.loads(result.stdout)["errors"]


def test_v5_01_live_pilot_is_current_only_once(tmp_path, monkeypatch):
    deck, spec = project(tmp_path, 9, [9, 1, 7, 7])
    package = build(deck, "--pilot")
    path = Path(package["pptx_path"])
    out = deck / "05_qa"
    result = _run_cli("render_qa.py", path, "--out-dir", out, "--json")
    assert not result.returncode, result.stdout
    report = json.loads(result.stdout)
    assert report["build_id"] == package["build_id"]
    assert report["purpose"] == "pilot" and report["status"] == "pending_visual_review"
    assert [p["slide_number"] for p in report["pages"]] == [1, 7, 9]
    assert {w["slide_number"] for w in report["static_warnings"]} >= {7}
    assert validate.validate_qa(deck)
    ready(deck, True)
    with monkeypatch.context() as context:
        context.chdir(tmp_path)
        assert validate.main(["qa", deck.name, "--for-review", "--json"]) == 0
    with Image.open(out / "contact_sheet.png") as sheet:
        for i, page in enumerate(report["pages"]):
            x, y = 16 + (i % 2)*496, 80 + (i // 2)*318
            with Image.open(out / page["png_path"]) as png:
                expected = png.convert("RGB").resize((480, 270), Image.Resampling.LANCZOS)
                assert sheet.crop((x, y, x+480, y+270)).tobytes() == expected.tobytes()
    for target in [out / report["pages"][1]["png_path"], out / "contact_sheet.png", path]:
        original = target.read_bytes()
        if target.suffix == ".png":
            with Image.open(target) as im:
                changed = im.convert("RGB")
            r, g, b = changed.getpixel((1, 1))
            changed.putpixel((1, 1), (r ^ 1, g, b))
            changed.save(target)
        else:
            target.write_bytes(original + b"!")
        assert target.name in str(ready(deck, False))
        target.write_bytes(original)
    rp = out / "qa_report.json"
    original = rp.read_bytes()
    report["pages"].reverse()
    rp.write_text(json.dumps(report), encoding="utf8")
    ready(deck, False)
    rp.write_bytes(original)
    second = render_qa.render_qa(path, out_dir=out)
    assert second["render_id"] != report["render_id"]
    current = rp.read_bytes()
    rp.write_bytes(original)
    assert "render_id" in str(ready(deck, False))
    rp.write_bytes(current)
    def failure(*args):
        raise RuntimeError("host failed")
    monkeypatch.setattr("scripts.page_export.render_com", failure)
    with pytest.raises(RuntimeError, match="host failed"):
        render_qa.render_qa(path, out_dir=out, renderer="powerpoint")
    ready(deck, False)
    states = [json.loads(p.read_text("utf8")) for p in (deck / "06_output/review/renders").glob("*.json")]
    assert any(s.get("status") == "failed" and s["attempted_renderers"] == ["powerpoint_com"]
               for s in states)


def test_v5_01_preview_and_loose_package_remain_diagnostic(tmp_path, monkeypatch):
    from test_render_qa import fake_export
    deck, _ = project(tmp_path)
    preview = build(deck, "--slides", "1,3")
    package = Path(preview["pptx_path"])
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    for path, purpose in [(package, "preview"), (deck / "06_output/other.pptx", "diagnostic")]:
        if path != package:
            path.write_bytes(package.read_bytes())
        report = render_qa.render_qa(path, out_dir=deck / "05_qa", renderer="libreoffice")
        assert report["purpose"] == purpose
        assert validate.validate_qa(deck, allow_pending=True) == []
        assert validate.validate_qa(deck)
        ready(deck, False)


def test_v5_01_direct_nested_pilot_maps_issue_to_original(tmp_path, monkeypatch):
    from test_render_qa import fake_export

    deck, _ = project(tmp_path, 7, [7, 1])
    (deck / "01_sources").mkdir()
    (deck / "01_sources/KEY_FACTS_ANCHOR.md").write_text("Synthetic", encoding="utf8")
    package = deck / "06_output/samples/nested.pptx"
    build(deck, "--pilot", "--output", package)
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    report = render_qa.render_qa(package, renderer="libreoffice")
    assert report["purpose"] == "pilot" and report["pages"][1]["slide_number"] == 7
    ready(deck, True)
    from test_v5_01_review import packet_for, review_data
    review = review_data(packet_for(deck))
    review["pages"][1]["issues"] = ["check"]
    review["dispositions"] = [dict(issue_id="check", code="FM-06", slide_number=7,
        description="Check crowding", action="open", reason="Review density", recheck="Too crowded")]
    review_path = deck / "review.json"
    review_path.write_text(json.dumps(review), encoding="utf8")
    updated = render_qa.record_visual_review(package, review_file=review_path, render_id=report["render_id"])
    assert updated["pages"][1]["issues"][0]["code"] == "FM-06"
    with pytest.raises(ValueError):
        render_qa.record_visual_review(deck, clear_slides=[2])
    wrong = package.with_name("another.pptx")
    wrong.write_bytes(package.read_bytes())
    with pytest.raises(ValueError, match="different"):
        render_qa.record_visual_review(wrong, out_dir=deck / "05_qa", summary="wrong")


def test_v5_01_reject_other_qa_directory(tmp_path, monkeypatch):
    from test_render_qa import fake_export
    deck, _ = project(tmp_path)
    package = Path(build(deck, "--pilot")["pptx_path"])
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    other = tmp_path / "other/05_qa"
    with pytest.raises(ValueError, match="outside"):
        render_qa.render_qa(package, out_dir=other, renderer="libreoffice")
    assert not other.exists()


def test_v5_01_same_path_uses_most_recent_build_purpose(tmp_path, monkeypatch):
    from test_render_qa import fake_export
    deck, _ = project(tmp_path)
    package = Path(build(deck, "--pilot")["pptx_path"])
    build(deck, "--slides", "1,3", "--output", package)
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    report = render_qa.render_qa(package, renderer="libreoffice")
    assert report["purpose"] == "preview"
    ready(deck, False)
