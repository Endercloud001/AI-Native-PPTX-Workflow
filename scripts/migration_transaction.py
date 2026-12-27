"""Reversible project-local contract migration using the registered 1.1 tool."""
from __future__ import annotations

from collections import Counter
import os
from pathlib import Path
import re
import shutil
from uuid import uuid4

from jsonschema import Draft202012Validator

from scripts import validate
from scripts.approvals import atomic, gate1_content, local, read
from scripts.claim_evidence import check_claim_plan
from scripts.contract_versions import CONTRACTS, CURRENT, FILES
from scripts.layout_decision import check_layout_plan
from scripts.migrate_deck import _read, _schema, preview_migration
from scripts.release_evidence import _check_page, file_digest
from scripts.release_registry import release_bytes, require_release


LEGACY_TOOL = "8c08936eebcc9860e7bf0c8a60214e7d494a9db1"
PROJECT = ("06_output", "05_qa", "04_slides", "03_spec.json", "02_outline.json", "01_sources", "00_raw")
ACTIVE = "06_output/.migration-active.json"


def _check_documents(deck, docs):
    for name, data in docs.items():
        for issue in Draft202012Validator(_schema(name, CURRENT)).iter_errors(data):
            raise ValueError(f"{name} {issue.json_path}: {issue.message}")
    outline, spec = docs["outline"], docs["spec"]
    gate1_content(deck, outline)
    errors = check_claim_plan(outline, spec) + check_layout_plan(spec)
    if errors:
        raise ValueError(" | ".join(errors))
    for page, original in zip(spec["slides"], outline["slides"], strict=True):
        _check_page(page, original, None)


def _qa_assets(deck, report, slide_count, purpose):
    pages = report["pages"]
    if report["slide_count"] != len(pages):
        raise ValueError("qa_report COUNT: page count differs from slide_count")
    numbers = [page["slide_number"] for page in pages]
    if (numbers != sorted(set(numbers)) or max(numbers) > slide_count or
            (purpose == "final" and numbers != list(range(1, slide_count + 1)))):
        raise ValueError("qa_report SEQUENCE: wrong original page numbers")
    if any(not page["non_blank"] for page in pages):
        raise ValueError("qa_report BLANK_PAGE")
    counts = Counter(issue["severity"] for page in pages for issue in page["issues"])
    if (counts["P0"] != report["p0_count"] or counts["P1"] != report["p1_count"] or
            (counts["P0"] and report["status"] == "passed")):
        raise ValueError("qa_report: incorrect historic issue counts or status")
    paths = set()
    for entry, field, folder in [(report, "pptx_path", "06_output"),
                                 (report, "contact_sheet_path", "05_qa"),
                                 *((page, "png_path", "05_qa") for page in pages)]:
        # Constrain the lexical path *before* testing existence or resolving links.
        target = Path(os.path.normpath(deck / "05_qa" / entry[field]))
        if (not target.is_relative_to(deck / folder) or target.is_relative_to(deck / "06_output/review")
                or target.resolve() != target or not target.is_file() or target in paths):
            raise ValueError(f"qa_report {field}: missing, duplicate or unsafe reference {entry[field]!r}")
        paths.add(target)
        entry[field] = Path(os.path.relpath(target, deck / "05_qa")).as_posix()
    return [path.relative_to(deck) for path in paths]


def _projected(deck, plan):
    if plan["status"] != "preview":
        missing = [f"{m['path']}: {m['reason']}" for m in plan["missing"]]
        raise ValueError(" | ".join(plan["errors"] + missing) or "Expected a complete 1.0 preview")
    docs = {kind: _read(deck, name) for name, kind in FILES.items()}
    report = docs["qa_report"]
    assets = _qa_assets(deck, report, len(docs["outline"]["slides"]), plan["build_purpose"])
    # Paths come exclusively from preview_migration's own fixed field vocabulary.
    for kind, entry in plan["contracts"].items():
        for change in entry["changes"]:
            parts = re.findall(r"\w+", change["path"])
            target = docs[kind]
            for step in parts[:-1]:
                target = target[int(step) if step.isdigit() else step]
            target[parts[-1]] = change["after"]
    for field in ("reviewed_at", "visual_review_summary", "static_warnings"):
        report.pop(field, None)
    for page in report["pages"]:
        page["issues"] = []
    report["p0_count"] = report["p1_count"] = 0
    _check_documents(deck, docs)
    return docs, assets


def _archive_root(root):
    """Use Windows extended paths for nested snapshots, retaining link checks."""
    if os.name != "nt":
        return root
    absolute = str(root.absolute())
    if absolute.startswith("\\\\?\\"):
        return local(root)
    if absolute.startswith("\\\\"):
        return local(Path("\\\\?\\UNC\\" + absolute[2:]))
    return local(Path("\\\\?\\" + absolute))


