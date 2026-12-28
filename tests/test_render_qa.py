"""Stage 5 CLI contracts and live desktop integration."""
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from pptx import Presentation

from scripts import render_qa as qa
from scripts import validate
from scripts.ppt_master_runtime import convert_svgs_to_native_pptx


@pytest.fixture
def deck(tmp_path):
    slides = tmp_path / "04_slides"
    slides.mkdir()
    files = []
    for n, color in enumerate(("#12679a", "#804120"), 1):
        path = slides / f"slide_{n:02d}.svg"
        path.write_text(f"""<svg xmlns="http://www.w3.org/2000/svg" width="1280"
            height="720" viewBox="0 0 1280 720">
          <rect width="1280" height="720" fill="#ffffff"/>
          <rect x="60" y="70" width="1160" height="560" fill="{color}"/>
          <text x="120" y="230" font-family="Arial" font-size="72" fill="#ffffff">Page {n}</text>
        </svg>""", encoding="utf-8")
        files.append(path)
    path = tmp_path / "06_output/deck.pptx"
    convert_svgs_to_native_pptx(files, path)
    return path


@pytest.mark.skipif(sys.platform != "win32", reason="live desktop integration on Windows")
def test_native_deck_auto_export_and_unlock(deck, tmp_path):
    import win32com.client

    def office_pids():
        query = "SELECT ProcessId FROM Win32_Process WHERE Name='wpp.exe' OR Name='POWERPNT.EXE'"
        return {p.ProcessId for p in win32com.client.GetObject("winmgmts:").ExecQuery(query)}

    before = office_pids()
    assert len(Presentation(deck).slides) == 2
    cli = [sys.executable, qa.__file__, str(tmp_path), "--renderer", "auto", "--json"]
    result = subprocess.run(cli, capture_output=True, timeout=150)
    assert result.returncode == 0, (result.stdout, result.stderr)
    deck.unlink()
    assert not office_pids() - before
    out = tmp_path / "05_qa"
    report = json.loads((out / "qa_report.json").read_text("utf-8"))
    assert report == json.loads(result.stdout)
    assert report["schema_version"] == "1.1"
    assert report["pptx_path"] == "../06_output/deck.pptx"
    assert report["renderer"] in qa.ENGINES.values()
    assert bool(report["fallback_warning"]) == (report["renderer"] != "powerpoint_com")
    assert datetime.fromisoformat(report["rendered_at"]).tzinfo
    assert report["slide_count"] == len(report["pages"]) == 2
    assert report["status"] == "pending_visual_review"
    assert report["p0_count"] == report["p1_count"] == 0
    assert report["checklist_ref"] == "references/failure-modes-checklist.md"
    assert len(list((out / "pages").glob("*.png"))) == 2
    for n, record in enumerate(report["pages"], 1):
        path = out / "pages" / f"slide_{n:02d}.png"
        assert record == dict(slide_number=n, png_path=f"pages/{path.name}", width=1920,
                              height=1080, non_blank=True, issues=[], png_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        with Image.open(path) as image:
            assert image.format == "PNG" and image.size == (1920, 1080)
            assert image.convert("RGB").getcolors(2) is None
            red, _, blue = image.convert("RGB").getpixel((960, 540))
            assert (blue > red) == (n == 1)
    assert report["contact_sheet_path"] == "contact_sheet.png"
    with Image.open(out / report["contact_sheet_path"]) as sheet:
        assert sheet.size == (1008, 398)
        sheet.verify()


def fake_export(source, pages, width, height, timeout):
    for n in (1, 2):
        image = Image.new("RGB", (width, height), "white")
        ImageDraw.Draw(image).rectangle((0, 0, 30, 30), fill="black")
        image.save(pages / f"slide_{n:02d}.png")


def test_reviewed_deck_survives_move(monkeypatch, deck, tmp_path):
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    original = tmp_path / "original"
    original.mkdir()
    shutil.move(deck.parent, original / "06_output")
    report = qa.render_qa(original, renderer="libreoffice", width=320, height=180)
    assert report["pptx_path"] == "../06_output/deck.pptx"
    assert report["contact_sheet_path"] == "contact_sheet.png"
    assert [p["png_path"] for p in report["pages"]] == ["pages/slide_01.png", "pages/slide_02.png"]
    assert qa.main([str(original), "--record-review", "--status", "passed"]) == 1
    moved = tmp_path / "迁移后 deck"
    shutil.move(original, moved)
    reviewed = json.loads((moved / "05_qa/qa_report.json").read_text("utf-8"))
    for field in ("pptx_path", "contact_sheet_path", "pages"):
        assert reviewed[field] == report[field]
    result = subprocess.run([sys.executable, validate.__file__, "qa", str(moved), "--allow-pending", "--json"],
                            capture_output=True, timeout=30)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert json.loads(result.stdout)["ok"]


def test_custom_out_keeps_external_pptx_in_scope(monkeypatch, deck, tmp_path):
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    out = tmp_path / "custom"
    out.mkdir()
    existing = out / deck.name
    existing.write_bytes(b"unrelated")
    report = qa.render_qa(deck, out_dir=out, renderer="libreoffice", width=320, height=180)
    saved = out / report["pptx_path"]
    assert saved.parent == out and not Path(report["pptx_path"]).is_absolute()
    assert saved.read_bytes() == deck.read_bytes()
    assert existing.read_bytes() == b"unrelated"
    rerun = qa.render_qa(deck, out_dir=out, renderer="libreoffice", width=320, height=180)
    assert rerun["pptx_path"] == report["pptx_path"]
    deck.unlink()
    assert validate.validate_qa(out, allow_pending=True) == []


def test_custom_out_snapshot_does_not_overwrite_conflicting_file(deck, tmp_path):
    out = tmp_path / "custom"
    out.mkdir()
    snapshot = out / qa._report_pptx_path(deck, out, deck)
    snapshot.write_bytes(b"unrelated")
    with pytest.raises(FileExistsError):
        qa._report_pptx_path(deck, out, deck)
    assert snapshot.read_bytes() == b"unrelated"


@pytest.mark.parametrize("mode,available,expected", [
    ("auto", "powerpoint", "powerpoint_com"),
    ("auto", "wps", "wps_com"),
    ("auto", None, "libreoffice_fallback"),
    ("libreoffice", None, "libreoffice_fallback"),
    ("wps", "wps", "wps_com"),
])
def test_renderer_selection(monkeypatch, deck, tmp_path, mode, available, expected):
    def office(engine, *args):
        if mode != "auto":
            assert engine == mode
        if engine == available or (engine == "wps" and available == "powerpoint"):
            return fake_export(*args)
        raise qa.RendererUnavailable(engine)

    monkeypatch.setattr("scripts.page_export.render_com", office)
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    out = tmp_path / "custom"
    (out / "pages").mkdir(parents=True)
    (out / "pages/slide_03.png").touch()
    assert qa.main([str(deck), "--renderer", mode, "--out-dir", str(out),
                    "--width", "320", "--height", "180"]) == 0
    report = json.loads((out / "qa_report.json").read_text("utf-8"))
    assert report["renderer"] == expected
    assert bool(report["fallback_warning"]) == (expected != "powerpoint_com")
    assert not (out / "pages/slide_03.png").exists()


def test_explicit_powerpoint_no_fallback(monkeypatch, deck, capsys):
    def office(engine, *args):
        if engine == "powerpoint":
            raise qa.RendererUnavailable("PowerPoint unavailable")
        fake_export(*args)

    monkeypatch.setattr("scripts.page_export.render_com", office)
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    assert qa.main([str(deck), "--renderer", "powerpoint", "--json"]) == 1
    captured = capsys.readouterr()
    assert "PowerPoint unavailable" in captured.err
    assert not json.loads(captured.out)["ok"]
    assert not (deck.parent / "05_qa/qa_report.json").exists()


@pytest.mark.parametrize("error", ["missing", "extra", "blank", "size"])
def test_reject_bad_exports(monkeypatch, deck, error):
    def export(source, pages, *args):
        fake_export(source, pages, *args)
        path = pages / "slide_02.png"
        if error == "missing":
            path.unlink()
        elif error == "extra":
            (pages / "slide_03.png").touch()
        else:
            Image.new("RGB", (320, 180) if error == "blank" else (12, 12)).save(path)

    monkeypatch.setattr("scripts.page_export.render_libreoffice", export)
    with pytest.raises(RuntimeError, match="blank|exactly|size"):
        qa.render_qa(deck, renderer="libreoffice", width=320, height=180)
    assert not (deck.parent / "05_qa/qa_report.json").exists()


@pytest.mark.parametrize("count,size,cols", [
    (1, (512, 398), 1), (2, (1008, 398), 2), (5, (1504, 716), 3),
])
def test_contact_sheet(tmp_path, count, size, cols):
    paths = []
    for i in range(count):
        paths.append(tmp_path / f"{i}.png")
        Image.new("RGB", (320, 180), (30*i, 100, 80)).save(paths[-1])
    output = tmp_path / "sheet.png"
    qa.make_contact_sheet(paths, output, "Native deck", "wps_com")
    with Image.open(output) as sheet:
        assert sheet.size == size
        assert sheet.crop((0, 0, size[0], 64)).getcolors(2) is None
        badges = set()
        for i in range(count):
            x, y = 16 + i % cols * 496, 80 + i // cols * 318
            assert sheet.getpixel((x + 240, y + 135)) == (30*i, 100, 80)
            assert sheet.crop((x, y, x+480, y+270)).getcolors(1) is not None
            badge = sheet.crop((x, y+270, x+54, y+301))
            assert badge.getcolors(2) is None
            badges.add(badge.tobytes())
        assert len(badges) == count

def test_libreoffice_pdf_to_numbered_png(monkeypatch, deck):
    def run(command, **options):
        assert options["timeout"] > 0
        if command[0] == "soffice":
            assert "--headless" in command
            assert command[1].startswith("-env:UserInstallation=file:")
            Path(command[-1]).with_suffix(".pdf").touch()
        else:
            assert command[0] == "pdftoppm"
            assert Path(command[-2]).is_file()
            for n in (1, 2):
                image = Image.new("RGB", (320, 180), "white")
                image.putpixel((0, 0), (n, 0, 0))
                image.save(f"{command[-1]}-{n:03d}.png")

    monkeypatch.setattr("scripts.page_export.shutil.which", lambda name: name)
    monkeypatch.setattr("scripts.page_export.subprocess.run", run)
    report = qa.render_qa(deck, renderer="libreoffice", width=320, height=180)
    for n, record in enumerate(report["pages"], 1):
        path = deck.parent / "05_qa/pages" / f"slide_{n:02d}.png"
        assert record["png_path"] == f"pages/{path.name}"
        with Image.open(path) as image:
            assert image.getpixel((0, 0)) == (n, 0, 0)


def _stalled_worker(pipe, engine, source, pages, width, height):
    import multiprocessing
    import time

    server = multiprocessing.Process(target=time.sleep, args=(30,))
    server.start()
    pipe.send(("owner", server.pid))
    pipe.recv()
    (pages / "server.pid").write_text(str(server.pid))
    time.sleep(30)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process handles")
def test_timeout_reaps_owned_server(monkeypatch, tmp_path):
    import win32process

    monkeypatch.setattr("scripts.page_export._office_worker", _stalled_worker)
    with pytest.raises(TimeoutError):
        qa.render_com("wps", tmp_path / "input.pptx", tmp_path, 320, 180, 2)
    assert int((tmp_path / "server.pid").read_text()) not in win32process.EnumProcesses()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows COM supervisor")
@pytest.mark.parametrize("start_error", [True, False])
def test_worker_failure_closes_both_pipes_and_process(monkeypatch, tmp_path, start_error):
    from unittest.mock import Mock
    ctx, parent, child, process = Mock(), Mock(), Mock(), Mock()
    ctx.Pipe.return_value = parent, child
    ctx.Process.return_value = process
    monkeypatch.setattr("scripts.page_export.multiprocessing.get_context", lambda _: ctx)
    if start_error:
        process.start.side_effect = OSError("spawn failure")
    parent.poll.return_value = True
    parent.recv.side_effect = EOFError
    process.exitcode = 0
    process.is_alive.return_value = False
    with pytest.raises(OSError if start_error else RuntimeError, match="spawn failure|without completion"):
        qa.render_com("wps", tmp_path / "input.pptx", tmp_path, 320, 180, 2)
    parent.close.assert_called_once()
    child.close.assert_called_once()
    process.close.assert_called_once()


def _make_qa_report(base_dir: Path, slide_count: int = 2, *, nested: bool = True) -> Path:
    qa_dir = base_dir / "05_qa" if nested else base_dir
    pages_dir = qa_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    pages = []
    for n in range(1, slide_count + 1):
        png = pages_dir / f"slide_{n:02d}.png"
        Image.new("RGB", (320, 180), (n * 40, 80, 120)).save(png)
        pages.append(dict(
            slide_number=n,
            png_path=str(png),
            width=320,
            height=180,
            non_blank=True,
            issues=[],
        ))
    sheet = qa_dir / "contact_sheet.png"
    Image.new("RGB", (512, 366), "#dce3ec").save(sheet)
    report = dict(
        schema_version="1.1",
        pptx_path=str(base_dir / "06_output" / "deck.pptx"),
        renderer="wps_com",
        fallback_warning="Rendered by wps_com. Recheck fonts and line breaks in PowerPoint.",
        rendered_at="2026-12-21T00:00:00+00:00",
        slide_count=slide_count,
        pages=pages,
        contact_sheet_path=str(sheet),
        p0_count=0,
        p1_count=0,
        status="pending_visual_review",
        checklist_ref="references/failure-modes-checklist.md",
    )
    report_path = qa_dir / "qa_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report_path


EXPECTED_REQUIRED_KEYS = {
    "schema_version",
    "pptx_path",
    "renderer",
    "fallback_warning",
    "rendered_at",
    "slide_count",
    "pages",
    "contact_sheet_path",
    "p0_count",
    "p1_count",
    "status",
    "checklist_ref",
}


def test_record_visual_review_source_resolution_and_schema(tmp_path):
    deck_dir = tmp_path / "demo_deck"
    report_path = _make_qa_report(deck_dir, slide_count=2)

    # 1. Source as deck directory, no summary -> no visual_review_summary key added
    r1 = qa.record_visual_review(deck_dir)
    assert set(r1.keys()) == EXPECTED_REQUIRED_KEYS | {"reviewed_at"}
    assert datetime.fromisoformat(r1["reviewed_at"]).tzinfo is not None
    assert r1["status"] == "pending_visual_review"
    assert r1["p0_count"] == 0 and r1["p1_count"] == 0

    # 2. Source as 05_qa directory, with summary
    r2 = qa.record_visual_review(deck_dir / "05_qa", summary="All pages inspected")
    assert set(r2.keys()) == EXPECTED_REQUIRED_KEYS | {"reviewed_at", "visual_review_summary"}
    assert r2["visual_review_summary"] == "All pages inspected"

    # 3. Source directly as qa_report.json file
    r3 = qa.record_visual_review(
        report_path,
        issues=[{"slide_number": 2, "code": "FM-06", "description": "Icon used instead of chart"}],
    )
    assert r3["p0_count"] == 0 and r3["p1_count"] == 1
    assert r3["status"] == "pending_visual_review"
    assert r3["pages"][1]["issues"] == [
        {"code": "FM-06", "severity": "P1", "description": "Icon used instead of chart"}
    ]
    assert set(r3["pages"][1]["issues"][0].keys()) == {"code", "severity", "description"}
    assert json.loads(report_path.read_text("utf-8")) == r3

    # 4. Custom out_dir override
    custom_out = tmp_path / "custom_qa"
    custom_report_path = _make_qa_report(custom_out, slide_count=2, nested=False)
    r4 = qa.record_visual_review(deck_dir, out_dir=custom_out, summary="Custom dir review")
    assert r4["visual_review_summary"] == "Custom dir review"
    assert json.loads(custom_report_path.read_text("utf-8")) == r4


def test_record_visual_review_default_severities_and_overrides(tmp_path):
    deck_dir = tmp_path / "sev_deck"
    _make_qa_report(deck_dir, slide_count=8)

    expected_map = {
        "FM-01": "P0",
        "FM-02": "P0",
        "FM-03": "P0",
        "FM-04": "P0",
        "FM-05": "P1",
        "FM-06": "P1",
        "FM-07": "P1",
        "FM-08": "P0",
    }
    all_issues = [
        {"slide_number": idx, "code": code, "description": f"Issue for {code}"}
        for idx, code in enumerate(expected_map, 1)
    ]
    report = qa.record_visual_review(deck_dir, issues=all_issues)
    assert report["p0_count"] == 5
    assert report["p1_count"] == 3
    assert report["status"] == "needs_fix"
    for idx, (code, sev) in enumerate(expected_map.items()):
        assert report["pages"][idx]["issues"] == [
            {"code": code, "severity": sev, "description": f"Issue for {code}"}
        ]

    # Override FM-05 (default P1) -> P0, and FM-01 (default P0) -> P1
    deck_dir2 = tmp_path / "override_deck"
    _make_qa_report(deck_dir2, slide_count=2)
    for code in ("FM-01", "FM-04"):
        with pytest.raises(ValueError, match="P0"):
            qa.record_visual_review(deck_dir2, issues=[f"1:{code}:P1:Cannot demote"])

    r_p0 = qa.record_visual_review(
        deck_dir2,
        issues=[{"slide_number": 2, "code": "FM-05", "severity": "P0", "description": "Nearly blank"}],
    )
    assert r_p0["p0_count"] == 1 and r_p0["p1_count"] == 0
    assert r_p0["status"] == "needs_fix"


def test_record_visual_review_clear_slides_and_recount(tmp_path):
    deck_dir = tmp_path / "clear_deck"
    _make_qa_report(deck_dir, slide_count=3)

    r1 = qa.record_visual_review(
        deck_dir,
        issues=[
            {"slide_number": 1, "code": "FM-01", "description": "Title overflow"},
            {"slide_number": 2, "code": "FM-07", "description": "Border radius drift"},
        ],
    )
    assert r1["p0_count"] == 1 and r1["p1_count"] == 1
    assert r1["status"] == "needs_fix"

    # Clear slide 1 P0 and record a P1 on slide 1; slide 2 P1 stays intact
    r2 = qa.record_visual_review(
        deck_dir,
        clear_slides=[1],
        issues=[{"slide_number": 1, "code": "FM-05", "description": "Slightly underfilled"}],
        summary="Fixed overflow on slide 1",
    )
    assert r2["p0_count"] == 0 and r2["p1_count"] == 2
    assert r2["status"] == "pending_visual_review"
    assert r2["pages"][0]["issues"] == [
        {"code": "FM-05", "severity": "P1", "description": "Slightly underfilled"}
    ]
    assert r2["pages"][1]["issues"] == [
        {"code": "FM-07", "severity": "P1", "description": "Border radius drift"}
    ]

    # Clear both slides -> 0 issues
    r3 = qa.record_visual_review(deck_dir, clear_slides=[1, 2])
    assert r3["p0_count"] == 0 and r3["p1_count"] == 0
    assert r3["status"] == "pending_visual_review"
    assert all(page["issues"] == [] for page in r3["pages"])


@pytest.mark.parametrize("kwargs", [
    {"issues": [{"slide_number": 0, "code": "FM-01", "description": "bad slide"}]},
    {"issues": [{"slide_number": 3, "code": "FM-01", "description": "out of range"}]},
    {"issues": [{"slide_number": True, "code": "FM-01", "description": "bool slide"}]},
    {"issues": [{"slide_number": 1, "code": "FM-09", "description": "unknown code"}]},
    {"issues": [{"slide_number": 1, "code": "FM-01", "description": "   "}]},
    {"issues": [{"slide_number": 1, "code": "FM-01", "severity": "P2", "description": "bad sev"}]},
    {"issues": [{"slide_number": 1, "code": "FM-01", "description": "extra", "foo": "bar"}]},
    {"clear_slides": [0]},
    {"clear_slides": [3]},
    {"issues": [{"slide_number": 1, "code": "FM-02", "description": "Overlap"}], "status": "passed"},
    {"status": "approved"},
])
def test_record_visual_review_validation_errors_preserve_file(tmp_path, kwargs):
    deck_dir = tmp_path / "invalid_deck"
    report_path = _make_qa_report(deck_dir, slide_count=2)
    original_bytes = report_path.read_bytes()

    with pytest.raises(ValueError):
        qa.record_visual_review(deck_dir, **kwargs)

    assert report_path.read_bytes() == original_bytes


def test_record_visual_review_rejects_passed_when_existing_p0_remains(tmp_path):
    deck_dir = tmp_path / "existing_p0_deck"
    report_path = _make_qa_report(deck_dir, slide_count=2)
    qa.record_visual_review(
        deck_dir,
        issues=[{"slide_number": 2, "code": "FM-08", "description": "Rasterized title"}],
    )
    before_bytes = report_path.read_bytes()

    with pytest.raises(ValueError, match="passed"):
        qa.record_visual_review(deck_dir, clear_slides=[1], status="passed")

    assert report_path.read_bytes() == before_bytes


def test_record_visual_review_atomic_write_leaves_original_on_replace_error(monkeypatch, tmp_path):
    import os
    deck_dir = tmp_path / "atomic_deck"
    report_path = _make_qa_report(deck_dir, slide_count=2)
    original_bytes = report_path.read_bytes()

    def boom(source, target):
        raise OSError("simulated disk failure")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError, match="simulated disk failure"):
        qa.record_visual_review(deck_dir, summary="Should not corrupt")

    assert report_path.read_bytes() == original_bytes
    assert list(report_path.parent.glob("*.tmp")) == []


