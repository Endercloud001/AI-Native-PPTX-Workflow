"""Per-page image identity. Legacy access never changes the source document."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping
import re

from lxml import etree

from scripts.contract_versions import MULTI, project_version
from scripts.project_io import digest, file_digest

ASSETS_DIRNAME = "assets"
ASSETS_SUBDIR = Path("04_slides") / ASSETS_DIRNAME
GENERATED = "generated"
CACHED = "cached"
KINDS = ("media", "assets")
XLINK = "{http://www.w3.org/1999/xlink}href"


def slots_for(page):
    if "image_slot" in page and "image_slots" in page:
        raise ValueError(f"slide {page['slide_number']}: mixed image declarations")
    if page.get("image_slot"):
        return [{**page["image_slot"], "slot_id": "main"}]
    slots = page.get("image_slots", [])
    seen = set()
    for slot in slots:
        key = slot["slot_id"]
        if key in seen:
            raise ValueError(f"slide {page['slide_number']}: duplicate slot_id {key!r}")
        seen.add(key)
    return slots


def _local(deck, name):
    target = deck / name
    resolved = target.resolve()
    if (not resolved.is_relative_to(deck.resolve()) or resolved != target.absolute()
            or ".." in Path(name).parts):
        raise ValueError(f"Unsafe project path {name}")
    return target


def _manifest(deck, kind):
    if kind not in KINDS:
        raise ValueError(f"Unknown media manifest {kind}")
    return _local(deck, f"04_slides/assets/{kind}_manifest.json")


def _key(row):
    return row["slide_number"], row["slot_id"]


def local_cache_key(raw_sha256, crop=None):
    if crop is None:
        return raw_sha256
    return _sha(json.dumps([raw_sha256, list(crop)], separators=(",", ":")).encode("ascii"))


def compute_prompt_hash(prompt: str, aspect_ratio: str) -> str:
    """Deterministic SHA-256 over ``(prompt, aspect_ratio)`` for local caching."""
    return digest({"aspect_ratio": aspect_ratio, "prompt": prompt})


def compute_cache_key(
    provider: str,
    model: str | None,
    prompt: str,
    aspect_ratio: str,
) -> str:
    """Deterministic SHA-256 over provider, model, prompt, and aspect ratio."""
    return digest(
        {
            "aspect_ratio": aspect_ratio,
            "model": model or "",
            "prompt": prompt,
            "provider": provider or "",
        }
    )


def verify_cached_generation(
    entry: Mapping[str, Any], path: Path, root: Path, prompt: str, aspect_ratio: str
) -> None:
    """Reject unverifiable 1.2 provenance before a cache hit or native build."""
    prefix = f"assets_manifest.json slide {entry['slide_number']} slot {entry['slot_id']}"
    if entry.get("status") not in (GENERATED, CACHED):
        raise ValueError(f"{prefix}: invalid generation status")
    for field in ("provider", "model"):
        if not isinstance(entry.get(field), str) or not entry[field].strip():
            raise ValueError(f"{prefix}: missing {field}")
    if entry.get("aspect_ratio") != aspect_ratio or entry.get("prompt_hash") != compute_prompt_hash(
        prompt, aspect_ratio
    ):
        raise ValueError(f"{prefix}: prompt or aspect_ratio mismatch")
    expected = compute_cache_key(entry["provider"], entry["model"], prompt, aspect_ratio)
    if entry.get("cache_key") != expected:
        raise ValueError(f"{prefix}: cache_key mismatch")
    if not re.fullmatch(r"[a-f0-9]{64}", str(entry.get("raw_sha256", ""))):
        raise ValueError(f"{prefix}: invalid raw_sha256")
    root = root.resolve()
    path = path.resolve()
    if (not path.is_relative_to(root / ASSETS_SUBDIR) or path.suffix.lower() != ".png"
            or entry.get("relative_path") != path.relative_to(root).as_posix() or not path.is_file()):
        raise ValueError(f"{prefix}: missing or unsafe relative_path")
    if file_digest(path) != entry.get("final_sha256"):
        raise ValueError(f"{prefix}: final_sha256 mismatch")


def records(deck, kind):
    path = _manifest(deck, kind)
    if not path.exists():
        return []
    data = json.loads(path.read_text("utf-8-sig"))
    if (not isinstance(data, dict) or data.get("schema_version") != project_version(deck)
            or not isinstance(data.get(kind), list)):
        raise ValueError(f"{path.name}: expected 1.2 {kind} records")
    seen = set()
    for row in data[kind]:
        if (not isinstance(row, dict) or type(row.get("slide_number")) is not int
                or not isinstance(row.get("slot_id"), str) or not row["slot_id"]):
            raise ValueError(f"{path.name}: missing original page or slot_id")
        if _key(row) in seen:
            raise ValueError(f"{path.name}: duplicate page and slot {_key(row)}")
        seen.add(_key(row))
    return data[kind]


def check_resolved_inputs(deck, spec):
    """Do not treat a lost or corrupt registered image as a fresh request."""
    deck = deck.resolve()
    current = {}
    for kind in KINDS:
        for row in records(deck, kind):
            if _key(row) in current:
                raise ValueError(f"Two manifests claim {_key(row)}")
            current[_key(row)] = row
    for page in spec["slides"]:
        for slot in slots_for(page):
            relative = slot.get("resolved_asset_path")
            if not relative:
                continue
            number, name = page["slide_number"], slot["slot_id"]
            prefix = f"slide {number} slot {name}"
            row = current.get((number, name))
            if not row or row.get("relative_path") != relative:
                raise ValueError(f"{prefix}: missing or mismatched existing image record")
            for field in ("raw_sha256", "final_sha256", "cache_key"):
                if not slot.get(field) or row.get(field) != slot[field]:
                    raise ValueError(f"{prefix}: missing or mismatched {field}")
            path = _local(deck, relative)
            if (not path.is_relative_to(deck / "04_slides/assets") or not path.is_file()
                    or file_digest(path) != row["final_sha256"]):
                raise ValueError(f"{prefix}: final_sha256 mismatch")


def _images(path):
    tree = etree.parse(str(path), etree.XMLParser(resolve_entities=False, no_network=True))
    images = {}
    for node in tree.xpath("//*[local-name()='image' and @data-slot-id]"):
        name = node.get("data-slot-id")
        if name in images:
            raise ValueError(f"{path.name}: duplicate image slot {name}")
        images[name] = node
    return tree, images


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def check_media(deck, spec, *, pages=None, package=None):
    """Check source identity, SVG binding and native images at their respective stages."""
    if spec.get("schema_version") not in MULTI:
        return
    deck = deck.resolve()
    rows = {}
    for kind in KINDS:
        for row in records(deck, kind):
            if _key(row) in rows:
                raise ValueError(f"Two media manifests claim {_key(row)}")
            rows[_key(row)] = kind, row
    if rows or any(_manifest(deck, k).exists() for k in KINDS):
        for k in KINDS:
            if not _manifest(deck, k).is_file():
                raise ValueError(f"Missing {k}_manifest.json")
    expected = {}
    for page in spec["slides"]:
        n = page["slide_number"]
        slots = slots_for(page)
        by_slot = {}
        for slot in slots:
            name = slot["slot_id"]
            prefix = f"slide {n} slot {name}"
            relative = slot.get("resolved_asset_path")
            mode = slot.get("acquisition_mode", "ai_generate")
            found = rows.pop((n, name), None)
            if not relative and not found:
                if pages is not None and n in pages:
                    raise ValueError(f"{prefix}: missing media or explicit fallback record")
                continue
            kind = "assets" if mode == "ai_generate" else "media"
            if not found or found[0] != kind:
                raise ValueError(f"{prefix}: missing {kind}_manifest.json record")
            row = found[1]
            if not relative and kind == "assets" and row.get("status") == "degraded_to_vector_only":
                if row.get("relative_path") or not row.get("fallback_reason"):
                    raise ValueError(f"{prefix}: invalid fallback")
                continue
            if not relative or relative != row.get("relative_path"):
                raise ValueError(f"{prefix}: resolved_asset_path differs from {kind}_manifest.json")
            for key in ("cache_key", "raw_sha256", "final_sha256"):
                if (not re.fullmatch("[a-f0-9]{64}", str(row.get(key, "")))
                        or slot.get(key) != row.get(key)):
                    raise ValueError(f"{prefix}: missing or mismatched {key}")
            path = _local(deck, relative)
            if kind == "media":
                source = "web_photo" if mode == "web_photo" else "local"
                if (row.get("source_type") != source or not row.get("source")
                        or (source == "web_photo" and row["source"] != slot.get("source_url"))
                        or row.get("crop") != slot.get("crop") or row.get("credit") != slot.get("credit")):
                    raise ValueError(f"{prefix}: source, credit or crop differs from media_manifest.json")
                cache = (_sha(row["source"].encode("utf8")) if source == "web_photo" else
                         local_cache_key(row["raw_sha256"], row.get("crop")))
                if cache != row["cache_key"]:
                    raise ValueError(f"{prefix}: cache_key differs from source")
                if (not path.resolve().is_relative_to((deck / "04_slides/assets").resolve())
                        or not path.is_file() or file_digest(path) != row["final_sha256"]):
                    raise ValueError(f"{prefix}: missing or changed media_manifest.json final bytes")
            else:
                verify_cached_generation(row, path, deck, slot["prompt"], slot["aspect_ratio"])
            by_slot[name] = row
        if pages is not None and n in pages:
            path = _local(deck, Path("04_slides") / page["output_svg"])
            _, images = _images(path)
            if images.keys() != by_slot.keys():
                raise ValueError(f"slide {n}: missing or extra SVG image slots {images.keys() ^ by_slot.keys()}")
            for name, row in by_slot.items():
                node = images[name]
                href = Path(row["relative_path"]).relative_to("04_slides").as_posix()
                if node.get("href", node.get(XLINK)) != href or node.get("href") and node.get(XLINK):
                    raise ValueError(f"slide {n} slot {name}: SVG reference mismatch")
            expected[n] = Counter(row["final_sha256"] for row in by_slot.values())
    if rows:
        raise ValueError(f"Unexpected media manifest records {sorted(rows)}")
    if package:
        check_embedded(package, pages, expected)


def check_embedded(package, pages, expected):
    """Count actual native picture bytes by original slide, including nested groups."""
    from pptx import Presentation

    def embedded(shapes):
        for shape in shapes:
            if shape.shape_type == 6:
                yield from embedded(shape.shapes)
            elif shape.shape_type == 13:
                yield _sha(shape.image.blob)

    for n, slide in zip(pages, Presentation(str(package)).slides, strict=True):
        if expected[n] - Counter(embedded(slide.shapes)):
            raise ValueError(f"slide {n}: native package missing expected image bytes")