def _inventory(root, names=PROJECT):
    """Walk only managed roots. Resolve each entry before descending into it."""
    root = _archive_root(root)
    entries = {}

    def visit(path):
        local(path)
        name = path.relative_to(root).as_posix()
        if path.is_dir():
            entries[name] = None
            for child in path.iterdir():
                visit(child)
        elif path.is_file():
            entries[name] = file_digest(path)
        else:
            raise ValueError(f"Unsupported project entry: {name}")

    for name in names:
        path = local(root / name)
        if path.exists():
            visit(path)
    return entries


def _copy_tree(source, destination, inventory):
    source, destination = _archive_root(source), _archive_root(destination)
    for name, fingerprint in inventory.items():
        target = local(destination / name)
        if fingerprint is None:
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(local(source / name), target)
    if _inventory(destination) != inventory:
        raise ValueError("Snapshot differs from the original project")


def _prepare(deck, plan, docs, assets, tools):
    before = _inventory(deck)
    if ACTIVE in before:
        raise ValueError("Conflicting active migration batch")
    batch = local(deck / ".migration" / uuid4().hex)
    batch.mkdir(parents=True)
    _copy_tree(deck, batch / "before", before)
    for version in tools:
        directory = CONTRACTS / f"v{version}"
        dest = batch / "schemas" / version
        dest.mkdir(parents=True)
        for kind in FILES.values():
            shutil.copyfile(directory / f"{kind}.schema.json", dest / f"{kind}.schema.json")
    stage = batch / "stage"
    for name in assets:
        target = local(stage / name)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local(batch / "before" / name), target)
    for name, kind in FILES.items():
        atomic(stage / name, docs[kind])
    staged = {kind: _read(stage, name) for name, kind in FILES.items()}
    _check_documents(deck, staged)
    issues = validate.validate_outline(stage / "02_outline.json")
    issues.extend(e for e in validate.validate_spec(stage / "03_spec.json") if e.code != "OUTLINE_UNAPPROVED")
    issues.extend(validate.validate_qa(stage, allow_pending=True))
    if issues:
        raise ValueError(" | ".join(f"{e.code}: {e.message}" for e in issues))
    if before != _inventory(deck):
        raise ValueError("Project changed while preparing migration")
    manifest = {"batch_id": batch.name, "tools": tools,
                "plan": plan, "before": before, "stage": _inventory(stage),
                "schemas": _inventory(batch, ("schemas",))}
    atomic(batch / "manifest.json", manifest)
    state = {"batch_id": batch.name, "phase": "applying",
             "manifest_sha256": file_digest(batch / "manifest.json")}
    atomic(batch.parent / "current.json", state)
    return batch, state


def _result(status, batch):
    return {"status": status, "batch_id": batch.name, "can_sign_off": False, "errors": []}


def _verified_batch(pointer, state, tools):
    token = state["batch_id"]
    if not re.fullmatch(r"[a-f0-9]{32}", token):
        raise ValueError("Invalid batch identifier")
    batch = local(pointer.parent / token)
    manifest = batch / "manifest.json"
    if file_digest(manifest) != state["manifest_sha256"]:
        raise ValueError("Migration manifest changed")
    data = read(manifest)
    if (data["batch_id"] != token or data["tools"] != tools
            or _inventory(batch, ("schemas",)) != data["schemas"]):
        raise ValueError("Mismatched migration batch, contracts or tool versions")
    for version in tools:
        directory = CONTRACTS / f"v{version}"
        for kind in FILES.values():
            name = f"{kind}.schema.json"
            # _inventory above verifies every original byte in the archive.
            archived = batch / "schemas" / version / name
            if release_bytes(archived) != release_bytes(directory / name):
                raise ValueError(f"Different {version} contract: {name}")
    for folder in ("before", "stage"):
        if _inventory(batch / folder) != data[folder]:
            raise ValueError(f"Damaged {folder} snapshot in batch {token}")
    return batch, data


def _binding(state):
    return {"batch_id": state["batch_id"], "manifest_sha256": state["manifest_sha256"]}


def _require_binding(deck, state):
    marker = local(deck / ACTIVE)
    if not marker.is_file() or read(marker) != _binding(state):
        raise ValueError("Mismatched active project and migration batch")


def _apply(deck, batch, state, tools):
    pointer = batch.parent / "current.json"
    _, data = _verified_batch(pointer, state, tools)
    live = _inventory(deck)
    if ACTIVE in live:
        _require_binding(deck, state)
        live.pop(ACTIVE)
    review = "06_output/review"
    retired = batch / "retired" / review
    if retired.exists():
        if (deck / review).exists():
            raise ValueError("Unexpected active review during migration")
        live.update(_inventory(batch / "retired", (review,)))
    for name in FILES:
        if live.get(name) == data["stage"][name]:
            live[name] = data["before"][name]
    if live != data["before"]:
        raise ValueError("Live project changed since the preview. Cannot resume.")
    if review in live and not retired.exists():
        retired.parent.mkdir(parents=True, exist_ok=True)
        local(deck / review).replace(local(retired))
    for name in FILES:
        target = local(deck / name)
        if file_digest(target) == data["stage"][name]:
            continue
        tmp = local(batch / "next.tmp")
        shutil.copyfile(local(batch / "stage" / name), tmp)
        if file_digest(tmp) != data["stage"][name] or file_digest(target) != data["before"][name]:
            raise ValueError(f"Changed migration input: {name}")
        tmp.replace(target)
    if any(file_digest(deck / name) != data["stage"][name] for name in FILES):
        raise ValueError("Migration output differs from staged batch")
    atomic(deck / ACTIVE, _binding(state))
    atomic(pointer, {**state, "phase": "active"})
    return _result("applied", batch)