def test_cli_record_review_flags_and_issues_json(tmp_path, capsys):
    deck_dir = tmp_path / "cli_deck"
    report_path = _make_qa_report(deck_dir, slide_count=3)

    # Record via repeatable --issue (including colon in description and explicit severity override)
    # plus inline --issues-json
    inline_json = json.dumps([
        {"slide_number": 3, "code": "FM-06", "description": "Replace icon row with chart"},
    ])
    rc = qa.main([
        str(deck_dir),
        "--record-review",
        "--issue", "1:FM-01:KPI: 42% clips card border",
        "--issue", "2:FM-05:P0:Severe empty canvas",
        "--issues-json", inline_json,
        "--summary", "Initial visual inspection",
        "--json",
    ])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out == json.loads(report_path.read_text("utf-8"))
    assert out["p0_count"] == 2 and out["p1_count"] == 1
    assert out["status"] == "needs_fix"
    assert out["visual_review_summary"] == "Initial visual inspection"
    assert out["pages"][0]["issues"] == [
        {"code": "FM-01", "severity": "P0", "description": "KPI: 42% clips card border"}
    ]
    assert out["pages"][1]["issues"] == [
        {"code": "FM-05", "severity": "P0", "description": "Severe empty canvas"}
    ]
    assert out["pages"][2]["issues"] == [
        {"code": "FM-06", "severity": "P1", "description": "Replace icon row with chart"}
    ]

    # Clear slides 1 and 2 via --clear-slide and pass --issues-json as a file path
    issues_file = tmp_path / "review_issues.json"
    issues_file.write_text(
        json.dumps([{"slide_number": 1, "code": "FM-07", "description": "Minor accent drift"}]),
        encoding="utf-8",
    )
    rc2 = qa.main([
        str(report_path),
        "--record-review",
        "--clear-slide", "1",
        "--clear-slide", "2",
        "--issues-json", str(issues_file),
        "--summary", "All P0 resolved",
    ])
    assert rc2 == 0
    stdout2 = capsys.readouterr().out
    assert "pending_visual_review" in stdout2
    final_report = json.loads(report_path.read_text("utf-8"))
    assert final_report["p0_count"] == 0 and final_report["p1_count"] == 2
    assert final_report["status"] == "pending_visual_review"
    assert final_report["pages"][1]["issues"] == []


