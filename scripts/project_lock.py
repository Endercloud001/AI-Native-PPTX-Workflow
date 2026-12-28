"""Kernel-owned lock released on process exit. Never delete a live lock file."""
from contextlib import contextmanager
import os
from scripts.project_io import local


def critic_lock(deck):
    """Serialize dispatches, observations and issue reconciliation on one project."""
    return exclusive(local(deck / "06_output/review") / "critic.lock")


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
