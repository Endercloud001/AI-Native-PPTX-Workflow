"""Behavior tests for deterministic cleanup CLI (scripts/clean.py) and inbox gitignore rules."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
CLEAN_SCRIPT = REPO_ROOT / "scripts" / "clean.py"


def _run_clean(
    *args: str,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, str(CLEAN_SCRIPT), *args],
        cwd=str(cwd or REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )


def _write_bytes(path: Path, payload: bytes) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return len(payload)


def _create_mock_repo(root: Path, deck_names: tuple[str, ...] = ("alpha",)) -> dict[str, Any]:
    """Build a realistic repository tree with both cleanable and hard-protected artifacts."""
    sizes: dict[str, int] = {}

    # Protected repository directories and files
    sizes["scripts_file"] = _write_bytes(root / "scripts" / "tool.py", b"print('ok')\n")
    sizes["contracts_file"] = _write_bytes(
        root / "contracts" / "outline.schema.json", b'{"type":"object"}\n'
    )
    sizes["templates_gitkeep"] = _write_bytes(root / "templates" / "_inbox" / ".gitkeep", b"")
    sizes["templates_pptx"] = _write_bytes(
        root / "templates" / "_inbox" / "corp.pptx", b"PK-template"
    )
    sizes["third_party_file"] = _write_bytes(
        root / "third_party" / "ppt_master" / "engine.py", b"# vendored\n"
    )

    # .venv and .git caches that MUST NEVER be touched
    sizes["venv_pycache"] = _write_bytes(
        root / ".venv" / "Lib" / "site-packages" / "__pycache__" / "pkg.cpython-312.pyc",
        b"V" * 120,
    )
    sizes["git_pycache"] = _write_bytes(
        root / ".git" / "hooks" / "__pycache__" / "hook.cpython-312.pyc",
        b"G" * 80,
    )

    # Global whitelisted caches
    sizes["global_cache"] = (
        _write_bytes(root / ".cache" / "http" / "resp.json", b"C" * 55)
        + _write_bytes(root / ".cache" / "index.bin", b"I" * 45)
    )
    sizes["pytest_cache"] = _write_bytes(
        root / ".pytest_cache" / "v" / "cache" / "nodeids", b"P" * 37
    )
    sizes["scripts_pycache"] = _write_bytes(
        root / "scripts" / "__pycache__" / "tool.cpython-312.pyc", b"S" * 64
    )
    sizes["tests_pycache"] = _write_bytes(
        root / "tests" / "__pycache__" / "test_tool.cpython-312.pyc", b"T" * 48
    )

    # Deck trees
    deck_sizes: dict[str, dict[str, int]] = {}
    for slug in deck_names:
        deck_dir = root / "decks" / slug
        ds: dict[str, int] = {}

        # Hard-protected deck files
        ds["raw_pdf"] = _write_bytes(deck_dir / "00_raw" / "brief.pdf", b"%PDF-1.4\n")
        ds["raw_gitkeep"] = _write_bytes(deck_dir / "00_raw" / ".gitkeep", b"")
        ds["source_md"] = _write_bytes(deck_dir / "01_sources" / "S01_brief.md", b"# Brief\n")
        ds["source_manifest"] = _write_bytes(
            deck_dir / "01_sources" / "manifest.json", b'{"sources":[]}\n'
        )
        ds["outline"] = _write_bytes(deck_dir / "02_outline.json", b'{"schema_version":"1.1","project_slug":"x"}\n')
        ds["spec"] = _write_bytes(deck_dir / "03_spec.json", b'{"schema_version":"1.1","project_slug":"x"}\n')
        ds["slide_svg"] = _write_bytes(
            deck_dir / "04_slides" / "slide_01.svg", b"<svg viewBox='0 0 1280 720'/>"
        )
        ds["slide_asset"] = _write_bytes(
            deck_dir / "04_slides" / "assets" / "img_01.png", b"\x89PNG\r\n"
        )
        ds["deck_pptx"] = _write_bytes(
            deck_dir / "06_output" / "deck.pptx", b"PROTECTED-FINAL-DECK" * 10
        )
        ds["custom_pptx"] = _write_bytes(
            deck_dir / "06_output" / "custom.pptx", b"NON-WHITELISTED-OUTPUT"
        )

        # Cleanable deck artifacts (default whitelist)
        ds["qa_dir"] = (
            _write_bytes(deck_dir / "05_qa" / "contact_sheet.png", b"Q" * 111)
            + _write_bytes(deck_dir / "05_qa" / "pages" / "slide_01.png", b"R" * 222)
            + _write_bytes(deck_dir / "05_qa" / "qa_report.json", b'{"schema_version":"1.1"}')
        )
        ds["pilot_pptx"] = _write_bytes(deck_dir / "06_output" / "pilot.pptx", b"P" * 333)
        ds["pilot_v2_pptx"] = _write_bytes(deck_dir / "06_output" / "pilot_v2.pptx", b"V" * 144)

        # Backup artifacts (cleaned ONLY with --include-backups)
        ds["deck_backup"] = _write_bytes(
            deck_dir / "06_output" / "deck_svg_backup.pptx", b"B" * 410
        )
        ds["pilot_backup"] = _write_bytes(
            deck_dir / "06_output" / "pilot_svg_backup.pptx", b"K" * 205
        )
        deck_sizes[slug] = ds

    sizes["decks"] = deck_sizes
    return sizes


def test_default_dry_run_lists_whitelist_without_deleting_and_reports_accurate_bytes(
    tmp_path: Path,
) -> None:
    sizes = _create_mock_repo(tmp_path, deck_names=("alpha",))
    alpha = sizes["decks"]["alpha"]

    proc = _run_clean("--root", str(tmp_path), "--json")
    assert proc.returncode == 0, proc.stderr

    report = json.loads(proc.stdout)
    assert report["mode"] == "dry_run"
    assert report["scope"] == "all"
    assert report["include_backups"] is False
    assert report["freed_bytes"] == 0

    items_by_path = {item["path"]: item for item in report["items"]}
    expected_sizes = {
        ".cache": sizes["global_cache"],
        ".pytest_cache": sizes["pytest_cache"],
        "decks/alpha/05_qa": alpha["qa_dir"],
        "decks/alpha/06_output/pilot.pptx": alpha["pilot_pptx"],
        "decks/alpha/06_output/pilot_v2.pptx": alpha["pilot_v2_pptx"],
        "scripts/__pycache__": sizes["scripts_pycache"],
        "tests/__pycache__": sizes["tests_pycache"],
    }
    assert set(items_by_path.keys()) == set(expected_sizes.keys())
    assert report["total_count"] == len(expected_sizes)
    assert report["total_bytes"] == sum(expected_sizes.values())

    for rel_path, expected_bytes in expected_sizes.items():
        item = items_by_path[rel_path]
        assert item["size_bytes"] == expected_bytes
        assert item["deleted"] is False
        assert item["kind"]
        # Dry-run must NOT delete anything on disk
        assert (tmp_path / rel_path).exists()

    # Backups and protected paths must NOT appear
    assert "decks/alpha/06_output/deck_svg_backup.pptx" not in items_by_path
    assert "decks/alpha/06_output/pilot_svg_backup.pptx" not in items_by_path
    assert "decks/alpha/06_output/deck.pptx" not in items_by_path


def test_apply_deletes_only_whitelisted_items_and_reports_freed_bytes(tmp_path: Path) -> None:
    sizes = _create_mock_repo(tmp_path, deck_names=("alpha",))
    alpha = sizes["decks"]["alpha"]

    proc = _run_clean("--root", str(tmp_path), "--apply", "--json")
    assert proc.returncode == 0, proc.stderr

    report = json.loads(proc.stdout)
    expected_freed = (
        sizes["global_cache"]
        + sizes["pytest_cache"]
        + sizes["scripts_pycache"]
        + sizes["tests_pycache"]
        + alpha["qa_dir"]
        + alpha["pilot_pptx"]
        + alpha["pilot_v2_pptx"]
    )
    assert report["mode"] == "apply"
    assert report["scope"] == "all"
    assert report["include_backups"] is False
    assert report["total_count"] == 7
    assert report["total_bytes"] == expected_freed
    assert report["freed_bytes"] == expected_freed
    assert all(item["deleted"] is True for item in report["items"])

    # Whitelisted items are gone
    for removed in (
        ".cache",
        ".pytest_cache",
        "decks/alpha/05_qa",
        "decks/alpha/06_output/pilot.pptx",
        "decks/alpha/06_output/pilot_v2.pptx",
        "scripts/__pycache__",
        "tests/__pycache__",
    ):
        assert not (tmp_path / removed).exists(), f"Expected removed: {removed}"

    # Backups are preserved when --include-backups is NOT set
    assert (tmp_path / "decks/alpha/06_output/deck_svg_backup.pptx").exists()
    assert (tmp_path / "decks/alpha/06_output/pilot_svg_backup.pptx").exists()

    # .venv and .git caches are preserved
    assert (tmp_path / ".venv/Lib/site-packages/__pycache__/pkg.cpython-312.pyc").exists()
    assert (tmp_path / ".git/hooks/__pycache__/hook.cpython-312.pyc").exists()

    # Protected source/output files are preserved
    assert (tmp_path / "decks/alpha/06_output/deck.pptx").exists()
    assert (tmp_path / "scripts/tool.py").exists()

    # Second run is a clean idempotent no-op
    again = _run_clean("--root", str(tmp_path), "--apply", "--json")
    assert again.returncode == 0, again.stderr
    again_report = json.loads(again.stdout)
    assert again_report["total_count"] == 0
    assert again_report["total_bytes"] == 0
    assert again_report["freed_bytes"] == 0


def test_deck_scope_isolates_single_deck_and_preserves_other_decks_and_global_caches(
    tmp_path: Path,
) -> None:
    sizes = _create_mock_repo(tmp_path, deck_names=("alpha", "beta"))
    alpha = sizes["decks"]["alpha"]

    proc = _run_clean("--root", str(tmp_path), "--deck", "alpha", "--apply", "--json")
    assert proc.returncode == 0, proc.stderr

    report = json.loads(proc.stdout)
    assert report["mode"] == "apply"
    assert report["scope"] == "deck:alpha"
    assert report["deck"] == "alpha"
    assert report["include_backups"] is False

    paths = {item["path"] for item in report["items"]}
    assert paths == {
        "decks/alpha/05_qa",
        "decks/alpha/06_output/pilot.pptx",
        "decks/alpha/06_output/pilot_v2.pptx",
    }
    expected_bytes = alpha["qa_dir"] + alpha["pilot_pptx"] + alpha["pilot_v2_pptx"]
    assert report["total_bytes"] == expected_bytes
    assert report["freed_bytes"] == expected_bytes

    # alpha whitelisted artifacts removed
    assert not (tmp_path / "decks/alpha/05_qa").exists()
    assert not (tmp_path / "decks/alpha/06_output/pilot.pptx").exists()
    assert not (tmp_path / "decks/alpha/06_output/pilot_v2.pptx").exists()

    # beta artifacts and ALL global caches remain completely untouched
    assert (tmp_path / "decks/beta/05_qa/contact_sheet.png").exists()
    assert (tmp_path / "decks/beta/06_output/pilot.pptx").exists()
    assert (tmp_path / "decks/beta/06_output/pilot_v2.pptx").exists()
    assert (tmp_path / ".cache/index.bin").exists()
    assert (tmp_path / ".pytest_cache/v/cache/nodeids").exists()
    assert (tmp_path / "scripts/__pycache__/tool.cpython-312.pyc").exists()
    assert (tmp_path / "tests/__pycache__/test_tool.cpython-312.pyc").exists()


def test_include_backups_removes_svg_backups_while_preserving_all_hard_protected_files(
    tmp_path: Path,
) -> None:
    _create_mock_repo(tmp_path, deck_names=("alpha",))

    protected_paths = [
        tmp_path / "decks/alpha/00_raw/brief.pdf",
        tmp_path / "decks/alpha/00_raw/.gitkeep",
        tmp_path / "decks/alpha/01_sources/S01_brief.md",
        tmp_path / "decks/alpha/01_sources/manifest.json",
        tmp_path / "decks/alpha/02_outline.json",
        tmp_path / "decks/alpha/03_spec.json",
        tmp_path / "decks/alpha/04_slides/slide_01.svg",
        tmp_path / "decks/alpha/04_slides/assets/img_01.png",
        tmp_path / "decks/alpha/06_output/deck.pptx",
        tmp_path / "decks/alpha/06_output/custom.pptx",
        tmp_path / ".venv/Lib/site-packages/__pycache__/pkg.cpython-312.pyc",
        tmp_path / ".git/hooks/__pycache__/hook.cpython-312.pyc",
        tmp_path / "templates/_inbox/.gitkeep",
        tmp_path / "templates/_inbox/corp.pptx",
        tmp_path / "scripts/tool.py",
        tmp_path / "contracts/outline.schema.json",
        tmp_path / "third_party/ppt_master/engine.py",
    ]
    before_contents = {p: p.read_bytes() for p in protected_paths}

    proc = _run_clean("--root", str(tmp_path), "--include-backups", "--apply", "--json")
    assert proc.returncode == 0, proc.stderr

    report = json.loads(proc.stdout)
    assert report["include_backups"] is True

    item_paths = [item["path"] for item in report["items"]]
    # Ensure no duplicates (e.g., pilot_svg_backup.pptx must appear exactly once)
    assert len(item_paths) == len(set(item_paths))
    assert "decks/alpha/06_output/deck_svg_backup.pptx" in item_paths
    assert "decks/alpha/06_output/pilot_svg_backup.pptx" in item_paths
    assert "decks/alpha/06_output/pilot.pptx" in item_paths

    assert not (tmp_path / "decks/alpha/06_output/deck_svg_backup.pptx").exists()
    assert not (tmp_path / "decks/alpha/06_output/pilot_svg_backup.pptx").exists()
    assert not (tmp_path / "decks/alpha/06_output/pilot.pptx").exists()

    # Every single hard-protected file must be byte-for-byte intact
    for p, expected in before_contents.items():
        assert p.exists(), f"Protected file was deleted: {p}"
        assert p.read_bytes() == expected, f"Protected file was modified: {p}"


def test_pycache_cleanup_skips_venv_git_and_protected_deck_dirs(tmp_path: Path) -> None:
    _create_mock_repo(tmp_path, deck_names=("alpha",))
    _write_bytes(tmp_path / "__pycache__" / "root.pyc", b"R" * 20)
    _write_bytes(tmp_path / "scripts" / "sub" / "__pycache__" / "sub.pyc", b"U" * 30)
    _write_bytes(tmp_path / "decks" / "alpha" / "00_raw" / "__pycache__" / "raw.pyc", b"0" * 10)
    _write_bytes(tmp_path / "decks" / "alpha" / "01_sources" / "__pycache__" / "src.pyc", b"1" * 10)
    _write_bytes(tmp_path / "decks" / "alpha" / "04_slides" / "__pycache__" / "sld.pyc", b"4" * 10)

    proc = _run_clean("--root", str(tmp_path), "--apply", "--json")
    assert proc.returncode == 0, proc.stderr

    report = json.loads(proc.stdout)
    paths = {item["path"] for item in report["items"]}

    assert "__pycache__" in paths
    assert "scripts/__pycache__" in paths
    assert "scripts/sub/__pycache__" in paths
    assert not (tmp_path / "__pycache__").exists()
    assert not (tmp_path / "scripts" / "sub" / "__pycache__").exists()

    # .venv, .git, and protected deck directories must NEVER be touched
    assert (tmp_path / ".venv/Lib/site-packages/__pycache__/pkg.cpython-312.pyc").exists()
    assert (tmp_path / ".git/hooks/__pycache__/hook.cpython-312.pyc").exists()
    assert (tmp_path / "decks/alpha/00_raw/__pycache__/raw.pyc").exists()
    assert (tmp_path / "decks/alpha/01_sources/__pycache__/src.pyc").exists()
    assert (tmp_path / "decks/alpha/04_slides/__pycache__/sld.pyc").exists()


@pytest.mark.parametrize(
    "bad_slug",
    [
        "",
        ".",
        "..",
        "../outside",
        "..\\outside",
        "alpha/beta",
        "alpha\\beta",
        "C:\\Windows",
        ".hidden",
        "alpha*",
        "nonexistent-deck",
    ],
)
def test_invalid_or_escaping_deck_slug_exits_nonzero(tmp_path: Path, bad_slug: str) -> None:
    _create_mock_repo(tmp_path, deck_names=("alpha",))
    outside_qa = tmp_path / "outside" / "05_qa" / "keep.txt"
    _write_bytes(outside_qa, b"do not touch")

    proc = _run_clean("--root", str(tmp_path), "--deck", bad_slug, "--apply", "--json")
    assert proc.returncode != 0
    assert proc.stderr.strip() != ""
    err_payload = json.loads(proc.stdout)
    assert err_payload["ok"] is False
    assert err_payload["error"]
    # Nothing should have been deleted on error
    assert (tmp_path / "decks/alpha/05_qa/contact_sheet.png").exists()
    assert outside_qa.exists()


def test_deck_scope_with_include_backups_deletes_only_target_deck_backups(
    tmp_path: Path,
) -> None:
    _create_mock_repo(tmp_path, deck_names=("alpha", "beta"))

    proc = _run_clean(
        "--root", str(tmp_path), "--deck", "alpha", "--include-backups", "--apply", "--json"
    )
    assert proc.returncode == 0, proc.stderr

    report = json.loads(proc.stdout)
    assert report["scope"] == "deck:alpha"
    assert report["include_backups"] is True
    paths = {item["path"] for item in report["items"]}
    assert paths == {
        "decks/alpha/05_qa",
        "decks/alpha/06_output/pilot.pptx",
        "decks/alpha/06_output/pilot_v2.pptx",
        "decks/alpha/06_output/deck_svg_backup.pptx",
        "decks/alpha/06_output/pilot_svg_backup.pptx",
    }
    assert (tmp_path / "decks/alpha/06_output/deck.pptx").exists()
    assert (tmp_path / "decks/beta/06_output/deck_svg_backup.pptx").exists()
    assert (tmp_path / "decks/beta/06_output/pilot_svg_backup.pptx").exists()
    assert (tmp_path / ".cache/index.bin").exists()


def test_human_readable_output_in_dry_run_and_apply(tmp_path: Path) -> None:
    _create_mock_repo(tmp_path, deck_names=("alpha",))

    dry = _run_clean("--root", str(tmp_path), "--deck", "alpha")
    assert dry.returncode == 0, dry.stderr
    assert "dry-run" in dry.stdout.lower()
    assert "decks/alpha/05_qa" in dry.stdout
    assert "--apply" in dry.stdout
    assert (tmp_path / "decks/alpha/05_qa").exists()

    applied = _run_clean("--root", str(tmp_path), "--deck", "alpha", "--apply")
    assert applied.returncode == 0, applied.stderr
    assert "apply" in applied.stdout.lower()
    assert not (tmp_path / "decks/alpha/05_qa").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows worktree junction")
def test_shared_cache_junction_is_excluded_from_scan_and_apply(tmp_path: Path) -> None:
    import _winapi

    root = tmp_path / "worktree"
    shared = tmp_path / "shared"
    _write_bytes(shared / "__pycache__" / "keep.pyc", b"keep")
    _write_bytes(root / ".pytest_cache" / "local", b"local")
    _winapi.CreateJunction(str(shared), str(root / ".cache"))
    for flags in ((), ("--apply",)):
        proc = _run_clean("--root", str(root), "--json", *flags)
        assert proc.returncode == 0, proc.stderr
        assert [row["path"] for row in json.loads(proc.stdout)["items"]] == [".pytest_cache"]
        assert (root / ".cache").samefile(shared)
        assert (shared / "__pycache__" / "keep.pyc").read_bytes() == b"keep"
    assert not (root / ".pytest_cache").exists()


def test_real_repo_dry_run_exits_zero_and_deletes_nothing() -> None:
    monitored = [
        REPO_ROOT / "decks" / ".gitkeep",
        REPO_ROOT / "templates" / "_inbox" / ".gitkeep",
        REPO_ROOT / "contracts" / "spec.schema.json",
        REPO_ROOT / "scripts" / "clean.py",
    ]
    existing_before = [p for p in monitored if p.exists()]
    assert existing_before, "Expected permanent tracked repo files to exist"

    proc = _run_clean("--json")
    assert proc.returncode == 0, proc.stderr

    report = json.loads(proc.stdout)
    assert report["mode"] == "dry_run"
    assert report["scope"] == "all"
    assert report["include_backups"] is False
    assert report["freed_bytes"] == 0
    assert report["total_count"] == len(report["items"])
    assert report["total_bytes"] == sum(item["size_bytes"] for item in report["items"])
    assert all(item["deleted"] is False for item in report["items"])

    # Never propose anything inside .venv/ or .git/
    for item in report["items"]:
        parts = Path(item["path"]).parts
        assert ".venv" not in parts
        assert ".git" not in parts

    # Everything monitored before must still exist untouched
    for p in existing_before:
        assert p.exists(), f"Real repo file disappeared during dry-run: {p}"


def test_template_inbox_and_gitignore_rules() -> None:
    inbox_gitkeep = REPO_ROOT / "templates" / "_inbox" / ".gitkeep"
    assert inbox_gitkeep.is_file(), "templates/_inbox/.gitkeep must exist"

    def _is_ignored(rel_path: str) -> bool:
        proc = subprocess.run(
            ["git", "check-ignore", "--no-index", "-q", rel_path],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode == 0

    assert _is_ignored("templates/_inbox/company-template.pptx") is True
    assert _is_ignored("templates/_inbox/.gitkeep") is False
    assert _is_ignored("decks/.gitkeep") is False
    assert _is_ignored("decks/demo-slug/00_raw/source-report.pdf") is True
    assert _is_ignored("decks/demo-slug/06_output/deck.pptx") is True


def test_missing_root_exits_nonzero(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist"
    proc = _run_clean("--root", str(missing), "--json")
    assert proc.returncode != 0
    assert proc.stderr.strip() != ""
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False
    assert payload["error"]


@pytest.mark.parametrize(
    "deck_name",
    [
        "John Rabe DeepSeek",
        "\u4e2d\u6587\u9879\u76ee 2026",
    ],
)
def test_space_and_unicode_deck_slugs_allowed(tmp_path: Path, deck_name: str) -> None:
    _create_mock_repo(tmp_path, deck_names=(deck_name,))
    qa_file = tmp_path / "decks" / deck_name / "05_qa" / "contact_sheet.png"
    assert qa_file.exists()

    dry = _run_clean("--root", str(tmp_path), "--deck", deck_name, "--json")
    assert dry.returncode == 0, dry.stderr
    dry_payload = json.loads(dry.stdout)
    assert dry_payload["mode"] == "dry_run"
    assert dry_payload["scope"] == f"deck:{deck_name}"
    assert qa_file.exists()

    applied = _run_clean("--root", str(tmp_path), "--deck", deck_name, "--apply", "--json")
    assert applied.returncode == 0, applied.stderr
    applied_payload = json.loads(applied.stdout)
    assert applied_payload["mode"] == "apply"
    assert applied_payload["scope"] == f"deck:{deck_name}"
    assert not qa_file.exists()
    assert (tmp_path / "decks" / deck_name / "03_spec.json").exists()


@pytest.mark.parametrize(
    "bad_slug",
    [
        "   ",
        " leading",
        "trailing ",
        "bad\x01name",
        "wild?card",
        "pipe|name",
        "con",
        "NUL",
        "trailing.",
    ],
)
def test_clean_still_rejects_unsafe_unicode_and_whitespace_slugs(tmp_path: Path, bad_slug: str) -> None:
    _create_mock_repo(tmp_path, deck_names=("alpha",))
    proc = _run_clean("--root", str(tmp_path), "--deck", bad_slug, "--json")
    assert proc.returncode != 0
