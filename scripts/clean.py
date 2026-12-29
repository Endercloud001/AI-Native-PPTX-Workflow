#!/usr/bin/env python3
"""Deterministic cleanup CLI for generated caches and temporary deck artifacts.

By default this tool runs in **dry-run** mode: it reports every whitelisted
artifact and the exact bytes that would be freed, without deleting anything,
and exits ``0``. Pass ``--apply`` explicitly to perform deletion.

CLI usage::

    python scripts/clean.py
    python scripts/clean.py --deck <slug>
    python scripts/clean.py --include-backups
    python scripts/clean.py --apply
    python scripts/clean.py --deck <slug> --include-backups --apply --json
    python scripts/clean.py --root <repo_root> --json

Whitelist (strict):
    - ``decks/*/05_qa/`` (directory)
    - ``decks/*/06_output/pilot*.pptx`` (excluding ``*_svg_backup.pptx`` unless
      ``--include-backups`` is set)
    - Global scope only (when ``--deck`` is omitted):
      ``.cache/``, ``__pycache__/`` (strictly skipping ``.venv/`` and ``.git/``),
      and ``.pytest_cache/``
    - Only when ``--include-backups`` is set:
      ``decks/*/06_output/*_svg_backup.pptx`` (e.g. ``deck_svg_backup.pptx``,
      ``pilot_svg_backup.pptx``)

Hard-protected paths (NEVER deleted under any flag combination):
    ``decks/*/00_raw/``, ``decks/*/01_sources/``, ``decks/*/02_outline.json``,
    ``decks/*/03_spec.json``, ``decks/*/04_slides/``,
    ``decks/*/06_output/deck.pptx``, ``.venv/``, ``.git/``, ``templates/``,
    ``scripts/``, ``contracts/``, ``third_party/``.
"""

from __future__ import annotations

import argparse
import json
import os
from contextlib import ExitStack
import shutil
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_VERSION = "1.0"

_DECK_SLUG_FORBIDDEN_CHARS = frozenset('<>:"/|?*')
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)

_SKIP_WALK_DIRS = frozenset({".venv", ".git", ".cache", ".pytest_cache", "decks"})
_PROTECTED_TOP_LEVEL_DIRS = frozenset(
    {".venv", ".git", "decks", "templates", "scripts", "contracts", "third_party"}
)
_PROTECTED_DECK_ENTRIES = frozenset(
    {"00_raw", "01_sources", "02_outline.json", "03_spec.json", "04_slides"}
)


if __package__:
    from .contract_versions import require_current
else:
    from contract_versions import require_current


class CleanError(Exception):
    """Boundary validation or safety-guard error for scripts/clean.py."""


@dataclass(frozen=True)
class CleanCandidate:
    abs_path: Path
    rel_path: str
    kind: str
    entry_type: str
    size_bytes: int


def _validate_root(root: Path) -> Path:
    if not root.exists():
        raise CleanError(f"Repository root does not exist: {root}")
    if not root.is_dir():
        raise CleanError(f"Repository root is not a directory: {root}")
    return root.resolve()


def _validate_deck_slug(root: Path, slug: str) -> Path:
    if not isinstance(slug, str) or not slug or slug != slug.strip():
        raise CleanError(f"Invalid deck slug {slug!r}: slug must be a non-empty identifier")
    if (
        "/" in slug
        or "\\" in slug
        or ":" in slug
        or ".." in slug
        or slug.startswith(".")
        or slug.endswith(".")
        or len(slug) > 128
        or any(ord(ch) < 32 or ch in _DECK_SLUG_FORBIDDEN_CHARS for ch in slug)
    ):
        raise CleanError(
            f"Invalid deck slug {slug!r}: path separators, drive letters, wildcards, control characters, and traversal tokens are forbidden"
        )
    base_name = slug.split(".", 1)[0].strip().lower()
    if slug.lower() in _WINDOWS_RESERVED_NAMES or base_name in _WINDOWS_RESERVED_NAMES:
        raise CleanError(
            f"Invalid deck slug {slug!r}: Windows reserved device names are forbidden"
        )

    decks_root = (root / "decks").resolve()
    deck_dir = root / "decks" / slug
    if deck_dir.is_symlink():
        raise CleanError(f"Refusing to traverse symlinked deck directory: decks/{slug}")
    if not deck_dir.exists() or not deck_dir.is_dir():
        raise CleanError(f"Deck directory not found: decks/{slug}")

    resolved_deck = deck_dir.resolve()
    if resolved_deck.parent != decks_root:
        raise CleanError(f"Deck path escapes decks/ directory: {slug!r}")
    return resolved_deck


