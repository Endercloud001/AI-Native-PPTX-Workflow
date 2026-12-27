"""Opt-in Windows host exercise, limited to the isolated engineering fixtures."""
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import sys
import time

import pywintypes
import pythoncom
import win32com.client
import win32process
from PIL import ImageGrab
from pptx import Presentation

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.render_qa import PROGIDS, _owned_pid
from scripts.release_evidence import file_digest
from scripts.template_skeleton import audit_native_toc
from scripts.approvals import read, atomic


def probe():
    result = {}
    for name, cls in PROGIDS.items():
        try:
            pywintypes.IID(cls)
            result[name] = "registered"
        except (pythoncom.com_error, ValueError):
            result[name] = "unregistered"
    result["libreoffice"] = bool(shutil.which("soffice"))
    result["poppler"] = bool(shutil.which("pdftoppm"))
    return result


@contextmanager
def opened(path, name, *, readonly):
    before = set(win32process.EnumProcesses())
    app = win32com.client.DispatchEx(PROGIDS[name])
    owned = _owned_pid(app, name, before)
    if not owned or app.Presentations.Count:
        raise RuntimeError("A shared Office process is busy. Retry with a separate host.")
    doc = None
    try:
        doc = app.Presentations.Open(str(path), readonly, False, readonly)
        yield doc, owned
    finally:
        if doc:
            doc.Close()
        if app.Presentations.Count == 0:
            app.Quit()


def edit(deck, package, out, host):
    toc = next(p for p in read(deck/"02_outline.json")["slides"] if p["page_type"] == "toc")
    n, title, chapters = toc["slide_number"], toc["action_title"], toc["key_points"][:]
    original = audit_native_toc(package, n, title, chapters)
    changed = out/"edited.pptx"
    shutil.copyfile(package, changed)
    with opened(changed, host, readonly=False) as (doc, pid):
        slide = doc.Slides.Item(n)
        shape = slide.Shapes.Item("chapter-2")
        if shape.TextFrame.TextRange.Text != chapters[1]:
            raise ValueError("Unexpected edit target")
        chapters[1] = "能量的转移"
        shape.TextFrame.TextRange.Text = chapters[1]
        doc.Save()
        slide.Export(str(out/"edited.png"), "PNG", 1280, 720)
        del shape, slide
    current = audit_native_toc(changed, n, title, chapters)
    notes = lambda path: [page.notes_slide.notes_text_frame.text for page in Presentation(path).slides]
    assert current["text"] == dict(original["text"], **{"chapter-2": chapters[1]})
    assert notes(package) == notes(changed)
    return dict(host=host, chapter=2, text=chapters[1], notes_equal=True,
                geometry_equal=current["geometry"] == original["geometry"],
                separators_equal=current["lines"] == original["lines"], sha256=file_digest(changed))


def play(deck, package, out, host):
    import win32gui
    n = len(Presentation(package).slides)
    with opened(package, host, readonly=True) as (doc, pid):
        settings = doc.SlideShowSettings
        settings.ShowType = 1
        settings.RangeType = 2
        settings.StartingSlide = n
        settings.EndingSlide = n
        settings.ShowWithAnimation = True
        window = settings.Run()
        if window is None:
            time.sleep(1)
            print("Show count",doc.Application.SlideShowWindows.Count, flush=True)
            window = doc.SlideShowWindow
        view = window.View
        try:
            time.sleep(1)
            start = time.monotonic()
            ms = lambda: int((time.monotonic()-start)*1000)
            def shot(name):
                if view.Slide.SlideIndex != n:
                    raise ValueError("Playback left the prediction page")
                try:
                    hwnd = int(window.HWND)
                except (AttributeError, TypeError, pythoncom.com_error):
                    hwnd = 0
                if not hwnd or not win32gui.IsWindow(hwnd):
                    matches = []
                    def find(h, _):
                        if win32process.GetWindowThreadProcessId(h)[1] == pid and win32gui.GetClientRect(h)[2] > 200:
                            print("Owned", h, win32gui.GetClassName(h), win32gui.IsWindowVisible(h), win32gui.GetClientRect(h))
                        if (win32process.GetWindowThreadProcessId(h)[1] == pid and win32gui.IsWindowVisible(h)
                                and win32gui.GetClientRect(h)[2] > 400):
                            matches.append(h)
                    win32gui.EnumWindows(find, None)
                    print("Show windows", [(h,win32gui.GetClassName(h)) for h in matches],flush=True)
                    if len(matches) != 1:
                        raise ValueError("Cannot identify isolated slide show window")
                    hwnd = matches[0]
                if win32process.GetWindowThreadProcessId(hwnd)[1] != pid:
                    raise ValueError("Foreign playback window")
                image = ImageGrab.grab(window=hwnd).convert("RGB")
                path = out / (name+".png")
                image.save(path)
                return dict(path=path.relative_to(deck).as_posix(), sha256=file_digest(path), ms=ms())
            result = dict(host="WPS" if host=="wps" else "PowerPoint", pptx_sha256=file_digest(package),
                          slide_number=n, first=shot("first"), click_ms=ms()+1)
            time.sleep(.05)
            result["click_ms"] = ms()
            view.Next()
            time.sleep(1)
            result["revealed"] = shot("revealed")
            if result["first"]["sha256"] == result["revealed"]["sha256"]:
                raise ValueError("No frame change")
            return result
        finally:
            try:
                view.Exit()
            except pythoncom.com_error:
                pass


if __name__ == "__main__":
    info = probe()
    print(info, flush=True)
    host, task, relative = sys.argv[1:]
    deck = (ROOT / relative).resolve()
    if not deck.is_relative_to(ROOT / ".cache") or read(deck/"engineering.json")["production"] is not False:
        raise ValueError("Use an engineering fixture under .cache")
    package = deck / "06_output/deck.pptx"
    if file_digest(package) != read(deck/"engineering.json")["pptx_sha256"]:
        raise ValueError("Changed engineering package")
    out = deck / "host"
    out.mkdir(exist_ok=True)
    atomic(out/"probe.json", info)
    result = {"edit":edit, "play":play}[task](deck, package, out, host)
    atomic(out/(task+".json"), result)
    print(result)
