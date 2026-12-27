"""Per-page image identity. Legacy access never changes the source document."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import re
from uuid import uuid4

from lxml import etree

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
    if (not target.resolve().is_relative_to(deck.resolve()) or target.resolve() != target.absolute()
            or ".." in Path(name).parts):
        raise ValueError(f"Unsafe project path {name}")
    return target


def _manifest(deck, kind):
    if kind not in KINDS:
        raise ValueError(f"Unknown media manifest {kind}")
    return _local(deck, f"04_slides/assets/{kind}_manifest.json")


def _key(row):
    return row["slide_number"], row["slot_id"]


def records(deck, kind):
    path = _manifest(deck, kind)
    if not path.exists():
        return []
    data = json.loads(path.read_text("utf-8-sig"))
    if (not isinstance(data, dict) or data.get("schema_version") != "1.2"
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
                    or _sha(path.read_bytes()) != row["final_sha256"]):
                raise ValueError(f"{prefix}: final_sha256 mismatch")


def save_records(deck, kind, rows):
    from scripts.approvals import atomic

    replaced = {_key(r) for r in rows}
    if len(rows) != len(replaced) or kind not in KINDS:
        raise ValueError(f"Duplicate slot or invalid media kind {kind}")
    existing = {k: records(deck, k) for k in KINDS}
    for k in KINDS:
        path = _manifest(deck, k)
        merged = [r for r in existing[k] if _key(r) not in replaced]
        if k == kind:
            merged.extend(rows)
        if not path.exists() or merged != existing[k]:
            atomic(path, {"schema_version": "1.2", k: sorted(merged, key=_key)})


def _images(path):
    tree = etree.parse(str(path), etree.XMLParser(resolve_entities=False, no_network=True))
    images = {}
    for node in tree.xpath("//*[local-name()='image' and @data-slot-id]"):
        name = node.get("data-slot-id")
        if name in images:
            raise ValueError(f"{path.name}: duplicate image slot {name}")
        images[name] = node
    return tree, images


def _update_svg(deck, page, slot_id, relative):
    path = _local(deck, Path("04_slides") / page["output_svg"])
    if not path.exists():
        return False  # The author can draw this page after acquisition.
    tree, images = _images(path)
    if slot_id not in images:
        return False
    node = images[slot_id]
    href = Path(relative).relative_to("04_slides").as_posix() if relative else None
    if href:
        if node.get("href", node.get(XLINK)) == href and not (node.get("href") and node.get(XLINK)):
            return False
        node.attrib.pop(XLINK, None)
        node.set("href", href)
    else:
        node.getparent().remove(node)
    tmp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        tree.write(str(tmp), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return True


def set_resolved(deck, spec, row):
    number, name = _key(row)
    page = next(p for p in spec["slides"] if p["slide_number"] == number)
    slot = next((s for s in slots_for(page) if s["slot_id"] == name), None)
    if slot is None:
        raise ValueError(f"slide {number}: unknown slot {name}")
    old = dict(slot)
    relative = row.get("relative_path")
    source_type = row.get("source_type")
    mode = {"web_photo": "web_photo", "local": "local_asset"}.get(source_type, "ai_generate")
    if old.get("resolved_asset_path") != relative or old.get("acquisition_mode") != mode:
        for key in ("credit", "watermark_checked", "source_url", "crop"):
            slot.pop(key, None)
    slot["acquisition_mode"] = mode
    if mode != "ai_generate":
        slot.pop("prompt", None)
        slot.pop("credit", None)
        if mode == "web_photo":
            slot["source_url"] = row["source"]
        for key in ("credit", "crop"):
            if row.get(key):
                slot[key] = row[key]
    if relative:
        slot["resolved_asset_path"] = relative
        for field in ("cache_key", "raw_sha256", "final_sha256"):
            slot[field] = row[field]
    else:
        slot.pop("resolved_asset_path", None)
        for field in ("cache_key", "raw_sha256", "final_sha256"):
            slot.pop(field, None)
    svg_changed = _update_svg(deck, page, name, relative)
    return old != slot or svg_changed


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def check_media(deck, spec, *, pages=None, package=None):
    """Check source identity, SVG binding and native images at their respective stages."""
    if spec.get("schema_version") != "1.2":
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
                cache = _sha(row["source"].encode("utf8")) if source == "web_photo" else row["raw_sha256"]
                if cache != row["cache_key"]:
                    raise ValueError(f"{prefix}: cache_key differs from source")
                if (not path.resolve().is_relative_to((deck / "04_slides/assets").resolve())
                        or not path.is_file() or _sha(path.read_bytes()) != row["final_sha256"]):
                    raise ValueError(f"{prefix}: missing or changed media_manifest.json final bytes")
            else:
                if __package__:
                    from .generate_assets import verify_cached_generation
                else:
                    from generate_assets import verify_cached_generation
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