def _compute_size_bytes(path: Path) -> int:
    if path.is_symlink():
        return 0
    if path.is_file():
        return path.lstat().st_size
    if not path.is_dir():
        return 0

    total = 0
    for dirpath, _dirnames, filenames in os.walk(path, followlinks=False):
        base = Path(dirpath)
        for name in filenames:
            file_path = base / name
            try:
                st = file_path.lstat()
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
    return total


def _assert_target_allowed(root: Path, target: Path, kind: str) -> str:
    """Defense-in-depth hard-protection check before reporting or deleting any target."""
    if target.is_symlink() or target.resolve() != target.absolute():
        raise CleanError(f"Safety guard blocked symlink target: {target}")

    resolved_root = root.resolve()
    resolved_target = target.resolve()
    try:
        rel = resolved_target.relative_to(resolved_root)
    except ValueError as exc:
        raise CleanError(f"Safety guard blocked target outside root: {target}") from exc

    if not rel.parts:
        raise CleanError("Safety guard blocked repository root deletion")

    parts_lower = tuple(part.lower() for part in rel.parts)

    # Never touch anything inside .venv or .git
    if ".venv" in parts_lower or ".git" in parts_lower:
        raise CleanError(f"Safety guard blocked protected VCS/venv path: {rel.as_posix()}")

    # Never delete top-level protected directories
    if len(parts_lower) == 1 and parts_lower[0] in _PROTECTED_TOP_LEVEL_DIRS:
        raise CleanError(f"Safety guard blocked protected top-level directory: {rel.as_posix()}")

    if parts_lower[0] == "decks":
        if len(parts_lower) < 3:
            raise CleanError(f"Safety guard blocked deck root path: {rel.as_posix()}")
        if parts_lower[2] in _PROTECTED_DECK_ENTRIES:
            raise CleanError(f"Safety guard blocked protected deck artifact: {rel.as_posix()}")
        if parts_lower[2] == "05_qa":
            if len(parts_lower) != 3 or kind != "qa_dir":
                raise CleanError(f"Safety guard blocked unexpected QA path: {rel.as_posix()}")
            return rel.as_posix()
        if parts_lower[2] == "06_output":
            if len(parts_lower) != 4:
                raise CleanError(f"Safety guard blocked 06_output directory: {rel.as_posix()}")
            filename = parts_lower[3]
            if filename == "deck.pptx":
                raise CleanError(f"Safety guard blocked protected final deck: {rel.as_posix()}")
            if kind == "pilot_pptx":
                if not (
                    filename.startswith("pilot")
                    and filename.endswith(".pptx")
                    and not filename.endswith("_svg_backup.pptx")
                ):
                    raise CleanError(f"Safety guard blocked non-pilot output: {rel.as_posix()}")
                return rel.as_posix()
            if kind == "backup_pptx":
                if not filename.endswith("_svg_backup.pptx"):
                    raise CleanError(f"Safety guard blocked non-backup output: {rel.as_posix()}")
                return rel.as_posix()
        raise CleanError(f"Safety guard blocked non-whitelisted deck path: {rel.as_posix()}")

    # Global repository cache whitelist
    if kind == "cache_dir" and parts_lower == (".cache",):
        return rel.as_posix()
    if kind == "pytest_cache_dir" and parts_lower == (".pytest_cache",):
        return rel.as_posix()
    if kind == "pycache_dir" and parts_lower[-1] == "__pycache__":
        return rel.as_posix()

    raise CleanError(f"Safety guard blocked non-whitelisted path: {rel.as_posix()}")


def _scan_deck(
    root: Path,
    deck_dir: Path,
    *,
    include_backups: bool,
) -> list[CleanCandidate]:
    found: list[CleanCandidate] = []

    qa_dir = deck_dir / "05_qa"
    if qa_dir.exists() and qa_dir.is_dir() and not qa_dir.is_symlink():
        rel_path = _assert_target_allowed(root, qa_dir, "qa_dir")
        found.append(
            CleanCandidate(
                abs_path=qa_dir.resolve(),
                rel_path=rel_path,
                kind="qa_dir",
                entry_type="dir",
                size_bytes=_compute_size_bytes(qa_dir),
            )
        )

    output_dir = deck_dir / "06_output"
    if output_dir.exists() and output_dir.is_dir() and not output_dir.is_symlink():
        for entry in sorted(output_dir.iterdir(), key=lambda p: p.name.lower()):
            if entry.is_symlink() or not entry.is_file():
                continue
            name_lower = entry.name.lower()
            if name_lower == "deck.pptx":
                continue
            if name_lower.endswith("_svg_backup.pptx"):
                if not include_backups:
                    continue
                kind = "backup_pptx"
            elif name_lower.startswith("pilot") and name_lower.endswith(".pptx"):
                kind = "pilot_pptx"
            else:
                continue

            rel_path = _assert_target_allowed(root, entry, kind)
            found.append(
                CleanCandidate(
                    abs_path=entry.resolve(),
                    rel_path=rel_path,
                    kind=kind,
                    entry_type="file",
                    size_bytes=_compute_size_bytes(entry),
                )
            )

    return found


