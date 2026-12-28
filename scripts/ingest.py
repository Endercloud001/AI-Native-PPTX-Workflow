#!/usr/bin/env python3
"""Issue 02: deterministic Stage 1 source ingestion CLI and importable library.

Converts local PDF / DOCX / Markdown / TXT / HTML files, fetched URLs and
Harness-authored research notes into numbered UTF-8 Markdown files
(``S01_<slug>.md``, ``S02_<slug>.md``, ...) inside a deck's ``01_sources/``
directory and maintains ``01_sources/manifest.json`` atomically and
idempotently.

CLI usage (see ``--help`` for every option)::

    python scripts/ingest.py <files-or-dirs...> --deck decks/<slug>
    python scripts/ingest.py <files-or-dirs...> --out decks/<slug>/01_sources
    python scripts/ingest.py --url https://example.com/article --out <01_sources>
    python scripts/ingest.py register-research --note note.md \
        --url https://example.com/source --deck decks/<slug> \
        --accessed-at 2026-02-14T09:30:00Z --title "Topic research"
    python scripts/ingest.py --research-note note.md \
        --source-url https://example.com/source --out <01_sources>

The module can also be imported::

    from scripts.ingest import ingest_sources, register_research, load_manifest

Manifest entry contract (``manifest.json``)::

    {
      "schema_version": "1.0",
      "stage": "01_sources",
      "output_dir": "01_sources",
      "deck_dir": ".",
      "project_slug": "<when declared in the project>",
      "created_at": "<UTC ISO-8601>",
      "updated_at": "<UTC ISO-8601>",
      "sources": [
        {
          "id": "S01",
          "filename": "S01_<slug>.md",
          "source_type": "pdf|docx|markdown|text|html|url|research",
          "original_ref": "<project-relative path, external absolute path or canonical URL>",
          "title": "<human readable title>",
          "sha256": "<sha256 of raw source bytes>",
          "ingested_at": "<UTC ISO-8601>",
          "char_count": 1234  // characters in the converted Markdown body
        }
      ]
    }

Identity and idempotency rules:

* A registered ``original_ref`` keeps its ID even if its new content matches
  another registered source. New references deduplicate by raw ``sha256``.
* Matching by ``sha256`` with the same ref is a no-op when the output file is
  present; matching by ``sha256`` with a different ref is skipped as duplicate
  content and never receives a new ``SNN``.
* Matching by canonical ``original_ref`` with changed content updates the
  existing entry in place and keeps its ``SNN`` and filename.
* New sources always receive ``max(existing SNN) + 1`` (``S01``, ``S02``, ...).
* Inputs are validated and converted before anything is written. If any input
  fails, the command prints actionable ``ERROR:`` lines, exits non-zero, and
  leaves an existing valid ``manifest.json`` byte-for-byte untouched.
"""

from __future__ import annotations

import argparse

if __package__:
    from .contract_versions import require_current
else:
    from contract_versions import require_current
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import urlsplit, urlunsplit

SCHEMA_VERSION = "1.0"
STAGE_NAME = "01_sources"
MANIFEST_FILENAME = "manifest.json"
GENERATOR = "scripts/ingest.py"

LOCAL_EXTENSION_TYPES: dict[str, str] = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".md": "markdown",
    ".txt": "text",
    ".html": "html",
    ".htm": "html",
}
SUPPORTED_EXTENSIONS = tuple(sorted(LOCAL_EXTENSION_TYPES))
URL_SOURCE_TYPES = ("url", "research")
URL_TIMEOUT_SECONDS = 30
USER_AGENT = "ai-native-pptx-workflow/ingest (+https://github.com/Endercloud001/AI-Native-PPTX-Workflow)"

_ID_RE = re.compile(r"^S(\d+)$")
_SPLIT_ID_RE = re.compile(r"^S(\d+)_")
_YAML_PLAIN_RE = re.compile(r"^[A-Za-z0-9_./:@+\-]+$")
_WINDOWS_RESERVED_NAMES = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}
REQUIRED_ENTRY_FIELDS = (
    "id",
    "filename",
    "source_type",
    "original_ref",
    "sha256",
    "ingested_at",
    "char_count",
)


if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.project_lock import exclusive
from scripts.project_io import digest


class IngestError(Exception):
    """Actionable ingestion failure; the CLI prints the message to stderr."""


@dataclass
class SourcePayload:
    """A parsed, validated source ready to be written as ``S<NN>_<slug>.md``."""

    source_type: str
    original_ref: str
    title: str
    slug: str
    sha256: str
    body: str
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class IngestResult:
    """Outcome of one ingestion / registration call."""

    command: str
    output_dir: Path
    manifest_path: Path
    manifest: dict[str, Any]
    added: list[dict[str, Any]] = field(default_factory=list)
    updated: list[dict[str, Any]] = field(default_factory=list)
    restored: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    manifest_updated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "command": self.command,
            "output_dir": str(self.output_dir),
            "manifest_path": str(self.manifest_path),
            "manifest_updated": self.manifest_updated,
            "added": self.added,
            "updated": self.updated,
            "warnings": [
                {"code": "SOURCE_REVIEW_REQUIRED", "source_id": entry["id"],
                 "message": f"{entry['id']} 原文已更新，请复核引用、必留数字和限定条件。"}
                for entry in self.updated
            ],
            "restored": self.restored,
            "skipped": self.skipped,
            "ignored": self.ignored,
            "source_count": len(self.manifest.get("sources", [])),
            "sources": [
                {
                    "id": entry.get("id"),
                    "filename": entry.get("filename"),
                    "source_type": entry.get("source_type"),
                    "original_ref": entry.get("original_ref"),
                    "sha256": entry.get("sha256"),
                    "char_count": entry.get("char_count"),
                }
                for entry in self.manifest.get("sources", [])
            ],
        }


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _normalize_timestamp(value: str, label: str) -> str:
    text = str(value).strip()
    if not text:
        raise IngestError(f"{label}: timestamp must not be empty")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError as exc:
        raise IngestError(
            f"{label}: invalid ISO-8601 timestamp {text!r} ({exc}); expected e.g. 2026-02-14T09:30:00Z"
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    parsed = parsed.astimezone(timezone.utc).replace(microsecond=0)
    return parsed.isoformat().replace("+00:00", "Z")


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def sanitize_slug(raw: str, max_length: int = 64) -> str:
    """Turn arbitrary text into a deterministic, filesystem-safe slug."""
    text = unicodedata.normalize("NFKC", raw or "").strip().lower()
    text = re.sub(r"[\s_]+", "-", text)
    text = re.sub(r"[^\w-]+", "-", text, flags=re.UNICODE)
    text = re.sub(r"-{2,}", "-", text).strip("-")
    if len(text) > max_length:
        text = text[:max_length].strip("-")
    if not text:
        return "source"
    if text.lower() in _WINDOWS_RESERVED_NAMES:
        return f"source-{text}"
    return text


def canonicalize_url(url: str) -> str:
    """Validate an http(s) URL and return its canonical form (no fragment)."""
    raw = (url or "").strip()
    if not raw:
        raise IngestError("empty URL; provide an http:// or https:// URL")
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise IngestError(
            f"unsupported URL scheme in {raw!r}; only http:// and https:// URLs are supported"
        )
    try:
        hostname = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise IngestError(f"invalid URL {raw!r} ({exc})") from exc
    if not hostname:
        raise IngestError(f"invalid URL {raw!r}: missing host name")
    host = hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = host
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, parts.query, ""))


