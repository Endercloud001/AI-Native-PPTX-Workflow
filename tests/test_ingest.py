"""Behavior tests for Issue 02: deterministic Stage 1 source ingestion.

All fixtures are real files created dynamically in ``tmp_path``: a valid multi-page PDF
(built as raw PDF syntax, read back by ``pypdf``), a valid ``.docx`` built with
``python-docx``, plus Markdown, plain text and HTML sources. The CLI is always exercised
through a subprocess exactly as an agent or user would invoke it.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Sequence

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
INGEST_SCRIPT = REPO_ROOT / "scripts" / "ingest.py"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


# ---------------------------------------------------------------------------
# Fixture builders
# ---------------------------------------------------------------------------


def make_pdf(path: Path, pages: Sequence[str]) -> None:
    """Write a real minimal multi-page PDF with Helvetica text extractable by pypdf."""
    page_ids: list[int] = []
    next_id = 4  # 1 = catalog, 2 = pages tree, 3 = font, then page/content pairs
    for _ in pages:
        page_ids.append(next_id)
        next_id += 2
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)

    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode("ascii"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for page_id, page_text in zip(page_ids, pages):
        content_id = page_id + 1
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
            ).encode("ascii")
        )
        escaped = page_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
        objects.append(
            b"<< /Length "
            + str(len(stream)).encode("ascii")
            + b" >>\nstream\n"
            + stream
            + b"\nendstream"
        )

    buffer = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(buffer))
        buffer += f"{index} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
    xref_offset = len(buffer)
    size = len(objects) + 1
    buffer += f"xref\n0 {size}\n".encode("ascii")
    buffer += b"0000000000 65535 f \n"
    for offset in offsets:
        buffer += f"{offset:010d} 00000 n \n".encode("ascii")
    buffer += (
        f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n"
    ).encode("ascii")
    path.write_bytes(bytes(buffer))


def make_docx(path: Path) -> None:
    """Write a real .docx with headings, paragraphs and a table."""
    from docx import Document

    document = Document()
    document.add_heading("Quarterly Report", level=1)
    document.add_paragraph("Revenue grew 25% year over year.")
    document.add_heading("Risks", level=2)
    document.add_paragraph("Supply chain volatility remains the top risk.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Metric"
    table.cell(0, 1).text = "Value"
    table.cell(1, 0).text = "Revenue"
    table.cell(1, 1).text = "25%"
    document.save(str(path))


def make_html(path: Path) -> None:
    path.write_text(
        "<!doctype html><html><head><title>Web Page Title</title>"
        "<style>.x { color: red; }</style></head><body>"
        "<h1>Web Heading</h1><p>Hello from HTML.</p>"
        "<ul><li>First item</li><li>Second item</li></ul>"
        "</body></html>",
        encoding="utf-8",
    )


def run_cli(*args: object) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, str(INGEST_SCRIPT), *(str(arg) for arg in args)]
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        cwd=str(REPO_ROOT),
    )


def read_manifest(out_dir: Path) -> dict:
    return json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))


def parse_frontmatter(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines and lines[0] == "---", f"{path} is missing YAML frontmatter"
    end_index = lines.index("---", 1)
    meta: dict[str, str] = {}
    for line in lines[1:end_index]:
        key, separator, value = line.partition(":")
        assert separator, f"invalid frontmatter line in {path}: {line!r}"
        value = value.strip()
        if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
            value = value[1:-1].replace("''", "'")
        meta[key.strip()] = value
    return meta


def make_seed_manifest(tmp_path: Path) -> tuple[Path, bytes, list[str]]:
    """Create a valid 01_sources with S01 already present; return its state snapshot."""
    out = tmp_path / "deck" / "01_sources"
    seed = tmp_path / "seed.md"
    seed.write_text("# Seed Source\n\nSeed body content.\n", encoding="utf-8")
    result = run_cli(seed, "--out", out)
    assert result.returncode == 0, result.stderr
    manifest_bytes = (out / "manifest.json").read_bytes()
    filenames = sorted(child.name for child in out.iterdir())
    assert read_manifest(out)["sources"][0]["id"] == "S01"
    return out, manifest_bytes, filenames


# ---------------------------------------------------------------------------
# Happy path: multi-format local ingestion
# ---------------------------------------------------------------------------


def test_ingest_local_formats_creates_numbered_markdown_and_manifest(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    pdf_path = raw / "market-report.pdf"
    make_pdf(
        pdf_path,
        ["Market size reached 42 billion in 2025.", "Growth is driven by enterprise adoption."],
    )
    docx_path = raw / "strategy-brief.docx"
    make_docx(docx_path)
    md_path = raw / "notes.md"
    md_path.write_text(
        "# Research Notes\n\n- Demand is rising\n- Costs are falling\n\n内部备注：保持中文。\n",
        encoding="utf-8",
    )
    txt_path = raw / "plain.txt"
    txt_path.write_text("Line one of the plain text source.\n\n第二段：中文内容。\n", encoding="utf-8")
    html_path = raw / "page.html"
    make_html(html_path)

    out = tmp_path / "deck" / "01_sources"
    result = run_cli(raw, "--out", out)
    assert result.returncode == 0, f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    assert result.stderr.strip() == ""

    summary = json.loads(result.stdout)
    assert summary["ok"] is True
    assert summary["manifest_updated"] is True
    assert len(summary["added"]) == 5
    assert summary["skipped"] == []

    manifest = read_manifest(out)
    assert manifest["schema_version"] == "1.0"
    assert manifest["stage"] == "01_sources"
    assert Path(manifest["output_dir"]) == out.resolve()
    assert manifest["created_at"]
    assert manifest["updated_at"]
    sources = manifest["sources"]
    assert [entry["id"] for entry in sources] == ["S01", "S02", "S03", "S04", "S05"]

    required_fields = {
        "id",
        "filename",
        "source_type",
        "original_ref",
        "sha256",
        "ingested_at",
        "char_count",
    }
    for entry in sources:
        assert required_fields <= set(entry)
        assert entry["filename"].startswith(f"{entry['id']}_")
        assert entry["filename"].endswith(".md")
        assert entry["char_count"] > 0

        md_file = out / entry["filename"]
        assert md_file.is_file()
        content = md_file.read_text(encoding="utf-8")  # must decode as strict UTF-8
        frontmatter = parse_frontmatter(md_file)
        assert frontmatter["source_id"] == entry["id"]
        assert frontmatter["source_type"] == entry["source_type"]
        assert frontmatter["original_ref"] == entry["original_ref"]
        assert frontmatter["ingested_at"] == entry["ingested_at"]
        assert frontmatter["sha256"] == entry["sha256"]
        assert int(frontmatter["char_count"]) == entry["char_count"]
        assert content.startswith("---\n")

    by_type = {entry["source_type"]: entry for entry in sources}
    assert set(by_type) == {"pdf", "docx", "markdown", "text", "html"}

    # Real multi-page PDF -> page markers + extracted text.
    pdf_entry = by_type["pdf"]
    assert pdf_entry["original_ref"] == str(pdf_path.resolve())
    assert pdf_entry["sha256"] == hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    assert pdf_entry["page_count"] == 2
    pdf_markdown = (out / pdf_entry["filename"]).read_text(encoding="utf-8")
    assert "## Page 1" in pdf_markdown
    assert "## Page 2" in pdf_markdown
    assert "Market size reached 42 billion in 2025." in pdf_markdown
    assert "Growth is driven by enterprise adoption." in pdf_markdown
    assert pdf_markdown.index("## Page 1") < pdf_markdown.index("## Page 2")

    # Real DOCX -> heading hierarchy, paragraphs and table content.
    docx_entry = by_type["docx"]
    assert docx_entry["sha256"] == hashlib.sha256(docx_path.read_bytes()).hexdigest()
    docx_markdown = (out / docx_entry["filename"]).read_text(encoding="utf-8")
    assert "# Quarterly Report" in docx_markdown
    assert "## Risks" in docx_markdown
    assert "Revenue grew 25% year over year." in docx_markdown
    assert "Supply chain volatility remains the top risk." in docx_markdown
    assert "| Metric | Value |" in docx_markdown
    assert "| Revenue | 25% |" in docx_markdown

    # Markdown / TXT keep UTF-8 content (including Chinese).
    md_markdown = (out / by_type["markdown"]["filename"]).read_text(encoding="utf-8")
    assert "# Research Notes" in md_markdown
    assert "- Demand is rising" in md_markdown
    assert "内部备注：保持中文。" in md_markdown
    txt_markdown = (out / by_type["text"]["filename"]).read_text(encoding="utf-8")
    assert "Line one of the plain text source." in txt_markdown
    assert "第二段：中文内容。" in txt_markdown

    # HTML -> readable Markdown, scripts/styles stripped, title captured.
    html_entry = by_type["html"]
    html_markdown = (out / html_entry["filename"]).read_text(encoding="utf-8")
    assert "Web Heading" in html_markdown
    assert "Hello from HTML." in html_markdown
    assert "First item" in html_markdown
    assert "color: red" not in html_markdown
    assert html_entry["title"] == "Web Page Title"


# ---------------------------------------------------------------------------
# Idempotency and incremental IDs
# ---------------------------------------------------------------------------


def test_ingest_is_idempotent_on_rerun(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "alpha.md").write_text("# Alpha\n\nAlpha body.\n", encoding="utf-8")
    (raw / "beta.txt").write_text("Beta body.\n", encoding="utf-8")
    make_pdf(raw / "gamma.pdf", ["Gamma page one."])
    out = tmp_path / "deck" / "01_sources"

    first = run_cli(raw, "--out", out)
    assert first.returncode == 0, first.stderr
    manifest_bytes = (out / "manifest.json").read_bytes()
    files_before = {child.name: child.read_bytes() for child in out.iterdir()}
    ids_before = [
        (entry["id"], entry["filename"], entry["sha256"], entry["ingested_at"])
        for entry in read_manifest(out)["sources"]
    ]
    assert [item[0] for item in ids_before] == ["S01", "S02", "S03"]

    second = run_cli(raw, "--out", out)
    assert second.returncode == 0, second.stderr
    summary = json.loads(second.stdout)
    assert summary["added"] == []
    assert summary["updated"] == []
    assert summary["manifest_updated"] is False
    assert len(summary["skipped"]) == 3
    assert {item["id"] for item in summary["skipped"]} == {"S01", "S02", "S03"}

    # Manifest and source markdown files are byte-for-byte untouched.
    assert (out / "manifest.json").read_bytes() == manifest_bytes
    assert {child.name: child.read_bytes() for child in out.iterdir()} == files_before
    ids_after = [
        (entry["id"], entry["filename"], entry["sha256"], entry["ingested_at"])
        for entry in read_manifest(out)["sources"]
    ]
    assert ids_after == ids_before

    # Re-running via explicit file paths (different invocation shape) is also idempotent.
    explicit = run_cli(raw / "alpha.md", raw / "beta.txt", raw / "gamma.pdf", "--out", out)
    assert explicit.returncode == 0, explicit.stderr
    explicit_summary = json.loads(explicit.stdout)
    assert explicit_summary["added"] == []
    assert summary["source_count"] == 3
    assert (out / "manifest.json").read_bytes() == manifest_bytes


def test_incremental_addition_appends_next_sequential_id(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "alpha.md").write_text("# Alpha\n\nAlpha body.\n", encoding="utf-8")
    (raw / "beta.txt").write_text("Beta body.\n", encoding="utf-8")
    out = tmp_path / "deck" / "01_sources"

    first = run_cli(raw, "--out", out)
    assert first.returncode == 0, first.stderr
    original_entries = list(read_manifest(out)["sources"])
    assert [entry["id"] for entry in original_entries] == ["S01", "S02"]
    original_files = {
        entry["id"]: (out / entry["filename"]).read_bytes() for entry in original_entries
    }

    # Add a brand-new source to the already-ingested directory.
    make_docx(raw / "gamma.docx")
    second = run_cli(raw, "--out", out)
    assert second.returncode == 0, second.stderr
    summary = json.loads(second.stdout)
    assert [entry["id"] for entry in summary["added"]] == ["S03"]
    assert len(summary["skipped"]) == 2

    manifest = read_manifest(out)
    entries = manifest["sources"]
    assert [entry["id"] for entry in entries] == ["S01", "S02", "S03"]
    # Existing IDs, filenames, hashes and output files are preserved unchanged.
    for old_entry, new_entry in zip(original_entries, entries[:2]):
        assert {key: new_entry[key] for key in old_entry} == old_entry
        assert (out / new_entry["filename"]).read_bytes() == original_files[old_entry["id"]]
    new_entry = entries[2]
    assert new_entry["source_type"] == "docx"
    assert new_entry["filename"].startswith("S03_")
    assert (out / new_entry["filename"]).is_file()

    # Adding another new file later appends S04.
    (raw / "delta.md").write_text("# Delta\n\nDelta body.\n", encoding="utf-8")
    third = run_cli(raw, "--out", out)
    assert third.returncode == 0, third.stderr
    assert [entry["id"] for entry in json.loads(third.stdout)["added"]] == ["S04"]
    assert [entry["id"] for entry in read_manifest(out)["sources"]] == [
        "S01",
        "S02",
        "S03",
        "S04",
    ]
    assert len(list(out.glob("S*.md"))) == 4


def test_identical_content_at_new_path_reuses_existing_id(tmp_path: Path) -> None:
    out = tmp_path / "01_sources"
    original = tmp_path / "one.md"
    duplicate = tmp_path / "copy-of-one.md"
    content = "# Same Source\n\nIdentical content body.\n"
    original.write_text(content, encoding="utf-8")
    duplicate.write_text(content, encoding="utf-8")

    result = run_cli(original, duplicate, "--out", out)
    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert [entry["id"] for entry in summary["added"]] == ["S01"]
    assert len(summary["skipped"]) == 1
    assert summary["skipped"][0]["id"] == "S01"

    manifest = read_manifest(out)
    assert len(manifest["sources"]) == 1
    assert manifest["sources"][0]["id"] == "S01"
    assert manifest["sources"][0]["original_ref"] == str(original.resolve())
    assert len(list(out.glob("S*.md"))) == 1

    # Re-running with only the duplicate path still does not create S02.
    rerun = run_cli(duplicate, "--out", out)
    assert rerun.returncode == 0, rerun.stderr
    rerun_summary = json.loads(rerun.stdout)
    assert rerun_summary["added"] == []
    assert len(rerun_summary["skipped"]) == 1
    assert [entry["id"] for entry in read_manifest(out)["sources"]] == ["S01"]


def test_deck_option_targets_01_sources_directory(tmp_path: Path) -> None:
    deck = tmp_path / "decks" / "demo-deck"
    source = tmp_path / "doc.md"
    source.write_text("# Doc\n\nContent.\n", encoding="utf-8")

    result = run_cli(source, "--deck", deck)
    assert result.returncode == 0, result.stderr
    out = deck / "01_sources"
    assert (out / "manifest.json").is_file()
    manifest = read_manifest(out)
    assert Path(manifest["deck_dir"]) == deck.resolve()
    assert Path(manifest["output_dir"]) == out.resolve()
    entry = manifest["sources"][0]
    assert entry["id"] == "S01"
    assert entry["filename"].startswith("S01_")
    assert (out / entry["filename"]).is_file()

    # Ingesting a second source with --deck keeps appending IDs.
    second = tmp_path / "doc2.txt"
    second.write_text("Second source body.\n", encoding="utf-8")
    result2 = run_cli(second, "--deck", deck)
    assert result2.returncode == 0, result2.stderr
    assert [entry["id"] for entry in read_manifest(out)["sources"]] == ["S01", "S02"]


# ---------------------------------------------------------------------------
# Research drop-in registration
# ---------------------------------------------------------------------------


def test_research_drop_in_assigns_snn_and_is_idempotent(tmp_path: Path) -> None:
    out = tmp_path / "deck" / "01_sources"
    seed = tmp_path / "seed.md"
    seed.write_text("# Seed\n\nSeed content.\n", encoding="utf-8")
    assert run_cli(seed, "--out", out).returncode == 0

    note = tmp_path / "web-research.md"
    note.write_text(
        "# 2026 AI PPT Market\n\n"
        "- Fact one (source: https://example.com/report)\n"
        "- Fact two (source: https://example.com/report)\n\n"
        "> \"Verbatim quote\" — https://example.com/report\n",
        encoding="utf-8",
    )
    command = (
        "register-research",
        "--note", note,
        "--url", "https://example.com/report",
        "--out", out,
        "--title", "2026 AI PPT Market",
        "--accessed-at", "2026-02-14T09:30:00Z",
        "--query", "AI PPT market",
    )
    result = run_cli(*command)
    assert result.returncode == 0, f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    summary = json.loads(result.stdout)
    assert summary["command"] == "register-research"
    assert [entry["id"] for entry in summary["added"]] == ["S02"]

    manifest = read_manifest(out)
    entries = manifest["sources"]
    assert [entry["id"] for entry in entries] == ["S01", "S02"]
    entry = entries[1]
    assert entry["source_type"] == "research"
    assert entry["original_ref"] == "https://example.com/report"
    assert entry["source_url"] == "https://example.com/report"
    assert entry["accessed_at"] == "2026-02-14T09:30:00Z"
    assert entry["query"] == "AI PPT market"
    assert entry["sha256"] == hashlib.sha256(note.read_bytes()).hexdigest()
    assert entry["filename"].startswith("S02_")
    assert entry["filename"].endswith(".md")
    assert entry["char_count"] > 0
    assert entry["ingested_at"].endswith("Z")

    registered = out / entry["filename"]
    content = registered.read_text(encoding="utf-8")
    frontmatter = parse_frontmatter(registered)
    assert frontmatter["source_id"] == "S02"
    assert frontmatter["source_type"] == "research"
    assert frontmatter["source_url"] == "https://example.com/report"
    assert frontmatter["original_ref"] == "https://example.com/report"
    assert frontmatter["accessed_at"] == "2026-02-14T09:30:00Z"
    assert frontmatter["sha256"] == entry["sha256"]
    assert int(frontmatter["char_count"]) == entry["char_count"]
    assert "Fact one (source: https://example.com/report)" in content
    assert "Verbatim quote" in content

    # Re-registering the same note + URL is a no-op: same S02, no duplicates.
    manifest_bytes = (out / "manifest.json").read_bytes()
    rerun = run_cli(*command)
    assert rerun.returncode == 0, rerun.stderr
    rerun_summary = json.loads(rerun.stdout)
    assert rerun_summary["added"] == []
    assert len(rerun_summary["skipped"]) == 1
    assert rerun_summary["skipped"][0]["id"] == "S02"
    assert (out / "manifest.json").read_bytes() == manifest_bytes
    assert len(list(out.glob("S*.md"))) == 2

    # A second research source can be registered through the main-mode flag pair.
    note2 = tmp_path / "second-research.md"
    note2.write_text("# Second Research\n\nMore findings.\n", encoding="utf-8")
    flag_result = run_cli(
        "--research-note", note2,
        "--source-url", "https://example.org/second#section",
        "--out", out,
    )
    assert flag_result.returncode == 0, flag_result.stderr
    flag_summary = json.loads(flag_result.stdout)
    assert [entry["id"] for entry in flag_summary["added"]] == ["S03"]
    entries = read_manifest(out)["sources"]
    assert [entry["id"] for entry in entries] == ["S01", "S02", "S03"]
    assert entries[2]["source_type"] == "research"
    assert entries[2]["original_ref"] == "https://example.org/second"
    assert entries[2]["accessed_at"] == entries[2]["ingested_at"]

    # Updating the note for the same source URL keeps the S03 assignment in place.
    note2.write_text("# Second Research\n\nMore findings, now revised.\n", encoding="utf-8")
    update_result = run_cli(
        "--research-note", note2,
        "--source-url", "https://example.org/second",
        "--out", out,
    )
    assert update_result.returncode == 0, update_result.stderr
    update_summary = json.loads(update_result.stdout)
    assert [entry["id"] for entry in update_summary["updated"]] == ["S03"]
    entries = read_manifest(out)["sources"]
    assert [entry["id"] for entry in entries] == ["S01", "S02", "S03"]
    assert entries[2]["sha256"] == hashlib.sha256(note2.read_bytes()).hexdigest()
    assert entries[2]["filename"] == flag_summary["added"][0]["filename"]
    assert len(list(out.glob("S*.md"))) == 3
    updated_markdown = (out / entries[2]["filename"]).read_text(encoding="utf-8")
    assert "More findings, now revised." in updated_markdown


def test_research_registration_validation_errors_leave_manifest_untouched(tmp_path: Path) -> None:
    out, manifest_bytes, filenames = make_seed_manifest(tmp_path)
    note = tmp_path / "note.md"
    note.write_text("# Note\n\nFinding.\n", encoding="utf-8")
    empty_note = tmp_path / "empty.md"
    empty_note.write_bytes(b"")

    cases = [
        (("register-research", "--note", empty_note, "--url", "https://example.com/b", "--out", out), "empty"),
        (("register-research", "--note", note, "--url", "ftp://example.com/c", "--out", out), "scheme"),
        (("register-research", "--note", note, "--url", "https://example.com/d", "--accessed-at", "not-a-date", "--out", out), "timestamp"),
        (("register-research", "--note", tmp_path / "missing.md", "--url", "https://example.com/e", "--out", out), "not found"),
    ]
    for args, expected in cases:
        result = run_cli(*args)
        assert result.returncode != 0, f"expected failure for {args}, got stdout: {result.stdout}"
        assert expected in result.stderr.lower(), result.stderr
        assert (out / "manifest.json").read_bytes() == manifest_bytes
        assert sorted(child.name for child in out.iterdir()) == filenames

    # --research-note without --source-url is a clear error.
    missing_url = run_cli("--research-note", note, "--out", out)
    assert missing_url.returncode != 0
    assert "--source-url" in missing_url.stderr
    assert (out / "manifest.json").read_bytes() == manifest_bytes


# ---------------------------------------------------------------------------
# Error handling: empty / corrupted / missing / unsupported
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "content", "expected_keyword"),
    [
        ("empty.txt", b"", "empty file"),
        ("whitespace.md", b"   \n\n\t\n", "no text"),
        ("blank.html", b"<html><body><script>var x = 1;</script>   </body></html>", "no extractable text"),
    ],
)
def test_empty_files_fail_without_corrupting_manifest(
    tmp_path: Path, filename: str, content: bytes, expected_keyword: str
) -> None:
    out, manifest_bytes, filenames = make_seed_manifest(tmp_path)
    empty_source = tmp_path / filename
    empty_source.write_bytes(content)

    result = run_cli(empty_source, "--out", out)
    assert result.returncode != 0
    assert expected_keyword in result.stderr.lower(), result.stderr
    assert filename in result.stderr
    assert (out / "manifest.json").read_bytes() == manifest_bytes
    assert sorted(child.name for child in out.iterdir()) == filenames


@pytest.mark.parametrize(
    ("filename", "content", "format_keyword"),
    [
        ("broken.pdf", b"%PDF-1.4\n\x00\xff truncated garbage without objects or trailer", "pdf"),
        ("broken.docx", b"this is definitely not a docx zip archive", "docx"),
    ],
)
def test_corrupted_sources_fail_without_corrupting_manifest(
    tmp_path: Path, filename: str, content: bytes, format_keyword: str
) -> None:
    out, manifest_bytes, filenames = make_seed_manifest(tmp_path)
    broken = tmp_path / filename
    broken.write_bytes(content)
    # A valid new source in the same run must not be partially committed either.
    valid_new = tmp_path / "valid-new.md"
    valid_new.write_text("# New\n\nShould not be written on failure.\n", encoding="utf-8")

    result = run_cli(valid_new, broken, "--out", out)
    assert result.returncode != 0
    stderr = result.stderr.lower()
    assert format_keyword in stderr, result.stderr
    assert "corrupted" in stderr or "unreadable" in stderr or "invalid" in stderr, result.stderr
    assert filename in result.stderr
    assert "error:" in stderr
    assert (out / "manifest.json").read_bytes() == manifest_bytes
    assert sorted(child.name for child in out.iterdir()) == filenames


def test_missing_path_and_unsupported_extension_errors(tmp_path: Path) -> None:
    out, manifest_bytes, filenames = make_seed_manifest(tmp_path)

    missing = tmp_path / "does-not-exist.pdf"
    result = run_cli(missing, "--out", out)
    assert result.returncode != 0
    assert "does not exist" in result.stderr.lower()
    assert "does-not-exist.pdf" in result.stderr
    assert (out / "manifest.json").read_bytes() == manifest_bytes
    assert sorted(child.name for child in out.iterdir()) == filenames

    unsupported = tmp_path / "spreadsheet.xlsx"
    unsupported.write_bytes(b"PK\x03\x04fake-xlsx")
    result2 = run_cli(unsupported, "--out", out)
    assert result2.returncode != 0
    stderr2 = result2.stderr.lower()
    assert "unsupported file extension" in stderr2
    assert ".xlsx" in stderr2
    assert ".pdf" in stderr2 and ".docx" in stderr2
    assert (out / "manifest.json").read_bytes() == manifest_bytes
    assert sorted(child.name for child in out.iterdir()) == filenames

    # Directories with only unsupported files also fail clearly.
    junk_dir = tmp_path / "junk"
    junk_dir.mkdir()
    (junk_dir / "data.xlsx").write_bytes(b"not supported")
    result3 = run_cli(junk_dir, "--out", out)
    assert result3.returncode != 0
    assert "no supported source files" in result3.stderr.lower()
    assert (out / "manifest.json").read_bytes() == manifest_bytes


def test_malformed_existing_manifest_is_not_overwritten(tmp_path: Path) -> None:
    out = tmp_path / "01_sources"
    out.mkdir()
    manifest = out / "manifest.json"
    manifest.write_text("{this is not valid json", encoding="utf-8")
    source = tmp_path / "doc.md"
    source.write_text("# Doc\n\nBody.\n", encoding="utf-8")

    result = run_cli(source, "--out", out)
    assert result.returncode != 0
    assert "manifest" in result.stderr.lower()
    assert manifest.read_text(encoding="utf-8") == "{this is not valid json"
    assert list(out.glob("S*.md")) == []


def test_missing_output_target_is_a_clear_error(tmp_path: Path) -> None:
    source = tmp_path / "doc.md"
    source.write_text("# Doc\n\nBody.\n", encoding="utf-8")

    result = run_cli(source)
    assert result.returncode != 0
    assert "--out" in result.stderr and "--deck" in result.stderr

    result2 = run_cli("--out", tmp_path / "01_sources")
    assert result2.returncode != 0
    assert "no input sources" in result2.stderr.lower()

    both = run_cli(source, "--out", tmp_path / "a", "--deck", tmp_path / "b")
    assert both.returncode != 0
    assert "not allowed" in both.stderr.lower() or "not both" in both.stderr.lower()


# ---------------------------------------------------------------------------
# URL ingestion (local HTTP server, no external network)
# ---------------------------------------------------------------------------


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


def test_url_ingestion_converts_html_and_is_idempotent(tmp_path: Path) -> None:
    site = tmp_path / "site"
    site.mkdir()
    (site / "article.html").write_text(
        "<!doctype html><html><head><title>Remote Article</title></head><body>"
        "<h1>Remote Heading</h1><p>Remote paragraph body.</p>"
        "<ul><li>Point A</li></ul></body></html>",
        encoding="utf-8",
    )
    (site / "plain.txt").write_text("Plain remote text body.\n", encoding="utf-8")

    handler = partial(_QuietHandler, directory=str(site))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        article_url = f"http://127.0.0.1:{port}/article.html#fragment"
        plain_url = f"http://127.0.0.1:{port}/plain.txt"
        out = tmp_path / "deck" / "01_sources"

        result = run_cli("--url", article_url, "--url", plain_url, "--out", out)
        assert result.returncode == 0, f"STDERR:\n{result.stderr}"
        summary = json.loads(result.stdout)
        assert [entry["id"] for entry in summary["added"]] == ["S01", "S02"]

        manifest = read_manifest(out)
        entries = manifest["sources"]
        assert [entry["source_type"] for entry in entries] == ["url", "url"]
        assert entries[0]["original_ref"] == f"http://127.0.0.1:{port}/article.html"
        assert entries[0]["title"] == "Remote Article"
        assert entries[1]["original_ref"] == plain_url
        article_markdown = (out / entries[0]["filename"]).read_text(encoding="utf-8")
        assert "Remote Heading" in article_markdown
        assert "Remote paragraph body." in article_markdown
        assert "Point A" in article_markdown
        plain_markdown = (out / entries[1]["filename"]).read_text(encoding="utf-8")
        assert "Plain remote text body." in plain_markdown
        frontmatter = parse_frontmatter(out / entries[0]["filename"])
        assert frontmatter["source_id"] == "S01"
        assert frontmatter["source_type"] == "url"
        assert frontmatter["sha256"] == entries[0]["sha256"]

        manifest_bytes = (out / "manifest.json").read_bytes()
        rerun = run_cli("--url", article_url, "--url", plain_url, "--out", out)
        assert rerun.returncode == 0, rerun.stderr
        rerun_summary = json.loads(rerun.stdout)
        assert rerun_summary["added"] == []
        assert len(rerun_summary["skipped"]) == 2
        assert (out / "manifest.json").read_bytes() == manifest_bytes

        # Invalid URL scheme fails clearly without touching the manifest.
        bad_url = run_cli("--url", "ftp://example.com/file", "--out", out)
        assert bad_url.returncode != 0
        assert "scheme" in bad_url.stderr.lower()
        assert (out / "manifest.json").read_bytes() == manifest_bytes
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# ---------------------------------------------------------------------------
# Importable module API
# ---------------------------------------------------------------------------


def test_module_api_is_importable_and_deterministic(tmp_path: Path) -> None:
    from scripts.ingest import (
        SCHEMA_VERSION,
        IngestError,
        ingest_sources,
        load_manifest,
        register_research,
    )

    assert SCHEMA_VERSION == "1.0"

    source = tmp_path / "api.md"
    source.write_text("# API Source\n\nModule body.\n", encoding="utf-8")
    out = tmp_path / "01_sources"

    result = ingest_sources([source], out_dir=out, now="2026-01-01T00:00:00Z")
    assert [entry["id"] for entry in result.added] == ["S01"]
    assert result.added[0]["ingested_at"] == "2026-01-01T00:00:00Z"
    assert result.manifest_updated is True

    again = ingest_sources([source], out_dir=out, now="2026-02-02T00:00:00Z")
    assert again.added == []
    assert len(again.skipped) == 1
    assert again.manifest_updated is False

    manifest = load_manifest(out)
    assert manifest is not None
    assert manifest["sources"][0]["ingested_at"] == "2026-01-01T00:00:00Z"

    note = tmp_path / "research.md"
    note.write_text("# Research Note\n\nFinding.\n", encoding="utf-8")
    research = register_research(
        note,
        "https://example.com/source",
        out_dir=out,
        now="2026-03-03T00:00:00Z",
    )
    assert [entry["id"] for entry in research.added] == ["S02"]
    assert research.added[0]["accessed_at"] == "2026-03-03T00:00:00Z"
    assert research.added[0]["ingested_at"] == "2026-03-03T00:00:00Z"

    with pytest.raises(IngestError):
        ingest_sources([tmp_path / "missing.md"], out_dir=out)
    assert [entry["id"] for entry in load_manifest(out)["sources"]] == ["S01", "S02"]


def test_concurrent_source_publish_rejects_stale_manifest(tmp_path, monkeypatch):
    from scripts import ingest
    raw = tmp_path / "00_raw"
    raw.mkdir()
    first, second = raw / "one.md", raw / "two.md"
    first.write_text("one")
    second.write_text("two")
    discover = ingest._discover_local_paths
    def overlap(*args, **kwargs):
        monkeypatch.setattr(ingest, "_discover_local_paths", discover)
        ingest.ingest_sources([second], deck_dir=tmp_path)
        return discover(*args, **kwargs)
    monkeypatch.setattr(ingest, "_discover_local_paths", overlap)
    with pytest.raises(ingest.IngestError, match="changed during ingestion"):
        ingest.ingest_sources([first], deck_dir=tmp_path)
    sources = ingest.load_manifest(tmp_path / "01_sources")["sources"]
    assert len(sources) == 1 and "two.md" in sources[0]["original_ref"]