def test_cli_record_review_errors_return_nonzero_and_keep_file(tmp_path, capsys):
    deck_dir = tmp_path / "cli_err_deck"
    report_path = _make_qa_report(deck_dir, slide_count=2)
    original_bytes = report_path.read_bytes()

    # Passing --status passed with a P0 issue must fail with non-zero and not touch file
    rc = qa.main([
        str(deck_dir),
        "--record-review",
        "--issue", "1:FM-01:Overflow",
        "--status", "passed",
        "--json",
    ])
    assert rc == 1
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["ok"] is False and payload["errors"]
    assert "ERROR:" in captured.err
    assert report_path.read_bytes() == original_bytes

    # Invalid severity in --issue spec
    rc_bad_sev = qa.main([
        str(deck_dir),
        "--record-review",
        "--issue", "1:FM-01:P2:Bad severity",
    ])
    assert rc_bad_sev == 1
    assert report_path.read_bytes() == original_bytes

    # Review flags without --record-review must fail without touching report
    rc_missing_flag = qa.main([
        str(deck_dir),
        "--issue", "1:FM-01:Overflow",
    ])
    assert rc_missing_flag == 1
    assert report_path.read_bytes() == original_bytes

    # Invalid --issues-json (non-array JSON or nonexistent file) must fail without touching report
    for bad_json in ('{"slide_number": 1}', str(tmp_path / "missing_issues.json")):
        rc_bad_json = qa.main([
            str(deck_dir),
            "--record-review",
            "--issues-json", bad_json,
        ])
        assert rc_bad_json == 1
        assert report_path.read_bytes() == original_bytes


