#!/usr/bin/env python3
"""Render PPTX slides to 1920x1080 PNGs via PowerPoint/WPS COM or LibreOffice, plus contact sheet & review.md."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import gc
import json
import math
import multiprocessing
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Sequence

from PIL import Image, ImageDraw, ImageFont

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.project_io import atomic, file_digest, write_text

PROGIDS = {"powerpoint": "PowerPoint.Application", "wps": "Kwpp.Application"}
ENGINES = {
    "powerpoint": "powerpoint_com",
    "wps": "wps_com",
    "libreoffice": "libreoffice_fallback",
}
DEFAULT_TIMEOUT = 120
_SHOW_START = 2.5
_SHOW_ADVANCE = 1.25
_SETTLE_LIMIT = 1.5


class RendererUnavailable(RuntimeError):
    """Raised when a requested rendering engine is absent on this machine."""


class _OfficeError(RuntimeError):
    """Sanitized COM failure crossing the worker pipe."""


class _PrintWindowFailed(RuntimeError):
    """PrintWindow returned zero for the requested slideshow frame."""


def _signed_long(value: Any) -> bool:
    return type(value) is int and -(2**31) <= value < 2**31


def _com_codes(exc: Exception) -> tuple[int | None, int | None]:
    import pythoncom

    if isinstance(exc, pythoncom.com_error):
        info = exc.excepinfo
        return exc.hresult, info[5] if type(info) is tuple and len(info) == 6 else None
    return None, None


def _diagnostic(operation: str, exc: Exception) -> str:
    if isinstance(exc, _PrintWindowFailed):
        return f"{operation} WPS PrintWindow failed"
    code, inner = _com_codes(exc)
    if not _signed_long(code):
        return f"{operation} {type(exc).__name__}"
    msg = f"{operation} HRESULT={code}"
    if _signed_long(inner):
        msg += f" scode={inner}"
    return msg


@contextmanager
def _operation(name: str, *, cleanup: bool = False):
    primary = sys.exc_info()[1] if cleanup else None
    try:
        yield
    except Exception as exc:
        msg = _diagnostic(name, exc)
        if primary is not None:
            msg = f"{primary} | cleanup: {msg}"
        raise _OfficeError(msg) from None


def _owned_pid(app: Any, engine: str, before: set[int]) -> int | None:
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


def _window_image(hwnd: int) -> Image.Image:
    import ctypes
    import win32gui
    import win32ui

    x, y, right, bottom = win32gui.GetWindowRect(hwnd)
    w, h = right - x, bottom - y
    handle = win32gui.GetWindowDC(hwnd)
    src = win32ui.CreateDCFromHandle(handle)
    dest = src.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    try:
        bitmap.CreateCompatibleBitmap(src, w, h)
        dest.SelectObject(bitmap)
        if not ctypes.windll.user32.PrintWindow(hwnd, dest.GetSafeHdc(), 2):
            raise _PrintWindowFailed()
        return Image.frombytes("RGB", (w, h), bitmap.GetBitmapBits(True), "raw", "BGRX")
    finally:
        dest.DeleteDC()
        src.DeleteDC()
        win32gui.ReleaseDC(hwnd, handle)
        win32gui.DeleteObject(bitmap.GetHandle())


def _stable_frame(capture, last_frame=None):
    deadline = time.monotonic() + _SETTLE_LIMIT
    previous = capture()
    changed = False
    for _ in range(3):
        interval = 0.25 if last_frame is not None and not changed else 0.4
        if time.monotonic() + interval > deadline:
            break
        time.sleep(interval)
        current = capture()
        if current is previous:
            return current
        w, h = current.size
        sw, sh = min(w, h * 16 / 9), min(h, w * 9 / 16)
        left, bottom = round((w - sw) / 2), round((h + sh) / 2)
        scale = max(1, sw / 1280)
        roi = (left, max(0, bottom - round(90 * scale)), min(w, left + round(240 * scale)), bottom)
        corner = current.crop(roi).tobytes()
        if current.size != previous.size or corner != previous.crop(roi).tobytes():
            changed = True
        elif changed or (
            last_frame is not None and last_frame.size == current.size and corner == last_frame.crop(roi).tobytes()
        ):
            return current
        else:
            last_frame = None
        previous = current
    return previous


def _capture_show(deck: Any, source: Path, root: Path, steps: list[int]) -> None:
    import ctypes
    import win32gui as gui

    ctypes.windll.user32.SetProcessDPIAware()

    def windows() -> set[int]:
        found: set[int] = set()

        def collect(hwnd, _):
            if (
                gui.IsWindowVisible(hwnd)
                and gui.GetClassName(hwnd) == "Qt5QWindowIcon"
                and source.stem.casefold() in gui.GetWindowText(hwnd).casefold()
            ):
                found.add(hwnd)

        gui.EnumWindows(collect, None)
        return found

    before = windows()
    with _operation("SlideShowSettings"):
        settings = deck.SlideShowSettings
        settings.AdvanceMode = 1
        settings.ShowWithAnimation = True
    with _operation("Run"):
        show = settings.Run()
    times: list[int] = []
    try:
        time.sleep(_SHOW_START)
        with _operation("View"):
            view = show.View
        with _operation("Window"):
            (hwnd,) = windows() - before
        for index, count in enumerate(steps, 1):
            image = None
            for k in range(count + 1):
                if times:
                    with _operation(f"Next page={index} click={k}"):
                        view.Next()
                    time.sleep(_SHOW_ADVANCE)
                with _operation(f"Capture page={index} click={k}"):
                    image = _stable_frame(lambda: _window_image(hwnd), image)
                    times.append(time.monotonic_ns())
                    image.save(root / f"frame_{len(times) - 1}.png")
        atomic(root / "times.json", times)
    finally:
        with _operation("Exit", cleanup=True):
            show.View.Exit()


def _office_worker(pipe, engine: str, source: Path, pages: Path, width: int, height: int, steps=None) -> None:
    try:
        import pythoncom
        import win32com.client
        import win32process
    except ImportError as exc:
        pipe.send(("unavailable", f"Import {type(exc).__name__}"))
        return

    pythoncom.CoInitialize()
    app = None
    owned = False
    try:
        before = set(win32process.EnumProcesses())
        try:
            app = win32com.client.DispatchEx(PROGIDS[engine])
        except pythoncom.com_error as exc:
            pipe.send(("unavailable", _diagnostic("DispatchEx", exc)))
            return
        try:
            pid = _owned_pid(app, engine, before)
            owned = bool(pid and app.Presentations.Count == 0)
            if owned:
                pipe.send(("owner", pid))
                pipe.recv()
            with _operation("Open"):
                deck = app.Presentations.Open(str(source), True, False, False)
            try:
                with _operation("Slides.Count"):
                    count = deck.Slides.Count
                for n in range(1, count + 1):
                    with _operation(f"Item page={n}"):
                        slide = deck.Slides.Item(n)
                    try:
                        with _operation(f"Export page={n}"):
                            slide.Export(str(pages / f"slide_{n:02d}.png"), "PNG", width, height)
                    finally:
                        slide = None
                if steps:
                    _capture_show(deck, source, pages.parent, steps)
            finally:
                with _operation("Close", cleanup=True):
                    deck.Close()
                deck = None
        finally:
            if owned:
                with _operation("Presentations.Count", cleanup=True):
                    empty = app.Presentations.Count == 0
                if empty:
                    with _operation("Quit", cleanup=True):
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


def render_com(engine: str, source: Path, pages: Path, width: int, height: int, timeout: float, *, steps=None) -> None:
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
    proc = ctx.Process(
        target=_office_worker,
        args=(child, engine, source, pages, width, height),
        kwargs={"steps": steps} if steps else {},
    )
    deadline = time.monotonic() + timeout
    handle = None
    failure = None
    completed = False
    try:
        try:
            proc.start()
        finally:
            child.close()
        while parent.poll(max(0.0, deadline - time.monotonic())):
            try:
                kind, value = parent.recv()
            except EOFError:
                break
            if kind == "owner":
                handle = win32api.OpenProcess(win32con.SYNCHRONIZE | win32con.PROCESS_TERMINATE, False, value)
                parent.send(False)
            elif kind == "shared":
                if handle is not None:
                    handle.Close()
                    handle = None
            elif kind == "error":
                failure = RuntimeError(f"{engine} export failed: {value}")
            elif kind == "unavailable":
                failure = RendererUnavailable(f"{PROGIDS[engine]} unavailable: {value}")
                break
            elif kind == "done":
                completed = True
                break
        proc.join(max(0.0, deadline - time.monotonic()))
        if proc.is_alive():
            raise TimeoutError(f"{engine} timed out after {timeout:g}s")
        if failure:
            raise failure
        if proc.exitcode:
            raise RuntimeError(f"{engine} worker exited with {proc.exitcode}")
        if not completed:
            raise RuntimeError(f"{engine} worker exited without completion")
    finally:
        parent.close()
        if proc.is_alive():
            proc.kill()
            proc.join(2)
        if not proc.is_alive():
            proc.close()
        if handle is not None:
            try:
                if win32event.WaitForSingleObject(handle, 2000) == win32event.WAIT_TIMEOUT:
                    win32api.TerminateProcess(handle, 1)
                    win32event.WaitForSingleObject(handle, 2000)
            finally:
                handle.Close()


def render_libreoffice(source: Path, pages: Path, width: int, height: int, timeout: float) -> None:
    office = shutil.which("soffice")
    poppler = shutil.which("pdftoppm")
    if not office or not poppler:
        raise RendererUnavailable("LibreOffice fallback requires soffice and pdftoppm on PATH")
    root = pages.parent
    deadline = time.monotonic() + timeout
    for cmd in (
        [
            office, f"-env:UserInstallation={(root / 'profile').as_uri()}", "--headless",
            "--convert-to", "pdf:impress_pdf_Export", "--outdir", str(root), str(source),
        ],
        [
            poppler, "-png", "-scale-to-x", str(width), "-scale-to-y", str(height),
            str(source.with_suffix(".pdf")), str(pages / "page"),
        ],
    ):
        subprocess.run(cmd, check=True, capture_output=True, timeout=max(1.0, deadline - time.monotonic()))
    for path in pages.glob("page-*.png"):
        num = int(path.stem.split("-")[-1])
        path.rename(pages / f"slide_{num:02d}.png")


def _font(size: int):
    for name in ("msyhbd.ttc", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def make_contact_sheet(paths: list[Path], output: Path, title: str, renderer: str, labels: list[Any] | None = None) -> None:
    """Tile slide PNGs into a readable contact sheet."""
    count = len(paths)
    cols = min(4, math.ceil(math.sqrt(count)))
    rows = math.ceil(count / cols)
    width = cols * 496 + 16
    sheet = Image.new("RGB", (width, 64 + rows * 318 + 16), "#dce3ec")
    draw = ImageDraw.Draw(sheet)
    draw.rectangle((0, 0, width, 63), fill="#101e32")
    heading, label = _font(22), _font(16)
    meta = f"{count} slides  /  {renderer}"
    right = width - 16 - draw.textlength(meta, font=label)
    while title and draw.textlength(title, font=heading) > right - 40:
        title = title[:-1]
    draw.text((16, 32), title, font=heading, fill="white", anchor="lm")
    draw.text((right, 32), meta, font=label, fill="#93e8de", anchor="lm")
    for i, path in enumerate(paths):
        x, y = 16 + i % cols * 496, 80 + i // cols * 318
        with Image.open(path) as img:
            sheet.paste(img.convert("RGB").resize((480, 270), Image.Resampling.LANCZOS), (x, y))
        draw.rounded_rectangle((x, y + 272, x + 54, y + 300), radius=5, fill="#101e32", outline="white", width=2)
        tag = str(labels[i] if labels else i + 1).zfill(2)
        draw.text((x + 27, y + 286), tag, fill="white", font=label, anchor="mm")
    sheet.save(output)


_REVIEW_STALE_RE = re.compile(r"^>\s*\[待复核\]\s*PPTX\s*已更新为\s*`?([0-9a-fA-F]{64})`?")
_REVIEW_HASH_RE = re.compile(r"^-\s*PPTX SHA-256:\s*`?([0-9a-fA-F]{64})`?", re.MULTILINE)


def _parse_labels(labels: str | Sequence[Any] | None, count: int) -> list[str] | None:
    if labels is None:
        return None
    if isinstance(labels, str):
        parsed = [tok.strip() for tok in labels.split(",") if tok.strip()]
    else:
        parsed = [str(tok).strip() for tok in labels if str(tok).strip()]
    if len(parsed) != count:
        raise ValueError(f"labels count ({len(parsed)}) does not match slide count ({count})")
    return parsed


def _write_review_template(out: Path, report: dict[str, Any]) -> Path:
    review_path = out / "review.md"
    new_hash = str(report.get("pptx_sha256") or "")
    if not review_path.exists():
        lines = [
            f"# Visual QA Review ({report['renderer']})",
            "",
            f"- Source: `{report['pptx_path']}`",
            f"- PPTX SHA-256: `{new_hash}`",
            f"- Rendered at: `{report['rendered_at']}`",
            f"- Slides: `{report['slide_count']}`",
            "",
            "## 1. Hard Defects (Blocking)",
            "- [ ] No overlap, clipping, garbled text, illegible contrast, or wrong numbers/images.",
            "",
            "## 2. Anti-AI-Slop First-Impression Critique",
            "- Notes on hierarchy, layout variety, visual rhythm, and concise copy:",
            "",
            "## 3. User Requirements & Revision Directives Check",
            "- All requested items verified against rendered PNGs.",
            "",
        ]
        write_text(review_path, "\n".join(lines))
        return review_path

    if new_hash:
        existing = review_path.read_text(encoding="utf-8")
        first_line, sep, rest = existing.partition("\n")
        stale_match = _REVIEW_STALE_RE.match(first_line)
        hash_match = _REVIEW_HASH_RE.search(existing)
        prev_hash = (
            stale_match.group(1) if stale_match else (hash_match.group(1) if hash_match else "")
        )
        if prev_hash.casefold() != new_hash.casefold():
            banner = f"> [待复核] PPTX 已更新为 `{new_hash}`"
            if stale_match:
                updated = f"{banner}{sep}{rest}"
            else:
                updated = f"{banner}\n\n{existing}"
            write_text(review_path, updated)
    return review_path


def render_qa(
    source: str | Path,
    *,
    out_dir: str | Path | None = None,
    renderer: str = "auto",
    width: int = 1920,
    height: int = 1080,
    timeout: float | None = None,
    capture_steps: bool = False,
    labels: str | Sequence[Any] | None = None,
) -> dict[str, Any]:
    """Render every slide of a PPTX to PNG, build contact_sheet.png, and scaffold review.md."""
    from pptx import Presentation
    from scripts.choreography import count_slide_clicks

    src = Path(source).expanduser().resolve()
    deck_pptx = src / "output" / "deck.pptx" if src.is_dir() else src
    if not deck_pptx.is_file():
        if src.is_dir() and (src / "06_output" / "deck.pptx").is_file():
            deck_pptx = src / "06_output" / "deck.pptx"
        else:
            raise FileNotFoundError(f"PPTX not found: {deck_pptx}")

    out = Path(out_dir).expanduser().resolve() if out_dir else (src / "qa" / "final" if src.is_dir() else deck_pptx.parent / "qa")
    out.mkdir(parents=True, exist_ok=True)

    prs = Presentation(str(deck_pptx))
    count = len(prs.slides)
    if count == 0:
        raise ValueError("Presentation has no slides")
    parsed_labels = _parse_labels(labels, count)

    steps = [count_slide_clicks(s.element) for s in prs.slides] if capture_steps else None
    if capture_steps:
        renderer = "wps"
    effective_timeout = float(timeout) if timeout is not None else (
        DEFAULT_TIMEOUT + (_SHOW_START + sum(steps) * (_SHOW_ADVANCE + _SETTLE_LIMIT) if steps else 0)
    )

    with tempfile.TemporaryDirectory(dir=out, ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        copy = root / (f"show-{file_digest(deck_pptx)[:8]}.pptx" if capture_steps else "input.pptx")
        shutil.copyfile(deck_pptx, copy)

        errors: list[str] = []
        chosen_engine = None
        pages_dir = None
        engines_to_try = list(ENGINES) if renderer == "auto" else [renderer]
        for engine in engines_to_try:
            pages_dir = root / engine
            pages_dir.mkdir(exist_ok=True)
            try:
                if engine == "libreoffice":
                    render_libreoffice(copy, pages_dir, width, height, effective_timeout)
                else:
                    render_com(engine, copy, pages_dir, width, height, effective_timeout, steps=steps)
                chosen_engine = engine
                break
            except RendererUnavailable as exc:
                errors.append(str(exc))
        if chosen_engine is None or pages_dir is None:
            raise RendererUnavailable(" | ".join(errors))

        exported = [pages_dir / f"slide_{i:02d}.png" for i in range(1, count + 1)]
        if any(not p.is_file() for p in exported):
            raise RuntimeError(f"{chosen_engine} did not export all {count} slide PNG(s)")

        pages_meta: list[dict[str, Any]] = []
        final_pngs: list[Path] = []
        for idx, img_path in enumerate(exported, 1):
            with Image.open(img_path) as img:
                if img.size != (width, height):
                    raise RuntimeError(f"{img_path.name}: expected {width}x{height}, got {img.size}")
                non_blank = any(lo != hi for lo, hi in img.convert("RGB").getextrema())
            dest = out / f"slide_{idx:02d}.png"
            shutil.move(str(img_path), str(dest))
            final_pngs.append(dest)
            pages_meta.append(
                {
                    "slide_number": idx,
                    "png_path": dest.name,
                    "png_sha256": file_digest(dest),
                    "width": width,
                    "height": height,
                    "non_blank": non_blank,
                }
            )

        sheet_path = out / "contact_sheet.png"
        make_contact_sheet(final_pngs, sheet_path, deck_pptx.stem, ENGINES[chosen_engine], labels=parsed_labels)

        playback_frames: list[str] = []
        if capture_steps and steps is not None:
            step_dir = out / "steps"
            step_dir.mkdir(exist_ok=True)
            frame_idx = 0
            all_step_paths: list[Path] = []
            all_step_labels: list[str] = []
            for s_idx, clicks in enumerate(steps, 1):
                for k in range(clicks + 1):
                    src_f = root / f"frame_{frame_idx}.png"
                    frame_idx += 1
                    if src_f.is_file():
                        dst_f = step_dir / f"slide_{s_idx:02d}_step_{k:02d}.png"
                        shutil.move(str(src_f), str(dst_f))
                        all_step_paths.append(dst_f)
                        all_step_labels.append(f"{s_idx:02d}/{k:02d}")
                        playback_frames.append(dst_f.relative_to(out).as_posix())
            if all_step_paths:
                make_contact_sheet(all_step_paths, out / "allsteps.png", "Playback steps", "wps_playback", all_step_labels)

    report: dict[str, Any] = {
        "ok": True,
        "pptx_path": str(deck_pptx),
        "pptx_sha256": file_digest(deck_pptx),
        "renderer": ENGINES[chosen_engine],
        "rendered_at": datetime.now(timezone.utc).isoformat(),
        "slide_count": count,
        "contact_sheet_path": str(sheet_path),
        "labels": parsed_labels,
        "pages": pages_meta,
        "playback_frames": playback_frames,
    }
    atomic(out / "qa_report.json", report)
    review_path = _write_review_template(out, report)
    report["review_path"] = str(review_path)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Path to .pptx file or deck directory")
    parser.add_argument("--out-dir", type=Path, help="Output directory for PNGs, contact sheet, and review.md")
    parser.add_argument("--renderer", choices=["auto", *ENGINES], default="auto")
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--timeout", type=float)
    parser.add_argument("--labels", help="Comma-separated slide labels for contact sheet, e.g. 1,4,7")
    parser.add_argument("--capture-steps", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = render_qa(
            args.source,
            out_dir=args.out_dir,
            renderer=args.renderer,
            width=args.width,
            height=args.height,
            timeout=args.timeout,
            capture_steps=args.capture_steps,
            labels=args.labels,
        )
    except Exception as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"{report['renderer']} | {report['slide_count']} slides | {report['contact_sheet_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
