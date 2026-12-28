"""Bounded kernel locks. Never delete a lock file, including after a crash."""
from contextlib import contextmanager
import errno
import math
import os
import threading
import time

from scripts.project_io import local

_held = threading.local()


@contextmanager
def critic_lock(deck, *, resume=False, **kwargs):
    """Serialize dispatches, observations and issue reconciliation on one project."""
    root = local(deck / "06_output/review")
    with exclusive(root / "critic.lock", **kwargs):
        if not resume and local(root / "score-intent.json").exists():
            raise ValueError("Incomplete score commit. Retry the original review request.")
        yield


def _attempt(handle):
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def exclusive(path, *, operation="write", timeout=10.0):
    if timeout < 0 or not math.isfinite(timeout):
        raise ValueError("Expected a finite nonnegative lock timeout")
    held = _held.__dict__.setdefault("paths", set())
    key = local(path).absolute()
    if key in held or (key.name.casefold() == "score.lock" and key.with_name("critic.lock") in held):
        raise ValueError(f"LOCK_ORDER: {operation} cannot acquire {key} while holding {held}")
    key.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    deadline = started + timeout
    with key.open("a+b") as handle:
        delay = 0.005
        while True:
            try:
                _attempt(handle)
                break
            except OSError as exc:
                # MSVCRT maps ERROR_LOCK_VIOLATION to EACCES. File-open access
                # errors happen before this loop and must never be retried.
                if os.name == "nt":
                    busy = (exc.errno == errno.EACCES and getattr(exc, "winerror", None) in (None, 33))
                else:
                    busy = exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK)
                if not busy:
                    raise
                now = time.monotonic()
                if now >= deadline:
                    raise TimeoutError(f"LOCK_TIMEOUT: {operation} {key} after {now-started:.3f}s. "
                                       "Retry after the active writer finishes.") from exc
                time.sleep(min(delay, deadline - now))
                delay = min(delay * 2, 0.1)
        held.add(key)
        try:
            yield
        finally:
            held.remove(key)


@contextmanager
def commit_lock(deck, operation="commit", *, timeout=10.0, resume=False):
    """Only for brief joint changes of QA, render and critic state."""
    root = deck / "06_output/review"
    deadline = time.monotonic() + timeout
    with exclusive(root / "score.lock", operation=operation, timeout=timeout):
        with critic_lock(deck, operation=operation, timeout=max(0, deadline-time.monotonic()), resume=resume):
            yield
