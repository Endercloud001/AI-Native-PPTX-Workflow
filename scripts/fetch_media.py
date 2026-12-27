"""Deterministic media fetcher/normalizer for the dual-track visual workflow.

Track A (``image_slot.acquisition_mode == "ai_generate"``) is handled by
``generate_assets.py``.  Track B (real photos) is handled here:

* remote ``http(s)`` photos (``--url`` or ``--from-spec`` with
  ``acquisition_mode == "web_photo"`` + ``source_url``), or
* local files (``--local`` defaults to ``local_asset``).

1.2 and 1.3 projects identify each image by original slide and slot. They use the
final content digest for the filename and keep the original bytes' digest
and optional local crop in the manifest. Only the coordinator can update
the spec and existing SVG references.

In 1.1 every image is validated/normalized with Pillow into a standard PNG or JPEG,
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


def _normalize_image(data: bytes, crop: list[int] | None = None) -> tuple[bytes, str, str, int, int]:
    """Validate ``data`` and return ``(bytes, ext, format, width, height)``."""
    try:
        with Image.open(io.BytesIO(data)) as probe:
            probe.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            source_format = image.format
            mode = image.mode
            orientation = image.getexif().get(0x0112, 1) if source_format == "JPEG" else 1
            if crop is not None:
                working = ImageOps.exif_transpose(image)
                if len(crop) != 4 or any(type(x) is not int for x in crop):
                    raise FetchMediaError("--crop requires four pixel coordinates")
                left, top, right, bottom = crop
                if not (0 <= left < right <= working.width and 0 <= top < bottom <= working.height):
                    raise FetchMediaError(f"Invalid --crop {crop} for {working.width}x{working.height} image")
                working = working.crop((left, top, right, bottom))
            elif source_format == "JPEG" and mode in ("RGB", "L") and orientation in (None, 1):
                return data, "jpg", "JPEG", image.width, image.height
            elif source_format == "PNG" and mode in ("RGB", "RGBA"):
                return data, "png", "PNG", image.width, image.height
            else:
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


def _acquire_slot(deck, number, slot, url, local, credit, timeout, min_width, crop=None, previous=None):
    from scripts.media_slots import _local, local_cache_key

    if url is not None:
        url = _check_url(url)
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
    raw_sha256 = hashlib.sha256(raw).hexdigest()
    if (source_type == "local" and crop is None and slot.get("acquisition_mode") == "local_asset"
            and slot.get("raw_sha256", raw_sha256) == raw_sha256):
        # A second import of the same sheet still means the selected rectangle.
        crop = slot.get("crop")
    data, ext, fmt, width, height = _normalize_image(raw, crop)
    if source_type == "local":
        key = local_cache_key(raw_sha256, crop)
    _check_width(width, min_width)
    final = hashlib.sha256(data).hexdigest()
    relative = f"04_slides/assets/media_{final}.{ext}"
    if (previous and slot.get("resolved_asset_path") and previous.get("relative_path") == slot["resolved_asset_path"]
            and previous.get("source") == source and previous.get("cache_key") == key
            and previous.get("final_sha256") == final and previous.get("raw_sha256") == raw_sha256):
        # Projects migrated from 1.1 can still have filenames based on URL rather than content.
        relative = previous["relative_path"]
    target = _local(deck, relative)
    if not target.exists() or target.read_bytes() != data:
        _atomic_write_bytes(target, data)
    row = dict(slide_number=number, slot_id=slot["slot_id"], source=source,
               source_type=source_type, relative_path=relative, svg_href=relative.split("/", 1)[1],
               cache_key=key, raw_sha256=raw_sha256, final_sha256=final,
               format=fmt, width=width, height=height, credit=credit, watermark_warning=warning,
               cache_hit=False)
    if crop is not None:
        row["crop"] = list(crop)
    return row


def _slot_requests(spec, *, slide, slot_id, url, local, from_spec, credit):
    from scripts.media_slots import slots_for

    if slot_id is not None and slide is None:
        raise FetchMediaError("--slot-id requires --slide")
    pages = spec["slides"] if slide is None else [p for p in spec["slides"] if p["slide_number"] == slide]
    if not pages:
        raise FetchMediaError(f"slide {slide} not found in {SPEC_FILENAME}")
    for page in pages:
        number = page["slide_number"]
        choices = slots_for(page)
        if slot_id is not None:
            choices = [s for s in choices if s["slot_id"] == slot_id]
            if not choices:
                raise FetchMediaError(f"slide {number} slot {slot_id}: unknown slot")
        if from_spec:
            choices = [s for s in choices if s.get("acquisition_mode") == "web_photo" and s.get("source_url")]
            if slot_id is not None and not choices:
                raise FetchMediaError(f"slide {number} slot {slot_id}: expected web_photo with source_url")
        if not from_spec and not choices:
            raise FetchMediaError(f"slide {number}: no image slot declared")
        if slide is not None and len(choices) > 1:
            names = ", ".join(s["slot_id"] for s in choices)
            raise FetchMediaError(f"slide {number}: specify --slot-id from {names}")
        for slot in choices:
            if from_spec:
                yield number, slot, slot["source_url"], None, credit if credit is not None else slot.get("credit")
            else:
                yield number, slot, url, local, credit


def _slot_cache(deck, previous, n, slot, uri, credit, min_width):
    """The same URL may have different approved revisions on different slides."""
    if not uri:
        return None
    from scripts.media_slots import _local

    uri = _check_url(uri)
    key = hashlib.sha256(uri.encode("utf-8")).hexdigest()
    old = previous.get((n, slot["slot_id"]))
    if not old or old.get("source") != uri:
        choices = [r for r in previous.values() if r.get("source") == uri]
        if len({(r.get("raw_sha256"), r.get("final_sha256")) for r in choices}) != 1:
            return None
        old = choices[0]
    if old.get("source_type") != "web_photo" or old.get("cache_key") != key:
        raise FetchMediaError("Invalid cache identity")
    path = _local(deck, old["relative_path"])
    if (not path.is_relative_to(deck / "04_slides/assets") or not path.is_file()
            or hashlib.sha256(path.read_bytes()).hexdigest() != old.get("final_sha256")):
        raise FetchMediaError("Changed or missing cached image")
    info = _inspect_cached(path)
    if info != (old.get("format"), old.get("width"), old.get("height")):
        raise FetchMediaError("Cached dimensions or format changed")
    _check_width(info[1], min_width)
    return dict(old, slide_number=n, slot_id=slot["slot_id"], credit=credit,
                svg_href=path.relative_to(deck / "04_slides").as_posix(), cache_hit=True)


def _fetch_slots(deck, spec, report, *, slide, slot_id, url, local, crop, from_spec, refresh,
                 credit, timeout, min_width, update_spec, role, mode, target_box, review_exception):
    from scripts import media_slots
    from scripts.media_review import check_options, placement_reviews

    if update_spec and role != "coordinator":
        raise FetchMediaError("Only --role coordinator can use --update-spec on a multi-slot project")
    if mode and mode != ("local_asset" if local is not None else "web_photo"):
        raise FetchMediaError("Mode does not match the multi-slot media source")
    if crop is not None and local is None:
        raise FetchMediaError("--crop requires --local")
    if refresh and (local is not None or slide is None):
        raise FetchMediaError("--refresh requires --slide and a web source")
    path = deck / SPEC_FILENAME
    issues = validate.validate_spec(path, check_media=False)
    if issues:
        raise FetchMediaError(" | ".join(i.message for i in issues))
    media_slots.check_resolved_inputs(deck, spec)
    requests_by_slot = list(_slot_requests(spec, slide=slide, slot_id=slot_id, url=url,
                                           local=local, from_spec=from_spec, credit=credit))
    if refresh and len(requests_by_slot) != 1:
        raise FetchMediaError("--refresh requires one web slot")
    check_options(len(requests_by_slot), target_box, review_exception)
    report["changes"] = []
    previous = {(r["slide_number"], r["slot_id"]): r for r in media_slots.records(deck, "media")}
    items = []
    for n, slot, uri, file, attr in requests_by_slot:
        try:
            cached = None if refresh else _slot_cache(deck, previous, n, slot, uri, attr, min_width)
            items.append(cached or _acquire_slot(deck, n, slot, uri, file, attr, timeout, min_width, crop,
                                                 previous.get((n, slot["slot_id"]))))
        except (FetchMediaError, OSError, ValueError) as exc:
            raise FetchMediaError(f"slide {n} slot {slot['slot_id']}: {exc}") from exc
    report["placement_reviews"] = placement_reviews(deck, spec, items, target_box, review_exception)
    if items:
        for item in items:
            old = previous.get((item["slide_number"], item["slot_id"]))
            if (refresh and old and old.get("source") == item["source"]
                    and any(old.get(k) != item[k] for k in ("raw_sha256", "final_sha256"))):
                report["changes"].append({
                    "slide_number": item["slide_number"], "slot_id": item["slot_id"],
                    "source": item["source"], "old_raw_sha256": old["raw_sha256"],
                    "raw_sha256": item["raw_sha256"], "old_final_sha256": old["final_sha256"],
                    "final_sha256": item["final_sha256"]})
            if not old or credit is not None:
                continue
            same_image = all(old.get(k) == item[k] for k in (
                "source", "cache_key", "raw_sha256", "final_sha256"))
            if same_image and not from_spec:
                item["credit"] = old.get("credit")
            elif not same_image and item["credit"] == old.get("credit"):
                # An unchanged credit in an edited spec still belongs to the old picture.
                item["credit"] = None
        # Cache hits are observations about this call, not a change to the registered picture.
        rows = []
        for item, (_, slot, *_) in zip(items, requests_by_slot, strict=True):
            old = previous.get((item["slide_number"], item["slot_id"]))
            if (old and item["source_type"] == "web_photo" and slot.get("acquisition_mode") == "web_photo"
                    and slot.get("source_url") == item["source"] and slot.get("credit") == item["credit"]
                    and slot.get("resolved_asset_path") == item["relative_path"]
                    and all(old.get(k) == item.get(k) for k in (
                        "source", "cache_key", "raw_sha256", "final_sha256", "credit"))):
                # The SVG may have been authored after download. Recheck its binding
                # without altering metadata from a migrated 1.1 acquisition.
                rows.append(old)
                continue
            rows.append(dict(item, cache_hit=False))
        report["spec_updated"] = media_slots.publish_records(
            deck, spec, "media", rows, update_spec=update_spec, write_spec=_write_spec_atomic, report=report)
        if report["changes"] and update_spec and (deck / "06_output/review/builds/latest-final.json").exists():
            from scripts.recover_delivery import inspect_delivery
            report["next_step"] = inspect_delivery(deck)["next_step"]
    report["media"] = items
    return report


def fetch_media(
    deck_dir: str | Path,
    *,
    slide: int | None = None,
    slot_id: str | None = None,
    crop: list[int] | None = None,
    refresh: bool = False,
    url: str | None = None,
    local: str | Path | None = None,
    from_spec: bool = False,
    mode: str | None = None,
    credit: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    min_width: int | None = None,
    target_box: list[float] | None = None,
    review_exception: tuple[str, str] | None = None,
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
    from scripts.contract_versions import CANDIDATE, MULTI, project_version
    if project_version(deck) in MULTI and not spec_path.is_file():
        raise FetchMediaError("A multi-slot project needs 03_spec.json before acquiring media")
    spec = _read_spec(spec_path) if (from_spec or update_spec or spec_path.is_file()) else None
    if min_width is None:
        # Released projects retain their existing 640px acquisition policy.
        min_width = 1 if spec and spec.get("schema_version") == CANDIDATE else DEFAULT_MIN_WIDTH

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

    if spec and spec.get("schema_version") in MULTI:
        try:
            return _fetch_slots(deck, spec, report, slide=slide, slot_id=slot_id,
                                url=url, local=local, crop=crop, from_spec=from_spec, refresh=refresh,
                                credit=credit, timeout=timeout_value, min_width=min_width,
                                update_spec=update_spec, role=role, mode=mode,
                                target_box=target_box, review_exception=review_exception)
        except ValueError as exc:
            raise FetchMediaError(str(exc)) from exc

    if slot_id is not None or crop is not None or refresh:
        raise FetchMediaError("--slot-id, --crop and --refresh require a 1.2 or 1.3 project")
    if target_box is not None or review_exception is not None:
        raise FetchMediaError("--target-box and --review-exception require a multi-slot contract")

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
    parser.add_argument("--slot-id", help="1.2/1.3 image slot on the original --slide")
    parser.add_argument("--role", help="Multi-slot spec writes require an explicit coordinator role")
    source = parser.add_argument_group("source (choose one)")
    source.add_argument("--url", help="http(s) image URL (requires --slide)")
    source.add_argument("--refresh", action="store_true", help="Re-fetch one web image and compare bytes")
    source.add_argument("--local", help="Local image path (requires --slide)")
    source.add_argument("--crop", type=int, nargs=4, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"),
                        help="1.2/1.3 local image rectangle in pixels after EXIF orientation")
    source.add_argument("--from-spec", action="store_true",
                        help="Fetch every image_slot with acquisition_mode=web_photo and source_url")
    parser.add_argument("--credit", help="Attribution / license credit string")
    parser.add_argument("--mode", choices=ACQUISITION_MODES,
                        help="Override acquisition_mode written by --update-spec "
                             "(default: local_asset for --local, web_photo for downloads)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                        help="HTTP timeout in seconds (default 30)")
    parser.add_argument("--min-width", type=int,
                        help="Minimum accepted width in px (default 640 for 1.1/1.2, 1 for 1.3)")
    parser.add_argument("--target-box", type=float, nargs=4, metavar=("X", "Y", "WIDTH", "HEIGHT"),
                        help="Planned canvas pixel box for one slot before its SVG exists")
    parser.add_argument("--review-exception", nargs=2, metavar=("PLACEMENT_ID", "REASON"),
                        help="Explain one exact image placement for this advisory report")
    parser.add_argument("--update-spec", action="store_true",
                        help="Atomically write resolved_asset_path back into 03_spec.json")
    parser.add_argument("--json", action="store_true", help="Emit a JSON report")
    return parser


def _format_human_report(report: dict[str, Any]) -> str:
    lines = [f"Media status: {report['status']}  (manifest: {report['manifest_path']})"]
    for item in report["media"]:
        flag = "cached" if item["cache_hit"] else "saved"
        slot = f" slot {item['slot_id']}" if "slot_id" in item else ""
        lines.append(
            f"  slide {item['slide_number']}{slot}: {flag} {item['relative_path']} "
            f"{item['width']}x{item['height']} {item['format']}"
        )
        if item["watermark_warning"]:
            lines.append(f"    WARNING: {item['watermark_warning']}")
    if report.get("placement_reviews"):
        from scripts.media_review import placement_message
        lines.extend(f"  {placement_message(r)}" for r in report["placement_reviews"])
    for change in report.get("changes", []):
        lines.append(f"  slide {change['slide_number']} slot {change['slot_id']}: "
                     f"content changed at {change['source']}")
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
            args.deck_dir, slide=args.slide, slot_id=args.slot_id, url=args.url, local=args.local,
            crop=args.crop, refresh=args.refresh,
            from_spec=args.from_spec, mode=args.mode, credit=args.credit, timeout=args.timeout,
            min_width=args.min_width, update_spec=args.update_spec, role=args.role,
            target_box=args.target_box, review_exception=args.review_exception,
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
