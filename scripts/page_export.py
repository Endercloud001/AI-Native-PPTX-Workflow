"""Export staged pages in an isolated Office process or via LibreOffice."""
from contextlib import contextmanager
import gc
import multiprocessing
import shutil
import subprocess
import sys
import time

from scripts.project_io import file_digest

PROGIDS = {"powerpoint": "PowerPoint.Application", "wps": "Kwpp.Application"}
ENGINES = {"powerpoint": "powerpoint_com", "wps": "wps_com",
           "libreoffice": "libreoffice_fallback"}


class RendererUnavailable(RuntimeError):
    """Only absent engines may be skipped in auto mode."""


class _OfficeError(RuntimeError):
    """Only fixed operation names, known indices and numeric codes cross the pipe."""


class _PrintWindowFailed(RuntimeError):
    """PrintWindow returned zero for the requested frame."""


def _signed_long(value):
    return type(value) is int and -(2**31) <= value < 2**31


def _com_codes(exc):
    import pythoncom

    if isinstance(exc, pythoncom.com_error):
        info = exc.excepinfo
        return exc.hresult, info[5] if type(info) is tuple and len(info) == 6 else None

    # A plain RuntimeError has no COM attributes. Accept only the complete
    # (HRESULT, message, EXCEPINFO, argerror) layout from the discovery case.
    if type(exc) is not RuntimeError or len(exc.args) != 4:
        return None, None
    code, message, info, arg = exc.args
    if (type(message) is not str
            or (arg is not None and (type(arg) is not int or not 0 <= arg < 2**32))
            or type(info) is not tuple or len(info) != 6
            or type(info[0]) is not int or not 0 <= info[0] < 2**16
            or type(info[4]) is not int or not 0 <= info[4] < 2**32
            or any(value is not None and type(value) is not str for value in info[1:4])
            or not _signed_long(info[5])):
        return None, None
    return code, info[5]


def _diagnostic(operation, exc):
    if isinstance(exc, _PrintWindowFailed):
        return f"{operation} WPS PrintWindow failed"
    code, inner = _com_codes(exc)
    if not _signed_long(code):
        return f"{operation} {type(exc).__name__}"
    message = f"{operation} HRESULT={code}"
    if _signed_long(inner):
        message += f" scode={inner}"
    return message


@contextmanager
def _operation(name, *, cleanup=False):
    # At a finally site capture the error being unwound before calling COM again.
    primary = sys.exc_info()[1] if cleanup else None
    try:
        yield
    except Exception as exc:
        message = _diagnostic(name, exc)
        if primary is not None:
            message = f"{_failure(primary)} | cleanup: {message}"
        raise _OfficeError(message) from None


def _failure(exc):
    return str(exc) if isinstance(exc, _OfficeError) else _diagnostic("Office", exc)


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


def _office_worker(pipe, engine, source, pages, width, height, steps=None):
    """Keep all COM proxies inside a disposable STA process."""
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
            keep_open = False
            if owned:
                pipe.send(("owner", pid))
                keep_open = pipe.recv()  # supervisor holds a process handle before Open
            while True:
                # Never keep the presentation or its proxies between edits.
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
                if not keep_open or app.Presentations.Count:
                    break
                pipe.send(("ready", None))
                if not pipe.poll(90):
                    pipe.send(("expired", None))
                    break
                job = pipe.recv()
                if job is None:
                    break
                if app.Presentations.Count:
                    raise _OfficeError("Preview host is now shared")
                source, pages, width, height = job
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
        pipe.send(("error", _failure(exc)))
    finally:
        app = None
        gc.collect()
        pythoncom.CoUninitialize()
    pipe.send(("done", None))


def _office_exports(engine, source, pages, width, height, timeout, *, reuse, steps=None):
    """Suspend only after an owned host has closed the previous presentation."""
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
                          args=(child, engine, source, pages, width, height),
                          kwargs={"steps": steps} if steps else {})
    deadline = time.monotonic() + timeout
    handle = None
    failure = None
    completed = expired = False
    try:
        try:
            process.start()
        finally:
            child.close()
        while parent.poll(max(0, deadline - time.monotonic())):
            try:
                kind, value = parent.recv()
            except EOFError:
                break
            if kind == "owner":
                handle = win32api.OpenProcess(win32con.SYNCHRONIZE | win32con.PROCESS_TERMINATE,
                                              False, value)
                parent.send(reuse)
            elif kind == "ready":
                job = yield
                # Idle time does not consume the next export's timeout. Drain
                # shared/expired before releasing any process handle.
                deadline = time.monotonic() + (timeout if job else min(timeout, 5))
                if not parent.poll():
                    parent.send(job)
            elif kind == "expired":
                expired = True
            elif kind == "shared":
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
        process.join(max(0, deadline - time.monotonic()))
        if process.is_alive():
            raise TimeoutError(f"{engine} timed out after {timeout:g}s")
        if failure:
            raise failure
        if process.exitcode:
            raise RuntimeError(f"{engine} worker exited with {process.exitcode}")
        if not completed:
            raise RuntimeError(f"{engine} worker exited without completion")
        return expired
    finally:
        parent.close()
        if process.is_alive():
            process.kill()
            process.join(2)
        if not process.is_alive():
            process.close()
        if handle is not None:
            try:
                if win32event.WaitForSingleObject(handle, 2000) == win32event.WAIT_TIMEOUT:
                    win32api.TerminateProcess(handle, 1)
                    win32event.WaitForSingleObject(handle, 2000)
            finally:
                handle.Close()