def _slug_from_url(canonical_url: str) -> str:
    try:
        parts = urlsplit(canonical_url)
    except ValueError:
        return "web-source"
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.strip("/")
    stem = ""
    if path:
        last = path.split("/")[-1]
        stem = last.rsplit(".", 1)[0] if "." in last else last
    combined = f"{host}-{stem}" if stem else host
    slug = sanitize_slug(combined)
    return slug or "web-source"


def _canonical_key(source_type: str, original_ref: str) -> str:
    ref = (original_ref or "").strip()
    if not ref:
        return ""
    if source_type in URL_SOURCE_TYPES or ref.lower().startswith(("http://", "https://")):
        try:
            return "url:" + canonicalize_url(ref)
        except IngestError:
            return "url:" + ref.lower()
    # Discovery resolves live files. Persisted paths are lexical identities:
    # do not dereference a legacy location or resolve a project path against CWD.
    return "path:" + os.path.normcase(os.path.normpath(ref))


def _decode_text(raw: bytes, ref: Any) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise IngestError(
                f"{ref}: file has a UTF-8 BOM but contains invalid UTF-8 bytes ({exc}); re-save it as UTF-8"
            ) from exc
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise IngestError(
                f"{ref}: file has a UTF-16 BOM but could not be decoded ({exc}); re-save it as UTF-8"
            ) from exc
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise IngestError(
            f"{ref}: file is not valid UTF-8 text ({exc}); re-save it as UTF-8 (optionally with BOM) and retry"
        ) from exc


def _collapse_blank_lines(text: str, max_blank: int = 1) -> str:
    return re.sub(r"\n{" + str(max_blank + 2) + r",}", "\n" * (max_blank + 1), text)


def _clean_markdown(text: str) -> str:
    text = normalize_newlines(text)
    lines = [line.rstrip() for line in text.split("\n")]
    text = "\n".join(lines)
    text = _collapse_blank_lines(text)
    return text.strip()


def _strip_frontmatter(text: str) -> str:
    """Drop an existing leading YAML frontmatter block, if present."""
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return text
    for index in range(1, len(lines)):
        if lines[index].strip() in ("---", "..."):
            return "\n".join(lines[index + 1 :]).lstrip("\n")
    return text


def _first_h1(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip()
    return ""


# ---------------------------------------------------------------------------
# Atomic file I/O
# ---------------------------------------------------------------------------


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Write ``content`` atomically via a temp file + ``os.replace``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# Frontmatter rendering
# ---------------------------------------------------------------------------


def _yaml_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    text = str(value)
    if text and _YAML_PLAIN_RE.match(text) and not text.startswith(("-", ":", "@")):
        return text
    return "'" + text.replace("'", "''") + "'"


def _frontmatter_meta(entry: dict[str, Any]) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "source_id": entry["id"],
        "source_type": entry["source_type"],
        "original_ref": entry["original_ref"],
        "title": entry.get("title", ""),
        "ingested_at": entry["ingested_at"],
    }
    for key in ("source_url", "accessed_at", "query", "page_count"):
        value = entry.get(key)
        if value not in (None, ""):
            meta[key] = value
    meta["sha256"] = entry["sha256"]
    meta["char_count"] = entry["char_count"]
    return meta


def render_markdown(meta: dict[str, Any], body: str) -> str:
    """Render canonical UTF-8 Markdown with YAML frontmatter."""
    stripped_body = body.strip()
    lines = ["---"]
    for key, value in meta.items():
        if value is None:
            continue
        lines.append(f"{key}: {_yaml_scalar(value)}")
    lines.append("---")
    parts = ["\n".join(lines)]
    title = str(meta.get("title") or "").strip()
    first_line = stripped_body.splitlines()[0].strip() if stripped_body else ""
    if title and not first_line.startswith("# "):
        parts.append(f"# {title}")
    if stripped_body:
        parts.append(stripped_body)
    return "\n\n".join(parts) + "\n"


# ---------------------------------------------------------------------------
# Source converters
# ---------------------------------------------------------------------------


def _read_source_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise IngestError(f"{path}: cannot read file ({exc})") from exc


