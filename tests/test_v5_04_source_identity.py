"""T16: move and revise a synthetic project through the Stage 1 CLI."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def run_ingest(deck):
    # The shell never receives an individual document name.
    return subprocess.run(
        [sys.executable, "scripts/ingest.py", str(deck / "00_raw"), "--deck", str(deck)],
        cwd=ROOT, capture_output=True, encoding="utf-8",
    )


def ingest(deck):
    result = run_ingest(deck)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def manifest(deck):
    return json.loads((deck / "01_sources/manifest.json").read_bytes())


def sources(deck):
    return {path.name: path.read_bytes() for path in (deck / "01_sources").iterdir()}


def _link(path, target):
    try:
        path.symlink_to(target, target_is_directory=target.is_dir())
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows developer mode or symlink privilege required")
        raise


@pytest.mark.parametrize("option", ["--deck", "--out"])
def test_redirected_sources_stage_never_writes_a_second_project(tmp_path, option):
    deck, other = tmp_path / "当前 项目", tmp_path / "其他 项目"
    (deck / "00_raw").mkdir(parents=True)
    (deck / "00_raw/report.md").write_bytes(b"report")
    (other / "01_sources").mkdir(parents=True)
    _link(deck / "01_sources", other / "01_sources")
    target = deck if option == "--deck" else deck / "01_sources"
    result = subprocess.run(
        [sys.executable, "scripts/ingest.py", str(deck / "00_raw"), option, str(target)],
        cwd=ROOT, capture_output=True, encoding="utf-8")
    assert result.returncode != 0 and "01_sources" in result.stderr
    assert sources(other) == {}


@pytest.mark.parametrize("redirect", ["stage", "file", "directory"])
def test_raw_discovery_cannot_import_from_another_project_through_a_link(tmp_path, redirect):
    deck, other = tmp_path / "项目 A", tmp_path / "项目 B"
    raw = deck / "00_raw"
    private = other / "00_raw" / "private.md"
    private.parent.mkdir(parents=True)
    private.write_bytes(b"unrelated source")
    deck.mkdir()
    if redirect == "stage":
        _link(raw, private.parent)
    else:
        raw.mkdir()
        (raw / "report.md").write_bytes(b"local evidence")
        if redirect == "file":
            _link(raw / "copy.md", private)
        else:
            _link(raw / "linked", private.parent)
    result = run_ingest(deck)
    assert result.returncode != 0 and "00_raw" in result.stderr
    assert not (deck / "01_sources").exists()


def test_linked_manifest_does_not_import_another_projects_source_ids(tmp_path):
    deck, other = tmp_path / "项目 A", tmp_path / "项目 B"
    for project in (deck, other):
        (project / "00_raw").mkdir(parents=True)
        (project / "00_raw/report.md").write_bytes(b"report")
    ingest(other)
    before = sources(other)
    output = deck / "01_sources"
    output.mkdir()
    _link(output / "manifest.json", other / "01_sources/manifest.json")
    result = run_ingest(deck)
    assert result.returncode != 0 and "manifest.json" in result.stderr
    assert sources(other) == before and not list(output.glob("*.md"))


def test_project_move_preserves_relative_references_and_project_slug(tmp_path):
    deck = tmp_path / "原始 “进度”"
    relative = "00_raw/分组 A/第一份 ‘报告’.md"
    source = deck / relative
    source.parent.mkdir(parents=True)
    source.write_text("# 进度\n\n已完成 50%", encoding="utf-8")
    schema = json.loads((ROOT / "contracts/outline.schema.json").read_bytes())
    outline = {"schema_version": schema["properties"]["schema_version"]["const"],
               "project_slug": "weekly-report",
               "slides": [{"source_refs": ["S01"]}]}
    (deck / "02_outline.json").write_text(json.dumps(outline), encoding="utf-8")
    first = ingest(deck)
    row, = manifest(deck)["sources"]
    assert row["id"] == "S01"
    assert row["original_ref"] == first["added"][0]["original_ref"] == relative
    header = (deck / "01_sources" / row["filename"]).read_text(encoding="utf-8").split("---")[1]
    assert f"original_ref: '{relative}'" in header
    assert manifest(deck)["project_slug"] == "weekly-report"
    before = sources(deck)

    moved = deck.rename(tmp_path / "搬家 后的“归档”")
    result = ingest(moved)
    assert not result["added"] and not result["updated"]
    assert result["skipped"][0]["id"] == "S01"
    assert sources(moved) == before
    assert json.loads((moved / "02_outline.json").read_bytes()) == outline


def legacy_project(tmp_path):
    deck = tmp_path / "原 “数据”"
    raw = deck / "00_raw/北区/数据 ‘最终’.md"
    raw.parent.mkdir(parents=True)
    raw.write_text("# 统计\n\n统计结果 10%", encoding="utf-8")
    ingest(deck)
    # Reproduce the pre-T16 on-disk format, including the absolute YAML field.
    output = deck / "01_sources"
    old = manifest(deck)
    old.update(deck_dir=str(deck), output_dir=str(output))
    row, = old["sources"]
    markdown = output / row["filename"]
    text = markdown.read_text(encoding="utf-8").replace(row["original_ref"], str(raw))
    markdown.write_text(text + "\n编辑批注 [S01]\n", encoding="utf-8")
    row["original_ref"] = str(raw)
    (output / "manifest.json").write_text(json.dumps(old), encoding="utf-8")
    return deck.rename(tmp_path / "迁入 ‘资料’"), row


def test_old_absolute_ref_rebases_by_full_raw_subpath_and_digest(tmp_path):
    deck, old = legacy_project(tmp_path)
    other = deck / "00_raw/A/数据 ‘最终’.md"
    other.parent.mkdir()
    other.write_bytes((deck / "00_raw/北区/数据 ‘最终’.md").read_bytes())
    result = ingest(deck)
    row, = manifest(deck)["sources"]
    relative = "00_raw/北区/数据 ‘最终’.md"
    assert row == dict(old, original_ref=relative)
    markdown = (deck / "01_sources" / old["filename"]).read_text(encoding="utf-8")
    assert f"original_ref: '{relative}'" in markdown
    assert "编辑批注 [S01]" in markdown
    assert not result["added"] and not result["updated"]
    before = sources(deck)
    assert not ingest(deck)["manifest_updated"]
    assert sources(deck) == before


def test_moved_legacy_source_requires_matching_digest_before_rebinding(tmp_path):
    deck, _ = legacy_project(tmp_path)
    before = sources(deck)
    raw = deck / "00_raw/北区/数据 ‘最终’.md"
    (deck / "00_raw/copy.md").write_bytes(raw.read_bytes())
    raw.write_text("同名，但已改版", encoding="utf-8")
    result = run_ingest(deck)
    assert result.returncode != 0
    assert "S01" in result.stderr and "sha256" in result.stderr and raw.name in result.stderr
    assert sources(deck) == before


def test_partial_ingestion_does_not_forget_unverified_legacy_locations(tmp_path):
    deck, old = legacy_project(tmp_path)
    original = deck / "00_raw/北区/数据 ‘最终’.md"
    saved = original.rename(deck / "保留原件.md")
    (deck / "00_raw/new.md").write_bytes(b"new file")
    assert ingest(deck)["added"][0]["id"] == "S02"
    saved.rename(original)
    assert not ingest(deck)["added"]
    row, new = manifest(deck)["sources"]
    assert row == dict(old, original_ref="00_raw/北区/数据 ‘最终’.md")
    assert new["id"] == "S02"


def test_legacy_manifest_cannot_redirect_a_header_rewrite(tmp_path):
    deck, old = legacy_project(tmp_path)
    data = manifest(deck)
    output = deck / "01_sources"
    victim = deck / "notes.md"
    before = (output / old["filename"]).read_bytes()
    victim.write_bytes(before)
    data["sources"][0]["filename"] = "../notes.md"
    (output / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
    initial = sources(deck)
    result = run_ingest(deck)
    assert result.returncode != 0 and "filename" in result.stderr
    assert victim.read_bytes() == before and sources(deck) == initial


def test_revised_source_keeps_number_warns_and_deduplicates_its_copy(tmp_path):
    deck = tmp_path / "季度 “汇报”"
    raw = deck / "00_raw"
    raw.mkdir(parents=True)
    original = raw / "报告 ‘定稿’.md"
    original.write_text("# 进度\n\n已完成 50%", encoding="utf-8")
    first, = ingest(deck)["added"]
    deck = deck.rename(tmp_path / "新 目录")
    raw = deck / "00_raw"
    original = raw / original.name
    original.write_text("# 进度\n\n已完成 60%", encoding="utf-8")

    result = ingest(deck)
    updated, = result["updated"]
    assert updated["id"] == "S01" and updated["filename"] == first["filename"]
    assert updated["sha256"] == hashlib.sha256(original.read_bytes()).hexdigest()
    assert updated["sha256"] != first["sha256"]
    assert manifest(deck)["sources"] == [updated]
    text = (deck / "01_sources" / first["filename"]).read_text(encoding="utf-8")
    assert updated["sha256"] in text and "60%" in text and "50%" not in text
    warning, = result["warnings"]
    assert warning["source_id"] == "S01" and "复核引用" in warning["message"]

    (raw / "A 副本.md").write_bytes(original.read_bytes())
    copied = ingest(deck)
    assert not copied["warnings"] and not copied["added"]
    assert manifest(deck)["sources"] == [updated]
    (raw / "后续.md").write_text("另一份独立来源", encoding="utf-8")
    new, = ingest(deck)["added"]
    assert new["id"] == "S02"
    assert manifest(deck)["sources"] == [updated, new]


def test_numbered_sources_can_converge_then_diverge_without_losing_either_id(tmp_path):
    raw = tmp_path / "00_raw"
    raw.mkdir()
    a, b = raw / "a.md", raw / "b.md"
    a.write_bytes(b"alpha")
    b.write_bytes(b"beta")
    first, second = ingest(tmp_path)["added"]
    a.write_bytes(b.read_bytes())

    result = ingest(tmp_path)
    assert [r["id"] for r in result["updated"]] == ["S01"]
    one, two = manifest(tmp_path)["sources"]
    assert one["filename"] == first["filename"] and two == second
    assert one["sha256"] == two["sha256"]
    assert b"beta" in (tmp_path / "01_sources" / one["filename"]).read_bytes()

    # The digest still belongs to S02 even after S01 changes again.
    a.write_bytes(b"gamma")
    (raw / "c.md").write_bytes(b"beta")
    result = ingest(tmp_path)
    assert not result["added"] and result["source_count"] == 2
    assert [r["id"] for r in result["updated"]] == ["S01"]
    assert {r["id"] for r in result["skipped"]} == {"S02"}


def test_early_copy_of_a_revision_and_exchanged_bytes_do_not_claim_a_new_number(tmp_path):
    raw = tmp_path / "00_raw"
    raw.mkdir()
    a, b = raw / "B.md", raw / "C.md"
    a.write_bytes(b"first")
    b.write_bytes(b"second")
    first, second = ingest(tmp_path)["added"]
    a.write_bytes(b"second")
    b.write_bytes(b"first")
    result = ingest(tmp_path)
    assert [e["id"] for e in result["updated"]] == ["S01", "S02"]
    one, two = manifest(tmp_path)["sources"]
    assert (one["sha256"], two["sha256"]) == (second["sha256"], first["sha256"])

    a.write_bytes(b"third")
    (raw / "A.md").write_bytes(b"third")
    result = ingest(tmp_path)
    assert not result["added"]
    assert [e["id"] for e in result["updated"]] == ["S01"]
    assert manifest(tmp_path)["sources"][0]["original_ref"] == "00_raw/B.md"