def test_record_visual_review_explicit_non_passed_statuses(tmp_path):
    deck_dir = tmp_path / "status_deck"
    _make_qa_report(deck_dir, slide_count=2)

    r1 = qa.record_visual_review(deck_dir, status="needs_fix", summary="Needs polish")
    assert r1["p0_count"] == 0 and r1["status"] == "needs_fix"
    assert r1["visual_review_summary"] == "Needs polish"

    r2 = qa.record_visual_review(deck_dir, status="pending_visual_review")
    assert r2["status"] == "pending_visual_review"
    # Existing summary preserved when summary=None
    assert r2["visual_review_summary"] == "Needs polish"


def test_record_visual_review_deduplicates_issues_idempotently(tmp_path, capsys):
    deck_dir = tmp_path / "dedup_deck"
    report_path = _make_qa_report(deck_dir, slide_count=2)

    # Running the exact same --issue command twice keeps only 1 record and p0_count == 1
    cmd = [str(deck_dir), "--record-review", "--issue", "1:FM-01:overflow", "--json"]
    assert qa.main(cmd) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["p0_count"] == 1 and first["p1_count"] == 0
    assert first["pages"][0]["issues"] == [
        {"code": "FM-01", "severity": "P0", "description": "overflow"}
    ]

    assert qa.main(cmd) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["p0_count"] == 1 and second["p1_count"] == 0
    assert second["status"] == "needs_fix"
    assert second["pages"][0]["issues"] == [
        {"code": "FM-01", "severity": "P0", "description": "overflow"}
    ]

    # Single command with duplicate --issue, overlapping --issues-json, and mixed existing/new
    # preserves existing order and deduplicates strictly by (code, severity, description)
    extra_json = json.dumps([
        {"slide_number": 1, "code": "FM-05", "description": "slightly sparse"},
        {"slide_number": 1, "code": "FM-01", "description": "overflow"},
        {"slide_number": 1, "code": "FM-07", "severity": "P1", "description": "inconsistent spacing"},
        {"slide_number": 2, "code": "FM-01", "description": "overflow"},
    ])
    assert qa.main([
        str(deck_dir),
        "--record-review",
        "--issue", "1:FM-05:slightly sparse",
        "--issue", "1:FM-05:slightly sparse",
        "--issue", "1:FM-01:  overflow  ",
        "--issues-json", extra_json,
        "--json",
    ]) == 0
    third = json.loads(capsys.readouterr().out)
    assert third == json.loads(report_path.read_text("utf-8"))
    assert third["pages"][0]["issues"] == [
        {"code": "FM-01", "severity": "P0", "description": "overflow"},
        {"code": "FM-05", "severity": "P1", "description": "slightly sparse"},
        {"code": "FM-07", "severity": "P1", "description": "inconsistent spacing"},
    ]
    assert third["pages"][1]["issues"] == [
        {"code": "FM-01", "severity": "P0", "description": "overflow"},
    ]
    assert third["p0_count"] == 2
    assert third["p1_count"] == 2
    assert third["status"] == "needs_fix"