def _convert_pdf(ref: str, raw: bytes) -> tuple[str, str]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise IngestError("pypdf is required for PDF ingestion; run pip install -r requirements.txt") from exc

    try:
        reader = PdfReader(io.BytesIO(raw), strict=False)
    except Exception as exc:
        raise IngestError(
            f"{ref}: corrupted or unreadable PDF ({type(exc).__name__}: {exc}); "
            "verify the file opens in a PDF reader or re-export it"
        ) from exc

    try:
        if reader.is_encrypted:
            try:
                if not reader.decrypt(""):
                    raise IngestError(
                        f"{ref}: PDF is encrypted/password-protected; decrypt it and retry"
                    )
            except IngestError:
                raise
            except Exception as exc:
                raise IngestError(
                    f"{ref}: PDF is encrypted/password-protected and could not be opened ({exc}); decrypt it and retry"
                ) from exc
        pages = list(reader.pages)
    except IngestError:
        raise
    except Exception as exc:
        raise IngestError(
            f"{ref}: corrupted or unreadable PDF ({type(exc).__name__}: {exc}); "
            "verify the file opens in a PDF reader or re-export it"
        ) from exc

    if not pages:
        raise IngestError(f"{ref}: PDF has no pages (corrupted or empty PDF); re-export it and retry")

    sections: list[str] = []
    for page_number, page in enumerate(pages, start=1):
        try:
            page_text = page.extract_text() or ""
        except Exception as exc:
            raise IngestError(
                f"{ref}: corrupted or unreadable PDF (failed to extract text from page {page_number}: "
                f"{type(exc).__name__}: {exc}); re-export it and retry"
            ) from exc
        page_text = _clean_markdown(page_text)
        if page_text:
            sections.append(f"## Page {page_number}\n\n{page_text}")
    if not sections:
        raise IngestError(
            f"{ref}: PDF has no extractable text (possibly a scanned/image-only PDF; OCR is not supported)"
        )
    return f"{len(pages)}", "\n\n".join(sections)


def _convert_docx(ref: str, raw: bytes) -> str:
    try:
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise IngestError(
            "python-docx is required for DOCX ingestion; run pip install -r requirements.txt"
        ) from exc

    try:
        document = Document(io.BytesIO(raw))
    except Exception as exc:
        raise IngestError(
            f"{ref}: corrupted or invalid DOCX ({type(exc).__name__}: {exc}); "
            "verify the file opens in Word or re-export it"
        ) from exc

    try:
        items = list(document.iter_inner_content())
    except AttributeError:  # pragma: no cover - older python-docx fallback
        items = [*document.paragraphs, *document.tables]
    except Exception as exc:
        raise IngestError(
            f"{ref}: corrupted or invalid DOCX (failed to read document body: "
            f"{type(exc).__name__}: {exc}); re-export it from Word and retry"
        ) from exc

    blocks: list[str] = []
    for item in items:
        if isinstance(item, Paragraph):
            text = item.text.strip()
            if not text:
                continue
            style_name = ""
            try:
                style_name = item.style.name if item.style is not None else ""
            except Exception:  # pragma: no cover - defensive against odd styles
                style_name = ""
            style_name = style_name or ""
            if style_name == "Title":
                blocks.append(f"# {text}")
            elif style_name.startswith("Heading"):
                match = re.search(r"(\d+)", style_name)
                level = min(max(int(match.group(1)) if match else 1, 1), 6)
                blocks.append(f"{'#' * level} {text}")
            elif "List" in style_name:
                blocks.append(f"- {text}")
            else:
                blocks.append(text)
        elif isinstance(item, Table):
            rows: list[str] = []
            column_count = 0
            try:
                for row in item.rows:
                    cells = [
                        re.sub(r"\s+", " ", cell.text).strip().replace("|", "\\|")
                        for cell in row.cells
                    ]
                    if not rows:
                        column_count = max(len(cells), 1)
                    rows.append("| " + " | ".join(cells) + " |")
            except Exception as exc:
                raise IngestError(
                    f"{ref}: corrupted or invalid DOCX (failed to read table: {type(exc).__name__}: {exc})"
                ) from exc
            if rows:
                separator = "| " + " | ".join(["---"] * max(column_count, 1)) + " |"
                blocks.append("\n".join([rows[0], separator, *rows[1:]]))

    body = "\n\n".join(blocks).strip()
    if not body:
        raise IngestError(f"{ref}: DOCX contains no extractable text (empty document)")
    return body


def _convert_markdown(ref: str, raw: bytes) -> str:
    text = _decode_text(raw, ref)
    body = normalize_newlines(text).strip()
    if not body:
        raise IngestError(f"{ref}: Markdown file contains no text (only whitespace)")
    return body


def _convert_text(ref: str, raw: bytes) -> str:
    text = _decode_text(raw, ref)
    body = _clean_markdown(text)
    if not body:
        raise IngestError(f"{ref}: text file contains no text (only whitespace)")
    return body


def _html_to_markdown(html_text: str, ref: str) -> tuple[str, str]:
    try:
        from bs4 import BeautifulSoup
        from markdownify import markdownify as md
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise IngestError(
            "beautifulsoup4 and markdownify are required for HTML ingestion; "
            "run pip install -r requirements.txt"
        ) from exc

    soup = BeautifulSoup(html_text, "html.parser")
    title = ""
    if soup.title is not None:
        title = soup.title.get_text(" ", strip=True)
    for tag in soup(["script", "style", "noscript", "template", "head"]):
        tag.decompose()
    root = soup.body if soup.body is not None else soup
    try:
        body = md(str(root), heading_style="ATX", bullets="-")
    except Exception as exc:
        raise IngestError(
            f"{ref}: failed to convert HTML to Markdown ({type(exc).__name__}: {exc})"
        ) from exc
    body = _clean_markdown(body)
    if not body:
        raise IngestError(f"{ref}: HTML document contains no extractable text")
    return title, body


def _convert_html(ref: str, raw: bytes) -> tuple[str, str]:
    html_text = _decode_text(raw, ref)
    title, body = _html_to_markdown(html_text, ref)
    return title, body


def _convert_local_file(path: Path, project: Path | None = None) -> SourcePayload:
    extension = path.suffix.lower()
    source_type = LOCAL_EXTENSION_TYPES.get(extension)
    if source_type is None:
        raise IngestError(
            f"{path}: unsupported file extension {path.suffix or '(none)'!r}; "
            f"supported extensions: {', '.join(SUPPORTED_EXTENSIONS)}"
        )
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path.absolute()
    ref = str(resolved)
    if project and resolved.is_relative_to(project):
        ref = resolved.relative_to(project).as_posix()
    raw = _read_source_bytes(resolved)
    if not raw:
        raise IngestError(f"{ref}: empty file (0 bytes); nothing to ingest")

    title = resolved.stem
    slug = sanitize_slug(resolved.stem)
    extra: dict[str, Any] = {}
    if source_type == "pdf":
        page_count, body = _convert_pdf(ref, raw)
        extra["page_count"] = int(page_count)
    elif source_type == "docx":
        body = _convert_docx(ref, raw)
    elif source_type == "markdown":
        body = _convert_markdown(ref, raw)
    elif source_type == "text":
        body = _convert_text(ref, raw)
    elif source_type == "html":
        page_title, body = _convert_html(ref, raw)
        if page_title:
            title = page_title
    else:  # pragma: no cover - guarded by LOCAL_EXTENSION_TYPES
        raise IngestError(f"{ref}: unsupported source type {source_type!r}")

    return SourcePayload(
        source_type=source_type,
        original_ref=ref,
        title=title,
        slug=slug,
        sha256=sha256_bytes(raw),
        body=body,
        extra=extra,
    )


