"""Publish the validated PPTX and optional SVG reference backup."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time
from uuid import uuid4


def replace_with_retry(source, target):
    for delay in (0.1, 0.3, None):
        try:
            os.replace(source, target)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) != 32 or delay is None:
                raise
            time.sleep(delay)


def _digest(path):
    hasher = hashlib.sha256()
    try:
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                hasher.update(chunk)
    except FileNotFoundError:
        return None
    return hasher.hexdigest()


def _marker(primary):
    return primary.with_name(f".{primary.name}.publish.json")


def _journal_digest(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode("utf-8")).hexdigest()


def _backup(primary):
    return primary.with_name(f"{primary.stem}_svg_backup.pptx")


def _local(path):
    if path.resolve() != path.absolute() or path.is_symlink():
        raise ValueError(f"Redirected publication file: {path}")
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError(f"Unsafe publication file: {path}")
    return path


def _snapshot(target, token):
    return target.with_name(f".{target.name}.{token}.previous")


def publication_blockers(primary):
    try:
        if primary.suffix.lower() != ".pptx":
            return [f"Expected a PPTX publication: {primary}"]
        _local(primary)
        if _local(_marker(primary)).exists():
            return [f"Unfinished publication for {primary}. Stop the writer and run publish_pair.py recover."]
    except (ValueError, OSError) as exc:
        return [str(exc)]
    return []


def _remove(paths):
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            # Once the marker is gone a stray snapshot cannot activate a recovery.
            pass


def recover_pair(primary):
    """Roll back an interrupted replacement without changing any build or QA record."""
    if primary.suffix.lower() != ".pptx":
        raise ValueError(f"Expected a PPTX publication: {primary}")
    _local(primary)
    marker = _local(_marker(primary))
    state = json.loads(marker.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or state.pop("journal_sha256", None) != _journal_digest(state):
        raise ValueError(f"Damaged publication journal: {marker}")
    token = state["token"]
    before, after = state["before"], state["after"]
    if (state["primary"] != primary.name or not re.fullmatch(r"[0-9a-f]{32}", token)
            or not isinstance(before, list) or not isinstance(after, list)
            or len(before) not in (1, 2) or len(before) != len(after)
            or any(not re.fullmatch(r"[0-9a-f]{64}", value)
                   for value in after + [old for old in before if old is not None])):
        raise ValueError(f"Invalid publication journal: {marker}")
    targets = [primary, _backup(primary)][:len(before)]
    snapshots = [_local(_snapshot(_local(path), token)) for path in targets]
    restore = []
    for path, original, new, saved in zip(targets, before, after, snapshots, strict=True):
        current = _digest(path)
        if current == original:
            continue
        if current != new or _digest(saved) != original:
            raise ValueError(f"Cannot recover changed publication or snapshot: {path}")
        restore.append((path, original, saved))
    for path, original, saved in restore:
        if original is None:
            path.unlink()
        else:
            replace_with_retry(saved, path)
    if [_digest(path) for path in targets] != before:
        raise ValueError("Restored publication differs from previous bytes")
    marker.unlink()
    _remove(snapshots)


def publish_pair(temp_deck, primary_path, temp_backup, backup_path, *, expected=None):
    """Install files validated by the builder. Only the caller may register success."""
    if errors := publication_blockers(primary_path):
        raise ValueError(errors[0])
    if (temp_backup is None) != (backup_path is None):
        raise ValueError("Expected both staged and target backup or neither")
    staged, targets = [temp_deck], [primary_path]
    if backup_path is not None:
        if backup_path != _backup(primary_path):
            raise ValueError(f"Unexpected SVG backup target: {backup_path}")
        staged.append(temp_backup)
        targets.append(backup_path)
    paths = staged + targets
    if len({p.name.casefold() for p in paths}) != len(paths):
        raise ValueError("Aliased publication files")
    for path in paths:
        if path.parent != primary_path.parent or path.suffix.lower() != ".pptx":
            raise ValueError(f"Expected a PPTX in the target directory: {path}")
        _local(path)
    token = uuid4().hex
    marker = _marker(primary_path)
    snapshots = [_snapshot(path, token) for path in targets]
    before = [_digest(path) for path in targets]
    after = [_digest(path) for path in staged]
    if None in after or hashlib.sha256(b"").hexdigest() in after:
        raise ValueError(f"Missing or empty staged publication: {staged}")
    if expected is not None and (after[0], after[1] if backup_path else None) != expected:
        raise ValueError("Changed staged publication after validation")
    created = []
    owns_marker = False
    try:
        for target, saved, fingerprint in zip(targets, snapshots, before):
            if fingerprint is not None:
                with target.open("rb") as source, saved.open("xb") as destination:
                    created.append(saved)
                    shutil.copyfileobj(source, destination)
                if _digest(saved) != fingerprint:
                    raise ValueError(f"Changed publication snapshot: {target}")
        with marker.open("x", encoding="utf-8") as stream:
            owns_marker = True
            # Another publisher may have completed while we copied the originals.
            # Never roll back a newer pair with these now-stale snapshots.
            if [_digest(_local(path)) for path in targets] != before:
                raise ValueError("Publication targets changed before exclusive access")
            if [_digest(_local(path)) for path in staged] != after:
                raise ValueError("Changed staged publication before installation")
            state = dict(primary=primary_path.name, token=token, before=before, after=after)
            json.dump({**state, "journal_sha256": _journal_digest(state)}, stream)
            stream.flush()
            os.fsync(stream.fileno())
    except (OSError, ValueError):
        if owns_marker:
            marker.unlink(missing_ok=True)
        _remove(created)
        raise
    try:
        for source, target in zip(staged, targets):
            replace_with_retry(source, target)
        if [_digest(path) for path in targets] != after:
            raise ValueError("PPTX publication mismatch: staged and installed bytes differ")
        marker.unlink()
    except (OSError, ValueError) as error:
        try:
            recover_pair(primary_path)
        except (ValueError, OSError) as rollback:
            raise OSError(f"Failed publication: {error}. Recovery failed: {rollback}") from rollback
        raise
    _remove(created)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "recover"])
    parser.add_argument("primary", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    status = "clear"
    try:
        errors = publication_blockers(args.primary)
        if errors and args.action == "recover":
            recover_pair(args.primary)
            status, errors = "restored", []
    except (ValueError, OSError, KeyError, TypeError) as exc:
        errors = [str(exc)]
    result = dict(status="blocked" if errors else status, errors=errors)
    print(json.dumps(result) if args.json else " | ".join(errors) or status)
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
