#!/usr/bin/env python3
"""Ingest local documents (MD/TXT/PDF/DOCX/PPTX/HTML), URLs, and local media into 01_sources/."""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Sequence
from urllib.parse import urlparse

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.project_io import atomic, write_text

LOCAL_DOC_TYPES: dict[str, str] = {
    ".md": "markdown",
    ".markdown": "markdown",
    ".txt": "text",
    ".pdf": "pdf",
    ".docx": "docx",
    ".pptx": "pptx",
    ".html": "html",
    ".htm": "html",
}
VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mov", ".wmv", ".webm", ".mkv"})
IMAGE_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"})
USER_AGENT = "AI-Native-PPTX-Workflow/7.2"


class IngestError(RuntimeError):
    """Raised when an input source cannot be ingested."""


@dataclass
class SourcePayload:
    source_type: str
    original_ref: str
    title: str
    slug: str
    sha256: str
    body: str
    kind: str = "document"
    extra: dict[str, Any] = field(default_factory=dict)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sanitize_slug(name: str) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", name.strip(), flags=re.UNICODE).strip("_-")
    return (cleaned[:48] or "source").lower()


def _decode_text(raw: bytes, ref: Any) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _clean_md(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _convert_pdf(ref: str, raw: bytes) -> tuple[int, str]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(raw), strict=False)
    if reader.is_encrypted:
        try:
            if not reader.decrypt(""):
                raise IngestError(f"{ref}: PDF is password-protected")
        except IngestError:
            raise
        except Exception as exc:
            raise IngestError(f"{ref}: encrypted PDF ({exc})") from exc
    pages = list(reader.pages)
    if not pages:
        raise IngestError(f"{ref}: PDF has no pages")
    sections: list[str] = []
    for idx, page in enumerate(pages, 1):
        txt = _clean_md(page.extract_text() or "")
        if txt:
            sections.append(f"## Page {idx}\n\n{txt}")
    if not sections:
        raise IngestError(f"{ref}: PDF has no extractable text")
    return len(pages), "\n\n".join(sections)


def _convert_docx(ref: str, raw: bytes) -> str:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(io.BytesIO(raw))
    items = list(doc.iter_inner_content()) if hasattr(doc, "iter_inner_content") else [*doc.paragraphs, *doc.tables]
    blocks: list[str] = []
    for item in items:
        if isinstance(item, Paragraph):
            text = item.text.strip()
            if not text:
                continue
            style = getattr(getattr(item, "style", None), "name", "") or ""
            if style == "Title":
                blocks.append(f"# {text}")
            elif style.startswith("Heading"):
                m = re.search(r"(\d+)", style)
                level = min(max(int(m.group(1)) if m else 1, 1), 6)
                blocks.append(f"{'#' * level} {text}")
            elif "List" in style:
                blocks.append(f"- {text}")
            else:
                blocks.append(text)
        elif isinstance(item, Table):
            rows: list[str] = []
            col_count = 0
            for row in item.rows:
                cells = [re.sub(r"\s+", " ", c.text).strip().replace("|", "\\|") for c in row.cells]
                col_count = max(col_count, len(cells))
                rows.append("| " + " | ".join(cells) + " |")
            if rows:
                sep = "| " + " | ".join(["---"] * max(col_count, 1)) + " |"
                blocks.append("\n".join([rows[0], sep, *rows[1:]]))
    body = _clean_md("\n\n".join(blocks))
    if not body:
        raise IngestError(f"{ref}: DOCX contains no extractable text")
    return body


def _convert_pptx(ref: str, raw: bytes) -> tuple[int, str]:
    from pptx import Presentation

    prs = Presentation(io.BytesIO(raw))
    sections: list[str] = []
    for idx, slide in enumerate(prs.slides, 1):
        lines: list[str] = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                txt = shape.text_frame.text.strip()
                if txt:
                    lines.append(txt)
            if getattr(shape, "has_table", False):
                tbl_rows = []
                for row in shape.table.rows:
                    cells = [re.sub(r"\s+", " ", c.text).strip().replace("|", "\\|") for c in row.cells]
                    tbl_rows.append("| " + " | ".join(cells) + " |")
                if tbl_rows:
                    sep = "| " + " | ".join(["---"] * len(shape.table.columns)) + " |"
                    lines.append("\n".join([tbl_rows[0], sep, *tbl_rows[1:]]))
        if slide.has_notes_slide:
            note = slide.notes_slide.notes_text_frame.text.strip()
            if note:
                lines.append(f"> Notes: {note}")
        if lines:
            sections.append(f"## Slide {idx}\n\n" + "\n\n".join(lines))
    body = _clean_md("\n\n".join(sections)) or "(Visual-only presentation; no text shapes extracted)"
    return len(prs.slides), body