def _looks_like_html(text: str) -> bool:
    head = text.lstrip()[:512].lower()
    return head.startswith("<!doctype html") or "<html" in head or "<body" in head or "<div" in head


def fetch_url_source(url: str) -> SourcePayload:
    """Fetch an http(s) URL and convert HTML/text content into Markdown."""
    try:
        import requests
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise IngestError("requests is required for URL ingestion; run pip install -r requirements.txt") from exc

    canonical = canonicalize_url(url)
    try:
        response = requests.get(
            canonical,
            timeout=URL_TIMEOUT_SECONDS,
            headers={"User-Agent": USER_AGENT},
        )
    except requests.RequestException as exc:
        raise IngestError(
            f"{url}: failed to fetch URL ({type(exc).__name__}: {exc}); check the URL and network access"
        ) from exc
    if response.status_code >= 400:
        reason = f" {response.reason}" if response.reason else ""
        raise IngestError(
            f"{url}: HTTP {response.status_code}{reason}; verify the URL is reachable without authentication"
        )
    raw = response.content or b""
    if not raw:
        raise IngestError(f"{url}: URL returned an empty response body")

    content_type = (response.headers.get("Content-Type") or "").lower()
    if raw.startswith(b"%PDF-") or "application/pdf" in content_type:
        page_count, body = _convert_pdf(canonical, raw)
        return SourcePayload(
            source_type="url",
            original_ref=canonical,
            title=_slug_from_url(canonical),
            slug=_slug_from_url(canonical),
            sha256=sha256_bytes(raw),
            body=body,
            extra={"page_count": int(page_count)},
        )
    if content_type.startswith(("image/", "audio/", "video/")):
        raise IngestError(
            f"{url}: unsupported URL content type {content_type!r}; only HTML, plain text and PDF URLs are supported"
        )
    declared_encoding = response.encoding
    if declared_encoding and declared_encoding.lower() not in ("iso-8859-1", "latin-1"):
        text = raw.decode(declared_encoding, errors="replace")
    else:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode(response.apparent_encoding or "utf-8", errors="replace")

    if "html" in content_type or "xml" in content_type or _looks_like_html(text):
        page_title, body = _html_to_markdown(text, canonical)
    else:
        body = _clean_markdown(text)
        if not body:
            raise IngestError(f"{url}: URL content contains no extractable text")
        page_title = ""

    return SourcePayload(
        source_type="url",
        original_ref=canonical,
        title=page_title or _slug_from_url(canonical),
        slug=_slug_from_url(canonical),
        sha256=sha256_bytes(raw),
        body=body,
        extra={},
    )


def prepare_research_note(
    note_path: str | os.PathLike[str],
    source_url: str,
    *,
    ingested_at: str,
    accessed_at: str | None = None,
    title: str | None = None,
    query: str | None = None,
) -> SourcePayload:
    """Validate a Harness-authored research note + source URL for drop-in."""
    canonical = canonicalize_url(source_url)
    path = Path(note_path).expanduser()
    if not path.exists():
        raise IngestError(
            f"{note_path}: research note not found; write the Markdown note first or check the path"
        )
    if not path.is_file():
        raise IngestError(f"{note_path}: research note path is not a regular file")
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path.absolute()
    raw = _read_source_bytes(resolved)
    if not raw:
        raise IngestError(f"{resolved}: research note is empty (0 bytes); add researched content and retry")
    text = _decode_text(raw, resolved)
    body = _strip_frontmatter(normalize_newlines(text)).strip()
    body = _collapse_blank_lines(body)
    if not body:
        raise IngestError(f"{resolved}: research note contains no text; add researched content and retry")

    resolved_title = (title or "").strip() or _first_h1(body) or resolved.stem
    if not resolved_title:
        resolved_title = _slug_from_url(canonical)
    accessed = _normalize_timestamp(accessed_at, "--accessed-at") if accessed_at else ingested_at
    slug = sanitize_slug(resolved.stem) or _slug_from_url(canonical)
    extra: dict[str, Any] = {"source_url": canonical, "accessed_at": accessed}
    if query and query.strip():
        extra["query"] = query.strip()
    return SourcePayload(
        source_type="research",
        original_ref=canonical,
        title=resolved_title,
        slug=slug,
        sha256=sha256_bytes(raw),
        body=body,
        extra=extra,
    )


# ---------------------------------------------------------------------------
# Manifest handling
# ---------------------------------------------------------------------------


def manifest_path_for(output_dir: str | os.PathLike[str]) -> Path:
    return Path(output_dir).expanduser().resolve() / MANIFEST_FILENAME


def _validate_manifest_structure(manifest: Any, ref: Any) -> None:
    if not isinstance(manifest, dict):
        raise IngestError(f"{ref}: manifest must be a JSON object")
    sources = manifest.get("sources")
    if not isinstance(sources, list):
        raise IngestError(f"{ref}: manifest is missing a 'sources' array")
    if manifest.get("deck_dir") is not None and not isinstance(manifest["deck_dir"], str):
        raise IngestError(f"{ref}: deck_dir must be a path or null")
    seen_ids: set[str] = set()
    for index, entry in enumerate(sources):
        if not isinstance(entry, dict):
            raise IngestError(f"{ref}: sources[{index}] must be a JSON object")
        for field_name in ("id", "filename", "source_type", "original_ref"):
            if not isinstance(entry.get(field_name), str) or not entry.get(field_name):
                raise IngestError(
                    f"{ref}: sources[{index}] is missing a non-empty string field {field_name!r}"
                )
        if not _ID_RE.match(entry["id"]):
            raise IngestError(
                f"{ref}: sources[{index}].id {entry['id']!r} must look like 'S01', 'S02', ..."
            )
        if entry["id"] in seen_ids:
            raise IngestError(f"{ref}: duplicate source id {entry['id']!r} in manifest")
        if not re.fullmatch(rf"{entry['id']}_[^/\\:]+\.md", entry["filename"]):
            raise IngestError(f"{ref}: sources[{index}].filename must be a local {entry['id']}_*.md")
        seen_ids.add(entry["id"])
        if not isinstance(entry.get("sha256"), str):
            raise IngestError(f"{ref}: sources[{index}] is missing a string field 'sha256'")
        if not isinstance(entry.get("ingested_at"), str):
            raise IngestError(f"{ref}: sources[{index}] is missing a string field 'ingested_at'")
        if not isinstance(entry.get("char_count"), int):
            raise IngestError(f"{ref}: sources[{index}] is missing an integer field 'char_count'")


