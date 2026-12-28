"""Checked project paths, canonical hashes, JSON publication and evidence timestamps."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from uuid import uuid4


def digest(data):
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def local(path):
    expected = path.absolute()
    if path.resolve() != expected:
        # Windows realpath can return a verbatim path if a missing directory
        # appears mid-resolution. Require a fresh exact match, never strip prefixes.
        if os.name != "nt" or path.resolve() != expected:
            raise ValueError(f"Redirected project file: {path}")
    return path


def read(path):
    return json.loads(local(path).read_text(encoding="utf-8-sig"))


def replace_with_retry(source, target):
    """Retry only Windows sharing violations. Never mask a permission failure."""
    for delay in (0.1, 0.3, None):
        try:
            os.replace(source, target)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) != 32 or delay is None:
                raise
            time.sleep(delay)


def json_bytes(data):
    """The exact on-disk encoding used by atomic(), including platform line endings."""
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    return text.replace("\n", os.linesep).encode("utf-8")


def atomic(path, data):
    local(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{uuid4().hex}.tmp")
    try:
        tmp.write_bytes(json_bytes(data))
        replace_with_retry(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def now():
    return datetime.now(timezone.utc).isoformat()


def timestamp(value):
    at = datetime.fromisoformat(value)
    if at.tzinfo is None or at > datetime.now(timezone.utc):
        raise ValueError("Missing timezone or future timestamp")
    return at


def file_digest(path):
    checksum = hashlib.sha256()
    with local(path).open("rb") as stream:
        while chunk := stream.read(256 * 1024):
            checksum.update(chunk)
    return checksum.hexdigest()


def write_asset_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def write_text(path: Path, content: str) -> None:
    """Publish template text with the same durability as its binary assets."""
    write_asset_bytes(path, content.encode("utf-8"))
