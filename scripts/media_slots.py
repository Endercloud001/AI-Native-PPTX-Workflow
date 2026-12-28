"""Publish or stage per-page media. Keep approved references intact on failure."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from uuid import uuid4

from lxml import etree

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.contract_versions import MULTI, project_version, require_current, check_migration, require_writable
from scripts.media_evidence import (
    ASSETS_DIRNAME, ASSETS_SUBDIR, CACHED, GENERATED, KINDS, XLINK,
    _images, _key, _local, _manifest, check_embedded, check_media, check_resolved_inputs,
    compute_cache_key, compute_prompt_hash, local_cache_key, records, slots_for, verify_cached_generation,
)
from scripts.project_io import atomic, digest, read, replace_with_retry


def write_checked_spec(spec_path: Path, spec: dict, *, error_type: type[Exception]) -> None:
    """Validate the staged UTF-8 document before publishing it under its live name."""
    from scripts.plan_validation import validate_spec

    serialized = json.dumps(spec, ensure_ascii=False, indent=2) + "\n"
    stream = NamedTemporaryFile("w", encoding="utf-8", newline="\n", delete=False,
                                prefix=f".{spec_path.name}.", suffix=".tmp", dir=spec_path.parent)
    try:
        with stream:
            stream.write(serialized)
            stream.flush()
            os.fsync(stream.fileno())
        issues = validate_spec(Path(stream.name))
        if issues:
            details = "; ".join(f"{i.path} [{i.code}] {i.message}" for i in issues)
            raise error_type(f"Updated deck spec failed validation: {details}")
        os.replace(stream.name, spec_path)
    except BaseException:
        try:
            os.unlink(stream.name)
        except OSError:
            pass
        raise


def save_records(deck, kind, rows):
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
    from scripts.project_lock import exclusive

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
    # Acquisition runs outside the lock. Serialize the live file set, including rollback.
    with exclusive(deck / ".tmp/media-publish.lock"):
        check_migration(deck)
        require_writable(project_version(deck))
        return _publish(deck, spec, kind, rows, requested, write_spec)


def _publish(deck, spec, kind, rows, requested, write_spec):
    paths = [_manifest(deck, k) for k in KINDS]
    spec_path = _local(deck, "03_spec.json")
    if read(spec_path) != spec:
        raise ValueError("Project spec changed during media acquisition. Reload before publishing.")
    slots = []
    for page in spec["slides"]:
        selected = [s for s in slots_for(page) if (page["slide_number"], s["slot_id"]) in requested]
        if selected:
            paths.append(_local(deck, Path("04_slides") / page["output_svg"]))
            slots.extend((slot, slot.copy()) for slot in selected)
    paths.append(spec_path)
    before = {p: p.read_bytes() if p.exists() else None for p in paths}
    changed = False
    try:
        save_records(deck, kind, rows)
        for row in rows:
            changed |= set_resolved(deck, spec, row)
        if changed:
            write_spec(spec_path, spec)
        else:
            check_media(deck, spec)
    except BaseException:
        # New immutable blobs may remain cached. Only restore live references.
        for slot, original in slots:
            slot.clear()
            slot.update(original)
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


def main(argv=None):
    from scripts.plan_validation import validate_spec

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