def test_render_qa_populates_and_preserves_static_warnings(monkeypatch, tmp_path):
    deck_dir = tmp_path / "warn_deck"
    slides = deck_dir / "04_slides"
    slides.mkdir(parents=True)
    slide_01 = slides / "slide_01.svg"
    slide_01.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">'
        '<rect x="0" y="0" width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="100" y="200" font-size="24" fill="#0F172A">Occluded title</text>'
        '<rect x="90" y="170" width="240" height="50" fill="#1E3A8A"/>'
        '</svg>',
        encoding="utf-8",
    )
    slide_02 = slides / "slide_02.svg"
    slide_02.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">'
        '<rect x="0" y="0" width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="100" y="200" font-size="24" fill="#0F172A">Clean slide</text>'
        '</svg>',
        encoding="utf-8",
    )
    pptx_path = deck_dir / "06_output" / "deck.pptx"
    convert_svgs_to_native_pptx([slide_01, slide_02], pptx_path)

    monkeypatch.setattr("scripts.page_export.render_com", lambda engine, *a: fake_export(*a))
    report = qa.render_qa(deck_dir, renderer="powerpoint", width=320, height=180)
    assert len(report["static_warnings"]) == 1
    assert report["static_warnings"][0]["code"] == "FM-02"
    assert report["static_warnings"][0]["slide_number"] == 1
    assert validate.validate_qa(deck_dir, allow_pending=True) == []

    # record_visual_review preserves static_warnings without silently signing off
    updated = qa.record_visual_review(deck_dir, summary="Inspected")
    assert updated["static_warnings"] == report["static_warnings"]
    assert validate.validate_qa(deck_dir)

    # Bare .pptx outside a deck directory yields static_warnings == []
    bare_out = tmp_path / "bare_qa"
    bare_report = qa.render_qa(pptx_path, out_dir=bare_out, renderer="powerpoint", width=320, height=180)
    assert bare_report["static_warnings"] == []
    assert validate.validate_qa(bare_out, allow_pending=True) == []


