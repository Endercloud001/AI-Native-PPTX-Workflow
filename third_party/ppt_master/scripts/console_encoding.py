"""UTF-8 stdio helper for the trimmed MIT-licensed ppt-master runtime."""

from __future__ import annotations

import io
import sys
from typing import TextIO


def _reconfigure_stream(stream: TextIO) -> TextIO:
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
        return stream
    except AttributeError:
        buffer = getattr(stream, "buffer", None)
        if buffer is None:
            return stream
        return io.TextIOWrapper(buffer, encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return stream


def read_utf8_stdin() -> str:
    """Read redirected stdin as UTF-8."""
    stream = sys.stdin
    if stream is None:
        raise OSError("standard input is unavailable")
    reconfigure = getattr(stream, "reconfigure", None)
    if callable(reconfigure) and not getattr(stream, "isatty", lambda: False)():
        try:
            reconfigure(encoding="utf-8", errors="strict")
        except (OSError, ValueError):
            pass
    return stream.read()


def configure_utf8_stdio() -> None:
    """Ensure stdout/stderr use UTF-8 on Windows consoles."""
    sys.stdout = _reconfigure_stream(sys.stdout)
    sys.stderr = _reconfigure_stream(sys.stderr)
