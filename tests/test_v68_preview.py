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
