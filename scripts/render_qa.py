"""Render a native deck for visual review. LibreOffice requires Poppler pdftoppm."""
from __future__ import annotations

import argparse
import gc
import json
import math
import multiprocessing
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation

PROGIDS = {"powerpoint": "PowerPoint.Application", "wps": "Kwpp.Application"}
ENGINES = {"powerpoint": "powerpoint_com", "wps": "wps_com",
           "libreoffice": "libreoffice_fallback"}


class RendererUnavailable(RuntimeError):
    """Only absent engines may be skipped in auto mode."""


def _owned_pid(app, engine, before):
    import pythoncom
    import win32com.client
    import win32process

    if engine == "powerpoint":
        try:
            hwnd = app.HWND
            if hwnd:
                pid = win32process.GetWindowThreadProcessId(hwnd)[1]
                return pid if pid not in before else None
        except (AttributeError, TypeError, pythoncom.com_error):
            pass

    # WPS 12.1 exposes an unusable HWND member in windowless mode.
    exe = "wpp.exe" if engine == "wps" else "POWERPNT.EXE"
    query = f"SELECT ProcessId,CommandLine FROM Win32_Process WHERE Name='{exe}'"
    candidates = []
    for p in win32com.client.GetObject("winmgmts:").ExecQuery(query):
        flags = set((p.CommandLine or "").lower().split())
        if int(p.ProcessId) in before or not flags.intersection({"-embedding", "/embedding"}):
            continue
        if engine == "wps" and "/automation" not in flags:
            continue
        candidates.append(int(p.ProcessId))
    return candidates[0] if len(candidates) == 1 else None


def _office_worker(pipe, engine, source, pages, width, height):
    """Keep all COM proxies inside a disposable STA process."""
    try:
        import pythoncom
        import win32com.client
        import win32process
    except ImportError as exc:
        pipe.send(("unavailable", str(exc)))
        return

    pythoncom.CoInitialize()
    app = deck = None
    owned = False
    try:
        before = set(win32process.EnumProcesses())
        try:
            app = win32com.client.DispatchEx(PROGIDS[engine])
        except pythoncom.com_error as exc:
            pipe.send(("unavailable", str(exc)))
            return
        try:
            pid = _owned_pid(app, engine, before)
            owned = bool(pid and app.Presentations.Count == 0)
            if owned:
                pipe.send(("owner", pid))
                pipe.recv()  # supervisor holds a stable process handle before Open
            # ReadOnly, Untitled, WithWindow (positional for late-bound WPS).
            deck = app.Presentations.Open(str(source), True, False, False)
            for n in range(1, deck.Slides.Count + 1):
                deck.Slides.Item(n).Export(str(pages / f"slide_{n:02d}.png"),
                                           "PNG", width, height)
        finally:
            try:
                if deck is not None:
                    deck.Close()
            finally:
                deck = None
                if owned:
                    if app.Presentations.Count == 0:
                        app.Quit()
                    else:
                        pipe.send(("shared", None))
    except Exception as exc:
        pipe.send(("error", str(exc)))
    finally:
        app = None
        gc.collect()
        pythoncom.CoUninitialize()
    pipe.send(("done", None))


def render_com(engine, source, pages, width, height, timeout):
    if sys.platform != "win32":
        raise RendererUnavailable(f"{engine} requires Windows")
    try:
        import win32api
        import win32con
        import win32event
    except ImportError as exc:
        raise RendererUnavailable(f"{engine} requires pywin32: {exc}") from exc

    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    process = ctx.Process(target=_office_worker,
                          args=(child, engine, source, pages, width, height))
    deadline = time.monotonic() + timeout
    handle = None
    failure = None
    process.start()
    child.close()
    try:
        while parent.poll(max(0, deadline - time.monotonic())):
            try:
                kind, value = parent.recv()
            except EOFError:
                break
            if kind == "owner":
                handle = win32api.OpenProcess(win32con.SYNCHRONIZE | win32con.PROCESS_TERMINATE,
                                              False, value)
                parent.send(True)
            elif kind == "shared":
                handle.Close()
                handle = None
            elif kind == "error":
                failure = RuntimeError(f"{engine} export failed: {value}")
            elif kind == "unavailable":
                failure = RendererUnavailable(f"{PROGIDS[engine]} unavailable: {value}")
                break
            elif kind == "done":
                break
        process.join(max(0, deadline - time.monotonic()))
        if process.is_alive():
            raise TimeoutError(f"{engine} timed out after {timeout:g}s")
        if failure:
            raise failure
        if process.exitcode:
            raise RuntimeError(f"{engine} worker exited with {process.exitcode}")
    finally:
        parent.close()
        if process.is_alive():
            process.kill()
            process.join(2)
        if handle is not None:
            try:
                if win32event.WaitForSingleObject(handle, 2000) == win32event.WAIT_TIMEOUT:
                    win32api.TerminateProcess(handle, 1)
                    win32event.WaitForSingleObject(handle, 2000)
            finally:
                handle.Close()


def render_libreoffice(source, pages, width, height, timeout):
    office = shutil.which("soffice")
    poppler = shutil.which("pdftoppm")
    if not office or not poppler:
        raise RendererUnavailable("LibreOffice requires soffice and Poppler pdftoppm on PATH")
    root = pages.parent
    deadline = time.monotonic() + timeout
    commands = [
        [office, f"-env:UserInstallation={(root / 'profile').as_uri()}", "--headless",
         "--convert-to", "pdf:impress_pdf_Export", "--outdir", str(root), str(source)],
        [poppler, "-png", "-scale-to-x", str(width), "-scale-to-y", str(height),
         str(source.with_suffix(".pdf")), str(pages / "page")],
    ]
    for command in commands:
        subprocess.run(command, check=True, capture_output=True,
                       timeout=max(0, deadline - time.monotonic()))
    for path in pages.glob("page-*.png"):
        number = int(path.stem.split("-")[-1])
        path.rename(pages / f"slide_{number:02d}.png")


