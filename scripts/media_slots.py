"""Per-page image identity. Legacy access never changes the source document."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import re
from uuid import uuid4

from lxml import etree

if __package__:
    from .contract_versions import MULTI, project_version
else:
    from contract_versions import MULTI, project_version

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


def local_cache_key(raw_sha256, crop=None):
    if crop is None:
        return raw_sha256
    return _sha(json.dumps([raw_sha256, list(crop)], separators=(",", ":")).encode("ascii"))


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
        merged.sort(key=_key)
        if not path.exists() or merged != sorted(existing[k], key=_key):
            atomic(path, {"schema_version": project_version(deck), k: merged})


def _selection(spec, requested):
    selected = [{"slide_number": p["slide_number"], "slot": slot}
                for p in spec["slides"] for slot in slots_for(p)
                if (p["slide_number"], slot["slot_id"]) in requested]
    if len(selected) != len(requested):
        raise ValueError("Proposal refers to an unknown original slide or slot")
    return selected


def publish_records(deck, spec, kind, rows, *, update_spec, write_spec, report=None):
    """Keep a worker's proposed replacement separate from the approved image."""
    from scripts.approvals import atomic, digest
    from scripts.publish_pair import replace_with_retry

    if not rows:
        return False
    deck = deck.resolve()
    requested = {_key(row) for row in rows}
    if len(requested) != len(rows):
        raise ValueError("Duplicate media identity in one update")
    if not update_spec:
        proposal = {"schema_version": spec["schema_version"], "kind": kind, kind: rows,
                    "targets": digest(_selection(spec, requested))}
        pending = _local(deck, f".tmp/media-pending/{kind}-{digest(proposal)}.json")
        atomic(pending, proposal)
        if report is not None:
            report["proposal_path"] = pending.relative_to(deck).as_posix()
        return False
    paths = [_manifest(deck, k) for k in KINDS]
    spec_path = _local(deck, "03_spec.json")
    if update_spec:
        paths.extend(_local(deck, Path("04_slides") / page["output_svg"])
                     for page in spec["slides"]
                     if any((page["slide_number"], s["slot_id"]) in requested for s in slots_for(page)))
        paths.append(spec_path)
    before = {p: p.read_bytes() if p.exists() else None for p in paths}
    changed = False
    try:
        save_records(deck, kind, rows)
        if update_spec:
            for row in rows:
                changed |= set_resolved(deck, spec, row)
            if changed:
                write_spec(spec_path, spec)
            else:
                check_media(deck, spec)
    except Exception:
        # New immutable blobs may remain cached. Only restore live references.
        for path, content in before.items():
            if content is None:
                path.unlink(missing_ok=True)
            elif not path.exists() or path.read_bytes() != content:
                tmp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
                try:
                    tmp.write_bytes(content)
                    replace_with_retry(tmp, path)
                finally:
                    tmp.unlink(missing_ok=True)
        raise
    return changed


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
    pending = tree.xpath("//*[local-name()='g' and @data-pending-image-slot=$slot]", slot=slot_id)
    if len(pending) + int(slot_id in images) > 1:
        raise ValueError(f"{path.name}: duplicate image slot {slot_id}")
    if pending and relative:
        node = pending[0]
        node.tag = etree.QName(etree.QName(node).namespace, "image")
        node.attrib.pop("data-pending-image-slot")
        node.set("data-slot-id", slot_id)
    elif slot_id in images:
        node = images[slot_id]
    else:
        return False
    href = Path(relative).relative_to("04_slides").as_posix() if relative else None
    if href:
        if node.get("href", node.get(XLINK)) == href and not (node.get("href") and node.get(XLINK)):
            return False
        node.attrib.pop(XLINK, None)
        node.set("href", href)
    else:
        # Keep its exact place, transforms and size for a later successful retry.
        node.tag = etree.QName(etree.QName(node).namespace, "g")
        for key in ("href", XLINK, "data-slot-id"):
            node.attrib.pop(key, None)
        node.set("data-pending-image-slot", slot_id)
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
    replaced = (old.get("resolved_asset_path") != relative or old.get("acquisition_mode") != mode
            or old.get("source_url") != (row.get("source") if mode == "web_photo" else None)
            or any(old.get(f) != row.get(f) for f in ("cache_key", "raw_sha256", "final_sha256")))
    if replaced:
        for key in ("credit", "watermark_checked", "source_url", "crop"):
            slot.pop(key, None)
    slot["acquisition_mode"] = mode
    if mode != "ai_generate":
        if replaced:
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


def main(argv=None):
    import argparse
    import sys
    if not __package__:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts.approvals import atomic, digest, read
    from scripts.contract_versions import require_current
    from scripts.validate import validate_spec

    parser = argparse.ArgumentParser(description="Adopt a staged 1.2 media proposal")
    parser.add_argument("deck", type=Path)
    parser.add_argument("--adopt", type=Path, required=True)
    parser.add_argument("--role", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        deck = args.deck.resolve()
        if args.role != "coordinator" or args.adopt.parent != Path(".tmp/media-pending"):
            raise ValueError("Expected coordinator and a project-relative .tmp/media-pending proposal")
        require_current(deck)
        spec = read(deck / "03_spec.json")
        proposal = read(_local(deck, args.adopt))
        kind = proposal["kind"]
        if (spec.get("schema_version") not in MULTI or proposal.get("schema_version") != spec["schema_version"]
                or kind not in KINDS or args.adopt.name != f"{kind}-{digest(proposal)}.json"):
            raise ValueError("Changed or invalid 1.2 proposal")
        rows = proposal[kind]
        if not rows or digest(_selection(spec, {_key(r) for r in rows})) != proposal["targets"]:
            raise ValueError("Stale proposal. Check the current image slots")
        check_resolved_inputs(deck, spec)

        def commit(path, data):
            check_media(deck, data)
            atomic(path, data)
            if issues := validate_spec(path):
                raise ValueError(" | ".join(i.message for i in issues))

        changed = publish_records(deck, spec, kind, rows, update_spec=True, write_spec=commit)
        result = {"ok": True, "spec_updated": changed}
    except (OSError, KeyError, TypeError, ValueError, etree.XMLSyntaxError) as exc:
        result = {"ok": False, "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False) if args.json else result.get("error", "Adopted"))
    return int(not result["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