def load_manifest(output_dir: str | os.PathLike[str]) -> dict[str, Any] | None:
    """Load and validate ``manifest.json``; return ``None`` when absent."""
    path = manifest_path_for(output_dir)
    if path.is_symlink():
        raise IngestError(f"{path}: refusing to import a linked manifest")
    if not path.exists():
        return None
    try:
        raw_text = path.read_bytes().decode("utf-8-sig")
    except OSError as exc:
        raise IngestError(f"{path}: cannot read existing manifest ({exc})") from exc
    except UnicodeDecodeError as exc:
        raise IngestError(
            f"{path}: existing manifest is not valid UTF-8 ({exc}); it was left untouched"
        ) from exc
    try:
        manifest = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise IngestError(
            f"{path}: existing manifest is not valid JSON ({exc}); fix or remove it before re-running — it was left untouched"
        ) from exc
    try:
        _validate_manifest_structure(manifest, path)
    except IngestError:
        raise
    return manifest


def _new_manifest(output_dir: Path, deck_dir: Path | None, now: str) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "stage": STAGE_NAME,
        "generator": GENERATOR,
        "output_dir": str(output_dir),
        "deck_dir": str(deck_dir) if deck_dir is not None else None,
        "created_at": now,
        "updated_at": now,
        "sources": [],
    }


def _next_source_number(manifest: dict[str, Any], output_dir: Path) -> int:
    highest = 0
    for entry in manifest.get("sources", []):
        match = _ID_RE.match(str(entry.get("id", "")))
        if match:
            highest = max(highest, int(match.group(1)))
    if output_dir.is_dir():
        try:
            children = list(output_dir.iterdir())
        except OSError:
            children = []
        for child in children:
            match = _SPLIT_ID_RE.match(child.name)
            if match:
                highest = max(highest, int(match.group(1)))
    return highest + 1


def _unique_filename(
    source_id: str, slug: str, claimed_filenames: set[str], output_dir: Path
) -> str:
    base = f"{source_id}_{slug}"
    candidate = f"{base}.md"
    counter = 2
    while candidate in claimed_filenames or (output_dir / candidate).exists():
        candidate = f"{base}-{counter}.md"
        counter += 1
    return candidate


def _build_entry(
    source_id: str, filename: str, payload: SourcePayload, ingested_at: str
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": source_id,
        "filename": filename,
        "source_type": payload.source_type,
        "original_ref": payload.original_ref,
        "title": payload.title,
        "sha256": payload.sha256,
        "ingested_at": ingested_at,
        "char_count": len(payload.body),
    }
    for key, value in payload.extra.items():
        if value is not None and key not in entry:
            entry[key] = value
    return entry


def _rebase_sources(
    manifest: dict[str, Any], project: Path, payloads: list[SourcePayload],
    writes: list[tuple[Path, str]],
) -> bool:
    """Rebase verified inputs. Keep the old root while any raw file is still absent."""
    old_root = Path(manifest.get("deck_dir") or ".")
    if not old_root.is_absolute():
        return True
    complete = True
    local = {Path(p.original_ref): p for p in payloads if p.source_type not in URL_SOURCE_TYPES}
    for entry in manifest["sources"]:
        if entry["source_type"] in URL_SOURCE_TYPES:
            continue
        old = Path(entry["original_ref"])
        if not old.is_relative_to(old_root / "00_raw"):
            continue
        payload = local.get(old.relative_to(old_root))
        if payload is None:
            complete = False
            continue
        if payload.sha256 != entry["sha256"]:
            if old_root != project:
                raise IngestError(
                    f"{entry['id']} {payload.original_ref}: sha256 mismatch after relocation. "
                    "Re-ingest the original version at this location before applying revisions."
                )
            entry["original_ref"] = payload.original_ref  # Same file, revised in place.
            continue
        entry["original_ref"] = payload.original_ref
        target = project / STAGE_NAME / entry["filename"]
        if target.is_symlink():
            raise IngestError(f"{target}: refusing to rebase a linked Markdown file")
        if not target.is_file():
            continue  # Normal missing-output restoration handles this source.
        text = _decode_text(_read_source_bytes(target), target)
        header = re.match(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|$)", text, re.S)
        field = re.search(r"(?m)^original_ref:[^\r\n]*", header[1]) if header else None
        if not field:
            raise IngestError(f"{target}: expected original_ref in the Markdown header")
        start = header.start(1)
        replacement = "original_ref: " + _yaml_scalar(payload.original_ref)
        writes.append((target, text[:start + field.start()] + replacement + text[start + field.end():]))
    return complete


def _project_metadata(project: Path, entries: list[dict[str, Any]]) -> dict[str, str]:
    if not any(
        e["source_type"] not in URL_SOURCE_TYPES and not Path(e["original_ref"]).is_absolute()
        for e in entries
    ):
        return {}
    metadata = {"deck_dir": ".", "output_dir": STAGE_NAME}
    # Stage 1 often precedes the outline. Never derive a slug from a folder name.
    for name in ("02_outline.json", "03_spec.json"):
        path = project / name
        if path.is_file():
            try:
                slug = json.loads(path.read_text(encoding="utf-8-sig")).get("project_slug")
            except (OSError, ValueError) as exc:
                raise IngestError(f"{path}: cannot read project_slug ({exc})") from exc
            if slug:
                metadata["project_slug"] = slug
                break
    return metadata


# ---------------------------------------------------------------------------
# Input discovery
# ---------------------------------------------------------------------------


