#!/usr/bin/env python3
"""Deterministic dry-run-by-default cleanup CLI for temporary QA and cache artifacts."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import stat
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
_SKIP_WALK_DIRS = frozenset({".venv", ".git", ".cache", ".pytest_cache", "decks"})
_PROTECTED_DECK_ENTRIES = frozenset(
    {
        "00_raw", "01_sources", "outline.md", "spec.json", "state.json", "revision.md", "slides",
        "02_outline.json", "03_spec.json", "04_slides",
    }
)


class CleanError(Exception):
    """Safety or validation error during cleanup."""


@dataclass(frozen=True)
class CleanCandidate:
    abs_path: Path
    rel_path: str
    kind: str
    entry_type: str
    size_bytes: int


def _size_bytes(path: Path) -> int:
    if path.is_symlink():
        return 0
    if path.is_file():
        return path.lstat().st_size
    total = 0
    for dirpath, _, filenames in os.walk(path, followlinks=False):
        for name in filenames:
            try:
                st = (Path(dirpath) / name).lstat()
                if stat.S_ISREG(st.st_mode):
                    total += st.st_size
            except OSError:
                continue
    return total


def _assert_safe(root: Path, target: Path, kind: str) -> str:
    if target.is_symlink():
        raise CleanError(f"Refusing symlink target: {target}")
    rel = target.resolve().relative_to(root.resolve())
    parts = tuple(p.lower() for p in rel.parts)
    if not parts or ".venv" in parts or ".git" in parts:
        raise CleanError(f"Protected path: {rel.as_posix()}")
    if parts[0] == "decks":
        if len(parts) < 3 or parts[2] in _PROTECTED_DECK_ENTRIES:
            raise CleanError(f"Protected deck artifact: {rel.as_posix()}")
        if parts[2] in {"qa", "05_qa"} and len(parts) == 3 and kind == "qa_dir":
            return rel.as_posix()
        if parts[2] in {"output", "06_output"} and len(parts) == 4:
            fname = parts[3]
            if fname == "deck.pptx":
                raise CleanError(f"Protected final deck: {rel.as_posix()}")
            if kind == "pilot_pptx" and (fname.startswith("pilot") or fname.startswith("preview")) and fname.endswith(".pptx"):
                return rel.as_posix()
            if kind == "backup_pptx" and fname.endswith("_svg_backup.pptx"):
                return rel.as_posix()
        raise CleanError(f"Non-whitelisted deck path: {rel.as_posix()}")
    if kind in {"cache_dir", "pytest_cache_dir"} and len(parts) == 1 and parts[0] in {".cache", ".pytest_cache"}:
        return rel.as_posix()
    if kind == "pycache_dir" and parts[-1] == "__pycache__":
        return rel.as_posix()
    raise CleanError(f"Non-whitelisted path: {rel.as_posix()}")


def _scan_deck(root: Path, deck_dir: Path, *, include_backups: bool) -> list[CleanCandidate]:
    found: list[CleanCandidate] = []
    for qa_name in ("qa", "05_qa"):
        qa_dir = deck_dir / qa_name
        if qa_dir.is_dir() and not qa_dir.is_symlink():
            rel = _assert_safe(root, qa_dir, "qa_dir")
            found.append(CleanCandidate(qa_dir.resolve(), rel, "qa_dir", "dir", _size_bytes(qa_dir)))
    for out_name in ("output", "06_output"):
        out_dir = deck_dir / out_name
        if not out_dir.is_dir() or out_dir.is_symlink():
            continue
        for entry in sorted(out_dir.iterdir(), key=lambda p: p.name.lower()):
            if entry.is_symlink() or not entry.is_file():
                continue
            low = entry.name.lower()
            if low == "deck.pptx":
                continue
            if low.endswith("_svg_backup.pptx"):
                if not include_backups:
                    continue
                kind = "backup_pptx"
            elif (low.startswith("pilot") or low.startswith("preview")) and low.endswith(".pptx"):
                kind = "pilot_pptx"
            else:
                continue
            rel = _assert_safe(root, entry, kind)
            found.append(CleanCandidate(entry.resolve(), rel, kind, "file", _size_bytes(entry)))
    return found


def _scan_global_caches(root: Path) -> list[CleanCandidate]:
    found: list[CleanCandidate] = []
    for name, kind in ((".cache", "cache_dir"), (".pytest_cache", "pytest_cache_dir")):
        target = root / name
        if target.is_dir() and not target.is_symlink() and target.resolve() == target:
            rel = _assert_safe(root, target, kind)
            found.append(CleanCandidate(target.resolve(), rel, kind, "dir", _size_bytes(target)))
    for dirpath, dirnames, _ in os.walk(root, topdown=True, followlinks=False):
        base = Path(dirpath)
        kept = []
        for name in sorted(dirnames):
            cand = base / name
            if cand.is_symlink() or name.lower() in _SKIP_WALK_DIRS:
                continue
            if name == "__pycache__":
                rel = _assert_safe(root, cand, "pycache_dir")
                found.append(CleanCandidate(cand.resolve(), rel, "pycache_dir", "dir", _size_bytes(cand)))
                continue
            kept.append(name)
        dirnames[:] = kept
    return found


def run_clean(
    *,
    root: Path = REPO_ROOT,
    deck: str | None = None,
    include_backups: bool = False,
    apply: bool = False,
) -> dict[str, Any]:
    resolved_root = Path(root).resolve()
    if not resolved_root.is_dir():
        raise CleanError(f"Root directory not found: {resolved_root}")
    candidates: list[CleanCandidate] = []
    if deck is not None:
        if any(ch in deck for ch in ("/", "\\", "..", ":")):
            raise CleanError(f"Invalid deck slug: {deck!r}")
        deck_dir = resolved_root / "decks" / deck
        if not deck_dir.is_dir():
            raise CleanError(f"Deck directory not found: decks/{deck}")
        candidates.extend(_scan_deck(resolved_root, deck_dir, include_backups=include_backups))
        scope = f"deck:{deck}"
    else:
        decks_root = resolved_root / "decks"
        if decks_root.is_dir():
            for entry in sorted(decks_root.iterdir(), key=lambda p: p.name.lower()):
                if entry.is_dir() and not entry.is_symlink() and not entry.name.startswith("."):
                    candidates.extend(_scan_deck(resolved_root, entry, include_backups=include_backups))
        candidates.extend(_scan_global_caches(resolved_root))
        scope = "all"

    unique = {c.rel_path: c for c in candidates}
    ordered = [unique[k] for k in sorted(unique)]
    items: list[dict[str, Any]] = []
    freed = 0
    for c in ordered:
        deleted = False
        if apply:
            _assert_safe(resolved_root, c.abs_path, c.kind)
            if c.entry_type == "dir":
                shutil.rmtree(c.abs_path)
            else:
                c.abs_path.unlink()
            deleted = True
            freed += c.size_bytes
        items.append(
            {
                "path": c.rel_path,
                "kind": c.kind,
                "entry_type": c.entry_type,
                "size_bytes": c.size_bytes,
                "deleted": deleted,
            }
        )
    return {
        "mode": "apply" if apply else "dry_run",
        "scope": scope,
        "total_count": len(items),
        "total_bytes": sum(i["size_bytes"] for i in items),
        "freed_bytes": freed,
        "items": items,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deck", default=None)
    parser.add_argument("--include-backups", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    try:
        report = run_clean(root=args.root, deck=args.deck, include_backups=args.include_backups, apply=args.apply)
    except Exception as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"[{report['mode'].upper()}] {report['total_count']} item(s), {report['total_bytes']} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