# --- V3-2: TEMPLATE_GROUNDING ---------------------------------------------------


def test_render_qa_static_warnings_include_unused_template_ref(tmp_path):
    deck_dir = tmp_path / "tpl_deck"
    slides = deck_dir / "04_slides"
    slides.mkdir(parents=True)
    (slides / "slide_01.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">'
        '<rect x="0" y="0" width="1280" height="720" fill="#FFFFFF"/></svg>', encoding="utf-8")
    assert qa._collect_static_warnings(deck_dir, True) == []
    spec = {"theme": {"source_type": "user_template", "template_dir": "brand"},
            "slides": [{"slide_number": 1, "element_refs": ["elements/el_a.svg"]}]}
    spec_path = deck_dir / "03_spec.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    found = qa._collect_static_warnings(deck_dir, True)
    assert [w["code"] for w in found] == ["UNUSED_TEMPLATE_REF_WARNING"]
    assert found[0]["file"] == str(spec_path)


def test_v5_01_legacy_writer_protection(tmp_path, deck, monkeypatch):
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    path = _make_qa_report(tmp_path, slide_count=2)
    old = json.loads(path.read_text("utf8"))
    old["schema_version"] = "1.0"
    path.write_text(json.dumps(old), encoding="utf8")
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    for args in [["--record-review"], ["--renderer", "libreoffice"]]:
        assert qa.main([str(tmp_path), *args]) != 0
        assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
