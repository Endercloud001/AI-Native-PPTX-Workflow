"""Controlled scheduling, using only temporary project roots."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import time
from threading import Event
import pytest
from scripts import project_lock, verify_v6
from scripts.project_io import read
from scripts.build_pptx import build_deck, BuildError
from test_v6_build import candidate, upstream
from test_v6_critic_packets import batch, assign, evidence, actors


@pytest.mark.parametrize("crash", [True, False])
def test_c01_bounded_wait_and_kernel_release(tmp_path, crash):
    path = tmp_path / "锁" / "critic.lock"
    code = """from scripts.project_lock import exclusive
from pathlib import Path
import sys
with exclusive(Path(sys.argv[1])):
    print("locked", flush=True)
    input()
"""
    with subprocess.Popen([sys.executable, "-c", code, str(path)], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as child:
        try:
            with ThreadPoolExecutor(1) as pool:
                ready = pool.submit(child.stdout.readline)
                try:
                    assert ready.result(timeout=10).strip() == "locked"
                except BaseException:
                    child.kill()
                    raise
            started = time.monotonic()
            with pytest.raises(TimeoutError, match="LOCK_TIMEOUT.*test.*critic.lock"):
                with project_lock.exclusive(path, operation="test", timeout=0.1):
                    pytest.fail("stole lock")
            assert 0.08 <= time.monotonic() - started < 2
            if crash:
                child.kill()
            else:
                child.stdin.write("\n")
                child.stdin.flush()
            child.wait(timeout=5)
            with project_lock.exclusive(path, timeout=1):
                assert path.exists()
        finally:
            if child.poll() is None:
                child.kill()


def test_c01_wrong_order_and_recursion(tmp_path):
    with project_lock.exclusive(tmp_path / "critic.lock"):
        for name in ("critic.lock", "score.lock"):
            with pytest.raises(ValueError, match="LOCK_ORDER"):
                with project_lock.exclusive(tmp_path / name, timeout=0):
                    pytest.fail("wrong lock order")


def test_c03_stale_conversion_cannot_replace_success(candidate, monkeypatch):
    from scripts import build_pptx
    first = Event()
    stop = Event()
    original = build_pptx._assemble

    def pause(*args):
        if not first.is_set():
            first.set()
            assert stop.wait(25)
        return original(*args)

    monkeypatch.setattr(build_pptx, "_assemble", pause)
    with ThreadPoolExecutor(1) as pool:
        older = pool.submit(build_deck, candidate, pilot=True)
        try:
            assert first.wait(10)
            newer = build_deck(candidate, pilot=True)
            content = Path(newer["pptx_path"]).read_bytes()
        finally:
            stop.set()
        with pytest.raises(BuildError, match="STALE_ATTEMPT"):
            older.result(timeout=10)
    assert Path(newer["pptx_path"]).read_bytes() == content
    root = candidate / "06_output/review/builds"
    assert read(root / "latest-pilot.json") == {"build_id": newer["build_id"]}
    assert read(root / (newer["build_id"] + ".json"))["status"] == "success"


def test_runner_can_keep_shards_outside_shared_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(verify_v6, "ROOT", tmp_path / "worktree")
    monkeypatch.setenv("PPT_VERIFY_CACHE", str(tmp_path / "short"))
    first, second = verify_v6.new_run(), verify_v6.new_run()
    assert first.parent == second.parent == tmp_path / "short"
    assert first.is_dir() and second.is_dir() and first != second
    assert not (tmp_path / "worktree").exists()


def test_c07_runner_isolates_two_copies(tmp_path, monkeypatch):
    commands = []
    def run(cmd, **kwargs):
        from types import SimpleNamespace
        commands.append((cmd, kwargs["env"]["TEMP"], kwargs["stdout"].name))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(verify_v6, "ROOT", tmp_path)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(verify_v6.subprocess, "run", run)
    for _ in range(2):
        verify_v6.run(1, ["tests/test_render_qa.py"], verify_v6.new_run())
    def fields(item):
        cmd, temp, log = item
        return [cmd[cmd.index(arg)+1] for arg in ("--basetemp", "-o", "--junitxml")] + [temp, log]
    assert all(a != b for a, b in zip(*map(fields, commands), strict=True))


def test_c02_identical_and_conflicting_receipts(batch):
    from scripts.critic_packets import receive
    deck, report, _ = batch
    packet = assign(batch)
    first = evidence(batch, packet)
    other = evidence(batch, packet, event_id="different", text="Other reply")
    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(lambda _: receive(deck, report, first), range(2)))
    assert replies[0] == replies[1]
    with pytest.raises(ValueError, match="different"):
        receive(deck, report, other)
    rows = read(deck / "06_output/review/dispatches.json")
    assert len(rows) == 1
    assert read(deck / "06_output/review/observations" / (packet["packet_id"] + ".json")) == replies[0]


def test_c04_staged_original_cannot_publish_after_render_switch(batch, monkeypatch):
    from contextlib import contextmanager
    from scripts import comparison_evidence, review_packet
    from scripts.project_io import atomic
    deck, report, _ = batch
    entered, release = Event(), Event()

    @contextmanager
    def export(*args):
        entered.set()
        assert release.wait(10)
        yield False

    monkeypatch.setattr(comparison_evidence, "prepare_references", export)
    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(review_packet.bind_review, deck, report, **actors(), binding_only=True)
        try:
            assert entered.wait(5)
            with project_lock.commit_lock(deck, "new render", timeout=1):
                atomic(deck / "06_output/review/renders/current.json", {"render_id": "a"*32})
        finally:
            release.set()
        with pytest.raises(ValueError, match="Stale render_id"):
            result.result(timeout=10)
    assert not (deck / "06_output/review/dispatches.json").exists()


def test_c06_equal_names_do_not_share_locks(tmp_path):
    a, b = (tmp_path / name for name in ("一", "二"))
    with project_lock.commit_lock(a):
        with project_lock.commit_lock(b, timeout=0):
            assert not (a / "06_output/review/score.lock").samefile(b / "06_output/review/score.lock")