def _convert_html(ref: str, raw: bytes) -> tuple[str, str]:
    from bs4 import BeautifulSoup
    from markdownify import markdownify as md

    soup = BeautifulSoup(_decode_text(raw, ref), "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    for tag in soup(["script", "style", "noscript", "template", "head"]):
        tag.decompose()
    root = soup.body if soup.body is not None else soup
    body = _clean_md(md(str(root), heading_style="ATX", bullets="-"))
    if not body:
        raise IngestError(f"{ref}: HTML contains no extractable text")
    return title, body


def _fetch_url(url: str) -> SourcePayload:
    import requests

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise IngestError(f"Invalid URL: {url}")
    resp = requests.get(url, timeout=20, headers={"User-Agent": USER_AGENT})
    if resp.status_code >= 400:
        raise IngestError(f"{url}: HTTP {resp.status_code}")
    raw = resp.content or b""
    if not raw:
        raise IngestError(f"{url}: empty response")
    ctype = (resp.headers.get("Content-Type") or "").lower()
    slug = _sanitize_slug(f"{parsed.netloc}_{Path(parsed.path).stem}")
    if raw.startswith(b"%PDF-") or "application/pdf" in ctype:
        pages, body = _convert_pdf(url, raw)
        return SourcePayload("url", url, slug, slug, _sha256_bytes(raw), body, extra={"page_count": pages})
    if ctype.startswith(("image/", "audio/", "video/")):
        raise IngestError(f"{url}: unsupported media URL type {ctype!r}")
    if "html" in ctype or "<html" in _decode_text(raw[:512], url).lower():
        title, body = _convert_html(url, raw)
    else:
        title, body = slug, _clean_md(_decode_text(raw, url))
    return SourcePayload("url", url, title or slug, slug, _sha256_bytes(raw), body)


def _ingest_local_file(path: Path, deck_dir: Path | None) -> SourcePayload | None:
    ext = path.suffix.lower()
    resolved = path.resolve()
    ref = resolved.relative_to(deck_dir.resolve()).as_posix() if deck_dir and resolved.is_relative_to(deck_dir.resolve()) else str(resolved)
    raw = resolved.read_bytes()
    digest = _sha256_bytes(raw)
    slug = _sanitize_slug(resolved.stem)

    if ext in VIDEO_EXTENSIONS:
        from scripts.media import probe_video, extract_poster

        meta = probe_video(resolved)
        poster_rel = None
        if deck_dir is not None:
            poster_path = deck_dir / "01_sources" / "posters" / f"{slug}_{digest[:8]}.png"
            if extract_poster(resolved, poster_path, duration_sec=meta.get("duration_sec")):
                poster_rel = poster_path.relative_to(deck_dir).as_posix()
        extra = {**meta, "poster": poster_rel, "size_bytes": len(raw)}
        summary_lines = [
            f"# Local Video: {resolved.name}",
            f"- Source: `{ref}`",
            f"- Size: {len(raw)} bytes",
            f"- Resolution: {meta.get('width')}x{meta.get('height')} (aspect {meta.get('aspect_ratio')})",
            f"- Duration: {meta.get('duration_sec')} s",
            f"- Codecs: video={meta.get('video_codec')}, audio={meta.get('audio_codec')}",
        ]
        if poster_rel:
            summary_lines.append(f"- Poster: `{poster_rel}`")
        if meta.get("compatibility_warnings"):
            summary_lines.append("- Warnings: " + "; ".join(meta["compatibility_warnings"]))
        return SourcePayload("video", ref, resolved.stem, slug, digest, "\n".join(summary_lines), kind="video", extra=extra)

    if ext in IMAGE_EXTENSIONS:
        from PIL import Image

        with Image.open(io.BytesIO(raw)) as img:
            w, h = img.size
            fmt = img.format or ext.lstrip(".").upper()
        extra = {"width": w, "height": h, "format": fmt, "size_bytes": len(raw)}
        body = f"# Local Image: {resolved.name}\n- Source: `{ref}`\n- Dimensions: {w}x{h} ({fmt})"
        return SourcePayload("image", ref, resolved.stem, slug, digest, body, kind="image", extra=extra)

    stype = LOCAL_DOC_TYPES.get(ext)
    if stype is None:
        return None
    if not raw:
        raise IngestError(f"{ref}: empty file")
    title = resolved.stem
    extra: dict[str, Any] = {}
    if stype == "pdf":
        pages, body = _convert_pdf(ref, raw)
        extra["page_count"] = pages
    elif stype == "docx":
        body = _convert_docx(ref, raw)
    elif stype == "pptx":
        slide_count, body = _convert_pptx(ref, raw)
        extra["slide_count"] = slide_count
    elif stype == "html":
        html_title, body = _convert_html(ref, raw)
        if html_title:
            title = html_title
    else:
        body = _clean_md(_decode_text(raw, ref))
        if not body:
            raise IngestError(f"{ref}: file contains no text")
    return SourcePayload(stype, ref, title, slug, digest, body, kind="document", extra=extra)


def _discover_paths(inputs: Sequence[str | Path]) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()
    for raw in inputs:
        p = Path(raw).expanduser().resolve()
        if not p.exists():
            raise IngestError(f"Input path does not exist: {raw}")
        if p.is_file():
            if p not in seen:
                seen.add(p)
                found.append(p)
        elif p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file() and not child.name.startswith("~$") and child.resolve() not in seen:
                    seen.add(child.resolve())
                    found.append(child.resolve())
    return found


def _render_md_doc(source_id: str, payload: SourcePayload, ingested_at: str) -> str:
    header = [
        "---",
        f"id: {source_id}",
        f"kind: {payload.kind}",
        f"source_type: {payload.source_type}",
        f"original_ref: {json.dumps(payload.original_ref, ensure_ascii=False)}",
        f"title: {json.dumps(payload.title, ensure_ascii=False)}",
        f"sha256: {payload.sha256}",
        f"ingested_at: {ingested_at}",
        "---",
        "",
    ]
    return "\n".join(header) + payload.body + "\n"


def ingest_sources(
    inputs: Sequence[str | Path] = (),
    *,
    urls: Sequence[str] = (),
    deck_dir: str | Path,
) -> dict[str, Any]:
    """Ingest local files/directories and URLs into ``<deck_dir>/01_sources/``."""
    deck = Path(deck_dir).expanduser().resolve()
    out_dir = deck / "01_sources"
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = out_dir / "manifest.json"
    now = _utc_now()
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    else:
        manifest = {
            "schema_version": "2.0",
            "created_at": now,
            "updated_at": now,
            "sources": [],
        }

    existing_by_key = {(s["original_ref"], s["sha256"]): s for s in manifest.get("sources", [])}
    next_idx = max(
        (int(m.group(1)) for s in manifest.get("sources", []) if (m := re.match(r"S(\d+)", str(s.get("id", ""))))),
        default=0,
    ) + 1

    payloads: list[SourcePayload] = []
    ignored: list[str] = []
    for path in _discover_paths(inputs):
        payload = _ingest_local_file(path, deck)
        if payload is None:
            ignored.append(str(path))
        else:
            payloads.append(payload)
    for url in urls:
        payloads.append(_fetch_url(url))

    added: list[dict[str, Any]] = []
    for payload in payloads:
        key = (payload.original_ref, payload.sha256)
        if key in existing_by_key:
            added.append(existing_by_key[key])
            continue
        sid = f"S{next_idx:02d}"
        next_idx += 1
        filename = f"{sid}_{payload.slug}.md"
        write_text(out_dir / filename, _render_md_doc(sid, payload, now))
        entry: dict[str, Any] = {
            "id": sid,
            "kind": payload.kind,
            "filename": filename,
            "source_type": payload.source_type,
            "original_ref": payload.original_ref,
            "title": payload.title,
            "sha256": payload.sha256,
            "ingested_at": now,
            "char_count": len(payload.body),
            **payload.extra,
        }
        manifest["sources"].append(entry)
        existing_by_key[key] = entry
        added.append(entry)

    manifest["updated_at"] = now
    atomic(manifest_path, manifest)

    facts_path = out_dir / "facts.md"
    if not facts_path.exists():
        lines = [
            "# Key Facts & Anchors",
            "",
            "Record key numbers, units, quotes, and media references from ingested sources below.",
            "",
        ]
        for s in manifest["sources"]:
            lines.append(f"- `{s['id']}` ({s['kind']}/{s['source_type']}): {s['title']} — `{s['original_ref']}`")
        write_text(facts_path, "\n".join(lines) + "\n")

    return {
        "ok": True,
        "output_dir": str(out_dir),
        "manifest_path": str(manifest_path),
        "sources": manifest["sources"],
        "ignored": ignored,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="*", help="Local files or directories (e.g. decks/<slug>/00_raw)")
    parser.add_argument("--deck", required=True, type=Path, help="Target deck directory")
    parser.add_argument("--url", action="append", default=[], help="HTTP(S) URL to ingest")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)
    try:
        report = ingest_sources(args.inputs, urls=args.url, deck_dir=args.deck)
    except Exception as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Ingested {len(report['sources'])} source(s) -> {report['manifest_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