def _check_raw_path(path: Path, raw_root: Path | None) -> None:
    if raw_root is None or not Path(os.path.abspath(path)).is_relative_to(raw_root):
        return
    try:
        if not path.resolve().is_relative_to(raw_root):
            raise IngestError(f"{path}: redirected input outside project 00_raw")
    except (OSError, RuntimeError) as exc:
        raise IngestError(f"{path}: cannot resolve project 00_raw input ({exc})") from exc


def _input_tree(directory: Path, raw_root: Path | None):
    if raw_root is None or not directory.is_relative_to(raw_root):
        yield from directory.rglob("*")
        return
    # Check directory links before traversal, including Windows junctions.
    for folder, folders, files in os.walk(directory):
        for name in folders:
            _check_raw_path(Path(folder) / name, raw_root)
        for name in files:
            child = Path(folder) / name
            _check_raw_path(child, raw_root)
            yield child


def _discover_local_paths(
    inputs: Sequence[str | os.PathLike[str]],
    output_dir: Path,
    errors: list[str],
    ignored: list[str],
    raw_root: Path | None = None,
) -> list[Path]:
    candidates: list[Path] = []
    seen: set[str] = set()
    supported_desc = ", ".join(SUPPORTED_EXTENSIONS)

    for raw_input in inputs:
        raw_text = str(raw_input)
        path = Path(raw_text).expanduser()
        _check_raw_path(path, raw_root)
        try:
            exists = path.exists()
        except OSError as exc:
            errors.append(f"{raw_text}: cannot access path ({exc})")
            continue
        if not exists:
            errors.append(
                f"{raw_text}: path does not exist (check the path or pass a file/directory that exists)"
            )
            continue
        if path.is_dir():
            try:
                directory = path.resolve()
            except OSError:
                directory = path.absolute()
            if directory == output_dir:
                errors.append(
                    f"{raw_text}: input directory is the output 01_sources directory; "
                    "pass source files or a different directory"
                )
                continue
            try:
                children = sorted(
                    _input_tree(directory, raw_root),
                    key=lambda item: str(item.relative_to(directory)).replace("\\", "/").lower(),
                )
            except OSError as exc:
                errors.append(f"{raw_text}: cannot scan directory ({exc})")
                continue
            found_in_dir = 0
            for child in children:
                try:
                    if not child.is_file():
                        continue
                    resolved_child = child.resolve()
                except OSError:
                    continue
                if child.name.startswith(".") or child.name.startswith("~$"):
                    continue
                try:
                    resolved_child.relative_to(output_dir)
                    continue
                except ValueError:
                    pass
                extension = resolved_child.suffix.lower()
                if extension not in LOCAL_EXTENSION_TYPES:
                    ignored.append(f"ignored unsupported file: {resolved_child}")
                    continue
                key = os.path.normcase(str(resolved_child))
                if key in seen:
                    continue
                seen.add(key)
                candidates.append(resolved_child)
                found_in_dir += 1
            if found_in_dir == 0:
                errors.append(
                    f"{raw_text}: directory contains no supported source files "
                    f"(supported extensions: {supported_desc})"
                )
        elif path.is_file():
            try:
                resolved = path.resolve()
            except OSError:
                resolved = path.absolute()
            try:
                resolved.relative_to(output_dir)
                errors.append(
                    f"{raw_text}: file is inside the output 01_sources directory; "
                    "pass an original source file instead of a generated S<NN>_*.md file"
                )
                continue
            except ValueError:
                pass
            extension = resolved.suffix.lower()
            if extension not in LOCAL_EXTENSION_TYPES:
                errors.append(
                    f"{raw_text}: unsupported file extension {resolved.suffix or '(none)'!r}; "
                    f"supported extensions: {supported_desc}"
                )
                continue
            key = os.path.normcase(str(resolved))
            if key in seen:
                continue
            seen.add(key)
            candidates.append(resolved)
        else:
            errors.append(f"{raw_text}: path is neither a regular file nor a directory")
    return candidates


# ---------------------------------------------------------------------------
# Core ingestion engine
# ---------------------------------------------------------------------------


def _resolve_targets(
    out_dir: str | os.PathLike[str] | None,
    deck_dir: str | os.PathLike[str] | None,
) -> tuple[Path, Path | None]:
    if out_dir is not None and deck_dir is not None:
        raise IngestError("specify either --out <01_sources_dir> or --deck <deck_dir>, not both")
    if out_dir is None and deck_dir is None:
        raise IngestError(
            "no output directory specified: pass --out <01_sources_dir> or --deck <deck_dir>"
        )
    if deck_dir is not None:
        deck = Path(deck_dir).expanduser().resolve()
        if deck.exists() and not deck.is_dir():
            raise IngestError(f"{deck_dir}: --deck path exists but is not a directory")
        out = deck / STAGE_NAME
    else:
        requested = Path(out_dir).expanduser()  # type: ignore[arg-type]
        # Resolve the owner first, before a redirected stage could change it.
        out = requested.parent.resolve() / requested.name
        deck = out.parent if os.path.normcase(out.name) == STAGE_NAME else None
    try:
        resolved = out.resolve()
    except (OSError, RuntimeError) as exc:
        raise IngestError(f"{out}: cannot resolve output directory ({exc})") from exc
    if deck is not None and resolved != out:
        raise IngestError(f"{out}: refusing a redirected {STAGE_NAME} directory")
    if resolved.exists() and not resolved.is_dir():
        raise IngestError(f"{out}: output path exists but is not a directory")
    return resolved, deck