def _font(size):
    for name in ("msyhbd.ttc", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def make_contact_sheet(paths, output, name, renderer):
    """Tile pages in reading order with 16px gutters and a 64px banner."""
    count = len(paths)
    columns = min(4, math.ceil(math.sqrt(count)))
    rows = math.ceil(count / columns)
    width = columns * 496 + 16
    sheet = Image.new("RGB", (width, 64 + rows * 286 + 16), "#dce3ec")
    draw = ImageDraw.Draw(sheet)
    draw.rectangle((0, 0, width, 63), fill="#101e32")
    heading, label = _font(22), _font(16)
    meta = f"{count} slides  /  {renderer}"
    right = width - 16 - draw.textlength(meta, font=label)
    while name and draw.textlength(name, font=heading) > right - 40:
        name = name[:-1]
    draw.text((16, 32), name, font=heading, fill="white", anchor="lm")
    draw.text((right, 32), meta, font=label, fill="#93e8de", anchor="lm")
    for i, path in enumerate(paths):
        x, y = 16 + i % columns * 496, 80 + i // columns * 286
        with Image.open(path) as image:
            sheet.paste(image.convert("RGB").resize((480, 270), Image.Resampling.LANCZOS), (x, y))
        draw.rounded_rectangle((x+6, y+6, x+54, y+34), radius=5,
                               fill="#101e32", outline="white", width=2)
        draw.text((x+30, y+20), f"{i+1:02d}", fill="white", font=label, anchor="mm")
    sheet.save(output)


def render_qa(source, *, out_dir=None, renderer="auto", width=1920, height=1080, timeout=120):
    """Publish only after all pages have passed count, geometry and color checks."""
    source = Path(source).expanduser().resolve()
    directory = source.is_dir()
    deck = source / "06_output/deck.pptx" if directory else source
    out = Path(out_dir).expanduser().resolve() if out_dir else (
        source if directory else source.parent) / "05_qa"
    if not deck.is_file() or deck.suffix.lower() != ".pptx":
        raise ValueError(f"Expected a .pptx file at {deck}")
    if width <= 0 or height <= 0 or width * 9 != height * 16:
        raise ValueError("Expected positive 16:9 dimensions")
    if timeout <= 0 or not math.isfinite(timeout):
        raise ValueError("Expected positive finite timeout")
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out, ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        # A stalled or shared Office server must never lock the user's original.
        copy = root / "input.pptx"
        shutil.copyfile(deck, copy)
        count = len(Presentation(copy).slides)
        if not count:
            raise ValueError("Presentation has no slides")
        errors = []
        if renderer != "auto" and renderer not in ENGINES:
            raise ValueError(f"Unknown renderer: {renderer}")
        for engine in ENGINES if renderer == "auto" else [renderer]:
            pages = root / engine
            pages.mkdir()
            try:
                if engine == "libreoffice":
                    render_libreoffice(copy, pages, width, height, timeout)
                else:
                    render_com(engine, copy, pages, width, height, timeout)
                break
            except RendererUnavailable as exc:
                errors.append(str(exc))
        else:
            raise RendererUnavailable(" | ".join(errors))

        paths = [pages / f"slide_{i:02d}.png" for i in range(1, count + 1)]
        if set(pages.glob("*.png")) != set(paths):
            raise RuntimeError(f"{engine} did not export exactly {count} pages")
        records = []
        for n, path in enumerate(paths, 1):
            with Image.open(path) as image:
                if image.format != "PNG" or image.size != (width, height):
                    raise RuntimeError(f"{path.name}: unexpected format or size {image.size}")
                if not any(lo != hi for lo, hi in image.convert("RGB").getextrema()):
                    raise RuntimeError(f"{path.name}: blank slide")
            records.append(dict(slide_number=n, png_path=str(out / "pages" / path.name),
                                width=width, height=height, non_blank=True, issues=[]))
        sheet = root / "contact_sheet.png"
        make_contact_sheet(paths, sheet, source.name if directory else deck.stem, ENGINES[engine])
        report = dict(
            schema_version="1.0", pptx_path=str(deck), renderer=ENGINES[engine],
            fallback_warning=None if engine == "powerpoint" else
            f"Rendered by {ENGINES[engine]}. Recheck fonts and line breaks in PowerPoint.",
            rendered_at=datetime.now(timezone.utc).isoformat(), slide_count=count, pages=records,
            contact_sheet_path=str(out / sheet.name), p0_count=0, p1_count=0,
            status="pending_visual_review", checklist_ref="references/failure-modes-checklist.md",
        )
        manifest = root / "qa_report.json"
        manifest.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        target = out / "pages"
        target.mkdir(exist_ok=True)
        for path in paths:
            path.replace(target / path.name)
        for old in target.glob("slide_*.png"):
            if old.stem[6:].isdigit() and pages / old.name not in paths:
                old.unlink()
        sheet.replace(out / sheet.name)
        manifest.replace(out / manifest.name)
        return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--renderer", choices=["auto", *ENGINES], default="auto")
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--json", action="store_true")
    args = vars(parser.parse_args(argv))
    as_json = args.pop("json")
    try:
        report = render_qa(**args)
    except Exception as exc:
        if as_json:
            print(json.dumps({"ok": False, "errors": [str(exc)]}))
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report) if as_json else
          f"{report['renderer']} | {report['slide_count']} slides | {report['contact_sheet_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
