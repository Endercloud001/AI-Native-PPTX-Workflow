"""Exercise the same supervised worker protocol without opening a desktop."""
from contextlib import contextmanager
import io
import json
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

from scripts import page_export, preview
from scripts.project_io import file_digest
from test_v6_build import candidate, upstream
from test_v6_pilot import export


def test_session_rechecks_inputs_and_approval(candidate, monkeypatch, capsys):
    deck = candidate
    calls = []
    svg = deck / "04_slides/slide_02.svg"
    gate = deck / "06_output/review/gate1/current.json"

    @contextmanager
    def session():
        try:
            yield export
        finally:
            calls.append("closed")

    def edits():
        yield "next\n"
        svg.write_bytes(svg.read_bytes() + b" ")
        yield "next\n"
        gate.unlink()
        yield "next\n"

    monkeypatch.setattr(page_export, "wps_session", session)
    monkeypatch.setattr(sys, "argv", ["preview.py", str(deck), "--renderer", "wps", "--session"])
    monkeypatch.setattr(sys, "stdin", Mock(readline=Mock(side_effect=edits())))
    with pytest.raises(SystemExit) as exc:
        preview.main()
    assert exc.value.code == 2 and calls == ["closed"]
    out, err = capsys.readouterr()
    assert "current.json" in err
    assert [json.loads(line)["rebuilt"] for line in out.splitlines()] == [[1, 2], [], [2]]
    assert not (deck / "05_qa/qa_report.json").exists()


@pytest.mark.parametrize("command", ["", "quit\n", "bad\n"])
def test_cli_session_closes_on_eof_quit_and_invalid_input(monkeypatch, command):
    done = []

    @contextmanager
    def session():
        try:
            yield None
        finally:
            done.append(True)

    monkeypatch.setattr(page_export, "wps_session", session)
    monkeypatch.setattr(preview, "preview", lambda **_: {})
    monkeypatch.setattr(sys, "stdin", io.StringIO(command))
    monkeypatch.setattr(sys, "argv", ["preview.py", ".", "--renderer", "wps", "--session"])
    if command.startswith("bad"):
        with pytest.raises(SystemExit):
            preview.main()
    else:
        preview.main()
    assert done == [True]


def test_damaged_second_export_does_not_publish(candidate):
    deck = candidate
    first = preview.preview(deck, renderer="wps", wps_export=export)
    paths = [Path(p["path"]) for p in first["pages"]] + [deck / "06_output/preview/index.json"]
    before = [file_digest(p) for p in paths]
    with pytest.raises(RuntimeError, match="exactly"):
        preview.preview(deck, renderer="wps", refresh=True, wps_export=lambda *args: None)
    assert before == [file_digest(p) for p in paths]


def test_reused_png_changed_while_exporting_another_page(candidate):
    deck = candidate
    first = preview.preview(deck, renderer="wps", wps_export=export)
    reused, rebuilt = [Path(p["path"]) for p in first["pages"]]
    initial = file_digest(rebuilt)
    svg = deck / "04_slides/slide_02.svg"
    svg.write_bytes(svg.read_bytes() + b" ")

    def interfere(*args):
        export(*args)
        reused.write_bytes(b"changed during export")

    with pytest.raises(ValueError, match="Preview images changed"):
        preview.preview(deck, renderer="wps", wps_export=interfere)
    assert file_digest(rebuilt) == initial
    assert preview.preview(deck, renderer="wps", wps_export=export)["rebuilt"] == [1, 2]


@pytest.mark.parametrize("mode", ["normal", "expired", "preexisting", "shared", "error"])
def test_worker_never_reuses_or_quits_shared_host(tmp_path, monkeypatch, mode):
    client = pytest.importorskip("win32com.client")
    pipe, app, first, second = Mock(), Mock(), Mock(), Mock()
    app.Presentations.Count = 0
    first.Slides.Count = second.Slides.Count = 1
    app.Presentations.Open.side_effect = [first, second]
    monkeypatch.setattr(client, "DispatchEx", lambda _: app)
    monkeypatch.setattr(page_export, "_owned_pid", lambda *_: None if mode == "preexisting" else 42)
    pipe.poll.return_value = mode != "expired"

    def requests():
        yield True
        if mode == "shared":
            app.Presentations.Count = 1
        if mode == "error":
            second.Slides.Item.return_value.Export.side_effect = RuntimeError("export failed")
        yield (tmp_path / "b.pptx", tmp_path, 320, 180)
        yield None

    pipe.recv.side_effect = requests()
    page_export._office_worker(pipe, "wps", tmp_path / "a.pptx", tmp_path, 320, 180)
    first.Close.assert_called_once()
    assert second.Close.call_count == int(mode in ("normal", "error"))
    assert app.Quit.call_count == int(mode not in ("preexisting", "shared"))
    events = [args.args[0][0] for args in pipe.send.call_args_list]
    assert ("expired" in events) == (mode == "expired")
    assert ("error" in events) == (mode in ("error", "shared"))
    assert ("shared" in events) == (mode == "shared")
    assert events[-1] == "done"