def _start_rollback(deck, batch, state, manifest):
    if preview_migration(deck)["status"] != "current":
        raise ValueError("Only a consistent upgraded project can be rolled back")
    restore = local(batch / "restore")
    old = batch / "before"
    if _read(old, "02_outline.json")["project_slug"] != _read(deck, "02_outline.json")["project_slug"]:
        raise ValueError("Snapshot belongs to a different project")
    _copy_tree(old, restore, manifest["before"])
    # The original approvals and QA are untouched in before/. Even the old tool
    # must see a pending report and two unapproved documents in the live tree.
    for name, kind in FILES.items():
        doc = _read(restore, name)
        if kind == "qa_report":
            doc["status"] = "pending_visual_review"
            doc.pop("reviewed_at", None)
            doc.pop("visual_review_summary", None)
        else:
            doc["approved_by_user" if kind == "outline" else "pilot_approved_by_user"] = False
        if issue := next(Draft202012Validator(_schema(kind, "1.0")).iter_errors(doc), None):
            raise ValueError(f"{name}: {issue.message}")
        atomic(restore / name, doc)
    snapshot = {"batch_id": batch.name, "active": _inventory(deck), "restore": _inventory(restore)}
    atomic(batch / "rollback.json", snapshot)
    state = {**state, "phase": "rolling_back", "rollback_sha256": file_digest(batch / "rollback.json")}
    atomic(batch.parent / "current.json", state)
    return state


def _rollback(deck, batch, state):
    if file_digest(batch / "rollback.json") != state["rollback_sha256"]:
        raise ValueError("Rollback manifest changed")
    snapshot = read(batch / "rollback.json")
    if snapshot["batch_id"] != batch.name:
        raise ValueError("Rollback batch differs from the selected migration")
    revoked, restore = local(batch / "revoked"), local(batch / "restore")
    moves = []
    for name in PROJECT:  # Retire 06_output, including all current batch pointers, first.
        current, saved, staged = (_inventory(root, (name,)) for root in (deck, revoked, restore))
        old, wanted = ({k: v for k, v in snapshot[key].items() if k.split("/")[0] == name}
                       for key in ("active", "restore"))
        if (current, saved, staged) == (wanted, old, {}):
            continue
        if (current, saved, staged) == (old, {}, wanted):
            if old:
                moves.append((deck / name, revoked / name))
        elif (current, saved, staged) != ({}, old, wanted):
            raise ValueError(f"{name}: data changed during rollback")
        if wanted:
            moves.append((restore / name, deck / name))
    revoked.mkdir(exist_ok=True)
    for source, target in moves:
        if local(target).exists():
            raise ValueError(f"Refusing to overwrite conflicting rollback destination {target}")
        local(source).replace(target)
    if _inventory(deck) != snapshot["restore"] or _inventory(revoked) != snapshot["active"]:
        raise ValueError("Restored files do not match the rollback batch")
    atomic(batch.parent / "current.json", {**state, "phase": "rolled_back"})
    return _result("rolled_back", batch)


def execute(deck: Path, *, apply=False, inputs=None, rollback=None, tool=None, recover=False):
    if sum((apply is True, rollback is not None, recover is True)) != 1:
        raise ValueError("Expected exactly one explicit migration action")
    tools = {"1.0": LEGACY_TOOL, CURRENT: require_release()}
    pointer = local(deck / ".migration/current.json")
    if pointer.exists():
        state = read(pointer)
        batch, data = _verified_batch(pointer, state, tools)
        if state["phase"] == "active":
            _require_binding(deck, state)
        if rollback is not None:
            if rollback != batch.name or tool != LEGACY_TOOL:
                raise ValueError("Expected current batch ID and matching legacy tool revision")
            if state["phase"] == "rolled_back":
                return _result("rolled_back", batch)
            if state["phase"] != "active":
                raise ValueError("Incomplete migration. Use --recover")
            return _rollback(deck, batch, _start_rollback(deck, batch, state, data))
        if recover and state["phase"] == "rolling_back":
            return _rollback(deck, batch, state)
        if recover and state["phase"] == "applying":
            return _apply(deck, batch, state, tools)
        if state["phase"] == "active" and preview_migration(deck)["status"] == "current":
            return _result("current", batch)
        if state["phase"] != "rolled_back":
            raise ValueError("Incomplete migration. Use --recover")
        if recover:
            return _result("rolled_back", batch)
    if recover or rollback is not None:
        raise ValueError("No migration batch to restore")
    plan = preview_migration(deck, inputs=inputs)
    docs, assets = _projected(deck, plan)
    batch, state = _prepare(deck, plan, docs, assets, tools)
    return _apply(deck, batch, state, tools)