def ingest_sources(
    inputs: Sequence[str | os.PathLike[str]] = (),
    *,
    out_dir: str | os.PathLike[str] | None = None,
    deck_dir: str | os.PathLike[str] | None = None,
    urls: Sequence[str] = (),
    research_note: str | os.PathLike[str] | None = None,
    research_url: str | None = None,
    title: str | None = None,
    accessed_at: str | None = None,
    query: str | None = None,
    now: str | None = None,
    command: str = "ingest",
) -> IngestResult:
    """Ingest local files/dirs, URLs and optionally one research note drop-in."""
    output_dir, deck = _resolve_targets(out_dir, deck_dir)
    try:
        require_current(deck)
    except (OSError, ValueError) as exc:
        raise IngestError(str(exc)) from exc
    now_iso = _normalize_timestamp(now, "now") if now else utc_now_iso()

    if not inputs and not urls and research_note is None:
        raise IngestError(
            "no input sources provided: pass file/directory paths, --url <url>, or --research-note <path>"
        )

    existing_manifest = load_manifest(output_dir)
    expected = digest(existing_manifest)
    # A standalone --out directory need not have a project. Keep its external
    # input contract unless it points at a deck's 01_sources alongside 00_raw.
    project = deck if deck and (deck_dir is not None or (deck / "00_raw").is_dir()) else None

    errors: list[str] = []
    ignored: list[str] = []
    payloads: list[SourcePayload] = []

    def collect(factory) -> None:
        try:
            payloads.append(factory())
        except IngestError as exc:
            errors.append(str(exc))
        except Exception as exc:  # pragma: no cover - defensive boundary
            errors.append(f"unexpected error while ingesting source: {type(exc).__name__}: {exc}")

    if inputs:
        local_paths = _discover_local_paths(
            inputs, output_dir, errors, ignored, project / "00_raw" if project else None,
        )
        for local_path in local_paths:
            collect(lambda p=local_path: _convert_local_file(p, project))

    for url in urls:
        collect(lambda u=url: fetch_url_source(u))

    if research_note is not None:
        if not research_url:
            errors.append(
                "--research-note requires --source-url <url> (or use the register-research "
                "subcommand with --note and --url)"
            )
        else:
            collect(
                lambda: prepare_research_note(
                    research_note,
                    research_url,
                    ingested_at=now_iso,
                    accessed_at=accessed_at,
                    title=title,
                    query=query,
                )
            )
    elif research_url:
        errors.append("--source-url requires --research-note <path>")

    if errors:
        raise IngestError("\n".join(errors))

    manifest = existing_manifest if existing_manifest is not None else _new_manifest(
        output_dir, deck, now_iso
    )
    entries: list[dict[str, Any]] = manifest.setdefault("sources", [])
    writes: list[tuple[Path, str]] = []
    all_rebased = True
    if project and existing_manifest:
        all_rebased = _rebase_sources(manifest, project, payloads, writes)

    # Index the current batch's *final* digests. Two registered sources may
    # converge or exchange bytes, and neither can surrender its existing ID.
    incoming = {}
    for payload in payloads:
        incoming.setdefault(_canonical_key(payload.source_type, payload.original_ref), payload.sha256)
    by_sha: dict[str, dict[str, Any]] = {}
    by_key: dict[str, dict[str, Any]] = {}
    for entry in entries:
        key = _canonical_key(entry["source_type"], entry["original_ref"])
        by_key.setdefault(key, entry)
        by_sha.setdefault(incoming.get(key, entry["sha256"]), entry)

    claimed_filenames: set[str] = {str(entry.get("filename", "")) for entry in entries}
    if output_dir.is_dir():
        try:
            claimed_filenames.update(child.name for child in output_dir.iterdir())
        except OSError:
            pass

    next_number = _next_source_number(manifest, output_dir)
    batch_added_keys: set[str] = set()
    added: list[dict[str, Any]] = []
    updated: list[dict[str, Any]] = []
    restored: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for payload in payloads:
        key = _canonical_key(payload.source_type, payload.original_ref)
        match_key = by_key.get(key)
        if match_key is None and payload.sha256 in by_sha:
            entry = by_sha[payload.sha256]
            skipped.append(
                {
                    "id": entry["id"],
                    "filename": entry["filename"],
                    "original_ref": payload.original_ref,
                    "reason": f"identical content already ingested as {entry['filename']}; no new SNN assigned",
                }
            )
            continue
        if match_key is not None and match_key["sha256"] == payload.sha256:
            entry = match_key
            target = output_dir / entry["filename"]
            if target.is_file():
                skipped.append(
                    {
                        "id": entry["id"],
                        "filename": entry["filename"],
                        "original_ref": payload.original_ref,
                        "reason": "unchanged (sha256 and original_ref match)",
                    }
                )
                continue
            manifest_meta = _frontmatter_meta(entry)
            writes.append((target, render_markdown(manifest_meta, payload.body)))
            restored.append(
                {
                    "id": entry["id"],
                    "filename": entry["filename"],
                    "original_ref": payload.original_ref,
                    "reason": "output markdown file was missing and has been restored",
                }
            )
            continue

        if key in batch_added_keys:
            existing_for_key = by_key.get(key)
            skipped.append(
                {
                    "id": existing_for_key["id"] if existing_for_key else None,
                    "filename": existing_for_key["filename"] if existing_for_key else None,
                    "original_ref": payload.original_ref,
                    "reason": "duplicate original_ref within the same run; first occurrence kept",
                }
            )
            continue

        if match_key is not None:
            entry = match_key
            old_id = entry["id"]
            old_filename = entry["filename"]
            entry.clear()
            entry.update(_build_entry(old_id, old_filename, payload, now_iso))
            content = render_markdown(_frontmatter_meta(entry), payload.body)
            writes.append((output_dir / old_filename, content))
            updated.append(dict(entry))
            continue

        source_id = f"S{next_number:02d}"
        next_number += 1
        filename = _unique_filename(source_id, payload.slug, claimed_filenames, output_dir)
        claimed_filenames.add(filename)
        entry = _build_entry(source_id, filename, payload, now_iso)
        entries.append(entry)
        by_sha[payload.sha256] = entry
        by_key[key] = entry
        batch_added_keys.add(key)
        content = render_markdown(_frontmatter_meta(entry), payload.body)
        writes.append((output_dir / filename, content))
        added.append(dict(entry))

    project_metadata = _project_metadata(project, entries) if project and all_rebased else {}
    changed = bool(
        writes or manifest_updated_needed(existing_manifest)
        or any(manifest.get(k) != v for k, v in project_metadata.items())
    )
    if changed:
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise IngestError(f"{output_dir}: cannot create output directory ({exc})") from exc
        lock = deck / ".tmp/ingest.lock" if deck else output_dir / ".ingest.lock"
        try:
            with exclusive(lock, operation="ingest"):
                require_current(deck)
                if digest(load_manifest(output_dir)) != expected:
                    raise IngestError("Source manifest changed during ingestion. Reload and retry.")
                for path, content in writes:
                    try:
                        atomic_write_text(path, content)
                    except OSError as exc:
                        raise IngestError(f"{path}: failed to write markdown output ({exc})") from exc

                manifest["schema_version"] = SCHEMA_VERSION
                manifest["stage"] = STAGE_NAME
                manifest["generator"] = GENERATOR
                manifest.update(project_metadata)
                manifest.setdefault("created_at", now_iso)
                manifest["updated_at"] = now_iso
                manifest["sources"] = entries
                _validate_manifest_structure(manifest, output_dir / MANIFEST_FILENAME)
                try:
                    atomic_write_text(
                        output_dir / MANIFEST_FILENAME,
                        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                    )
                except OSError as exc:
                    raise IngestError(
                        f"{output_dir / MANIFEST_FILENAME}: failed to write manifest ({exc})"
                    ) from exc

        except (ValueError, OSError) as exc:
            raise IngestError(str(exc)) from exc

    return IngestResult(
        command=command,
        output_dir=output_dir,
        manifest_path=output_dir / MANIFEST_FILENAME,
        manifest=manifest,
        added=added,
        updated=updated,
        restored=restored,
        skipped=skipped,
        ignored=ignored,
        manifest_updated=changed,
    )


