"""T15. Temporary builds, with faults injected at the operating-system boundary."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def output(tmp_path):
    folder = tmp_path / "项目 “交付”" / "06_output"
    folder.mkdir(parents=True)
    for name, data in [("deck.pptx", b"old main"), ("deck_svg_backup.pptx", b"old backup"),
                       (".new-main.pptx", b"new main"), (".new-backup.pptx", b"new backup")]:
        (folder / name).write_bytes(data)
    return folder


def pair(folder):
    return tuple((folder / name).read_bytes() if (folder / name).exists() else None
                 for name in ("deck.pptx", "deck_svg_backup.pptx"))


# Exercise the builder's publication API without adding a CLI that could bypass the gates.
DRIVER = r"""
import hashlib, json, os, sys, time
from pathlib import Path
from scripts.publish_pair import publish_pair

out = Path(sys.argv[1])
main, backup = out / "deck.pptx", out / "deck_svg_backup.pptx"
fault = sys.argv[2]
replace = os.replace
events = {"waits": [], "refused": 0}
time.sleep = events["waits"].append

def filesystem(src, dst):
    if Path(dst) == main and (fault in ("locked", "permanent") or
                              fault == "transient" and events["refused"] < 2):
        events["refused"] += 1
        exc = PermissionError("package denied")
        exc.winerror = 5 if fault == "permanent" else 32
        raise exc
    if Path(dst) == backup and fault in ("backup", "interrupted", "loser"):
        raise OSError("backup denied")
    if Path(dst) == main and fault == "interrupted" and main.read_bytes() == b"new main":
        raise OSError("restore denied")
    replace(src, dst)
    if Path(dst) == backup and fault == "crash":
        os._exit(89)
    if Path(dst) == backup and fault == "corrupted":
        backup.write_bytes(b"corrupted during installation")

os.replace = filesystem
staged = [out / ".new-main.pptx", out / ".new-backup.pptx"]
options = {}
if fault == "changed":
    options["expected"] = tuple(hashlib.sha256(p.read_bytes()).hexdigest() for p in staged)
    staged[1].write_bytes(b"swapped after validation")
elif fault == "outside":
    staged[1] = out.parent / "elsewhere.pptx"
elif fault == "alias":
    staged[1] = main
elif fault == "unrelated":
    backup = out / "unrelated.pptx"
elif fault == "incomplete":
    backup = None
elif fault == "single":
    backup = staged[1] = None
    options["expected"] = (hashlib.sha256(staged[0].read_bytes()).hexdigest(), None)
elif fault == "disk-full":
    def no_space(fd):
        raise OSError("no space to sync")
    os.fsync = no_space
elif fault == "race":
    # A second builder finishes between the first builder's read and exclusive create.
    def competing_builder(event, args):
        global fault
        if event == "open" and args[0] == str(out / ".deck.pptx.publish.json") and fault == "race":
            fault = "winner"
            first, second = out / ".winner-main.pptx", out / ".winner-backup.pptx"
            first.write_bytes(b"winner main")
            second.write_bytes(b"winner backup")
            publish_pair(first, main, second, backup)
            fault = "loser"
    sys.addaudithook(competing_builder)
try:
    publish_pair(staged[0], main, staged[1], backup, **options)
except (ValueError, OSError) as exc:
    print(json.dumps({**events, "error": str(exc)}))
    sys.exit(1)