def _scan_global_caches(root: Path) -> list[CleanCandidate]:
    found: list[CleanCandidate] = []

    for dirname, kind in ((".cache", "cache_dir"), (".pytest_cache", "pytest_cache_dir")):
        target = root / dirname
        # Windows worktrees may share .cache through a junction, which is
        # invisible to is_symlink(). Only propose caches local to this root.
        if target.is_dir() and not target.is_symlink() and target.resolve() == target:
            rel_path = _assert_target_allowed(root, target, kind)
            found.append(
                CleanCandidate(
                    abs_path=target.resolve(),
                    rel_path=rel_path,
                    kind=kind,
                    entry_type="dir",
                    size_bytes=_compute_size_bytes(target),
                )
            )

    for dirpath, dirnames, _filenames in os.walk(root, topdown=True, followlinks=False):
        base = Path(dirpath)
        kept: list[str] = []
        for name in sorted(dirnames):
            candidate = base / name
            if candidate.is_symlink():
                continue
            name_lower = name.lower()
            if name_lower in _SKIP_WALK_DIRS:
                continue
            if name == "__pycache__":
                rel_path = _assert_target_allowed(root, candidate, "pycache_dir")
                found.append(
                    CleanCandidate(
                        abs_path=candidate.resolve(),
                        rel_path=rel_path,
                        kind="pycache_dir",
                        entry_type="dir",
                        size_bytes=_compute_size_bytes(candidate),
                    )
                )
                continue
            kept.append(name)
        dirnames[:] = kept

    return found


def _handle_remove_readonly(func: Any, path: str, exc_info: Any) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _delete_candidate(root: Path, candidate: CleanCandidate) -> None:
    # Re-verify safety guard immediately prior to deletion
    _assert_target_allowed(root, candidate.abs_path, candidate.kind)
    if candidate.kind == "qa_dir":
        # Restoring the old PNGs must never resurrect a prior sign-off.
        marker = candidate.abs_path.parent / "06_output/review/renders/current.json"
        if marker.resolve() != marker:
            raise CleanError("Refusing redirected render marker")
        if marker.is_file():
            if __package__:
                from .project_io import atomic
            else:
                from project_io import atomic
            atomic(marker, {"render_id": None, "status": "cleaned"})
    if candidate.entry_type == "dir":
        if sys.version_info >= (3, 12):
            shutil.rmtree(candidate.abs_path, onexc=_handle_remove_readonly)
        else:
            shutil.rmtree(candidate.abs_path, onerror=_handle_remove_readonly)
    else:
        try:
            candidate.abs_path.unlink()
        except PermissionError:
            os.chmod(candidate.abs_path, stat.S_IWRITE)
            candidate.abs_path.unlink()


