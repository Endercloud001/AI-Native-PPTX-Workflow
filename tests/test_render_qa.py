"""Stage 5 CLI contracts and live desktop integration."""
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from pptx import Presentation

from scripts import render_qa as qa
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
    assert report["schema_version"] == "1.0"
    assert report["pptx_path"] == str(deck)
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
        assert record == dict(slide_number=n, png_path=str(path), width=1920,
                              height=1080, non_blank=True, issues=[])
        with Image.open(path) as image:
            assert image.format == "PNG" and image.size == (1920, 1080)
            assert image.convert("RGB").getcolors(2) is None
            red, _, blue = image.convert("RGB").getpixel((960, 540))
            assert (blue > red) == (n == 1)
    assert report["contact_sheet_path"] == str(out / "contact_sheet.png")
    with Image.open(report["contact_sheet_path"]) as sheet:
        assert sheet.size == (1008, 366)
        sheet.verify()


def fake_export(source, pages, width, height, timeout):
    for n in (1, 2):
        image = Image.new("RGB", (width, height), "white")
        ImageDraw.Draw(image).rectangle((0, 0, 30, 30), fill="black")
        image.save(pages / f"slide_{n:02d}.png")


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

    monkeypatch.setattr(qa, "render_com", office)
    monkeypatch.setattr(qa, "render_libreoffice", fake_export)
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

    monkeypatch.setattr(qa, "render_com", office)
    monkeypatch.setattr(qa, "render_libreoffice", fake_export)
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

    monkeypatch.setattr(qa, "render_libreoffice", export)
    with pytest.raises(RuntimeError, match="blank|exactly|size"):
        qa.render_qa(deck, renderer="libreoffice", width=320, height=180)
    assert not (deck.parent / "05_qa/qa_report.json").exists()


@pytest.mark.parametrize("count,size,cols", [
    (1, (512, 366), 1), (2, (1008, 366), 2), (5, (1504, 652), 3),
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
            x, y = 16 + i % cols * 496, 80 + i // cols * 286
            assert sheet.getpixel((x + 240, y + 135)) == (30*i, 100, 80)
            badge = sheet.crop((x + 10, y + 10, x + 50, y + 30))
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

    monkeypatch.setattr(qa.shutil, "which", lambda name: name)
    monkeypatch.setattr(qa.subprocess, "run", run)
    report = qa.render_qa(deck, renderer="libreoffice", width=320, height=180)
    for n, record in enumerate(report["pages"], 1):
        path = deck.parent / "05_qa/pages" / f"slide_{n:02d}.png"
        assert record["png_path"] == str(path)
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

    monkeypatch.setattr(qa, "_office_worker", _stalled_worker)
    with pytest.raises(TimeoutError):
        qa.render_com("wps", tmp_path / "input.pptx", tmp_path, 320, 180, 2)
    assert int((tmp_path / "server.pid").read_text()) not in win32process.EnumProcesses()