def manifest_updated_needed(manifest: dict[str, Any] | None) -> bool:
    return manifest is None


def register_research(
    note: str | os.PathLike[str],
    source_url: str,
    *,
    out_dir: str | os.PathLike[str] | None = None,
    deck_dir: str | os.PathLike[str] | None = None,
    title: str | None = None,
    accessed_at: str | None = None,
    query: str | None = None,
    now: str | None = None,
) -> IngestResult:
    """Register a Harness-authored research note + source URL as the next ``SNN``."""
    if not source_url or not str(source_url).strip():
        raise IngestError(
            "register-research requires a source URL: pass --url <https://...> for the researched source"
        )
    return ingest_sources(
        research_note=note,
        research_url=source_url,
        out_dir=out_dir,
        deck_dir=deck_dir,
        title=title,
        accessed_at=accessed_at,
        query=query,
        now=now,
        command="register-research",
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _reconfigure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # pragma: no cover - best effort
                pass


def _add_target_arguments(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--out",
        metavar="DIR",
        help="Target 01_sources directory (created if missing).",
    )
    group.add_argument(
        "--deck",
        metavar="DECK_DIR",
        help="Deck directory; targets <deck_dir>/01_sources/.",
    )


def build_parser(mode: str = "ingest") -> argparse.ArgumentParser:
    if mode == "research":
        parser = argparse.ArgumentParser(
            prog="ingest.py register-research",
            description=(
                "Register a Harness-authored Markdown research note together with its source URL "
                "as the next numbered S<NN> source in 01_sources/ and manifest.json."
            ),
        )
        parser.add_argument(
            "--note",
            "--research-note",
            dest="note",
            required=True,
            metavar="PATH",
            help="Path to the Markdown research note written by the Harness.",
        )
        parser.add_argument(
            "--url",
            "--source-url",
            dest="source_url",
            required=True,
            metavar="URL",
            help="Canonical http(s) source URL backing the research note.",
        )
        _add_target_arguments(parser)
        parser.add_argument("--title", help="Optional title (defaults to first H1 heading or note filename).")
        parser.add_argument(
            "--accessed-at",
            dest="accessed_at",
            metavar="ISO8601",
            help="Access timestamp of the source (defaults to ingestion time, UTC).",
        )
        parser.add_argument("--query", help="Optional research query/topic recorded in metadata.")
        return parser

    parser = argparse.ArgumentParser(
        prog="ingest.py",
        description=(
            "Deterministic Stage 1 ingestion: convert PDF/DOCX/MD/TXT/HTML files, URLs and "
            "research notes into numbered UTF-8 Markdown sources (S01_<slug>.md, ...) plus "
            "01_sources/manifest.json."
        ),
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        help=(
            "Local source files and/or directories (.pdf, .docx, .md, .txt, .html, .htm). "
            "Directories are scanned recursively in deterministic sorted order."
        ),
    )
    _add_target_arguments(parser)
    parser.add_argument(
        "--url",
        action="append",
        default=[],
        metavar="URL",
        help="Fetch an http(s) URL and convert it to Markdown (repeatable).",
    )
    parser.add_argument(
        "--research-note",
        dest="research_note",
        metavar="PATH",
        help="Register a Harness-authored research note (pair with --source-url).",
    )
    parser.add_argument(
        "--source-url",
        "--research-url",
        dest="research_url",
        metavar="URL",
        help="Source URL paired with --research-note.",
    )
    parser.add_argument("--title", help="Optional title for a --research-note registration.")
    parser.add_argument(
        "--accessed-at",
        dest="accessed_at",
        metavar="ISO8601",
        help="Access timestamp for --research-note (defaults to ingestion time, UTC).",
    )
    parser.add_argument("--query", help="Optional research query/topic for --research-note metadata.")
    return parser


def main(argv: list[str] | None = None) -> int:
    _reconfigure_stdio()
    raw_args = list(sys.argv[1:] if argv is None else argv)
    mode = "ingest"
    if raw_args and raw_args[0] in ("register-research", "--register-research"):
        mode = "research"
        raw_args = raw_args[1:]

    parser = build_parser(mode)
    args = parser.parse_args(raw_args)
    if not args.out and not args.deck:
        parser.error("one of --out <01_sources_dir> or --deck <deck_dir> is required")

    if mode == "research":
        try:
            result = register_research(
                args.note,
                args.source_url,
                out_dir=args.out,
                deck_dir=args.deck,
                title=args.title,
                accessed_at=args.accessed_at,
                query=args.query,
            )
        except IngestError as exc:
            _print_errors(exc)
            return 1
    else:
        if not args.inputs and not args.url and not args.research_note:
            parser.error(
                "no input sources provided: pass file/directory paths, --url <url>, or --research-note <path>"
            )
        try:
            result = ingest_sources(
                args.inputs,
                out_dir=args.out,
                deck_dir=args.deck,
                urls=args.url,
                research_note=args.research_note,
                research_url=args.research_url,
                title=args.title,
                accessed_at=args.accessed_at,
                query=args.query,
            )
        except IngestError as exc:
            _print_errors(exc)
            return 1

    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    return 0


def _print_errors(exc: IngestError) -> None:
    lines = [line for line in str(exc).splitlines() if line.strip()] or ["unknown ingestion error"]
    for line in lines:
        print(f"ERROR: {line}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