def test_expired_worker_drains_shared_handle_and_restarts_once(tmp_path, monkeypatch):
    api = pytest.importorskip("win32api")
    events = pytest.importorskip("win32event")
    ctx, expired, active, handle = Mock(), Mock(), Mock(), Mock()
    ctx.Pipe.side_effect = [(expired, Mock()), (active, Mock())]
    ctx.Process.return_value.is_alive.return_value = False
    ctx.Process.return_value.exitcode = 0
    monkeypatch.setattr(page_export.multiprocessing, "get_context", lambda _: ctx)
    monkeypatch.setattr(api, "OpenProcess", lambda *_: handle)
    terminate = Mock()
    monkeypatch.setattr(api, "TerminateProcess", terminate)
    monkeypatch.setattr(events, "WaitForSingleObject", lambda *_: events.WAIT_TIMEOUT)
    expired.poll.return_value = active.poll.return_value = True
    expired.recv.side_effect = [("owner", 42), ("ready", None), ("expired", None),
                                ("shared", None), ("done", None)]
    active.recv.side_effect = [("done", None)]
    with page_export.wps_session() as render:
        assert not ctx.Process.called
        render(tmp_path / "a.pptx", tmp_path, 320, 180, 10)
        render(tmp_path / "b.pptx", tmp_path, 320, 180, 10)
    assert ctx.Process.call_count == 2
    assert ctx.Process.call_args.kwargs["args"][2].name == "b.pptx"
    expired.send.assert_called_once_with(True)
    handle.Close.assert_called_once()
    terminate.assert_not_called()
    expired.close.assert_called_once()
    active.close.assert_called_once()


@pytest.fixture
def office_fault(tmp_path, monkeypatch):
    """Run the worker inline, with the same error pipe consumed by render_com."""
    client = pytest.importorskip("win32com.client")
    com = pytest.importorskip("pythoncom")
    gui = pytest.importorskip("win32gui")
    app, deck, show = Mock(), Mock(), Mock()
    app.Presentations.Open.return_value = deck
    deck.Slides.Count = 1
    deck.SlideShowSettings.Run.return_value = show
    monkeypatch.setattr(client, "DispatchEx", Mock(return_value=app))
    monkeypatch.setattr(page_export, "_owned_pid", lambda *_: None)
    show.View.Slide.SlideIndex = 1
    show.Presentation.Name = "secret.pptx"

    def enumerate_windows(visit, _):
        if deck.SlideShowSettings.Run.called:
            visit(7, None)

    monkeypatch.setattr(gui, "EnumWindows", enumerate_windows)
    monkeypatch.setattr(gui, "IsWindowVisible", lambda _: True)
    monkeypatch.setattr(gui, "GetClassName", lambda _: "Qt5QWindowIcon")
    monkeypatch.setattr(gui, "GetWindowText", lambda _: "private title secret.pptx")
    monkeypatch.setattr(page_export.time, "sleep", Mock())
    monkeypatch.setattr("ctypes.windll.user32.SetProcessDPIAware", Mock())

    ctx, parent, child = Mock(), Mock(), Mock()
    ctx.Pipe.return_value = parent, child
    process = ctx.Process.return_value
    process.is_alive.return_value = False
    process.exitcode = 0
    messages = []
    child.send.side_effect = messages.append
    parent.poll.side_effect = lambda *_: bool(messages)
    parent.recv.side_effect = lambda: messages.pop(0)

    def start():
        job = ctx.Process.call_args.kwargs
        job["target"](*job["args"], **job["kwargs"])

    process.start.side_effect = start
    monkeypatch.setattr(page_export.multiprocessing, "get_context", lambda _: ctx)
    fault = com.com_error(-2147352567, "secret.pptx",
                          (0, "private title", "private text", None, 0, -2147467259), None)
    calls = dict(Open=app.Presentations.Open, Export=deck.Slides.Item.return_value.Export,
                 Run=deck.SlideShowSettings.Run, Close=deck.Close, Next=show.View.Next,
                 Exit=show.View.Exit, DispatchEx=client.DispatchEx)

    def fail(operation, error=fault):
        if operation != "PrintWindow":
            monkeypatch.setattr(page_export, "_window_image", Mock())
            calls[operation].side_effect = [None, error] if operation == "Next" else error
        with pytest.raises(RuntimeError) as caught:
            page_export.render_com("wps", tmp_path / "secret.pptx", tmp_path / "wps",
                                   320, 180, 10, steps=[2])
        expected = page_export.RendererUnavailable if operation == "DispatchEx" else RuntimeError
        assert type(caught.value) is expected
        assert calls[operation].call_count == (2 if operation == "Next" else 1)
        return str(caught.value)

    return fail, calls


