"""Preview a 1.1 → 1.2 media migration. Production writes require both registered releases (#46)."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
from zipfile import BadZipFile

from lxml import etree
from pptx.exc import PackageNotFoundError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import fetch_media, generate_assets, validate
from scripts.approvals import local
from scripts.contract_versions import CURRENT, DEVELOPMENT, FILES, require_current
from scripts.media_slots import KINDS, XLINK, check_embedded, records as slot_records, slots_for
from scripts.migrate_deck import _read, preview_migration
from scripts.migration_transaction import _check_documents, _qa_assets
from scripts.release_evidence import file_digest
from scripts.release_registry import MigrationClosed


MANIFESTS = {k: f"04_slides/assets/{k}_manifest.json" for k in KINDS}


def _manifest_changes(deck):
    changes, records = {}, {}
    for kind, name in MANIFESTS.items():
        old = _read(deck, name) if local(deck / name).exists() else None
        if old is not None and (old.get("schema_version") != "1.0" or not isinstance(old.get(kind), list)):
            raise ValueError(f"{name}: expected legacy 1.0 {kind} records")
        rows = old[kind] if old else []
        changes[kind] = dict(current_version=old and old["schema_version"], target_version=DEVELOPMENT,
                             file=name, before=rows, after=[])
        for row in rows:
            n = row.get("slide_number") if isinstance(row, dict) else None
            if type(n) is not int or n < 1 or n in records or "slot_id" in row:
                raise ValueError(f"{name} slide {n}: invalid or duplicate legacy record")
            records[n] = kind, row
    return changes, records


def _file(deck, name):
    path = Path(name)
    if path.anchor or ".." in path.parts:
        raise ValueError(f"Expected a project-relative path: {name}")
    return local(deck / path)


def _inputs(deck, name):
    if not name:
        return {}
    doc = _read(deck, _file(deck, name).relative_to(deck))
    if set(doc) != {"pages"} or not isinstance(doc["pages"], list):
        raise ValueError("Expected an inputs object containing only pages")
    proof = {}
    for item in doc["pages"]:
        n = item.get("slide_number") if isinstance(item, dict) else None
        if (type(n) is not int or n < 1 or n in proof or set(item) - {"slide_number", "raw_path", "model"}
                or any(not isinstance(v, str) or not v.strip() for k, v in item.items() if k != "slide_number")):
            raise ValueError(f"Invalid or duplicate migration input on slide {n}")
        proof[n] = item
    return proof


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _local_source(deck, row):
    """Only open originals inside this copy, including relocated raw/temp files."""
    path = Path(row["source"])
    if path.is_relative_to(deck):
        path = path.relative_to(deck)
    elif path.anchor:
        # Do not resolve or stat absolute paths belonging to a previous checkout.
        for index, part in enumerate(path.parts):
            if part in {"00_raw", ".tmp", "04_slides"}:
                path = Path(*path.parts[index:])
                break
        else:
            return None
    source = _file(deck, path)
    if source.is_file():
        row["source"] = path.as_posix()
        return source.read_bytes()
    return None


def _prove_image(deck, kind, slot, old, proof, missing):
    n = old["slide_number"]
    row = dict(old, slot_id="main")
    relative = slot.get("resolved_asset_path")
    if kind == "assets":
        prompt_hash = generate_assets.compute_prompt_hash(slot["prompt"], slot["aspect_ratio"])
        if row.get("prompt_hash") != prompt_hash or row.get("aspect_ratio") != slot["aspect_ratio"]:
            raise ValueError("prompt or aspect_ratio mismatch")
        if row.get("status") == generate_assets.STATUS_DEGRADED:
            reason = row.get("fallback_reason")
            if (relative or row["relative_path"] is not None or proof
                    or not isinstance(reason, str) or not reason.strip()):
                raise ValueError("invalid vector fallback")
            return row
    if not relative or relative != row.get("relative_path"):
        raise ValueError("unresolved or mismatched relative_path")
    target = _file(deck, relative)
    if target.parent != deck / "04_slides/assets":
        raise ValueError(f"Image outside the asset directory: {relative}")
    final = target.read_bytes()
    raw = _file(deck, proof["raw_path"]).read_bytes() if "raw_path" in proof else None
    if kind == "media":
        source_type = "web_photo" if slot["acquisition_mode"] == "web_photo" else "local"
        if (row.get("source_type") != source_type or not isinstance(row.get("source"), str)
                or not row["source"].strip() or row.get("credit") != slot.get("credit") or "model" in proof):
            raise ValueError("source type, credit or supplemental model mismatch")
        _, ext, fmt, width, height = fetch_media._normalize_image(final)
        if (row["width"], row["height"], row["format"]) != (width, height, fmt):
            raise ValueError("final image metadata mismatch")
        key = row.pop("sha256")
        if target.name != f"media_{key[:12]}.{ext}":
            raise ValueError("cache_key differs from original filename")
        if source_type == "web_photo":
            if _sha(row["source"].encode("utf8")) != key or slot.get("source_url") != row["source"]:
                raise ValueError("source URL or cache_key mismatch")
        else:
            source = _local_source(deck, row)
            if source is not None and _sha(source) != key:
                raise ValueError("local original changed")
            if raw is None:
                raw = source if source is not None else final if _sha(final) == key else None
            if raw is not None and _sha(raw) != key:
                raise ValueError("local raw_sha256 mismatch")
    if raw is None:
        missing.append(dict(slide_number=n, field="raw_path"))
    if kind == "assets" and "model" not in proof:
        missing.append(dict(slide_number=n, field="model"))
    if raw is None or (kind == "assets" and "model" not in proof):
        return row
    if kind == "assets":
        row["model"] = proof["model"]
        key = generate_assets.compute_cache_key(row["provider"], row["model"], slot["prompt"], slot["aspect_ratio"])
        if target.name != f"img_{key[:12]}.png":
            raise ValueError("generation model or cache_key differs from original filename")
        normalized = generate_assets._ensure_png(raw)
    else:
        normalized = fetch_media._normalize_image(raw)[0]
    if normalized != final:
        raise ValueError("raw_path does not reproduce final bytes")
    identity = dict(cache_key=key, raw_sha256=_sha(raw), final_sha256=_sha(final))
    row.update(identity)
    slot.update(identity)
    if kind == "assets":
        generate_assets.verify_cached_generation(row, target, deck, slot["prompt"], slot["aspect_ratio"])
    return row


def bind_svg(deck, page, *, write=False):
    """An unmarked legacy image is safe to label only if the reference is unique."""
    path = _file(deck / "04_slides", page["output_svg"])
    href = Path(page["image_slot"]["resolved_asset_path"]).relative_to("04_slides").as_posix()
    tree = etree.parse(str(path), etree.XMLParser(resolve_entities=False, no_network=True))
    matches = []
    for node in tree.xpath("//*[local-name()='image']"):
        links = [node.get(k) for k in ("href", XLINK) if node.get(k) is not None]
        if href in links:
            if len(links) != 1 or node.get("data-slot-id", "main") != "main":
                raise ValueError(f"{path.name}: conflicting SVG reference to {href}")
            matches.append(node)
        elif node.get("data-slot-id") is not None:
            raise ValueError(f"{path.name}: unexpected SVG slot")
    if len(matches) != 1:
        raise ValueError(f"{path.name}: {len(matches)} SVG references to {href}, expected one")
    if write and matches[0].get("data-slot-id") is None:
        matches[0].set("data-slot-id", "main")
        tree.write(str(path), encoding="utf-8")


def require_recovered(deck):
    """An unrelated writer must finish recovery before any migration or rollback."""
    from scripts.migration_transaction import _archive_root

    root = _archive_root(deck)
    output = local(root / "06_output")
    folders = [output] if output.is_dir() else []
    blockers = []
    while folders:
        for path in sorted(folders.pop().iterdir()):
            if local(path).is_dir():
                folders.append(path)
            elif path.name.startswith(".") and path.name.lower().endswith(".pptx.publish.json"):
                blockers.append(f"Incomplete publication: {path.relative_to(root)}. Run publish_pair.py recover first.")
    previous = local(deck / ".migration/current.json")
    if previous.exists() and _read(deck, previous).get("phase") not in {"active", "rolled_back"}:
        blockers.append("Incomplete 1.1 migration. Use the registered 1.1 tool with --recover first.")
    if blockers:
        raise ValueError(" | ".join(blockers))


def _legacy(deck):
    plan = preview_migration(deck)
    if plan["status"] != "current":
        if any(c["current_version"] != CURRENT for c in plan["contracts"].values()):
            versions = {c["file"]: c["current_version"] for c in plan["contracts"].values()}
            raise ValueError(f"VERSION_MISMATCH: expected 1.1, got {versions} {plan['errors']}")
        raise ValueError(" | ".join(plan["errors"]) or "Expected a complete 1.1 project")
    docs = {kind: _read(deck, file) for file, kind in FILES.items()}
    _check_documents(deck, docs)
    report = docs["qa_report"]
    if report.get("purpose") not in {"pilot", "preview", "final"}:
        raise ValueError("qa_report: missing or diagnostic build purpose")
    _qa_assets(deck, report, len(docs["outline"]["slides"]), report["purpose"])
    return docs


def project_changes(deck, inputs=None):
    require_recovered(deck)
    for name in (*FILES, *MANIFESTS.values(), ".slot-migration/current.json"):
        local(deck / name)
    try:
        require_current(deck)
    except ValueError as exc:
        raise ValueError(f"VERSION_MISMATCH: {exc}") from exc
    missing = [name for name in FILES if not (deck / name).is_file()]
    if missing:
        raise ValueError("Missing project contracts: " + ", ".join(missing))
    if _read(deck, "02_outline.json").get("schema_version") == DEVELOPMENT:
        missing = [name for name in MANIFESTS.values() if not (deck / name).is_file()]
        if missing:
            raise ValueError("Missing 1.2 manifest: " + ", ".join(missing))
        for kind in MANIFESTS:
            slot_records(deck, kind)
        problems = validate.validate_qa(deck, allow_pending=True)
        if problems:
            raise ValueError(" | ".join(f"{e.code}: {e.message}" for e in problems))
        return dict(status="current", read_only=True, can_apply=False, can_sign_off=False, errors=[])
    docs = _legacy(deck)
    contracts = {k: dict(current_version=doc.get("schema_version"), target_version=DEVELOPMENT)
                 for k, doc in docs.items()}
    changes, records = _manifest_changes(deck)
    supplied = _inputs(deck, inputs)
    pages, missing = [], []
    report = docs["qa_report"]
    expected = {p["slide_number"]: Counter() for p in report["pages"]}
    for page in docs["spec"]["slides"]:
        n = page["slide_number"]
        slots = slots_for(page)
        pages.append(dict(slide_number=n, image_slot=page.get("image_slot"), image_slots=slots))
        if not slots:
            continue
        slot, = slots
        kind = "assets" if slot.get("acquisition_mode", "ai_generate") == "ai_generate" else "media"
        if n not in records or records[n][0] != kind:
            raise ValueError(f"slide {n} main: missing {MANIFESTS[kind]} record")
        _, row = records.pop(n)
        try:
            converted = _prove_image(deck, kind, slot, row, supplied.pop(n, {}), missing)
            if converted.get("relative_path"):
                bind_svg(deck, page)
                if n in expected:
                    expected[n][_sha(_file(deck, row["relative_path"]).read_bytes())] += 1
        except (ValueError, OSError, KeyError, TypeError, fetch_media.FetchMediaError,
                generate_assets.ProviderFailure) as exc:
            raise ValueError(f"slide {n} main {MANIFESTS[kind]}: {exc}") from exc
        changes[kind]["after"].append(converted)
    if supplied:
        raise ValueError(f"Unexpected migration input for slides {sorted(supplied)}")
    if records:
        raise ValueError(f"Unexpected legacy image records on slides {sorted(records)}")
    package = (deck / "05_qa" / report["pptx_path"]).resolve()
    check_embedded(package, list(expected), expected)
    for record, kind in [(report, "pptx"), (report, "contact_sheet"), *((p, "png") for p in report["pages"])]:
        path = (deck / "05_qa" / record[f"{kind}_path"]).resolve()
        if record.get(f"{kind}_sha256") and file_digest(path) != record[f"{kind}_sha256"]:
            raise ValueError(f"qa_report: {path.name} differs from recorded {kind}_sha256")
    return dict(status="needs_input" if missing else "preview", read_only=True, can_apply=False,
                can_sign_off=False, contracts=contracts, manifests=changes, pages=pages,
                missing=missing, reapprove=["gate1", "gate2"], errors=[])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("deck", type=Path)
    parser.add_argument("--inputs", help="Project-relative file providing original media and generation model")
    parser.add_argument("--json", action="store_true")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true")
    action.add_argument("--recover", action="store_true")
    action.add_argument("--rollback", metavar="BATCH")
    parser.add_argument("--tool-version", help="Registered 1.1 revision required for rollback")
    parser.add_argument("--development", action="store_true", help="Target is an isolated rehearsal copy")
    args = parser.parse_args(argv)
    try:
        deck = args.deck.resolve()
        if args.apply or args.recover or args.rollback is not None:
            from scripts.slot_migration_transaction import execute
            result = execute(deck, development=args.development, apply=args.apply, inputs=args.inputs,
                             rollback=args.rollback, tool=args.tool_version, recover=args.recover)
        else:
            result = project_changes(deck, args.inputs)
    except MigrationClosed as exc:
        result = {"status": "closed", "read_only": True, "errors": [str(exc)], "can_sign_off": False}
    except (ValueError, OSError, KeyError, TypeError, RuntimeError, etree.XMLSyntaxError,
            BadZipFile, PackageNotFoundError) as exc:
        result = {"status": "blocked", "errors": [str(exc)], "can_sign_off": False}
    print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2))
    return 2 if result["status"] == "closed" else int(bool(result["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