def render_com(engine, source, pages, width, height, timeout, *, steps=None):
    next(_office_exports(engine, source, pages, width, height, timeout, reuse=False, steps=steps), None)


@contextmanager
def wps_session():
    """Lazily reuse only an owned WPS worker. Shared instances stay single-use."""
    worker = None

    def export(source, pages, width, height, timeout):
        nonlocal worker
        job = (source, pages, width, height)
        if worker is not None:
            try:
                worker.send(job)
                return
            except StopIteration as done:
                worker = None
                if not done.value:  # shared after export, already complete
                    return
        worker = _office_exports("wps", *job, timeout, reuse=True)
        try:
            next(worker)
        except StopIteration:
            worker = None

    try:
        yield export
    finally:
        if worker is not None:
            next(worker, None)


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


def export_pages(copy, root, numbers, renderer, width, height, timeout, *, on_engine=None,
                 wps_export=None, steps=None):
    """Export a staged package and validate every original page before publication."""
    from PIL import Image

    count = len(numbers)
    if not count:
        raise ValueError("Presentation has no slides")
    errors = []
    if renderer != "auto" and renderer not in ENGINES:
        raise ValueError(f"Unknown renderer: {renderer}")
    for engine in ENGINES if renderer == "auto" else [renderer]:
        if on_engine:
            on_engine(ENGINES[engine])
        pages = root / engine
        pages.mkdir()
        try:
            if engine == "libreoffice":
                render_libreoffice(copy, pages, width, height, timeout)
            elif engine == "wps" and wps_export is not None:
                wps_export(copy, pages, width, height, timeout)
            else:
                render_com(engine, copy, pages, width, height, timeout, **({'steps': steps} if steps else {}))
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
        records.append(dict(slide_number=numbers[n-1], png_path=f"pages/{path.name}",
                            png_sha256=file_digest(path),
                            width=width, height=height, non_blank=True, issues=[]))
    return engine, paths, records


def _window_image(hwnd):
    """Print only this window, including its letterbox. Never sample the desktop."""
    import ctypes
    import win32gui
    import win32ui
    from PIL import Image

    x, y, right, bottom = win32gui.GetWindowRect(hwnd)
    w, h = right-x, bottom-y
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


_SHOW_START = 2.5
_SHOW_ADVANCE = 1.25
_SETTLE_LIMIT = 1.5


def playback_wait(steps):
    """Budget each page's initial frame and every click in the staged show."""
    frames = len(steps) + sum(steps)
    return _SHOW_START + max(0, frames-1)*_SHOW_ADVANCE + frames*_SETTLE_LIMIT


def _stable_frame(capture, last_frame=None):
    """Wait for toolbar fade, retaining every pixel of the latest full frame."""
    deadline = time.monotonic() + _SETTLE_LIMIT
    previous = capture()
    changed = False
    for _ in range(3):
        interval = .25 if last_frame is not None and not changed else .4
        if time.monotonic() + interval > deadline:
            break
        time.sleep(interval)
        current = capture()
        if current is previous:
            return current
        # WPS anchors controls to the 16:9 slide, above any window bars.
        # Stationary controls can persist across several samples. Only
        # shorten the wait after a transition, or when the preceding
        # click already showed the same region. Never reuse its pixels.
        width, height = current.size
        sw, sh = min(width, height*16/9), min(height, width*9/16)
        left, bottom = round((width-sw)/2), round((height+sh)/2)
        scale = max(1, sw/1280)
        roi = (left, max(0, bottom-round(90*scale)), min(width, left+round(240*scale)), bottom)
        corner = current.crop(roi).tobytes()
        if current.size != previous.size or corner != previous.crop(roi).tobytes():
            changed = True
        elif changed or (last_frame is not None and last_frame.size == current.size
                         and corner == last_frame.crop(roi).tobytes()):
            return current
        else:
            last_frame = None
        previous = current
    return previous


def _capture_show(deck, source, root, steps):
    import ctypes
    import win32gui as gui
    from scripts.project_io import atomic

    ctypes.windll.user32.SetProcessDPIAware()

    def windows():
        found = set()
        def collect(hwnd, _):
            if (gui.IsWindowVisible(hwnd) and gui.GetClassName(hwnd) == "Qt5QWindowIcon"
                    and source.stem.casefold() in gui.GetWindowText(hwnd).casefold()):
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
    times = []
    try:
        time.sleep(_SHOW_START)
        with _operation("View"):
            view = show.View
        with _operation("Window"):
            hwnd, = windows() - before
        for index, count in enumerate(steps, 1):
            image = None
            for k in range(count+1):
                if times:
                    with _operation(f"Next page={index} click={k}"):
                        view.Next()
                    time.sleep(_SHOW_ADVANCE)
                with _operation(f"Verify page={index} click={k}"):
                    unexpected = (view.Slide.SlideIndex != index or windows() - before != {hwnd}
                                  or source.stem.casefold() not in show.Presentation.Name.casefold())
                if unexpected:
                    raise _OfficeError(f"Unexpected WPS slideshow window or slide page={index} click={k}")
                with _operation(f"Capture page={index} click={k}"):
                    image = _stable_frame(lambda: _window_image(hwnd), image)
                    times.append(time.monotonic_ns())
                    image.save(root / f"frame_{len(times)-1}.png")
        atomic(root / "times.json", times)
    finally:
        with _operation("Exit", cleanup=True):
            show.View.Exit()
