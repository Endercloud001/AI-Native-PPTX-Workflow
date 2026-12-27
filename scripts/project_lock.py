"""Kernel-owned lock released on process exit. Never delete a live lock file."""
from contextlib import contextmanager
import os
from scripts.approvals import local


@contextmanager
def exclusive(path):
    local(path).parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
