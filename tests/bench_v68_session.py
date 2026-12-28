"""Opt-in desktop comparison of repeated CLI calls and a single WPS edit session."""
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter

from scripts.project_io import atomic, file_digest
from test_v6_defaults import plan, respond, start, write_pages


def test_edit_session(tmp_path):
    import win32com.client

    def hosts():
        query = "SELECT ProcessId FROM Win32_Process WHERE Name='wpp.exe'"
        return {p.ProcessId for p in win32com.client.GetObject("winmgmts:").ExecQuery(query)}

    deck = tmp_path / "garden"
    shown = start(deck)
    assert respond(deck, shown, "同意")["decision"] == "approve"
    plan(deck, shown)
    write_pages(deck, True)
    svg = deck / "04_slides/slide_01.svg"
    original = svg.read_bytes()
    command = [sys.executable, "-B", "scripts/preview.py", str(deck), "--renderer", "wps"]
    before = hosts()
    results = {}
    for mode in ("once", "session"):
        process = None
        rows = results[mode] = []
        try:
            for n in range(7):
                svg.write_bytes(original.replace(b'y="258"', f'y="{260 + n * 5}"'.encode()))
                started = perf_counter()
                if mode == "once":
                    raw = subprocess.check_output(command + ([] if n else ["--refresh"]), timeout=150)
                else:
                    if process is None:
                        process = subprocess.Popen(command + ["--session", "--refresh"],
                                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE)
                    else:
                        process.stdin.write(b"next\n")
                        process.stdin.flush()
                    raw = process.stdout.readline()
                elapsed = perf_counter() - started
                row = json.loads(raw)
                assert row["rebuilt"] == ([1] if n else [1, 2])
                hashes = [file_digest(Path(p["path"])) for p in row["pages"]]
                assert hashes == [p["png_sha256"] for p in row["pages"]]
                rows.append(dict(seconds=elapsed, hashes=hashes))
        finally:
            if process is not None:
                with process:
                    process.stdin.close()  # EOF must drain the owned host even after a failed assertion.
                    try:
                        assert process.wait(timeout=15) == 0
                    except subprocess.TimeoutExpired:
                        process.kill()
                        raise
        assert not hosts() - before
        assert len({r["hashes"][0] for r in rows}) == 7
        assert len({r["hashes"][1] for r in rows}) == 1
        print(mode, "first", rows[0]["seconds"], "edit median", median(r["seconds"] for r in rows[1:]))
    assert [r["hashes"] for r in results["once"]] == [r["hashes"] for r in results["session"]]
    atomic(tmp_path / "wps-session.json", results)