def test_office_fault_print_window_has_fixed_name_and_frame(office_fault, monkeypatch):
    fail, calls = office_fault
    gui = pytest.importorskip("win32gui")
    ui = pytest.importorskip("win32ui")
    monkeypatch.setattr(gui, "GetWindowRect", lambda _: (0, 0, 320, 180))
    for name in ("GetWindowDC", "ReleaseDC", "DeleteObject"):
        monkeypatch.setattr(gui, name, Mock())
    monkeypatch.setattr(ui, "CreateDCFromHandle", Mock())
    monkeypatch.setattr(ui, "CreateBitmap", Mock())
    calls["PrintWindow"] = Mock(return_value=0)
    monkeypatch.setattr("ctypes.windll.user32.PrintWindow", calls["PrintWindow"])
    assert fail("PrintWindow") == "wps export failed: Capture page=1 click=0 WPS PrintWindow failed"


@pytest.mark.parametrize("operation", ["Open", "Export", "Run", "Run+Close"])
def test_office_fault_original_discovery_tuple(office_fault, operation):
    fail, calls = office_fault
    fault = RuntimeError(-2147352567, "test", (0, None, None, None, 0, -2147467259), None)
    cleanup = ""
    if operation == "Run+Close":
        calls["Close"].side_effect = RuntimeError("cleanup")
        cleanup = " | cleanup: Close RuntimeError"
        operation = "Run"
    page = " page=1" if operation == "Export" else ""
    assert fail(operation, fault) == (
        f"wps export failed: {operation}{page} HRESULT=-2147352567 scode=-2147467259{cleanup}")


@pytest.mark.parametrize("fault", [
    RuntimeError("secret.pptx HRESULT=-2147352567 scode=-2147467259"),
    RuntimeError("WPS PrintWindow failed"),
    RuntimeError(-2147352567, "title", (0, None, None, None, 0, -2147467259)),
    RuntimeError(-2147352567, 123, (0, None, None, None, 0, -2147467259), None),
    RuntimeError(-2147352567, "title", [0, None, None, None, 0, -2147467259], None),
    RuntimeError(-2147352567, "title", (0, None, None, None, 0, -2147467259, 1), None),
    RuntimeError(-2147352567, "title", (0, 123, None, None, 0, -2147467259), None),
    RuntimeError(-2147352567, "title", (0, None, None, None, 0, True), None),
    RuntimeError(-2147352567, "title", (0, None, None, None, 0, "-2147467259"), None),
    RuntimeError(True, "title", (0, None, None, None, 0, -2147467259), None),
    RuntimeError(-2147352567, "title", (0, None, None, None, 0, -2147467259), "text"),
    RuntimeError(-2147352567, "title", (0, None, None, None, 0, -2147467259), -1),
    RuntimeError(-2147352567, "title", (65536, None, None, None, 0, -2147467259), None),
    RuntimeError(-2147352567, "title", (0, None, None, None, -1, -2147467259), None),
    RuntimeError(-2147352567, "title", (0, None, None, None, 0, 2**64), None),
    ValueError(-2147352567, "title", (0, None, None, None, 0, -2147467259), None),
])
def test_office_fault_rejects_unverified_codes(office_fault, fault):
    fail, _ = office_fault
    assert fail("Open", fault) == f"wps export failed: Open {type(fault).__name__}"


def test_office_fault_unrelated_attributes_do_not_identify_com(office_fault):
    fail, _ = office_fault
    fault = ValueError("private text")
    fault.hresult = -2147352567
    fault.excepinfo = (0, None, None, None, 0, -2147467259)
    assert fail("Open", fault) == "wps export failed: Open ValueError"


@pytest.mark.parametrize("operation", ["Open", "Export", "Run"])
def test_office_fault_identifies_operation_without_document_data(office_fault, operation):
    fail, _ = office_fault
    page = " page=1" if operation == "Export" else ""
    assert fail(operation) == (
        f"wps export failed: {operation}{page} HRESULT=-2147352567 scode=-2147467259")


def test_office_fault_names_next_target(office_fault):
    fail, _ = office_fault
    assert fail("Next") == (
        "wps export failed: Next page=1 click=2 HRESULT=-2147352567 scode=-2147467259")


def test_office_fault_keeps_run_before_close(office_fault):
    fail, calls = office_fault
    calls["Close"].side_effect = RuntimeError("private text")
    assert fail("Run") == (
        "wps export failed: Run HRESULT=-2147352567 scode=-2147467259"
        " | cleanup: Close RuntimeError")
    calls["Close"].assert_called_once()


def test_office_fault_close_alone_fails(office_fault):
    fail, _ = office_fault
    assert fail("Close") == "wps export failed: Close HRESULT=-2147352567 scode=-2147467259"


def test_office_fault_unavailable_only_on_dispatch(office_fault):
    fail, calls = office_fault
    assert fail("DispatchEx") == (
        "Kwpp.Application unavailable: DispatchEx HRESULT=-2147352567 scode=-2147467259")
    calls["Open"].assert_not_called()


def test_office_fault_nested_cleanup(office_fault):
    fail, calls = office_fault
    calls["Exit"].side_effect = ValueError("private title")
    calls["Close"].side_effect = OSError("secret.pptx")
    assert fail("Next") == (
        "wps export failed: Next page=1 click=2 HRESULT=-2147352567 scode=-2147467259"
        " | cleanup: Exit ValueError | cleanup: Close OSError")