def run_clean(
    *,
    root: Path = REPO_ROOT,
    deck: str | None = None,
    include_backups: bool = False,
    apply: bool = False,
) -> dict[str, Any]:
    """Scan (and optionally delete) whitelisted cache and temporary deck artifacts."""
    resolved_root = _validate_root(root)
    candidates: list[CleanCandidate] = []

    if deck is not None:
        deck_dir = _validate_deck_slug(resolved_root, deck)
        candidates.extend(_scan_deck(resolved_root, deck_dir, include_backups=include_backups))
        scope = f"deck:{deck}"
    else:
        decks_root = resolved_root / "decks"
        if decks_root.exists() and decks_root.is_dir() and not decks_root.is_symlink():
            for entry in sorted(decks_root.iterdir(), key=lambda p: p.name.lower()):
                if entry.is_symlink() or not entry.is_dir() or entry.name.startswith("."):
                    continue
                candidates.extend(
                    _scan_deck(resolved_root, entry, include_backups=include_backups)
                )
        candidates.extend(_scan_global_caches(resolved_root))
        scope = "all"

    # Deduplicate and sort deterministically by relative POSIX path
    unique_by_path: dict[str, CleanCandidate] = {}
    for item in candidates:
        unique_by_path[item.rel_path] = item
    ordered = [unique_by_path[key] for key in sorted(unique_by_path)]

    # Validate every affected project before the first deletion. A dry run
    # inventories filenames only, including on legacy checkouts.
    with ExitStack() as held:
        if apply:
            affected = {item.rel_path.split("/")[1] for item in ordered
                        if item.rel_path.startswith("decks/")}
            for name in sorted(affected):
                try:
                    if not __package__:
                        sys.path.insert(0, str(REPO_ROOT))
                    from scripts.project_lock import commit_lock, exclusive
                    from scripts.critic_findings import require_organized
                    from scripts.project_artifacts import check_cleanup
                    project = resolved_root / "decks" / name
                    require_current(project)
                    held.enter_context(exclusive(project / "06_output/review/render.lock",
                                                 operation="clean", timeout=0))
                    held.enter_context(commit_lock(project, "clean"))
                    require_current(project)
                    require_organized(project)
                    check_cleanup(project)
                    original = [item for item in ordered if item.rel_path.startswith(f"decks/{name}/")]
                    fresh = _scan_deck(resolved_root, project, include_backups=include_backups)
                    if sorted(fresh, key=lambda c:c.rel_path) != original:
                        raise CleanError("Cleanup candidates changed, inspect a fresh dry run")
                except (OSError, KeyError, ValueError) as exc:
                    raise CleanError(str(exc)) from exc

        items: list[dict[str, Any]] = []
        freed_bytes = 0
        for item in ordered:
            deleted = False
            if apply:
                _delete_candidate(resolved_root, item)
                deleted = True
                freed_bytes += item.size_bytes
            items.append(
                {
                    "path": item.rel_path,
                    "kind": item.kind,
                    "entry_type": item.entry_type,
                    "size_bytes": item.size_bytes,
                    "deleted": deleted,
                    "reason": "explicit maintenance invalidates QA" if item.kind == "qa_dir"
                              else "explicit backup removal" if item.kind == "backup_pptx" else item.kind,
                }
            )

    total_bytes = sum(item["size_bytes"] for item in items)
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "apply" if apply else "dry_run",
        "scope": scope,
        "deck": deck,
        "root": str(resolved_root),
        "include_backups": bool(include_backups),
        "invalidated_renders": [item["path"].rsplit("/05_qa", 1)[0] + "/06_output/review/renders/current.json"
                                for item in items if item["kind"] == "qa_dir"
                                and (resolved_root / item["path"]).parent.joinpath(
                                    "06_output/review/renders/current.json").is_file()],
        "items": items,
        "total_count": len(items),
        "total_bytes": total_bytes,
        "freed_bytes": freed_bytes,
    }


def _format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KiB"
    return f"{size / (1024 * 1024):.2f} MiB"


def _format_human_report(report: dict[str, Any]) -> str:
    mode_label = "APPLY" if report["mode"] == "apply" else "DRY-RUN"
    lines = [
        f"[{mode_label}] scope={report['scope']} include_backups={report['include_backups']}",
    ]
    for path in report["invalidated_renders"]:
        lines.append(f"Render invalidation: {path}")
    if not report["items"]:
        lines.append("No cleanable artifacts found.")
        return "\n".join(lines)

    for item in report["items"]:
        verb = "DELETED" if item["deleted"] else "WOULD DELETE"
        lines.append(
            f"  {verb:12s} [{item['kind']}] {item['path']} ({_format_bytes(item['size_bytes'])})"
        )

    lines.append(
        f"Total: {report['total_count']} item(s), "
        f"{report['total_bytes']} bytes ({_format_bytes(report['total_bytes'])}), "
        f"freed={report['freed_bytes']} bytes"
    )
    if report["mode"] == "dry_run":
        lines.append("Re-run with --apply to delete the listed artifacts.")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Deterministically clean whitelisted caches and temporary deck artifacts "
            "(dry-run by default; pass --apply to delete)."
        )
    )
    parser.add_argument(
        "--deck",
        default=None,
        help="Restrict cleanup to a single deck slug under decks/<slug>/",
    )
    parser.add_argument(
        "--include-backups",
        action="store_true",
        help="Also include decks/*/06_output/*_svg_backup.pptx files",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually delete matched artifacts (without this flag, only dry-run preview runs)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print structured JSON output",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=REPO_ROOT,
        help="Repository root directory (defaults to this repository root)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        report = run_clean(
            root=args.root,
            deck=args.deck,
            include_backups=bool(args.include_backups),
            apply=bool(args.apply),
        )
    except CleanError as exc:
        message = str(exc)
        if args.json:
            print(
                json.dumps(
                    {"ok": False, "error": message, "errors": [message]},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        print(f"ERROR: {message}", file=sys.stderr)
        return 1
    except OSError as exc:
        message = str(exc)
        if args.json:
            print(
                json.dumps(
                    {"ok": False, "error": message, "errors": [message]},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        print(f"ERROR: {message}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(_format_human_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
