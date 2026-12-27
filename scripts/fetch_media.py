"""Deterministic media fetcher/normalizer for the dual-track visual workflow.

Track A (``image_slot.acquisition_mode == "ai_generate"``) is handled by
``generate_assets.py``.  Track B (real photos) is handled here:

* remote ``http(s)`` photos (``--url`` or ``--from-spec`` with
  ``acquisition_mode == "web_photo"`` + ``source_url``), or
* local files (``--local`` defaults to ``local_asset``).

Every image is validated/normalized with Pillow into a standard PNG or JPEG,
stored content-addressed under ``<deck>/04_slides/assets/media_<hash12>.<ext>``
(``hash12`` = SHA-256 of the URL for remote media, of the file bytes for local
media), recorded in ``04_slides/assets/media_manifest.json`` and, with
``--update-spec``, wired into ``03_spec.json`` as
``image_slot.resolved_asset_path``.  ``resolved_asset_path`` follows the same
convention as ``generate_assets.py``: a POSIX path relative to the deck root
(``04_slides/assets/media_<hash12>.png``); the SVG-relative form
(``assets/media_<hash12>.png``) is reported as ``svg_href``.

Exit codes: 0 success, 1 partial failure (``--from-spec``), 2 usage/fatal error.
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
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import requests
from PIL import Image, ImageOps

from scripts import validate

SCHEMA_VERSION = "1.0"
SPEC_FILENAME = "03_spec.json"
SLIDES_DIRNAME = "04_slides"
ASSETS_DIRNAME = "assets"
MANIFEST_FILENAME = "media_manifest.json"
USER_AGENT = (
    "AI-Native-PPTX-Workflow/2.0 "
    "(+https://github.com/Endercloud001/AI-Native-PPTX-Workflow)"
)
DEFAULT_TIMEOUT = 30.0
DEFAULT_MIN_WIDTH = 640
MAX_DOWNLOAD_BYTES = 15 * 1024 * 1024
CHUNK_SIZE = 64 * 1024
ALLOWED_SCHEMES = {"http", "https"}
EXTENSIONS = ("png", "jpg")
ACQUISITION_MODES = ("local_asset", "web_photo", "ai_generate")
ASPECT_CHOICES = {"16:9": 16 / 9, "4:3": 4 / 3, "1:1": 1.0, "3:4": 3 / 4}

WATERMARK_RISK_DOMAINS = (
    "mmbiz.qpic.cn",
    "qpic.cn",
    "shutterstock.com",
    "gettyimages.com",
    "istockphoto.com",
    "alamy.com",
    "dreamstime.com",
    "123rf.com",
    "vcg.com",
    "nipic.com",
    "588ku.com",
    "zhimg.com",
    "sinaimg.cn",
    "baidu.com",
)


class FetchMediaError(Exception):
    """Fatal, user-facing media acquisition error."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def watermark_warning(url: str) -> str:
    """Return a non-empty warning when ``url`` is on a watermark-risk domain."""
    try:
        host = (urlparse(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    for domain in WATERMARK_RISK_DOMAINS:
        if host == domain or host.endswith("." + domain):
            return (
                f"High watermark/copyright risk domain '{domain}': verify the image "
                "is clean and licensed, or replace it with a Wikimedia Commons / "
                "own-photo source"
            )
    return ""


def _atomic_write_bytes(path: Path, data: bytes) -> None:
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


def _write_json_atomic(path: Path, payload: Any) -> None:
    data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    _atomic_write_bytes(path, data)


def _check_url(url: Any) -> str:
    if not isinstance(url, str) or not url.strip():
        raise FetchMediaError("URL is empty: only http:// and https:// URLs are allowed")
    candidate = url.strip()
    try:
        parsed = urlparse(candidate)
        host = parsed.hostname
    except ValueError as exc:
        raise FetchMediaError(f"Invalid URL: {exc}") from exc
    if parsed.scheme.lower() not in ALLOWED_SCHEMES or not host:
        raise FetchMediaError(
            f"Unsupported URL {candidate[:80]!r}: only http:// and https:// URLs are allowed"
        )
    return candidate


def _limit_message() -> str:
    return f"exceeds the {MAX_DOWNLOAD_BYTES // (1024 * 1024)} MB size limit"


def _download(url: str, timeout: float) -> tuple[bytes, str]:
    headers = {"User-Agent": USER_AGENT, "Accept": "image/*,*/*;q=0.5"}
    try:
        response = requests.get(url, headers=headers, timeout=timeout, stream=True)
    except requests.Timeout as exc:
        raise FetchMediaError(f"Request timed out after {timeout:g}s: {url}") from exc
    except requests.RequestException as exc:
        raise FetchMediaError(f"Request failed for {url}: {type(exc).__name__}") from exc
    try:
        status = getattr(response, "status_code", 200)
        if not 200 <= int(status) < 300:
            raise FetchMediaError(f"HTTP {status} while fetching {url}")
        length = (getattr(response, "headers", None) or {}).get("Content-Length")
        try:
            declared = int(length) if length is not None else None
        except (TypeError, ValueError):
            declared = None
        if declared is not None and declared > MAX_DOWNLOAD_BYTES:
            raise FetchMediaError(f"Response {_limit_message()} (Content-Length {declared})")
        buffer = bytearray()
        try:
            for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
                if not chunk:
                    continue
                buffer.extend(chunk)
                if len(buffer) > MAX_DOWNLOAD_BYTES:
                    raise FetchMediaError(f"Response {_limit_message()}; download aborted")
        except requests.Timeout as exc:
            raise FetchMediaError(f"Request timed out after {timeout:g}s: {url}") from exc
        except requests.RequestException as exc:
            raise FetchMediaError(f"Download failed for {url}: {type(exc).__name__}") from exc
        final_url = getattr(response, "url", "") or url
        return bytes(buffer), str(final_url)
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            close()


def _normalize_image(data: bytes) -> tuple[bytes, str, str, int, int]:
    """Validate ``data`` and return ``(bytes, ext, format, width, height)``."""
    try:
        with Image.open(io.BytesIO(data)) as probe:
            probe.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            source_format = image.format
            mode = image.mode
            orientation = image.getexif().get(0x0112, 1) if source_format == "JPEG" else 1
            if source_format == "JPEG" and mode in ("RGB", "L") and orientation in (None, 1):
                return data, "jpg", "JPEG", image.width, image.height
            if source_format == "PNG" and mode in ("RGB", "RGBA"):
                return data, "png", "PNG", image.width, image.height
            working = ImageOps.exif_transpose(image) if source_format == "JPEG" else image
            if source_format == "JPEG":
                converted = working.convert("RGB")
                out = io.BytesIO()
                converted.save(out, format="JPEG", quality=95)
                return out.getvalue(), "jpg", "JPEG", converted.width, converted.height
            has_alpha = mode in ("RGBA", "LA", "PA") or (
                mode == "P" and "transparency" in image.info
            )
            converted = working.convert("RGBA" if has_alpha else "RGB")
            out = io.BytesIO()
            converted.save(out, format="PNG")
            return out.getvalue(), "png", "PNG", converted.width, converted.height
    except FetchMediaError:
        raise
    except Exception as exc:
        raise FetchMediaError("Payload is not a valid image Pillow can decode") from exc


def _inspect_cached(path: Path) -> tuple[str, int, int] | None:
    try:
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            return str(image.format), image.width, image.height
    except Exception:
        return None


def _find_cached(assets_dir: Path, hash12: str) -> Path | None:
    for ext in EXTENSIONS:
        candidate = assets_dir / f"media_{hash12}.{ext}"
        if candidate.is_file() and _inspect_cached(candidate) is not None:
            return candidate
    return None


def _check_width(width: int, min_width: int) -> None:
    if width < min_width:
        raise FetchMediaError(
            f"Image width {width}px is below the minimum width {min_width}px"
        )


def _timeout_value(timeout: Any) -> float:
    try:
        value = float(timeout)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT
    return value if value > 0 else DEFAULT_TIMEOUT


# ---------------------------------------------------------------------------
# Spec / manifest
# ---------------------------------------------------------------------------


def _read_spec(spec_path: Path) -> dict[str, Any]:
    if not spec_path.is_file():
        raise FetchMediaError(f"Deck spec not found: {spec_path}")
    try:
        data = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise FetchMediaError(f"Cannot read deck spec {spec_path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("slides"), list):
        raise FetchMediaError(f"Deck spec has no slides array: {spec_path}")
    return data


def _slide_entry(spec: dict[str, Any], number: int) -> dict[str, Any] | None:
    for index, slide in enumerate(spec["slides"]):
        if not isinstance(slide, dict):
            continue
        declared = slide.get("slide_number")
        if (declared if isinstance(declared, int) else index + 1) == number:
            return slide
    return None


def _write_spec_atomic(spec_path: Path, spec: dict[str, Any]) -> None:
    serialized = json.dumps(spec, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{spec_path.name}.", suffix=".tmp", dir=str(spec_path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(serialized)
            stream.flush()
            os.fsync(stream.fileno())
        issues = validate.validate_spec(Path(tmp_name))
        if issues:
            details = "; ".join(f"{i.path} [{i.code}] {i.message}" for i in issues)
            raise FetchMediaError(f"Updated deck spec failed validation: {details}")
        os.replace(tmp_name, spec_path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _nearest_aspect(width: int, height: int) -> str:
    ratio = width / height if height else 16 / 9
    return min(ASPECT_CHOICES, key=lambda name: abs(ASPECT_CHOICES[name] - ratio))


def _apply_to_spec(spec: dict[str, Any], items: list[dict[str, Any]], mode: str | None = None) -> bool:
    changed = False
    for item in items:
        slide = _slide_entry(spec, item["slide_number"])
        if slide is None:
            raise FetchMediaError(f"Slide {item['slide_number']} not found in {SPEC_FILENAME}")
        slot = slide.get("image_slot")
        if not isinstance(slot, dict):
            slot = {
                "prompt": f"Photo for slide {item['slide_number']}",
                "aspect_ratio": _nearest_aspect(item["width"], item["height"]),
                "fallback_mode": "vector_only",
            }
            slide["image_slot"] = slot
            changed = True
        previous_path = slot.get("resolved_asset_path")
        if (item["source_type"] == "local" and previous_path != item["relative_path"]
                and (previous_path or slot.get("acquisition_mode") == "web_photo")):
            # Attribution and watermark review belong to the replaced image.
            for key in ("source_url", "credit", "watermark_checked"):
                slot.pop(key, None)
        updates: dict[str, Any] = {
            "resolved_asset_path": item["relative_path"],
            "acquisition_mode": mode or ("local_asset" if item["source_type"] == "local" else "web_photo"),
        }
        if item["source_type"] == "web_photo":
            updates["source_url"] = item["source"]
        if item.get("credit"):
            updates["credit"] = item["credit"]
        for key, value in updates.items():
            if slot.get(key) != value:
                slot[key] = value
                changed = True
    return changed


def _load_manifest(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    media = data.get("media") if isinstance(data, dict) else None
    return [m for m in media if isinstance(m, dict)] if isinstance(media, list) else []


MANIFEST_FIELDS = (
    "slide_number", "source", "source_type", "relative_path", "sha256",
    "width", "height", "format", "credit", "watermark_warning", "cache_hit",
)


def _write_manifest(path: Path, items: list[dict[str, Any]]) -> None:
    replaced = {item["slide_number"] for item in items}
    merged = [m for m in _load_manifest(path) if m.get("slide_number") not in replaced]
    merged.extend({key: item.get(key) for key in MANIFEST_FIELDS} for item in items)
    merged.sort(key=lambda m: m.get("slide_number") if isinstance(m.get("slide_number"), int) else 0)
    _write_json_atomic(path, {"schema_version": SCHEMA_VERSION, "media": merged})


# ---------------------------------------------------------------------------
# Acquisition
# ---------------------------------------------------------------------------


def _store(
    *, deck: Path, assets_dir: Path, slide_number: int, key: str, source: str,
    source_type: str, data_loader, credit: str | None, warning: str, min_width: int,
) -> dict[str, Any]:
    hash12 = key[:12]
    cached = _find_cached(assets_dir, hash12)
    cache_hit = cached is not None
    if cached is not None:
        fmt, width, height = _inspect_cached(cached)  # type: ignore[misc]
        _check_width(width, min_width)
        path = cached
    else:
        data, final_url = data_loader()
        normalized, ext, fmt, width, height = _normalize_image(data)
        _check_width(width, min_width)
        path = assets_dir / f"media_{hash12}.{ext}"
        _atomic_write_bytes(path, normalized)
        warning = warning or (watermark_warning(final_url) if final_url else "")
    relative = path.relative_to(deck).as_posix()
    return {
        "slide_number": slide_number,
        "source": source,
        "source_type": source_type,
        "relative_path": relative,
        "svg_href": path.relative_to(deck / SLIDES_DIRNAME).as_posix(),
        "sha256": key,
        "width": width,
        "height": height,
        "format": fmt,
        "credit": credit,
        "watermark_warning": warning,
        "cache_hit": cache_hit,
    }


def _fetch_remote(deck, assets_dir, slide_number, url, credit, timeout, min_width):
    url = _check_url(url)
    key = hashlib.sha256(url.encode("utf-8")).hexdigest()
    return _store(
        deck=deck, assets_dir=assets_dir, slide_number=slide_number, key=key, source=url,
        source_type="web_photo", data_loader=lambda: _download(url, timeout),
        credit=credit, warning=watermark_warning(url), min_width=min_width,
    )


def _fetch_local(deck, assets_dir, slide_number, local, credit, min_width):
    path, data = _local_bytes(local)
    key = hashlib.sha256(data).hexdigest()
    return _store(
        deck=deck, assets_dir=assets_dir, slide_number=slide_number, key=key,
        source=path.resolve().as_posix(), source_type="local",
        data_loader=lambda: (data, ""), credit=credit, warning="", min_width=min_width,
    )


def _local_bytes(local):
    path = Path(local).expanduser()
    if not path.is_file():
        raise FetchMediaError(f"Local file not found: {path}")
    size = path.stat().st_size
    if size > MAX_DOWNLOAD_BYTES:
        raise FetchMediaError(f"Local file {_limit_message()}: {path}")
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise FetchMediaError(f"Cannot read local file {path}: {exc}") from exc
    return path, data


def _acquire_slot(deck, number, slot, url, local, credit, timeout, min_width):
    from scripts.media_slots import _local

    if url is not None:
        raw, final_url = _download(url, timeout)
        source, source_type = url, "web_photo"
        warning = watermark_warning(url) or watermark_warning(final_url)
        key = hashlib.sha256(url.encode("utf8")).hexdigest()
    else:
        path, raw = _local_bytes(local)
        source = path.resolve()
        if source.is_relative_to(deck):
            source = source.relative_to(deck)
        source, source_type, warning = source.as_posix(), "local", ""
        key = hashlib.sha256(raw).hexdigest()
    data, ext, fmt, width, height = _normalize_image(raw)
    _check_width(width, min_width)
    final = hashlib.sha256(data).hexdigest()
    relative = f"04_slides/assets/media_{final}.{ext}"
    target = _local(deck, relative)
    if not target.exists() or target.read_bytes() != data:
        _atomic_write_bytes(target, data)
    return dict(slide_number=number, slot_id=slot["slot_id"], source=source,
                source_type=source_type, relative_path=relative, svg_href=relative.split("/", 1)[1],
                cache_key=key, raw_sha256=hashlib.sha256(raw).hexdigest(), final_sha256=final,
                format=fmt, width=width, height=height, credit=credit, watermark_warning=warning,
                cache_hit=False)


def _fetch_slots(deck, spec, report, *, slide, url, local, from_spec,
                 credit, timeout, min_width, update_spec, role, mode):
    from scripts import media_slots

    if update_spec and role != "coordinator":
        raise FetchMediaError("Only --role coordinator can use --update-spec on a 1.2 project")
    if mode and mode != ("local_asset" if local is not None else "web_photo"):
        raise FetchMediaError("Mode does not match the 1.2 media source")
    path = deck / SPEC_FILENAME
    issues = validate.validate_spec(path, check_media=False)
    if issues:
        raise FetchMediaError(" | ".join(i.message for i in issues))
    media_slots.check_resolved_inputs(deck, spec)
    requests_by_slot = []
    if from_spec:
        for page in spec["slides"]:
            if slide is not None and page["slide_number"] != slide:
                continue
            for slot in media_slots.slots_for(page):
                if slot.get("acquisition_mode") == "web_photo" and slot.get("source_url"):
                    requests_by_slot.append((page["slide_number"], slot, slot["source_url"],
                                             None, credit if credit is not None else slot.get("credit")))
    else:
        page = _slide_entry(spec, slide)
        choices = media_slots.slots_for(page) if page else []
        if len(choices) != 1:
            raise FetchMediaError(f"slide {slide}: expected one identifiable image slot")
        requests_by_slot.append((slide, choices[0], url, local, credit))
    if any(slot.get("crop") for _, slot, *_ in requests_by_slot):
        raise FetchMediaError("A crop requires an explicit local crop import")
    items = [_acquire_slot(deck, n, slot, uri, file, attr, timeout, min_width)
             for n, slot, uri, file, attr in requests_by_slot]
    if items:
        previous = {(r["slide_number"], r["slot_id"]): r for r in media_slots.records(deck, "media")}
        for item in items:
            old = previous.get((item["slide_number"], item["slot_id"]))
            if old and item["credit"] is None and all(
                    old.get(key) == item[key] for key in ("source", "raw_sha256", "final_sha256")):
                item["credit"] = old.get("credit")
        media_slots.save_records(deck, "media", items)
        if update_spec:
            for item in items:
                report["spec_updated"] |= media_slots.set_resolved(deck, spec, item)
            if report["spec_updated"]:
                _write_spec_atomic(path, spec)
    report["media"] = items
    return report


def fetch_media(
    deck_dir: str | Path,
    *,
    slide: int | None = None,
    url: str | None = None,
    local: str | Path | None = None,
    from_spec: bool = False,
    mode: str | None = None,
    credit: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    min_width: int = DEFAULT_MIN_WIDTH,
    update_spec: bool = False,
    role: str | None = None,
) -> dict[str, Any]:
    """Acquire, normalize and register media; raise ``FetchMediaError`` on fatal errors."""
    deck = Path(deck_dir).expanduser().resolve()
    try:
        require_current(deck)
    except (OSError, ValueError) as exc:
        raise FetchMediaError(str(exc)) from exc
    if not deck.is_dir():
        raise FetchMediaError(f"Deck directory not found: {deck}")
    modes = [bool(url is not None), bool(local is not None), bool(from_spec)]
    if sum(modes) != 1:
        raise FetchMediaError("Choose exactly one of --url, --local or --from-spec")
    if not from_spec and slide is None:
        raise FetchMediaError("--slide is required with --url/--local")
    if mode is not None and mode not in ACQUISITION_MODES:
        raise FetchMediaError(f"Invalid acquisition mode: {mode}")
    timeout_value = _timeout_value(timeout)
    assets_dir = deck / SLIDES_DIRNAME / ASSETS_DIRNAME
    spec_path = deck / SPEC_FILENAME
    from scripts.contract_versions import DEVELOPMENT, project_version
    if project_version(deck) == DEVELOPMENT and not spec_path.is_file():
        raise FetchMediaError("A 1.2 project needs 03_spec.json before acquiring media")
    spec = _read_spec(spec_path) if (from_spec or update_spec or spec_path.is_file()) else None

    report: dict[str, Any] = {
        "ok": True,
        "status": "ok",
        "mode": "from_spec" if from_spec else ("url" if url is not None else "local"),
        "deck": str(deck),
        "spec_path": str(spec_path),
        "manifest_path": str(assets_dir / MANIFEST_FILENAME),
        "update_spec": bool(update_spec),
        "spec_updated": False,
        "media": [],
        "skipped": [],
        "errors": [],
    }
    items: list[dict[str, Any]] = []

    if spec and spec.get("schema_version") == "1.2":
        try:
            return _fetch_slots(deck, spec, report, slide=slide, url=url, local=local, from_spec=from_spec,
                                credit=credit, timeout=timeout_value, min_width=min_width,
                                update_spec=update_spec, role=role, mode=mode)
        except ValueError as exc:
            raise FetchMediaError(str(exc)) from exc

    if from_spec:
        assert spec is not None
        for index, entry in enumerate(spec["slides"]):
            if not isinstance(entry, dict):
                continue
            number = entry.get("slide_number")
            number = number if isinstance(number, int) else index + 1
            if slide is not None and number != slide:
                continue
            slot = entry.get("image_slot")
            if not isinstance(slot, dict) or slot.get("acquisition_mode") != "web_photo":
                continue
            source_url = slot.get("source_url")
            if not isinstance(source_url, str) or not source_url.strip():
                report["skipped"].append({"slide_number": number, "reason": "missing_source_url"})
                continue
            slot_credit = credit if credit is not None else slot.get("credit")
            try:
                items.append(_fetch_remote(deck, assets_dir, number, source_url, slot_credit,
                                           timeout_value, min_width))
            except FetchMediaError as exc:
                report["errors"].append({"slide_number": number, "error": str(exc)})
    else:
        assert slide is not None
        if spec is not None and _slide_entry(spec, slide) is None:
            raise FetchMediaError(f"Slide {slide} not found in {SPEC_FILENAME}")
        if url is not None:
            items.append(_fetch_remote(deck, assets_dir, slide, url, credit, timeout_value,
                                       min_width))
        else:
            items.append(_fetch_local(deck, assets_dir, slide, local, credit, min_width))

    if items:
        _write_manifest(assets_dir / MANIFEST_FILENAME, items)
        if update_spec:
            assert spec is not None
            if _apply_to_spec(spec, items, mode):
                _write_spec_atomic(spec_path, spec)
                report["spec_updated"] = True
    report["media"] = items
    if report["errors"]:
        report["ok"] = False
        report["status"] = "partial_failure" if items else "error"
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Fetch, validate and normalize real-photo media for a deck."
    )
    parser.add_argument("deck_dir", help="Deck directory containing 03_spec.json / 04_slides")
    parser.add_argument("--slide", type=int, help="Target slide number (1-based)")
    parser.add_argument("--role", help="1.2 spec writes require an explicit coordinator role")
    source = parser.add_argument_group("source (choose one)")
    source.add_argument("--url", help="http(s) image URL (requires --slide)")
    source.add_argument("--local", help="Local image path (requires --slide)")
    source.add_argument("--from-spec", action="store_true",
                        help="Fetch every image_slot with acquisition_mode=web_photo and source_url")
    parser.add_argument("--credit", help="Attribution / license credit string")
    parser.add_argument("--mode", choices=ACQUISITION_MODES,
                        help="Override acquisition_mode written by --update-spec "
                             "(default: local_asset for --local, web_photo for downloads)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                        help="HTTP timeout in seconds (default 30)")
    parser.add_argument("--min-width", type=int, default=DEFAULT_MIN_WIDTH,
                        help="Minimum accepted image width in px (default 640)")
    parser.add_argument("--update-spec", action="store_true",
                        help="Atomically write resolved_asset_path back into 03_spec.json")
    parser.add_argument("--json", action="store_true", help="Emit a JSON report")
    return parser


def _format_human_report(report: dict[str, Any]) -> str:
    lines = [f"Media status: {report['status']}  (manifest: {report['manifest_path']})"]
    for item in report["media"]:
        flag = "cached" if item["cache_hit"] else "saved"
        lines.append(
            f"  slide {item['slide_number']}: {flag} {item['relative_path']} "
            f"{item['width']}x{item['height']} {item['format']}"
        )
        if item["watermark_warning"]:
            lines.append(f"    WARNING: {item['watermark_warning']}")
    for skipped in report["skipped"]:
        lines.append(f"  slide {skipped['slide_number']}: skipped ({skipped['reason']})")
    for error in report["errors"]:
        lines.append(f"  slide {error['slide_number']}: ERROR {error['error']}")
    if report["spec_updated"]:
        lines.append(f"Spec updated: {report['spec_path']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except (OSError, ValueError):
                pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.from_spec and (args.url or args.local):
        parser.error("--from-spec cannot be combined with --url/--local")
    if not args.from_spec and sum(bool(v) for v in (args.url, args.local)) != 1:
        parser.error("choose exactly one of --url, --local or --from-spec")
    if not args.from_spec and args.slide is None:
        parser.error("--slide is required with --url/--local")
    try:
        report = fetch_media(
            args.deck_dir, slide=args.slide, url=args.url, local=args.local,
            from_spec=args.from_spec, mode=args.mode, credit=args.credit, timeout=args.timeout,
            min_width=args.min_width, update_spec=args.update_spec, role=args.role,
        )
    except (FetchMediaError, OSError) as exc:
        message = str(exc)
        if args.json:
            print(json.dumps({"ok": False, "status": "error", "error": message,
                              "errors": [message]}, ensure_ascii=False, indent=2))
        print(f"ERROR: {message}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(_format_human_report(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