print(json.dumps(events))
"""


def run(folder, fault, status):
    proc = subprocess.run([sys.executable, "-X", "utf8", "-c", DRIVER, str(folder), fault],
                          cwd=ROOT, capture_output=True, encoding="utf-8", timeout=15)
    if status == 89:
        assert proc.returncode == 89, (proc.stdout, proc.stderr)
        return
    assert proc.returncode == status and proc.stdout, (proc.stdout, proc.stderr)
    return json.loads(proc.stdout)


def test_backup_failure_restores_both_old_files(output):
    report = run(output, "backup", 1)
    assert "backup denied" in report["error"]
    assert pair(output) == (b"old main", b"old backup")


@pytest.mark.parametrize("fault,status,refusals,waits", [
    ("transient", 0, 2, [0.1, 0.3]),
    ("locked", 1, 3, [0.1, 0.3]),
    ("permanent", 1, 1, []),
])
def test_retry_only_sharing_violations(output, fault, status, refusals, waits):
    report = run(output, fault, status)
    assert report["waits"] == waits and report["refused"] == refusals
    assert pair(output) == ((b"old main", b"old backup") if status else (b"new main", b"new backup"))


def command(folder, action, status):
    proc = subprocess.run([sys.executable, "-X", "utf8", "scripts/publish_pair.py", action,
                           str(folder / "deck.pptx"), "--json"], cwd=ROOT,
                          capture_output=True, encoding="utf-8", timeout=15)
    assert proc.returncode == status and proc.stdout, (proc.stdout, proc.stderr)
    return json.loads(proc.stdout)


def test_interrupted_recovery_blocks_next_attempt_until_old_pair_is_restored(output):
    report = run(output, "interrupted", 1)
    assert "backup denied" in report["error"] and "restore denied" in report["error"]
    assert command(output, "check", 1)["errors"]
    (output / ".new-main.pptx").write_bytes(b"another attempt")
    assert "recover" in run(output, "retry", 1)["error"]
    assert pair(output) == (b"new main", b"old backup")
    assert command(output, "recover", 0)["status"] == "restored"
    assert pair(output) == (b"old main", b"old backup")
    assert not command(output, "check", 0)["errors"]
    run(output, "retry", 0)
    assert pair(output) == (b"another attempt", b"new backup")


@pytest.mark.parametrize("invalid", ["changed", "empty", "missing"])
def test_invalid_second_stage_never_installs_main(output, invalid):
    backup = output / ".new-backup.pptx"
    if invalid == "empty":
        backup.write_bytes(b"")
    elif invalid == "missing":
        backup.unlink()
    assert "staged" in run(output, invalid, 1)["error"]
    assert pair(output) == (b"old main", b"old backup")
    assert (output / ".new-main.pptx").read_bytes() == b"new main"
    assert not command(output, "check", 0)["errors"]


def test_post_installation_mismatch_is_never_published(output):
    report = run(output, "corrupted", 1)
    assert "publication" in report["error"]
    assert command(output, "check", 1)["errors"]
    assert command(output, "recover", 1)["errors"]
    assert pair(output)[1] == b"corrupted during installation"
    # A manually verified original is safe to keep. Recovery completes the other side.
    (output / "deck_svg_backup.pptx").write_bytes(b"old backup")
    command(output, "recover", 0)
    assert pair(output) == (b"old main", b"old backup")


@pytest.mark.parametrize("invalid", ["outside", "alias", "unrelated", "incomplete"])
def test_rejects_unsafe_paths_before_consuming_staged_files(output, invalid):
    outside = output.parent / "elsewhere.pptx"
    outside.write_bytes(b"private")
    original = {p.name: p.read_bytes() for p in output.iterdir()}
    assert run(output, invalid, 1)["error"]
    assert {p.name: p.read_bytes() for p in output.iterdir()} == original
    assert outside.read_bytes() == b"private"


def test_process_dies_after_both_renames_before_commit(output):
    run(output, "crash", 89)
    assert pair(output) == (b"new main", b"new backup")
    assert command(output, "check", 1)["errors"]
    command(output, "recover", 0)
    assert pair(output) == (b"old main", b"old backup")
    assert {p.name for p in output.iterdir()} == {"deck.pptx", "deck_svg_backup.pptx"}
    assert command(output, "recover", 0)["status"] == "clear"


@pytest.mark.parametrize("symmetric", [False, True])
def test_damaged_journal_cannot_partially_restore_or_clear_guard(output, symmetric):
    run(output, "crash", 89)
    journal = output / ".deck.pptx.publish.json"
    state = json.loads(journal.read_bytes())
    state["after"].pop()
    if symmetric:
        state["before"].pop()
    journal.write_text(json.dumps(state), encoding="utf-8")
    assert command(output, "recover", 1)["errors"]
    assert pair(output) == (b"new main", b"new backup")
    assert command(output, "check", 1)["errors"]


def test_failed_sync_before_rename_leaves_originals_and_no_dangling_journal(output):
    original = {p.name: p.read_bytes() for p in output.iterdir()}
    assert "no space" in run(output, "disk-full", 1)["error"]
    assert {p.name: p.read_bytes() for p in output.iterdir()} == original
    run(output, "retry", 0)


def test_rollback_first_build_removes_new_primary_when_no_pair_existed(output):
    (output / "deck.pptx").unlink()
    (output / "deck_svg_backup.pptx").unlink()
    run(output, "backup", 1)
    assert pair(output) == (None, None)
    assert {p.name for p in output.iterdir()} == {".new-backup.pptx"}


def test_explicit_single_output_does_not_claim_or_replace_an_unrelated_backup(output):
    run(output, "single", 0)
    assert pair(output) == (b"new main", b"old backup")


@pytest.mark.skipif(os.name != "nt", reason="Windows delete-sharing semantics")
def test_actual_windows_handle_prevents_backup_rename_only_until_closed(output):
    with (output / "deck_svg_backup.pptx").open("rb"):
        report = run(output, "real-handle", 1)
    # MoveFileExW may report ACCESS_DENIED instead of SHARING_VIOLATION for open targets.
    if "WinError 5]" in report["error"]:
        assert report["waits"] == []
    else:
        assert "WinError 32]" in report["error"] and report["waits"] == [0.1, 0.3]
    assert pair(output) == (b"old main", b"old backup")
    (output / ".new-main.pptx").write_bytes(b"new main")
    run(output, "retry", 0)
    assert pair(output) == (b"new main", b"new backup")


def test_stale_writer_cannot_rollback_a_newer_successful_pair(output):
    report = run(output, "race", 1)
    assert pair(output) == (b"winner main", b"winner backup")
    assert "changed" in report["error"].lower()
    assert not command(output, "check", 0)["errors"]
