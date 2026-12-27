"""Journal a 1.2 upgrade separately from any previous 1.0 → 1.1 migration."""
from __future__ import annotations

from pathlib import Path
import shutil
from uuid import uuid4

from scripts import media_slots, migration_transaction as transaction, validate
from scripts.approvals import atomic, local, read
from scripts.contract_versions import CONTRACTS, CURRENT, DEVELOPMENT, FILES, require_current
from scripts.migrate_slots import MANIFESTS, bind_svg, project_changes, require_recovered
from scripts.release_evidence import file_digest
from scripts.release_registry import registered_11
from scripts.upgrade_registry import require_upgrade


ACTIVE = "06_output/.slot-migration-active.json"
REVIEW = "06_output/review"


def _without_reviews(inventory):
    return {name: value for name, value in inventory.items()
            if name != REVIEW and not name.startswith(REVIEW + "/")}


def _reset(root, version, *, pages=None):
    """Keep historical QA only as an unsigned structural record in the working tree."""
    outline, spec, qa = (read(root / name) for name in FILES)
    outline.update(schema_version=version, approved_by_user=False)
    spec.update(schema_version=version, pilot_approved_by_user=False)
    if pages is not None:
        for page, mapping in zip(spec["slides"], pages, strict=True):
            if "image_slot" in page:
                if page["image_slot"].get("resolved_asset_path"):
                    bind_svg(root, page, write=True)
                del page["image_slot"]
                page["image_slots"] = mapping["image_slots"]
    schema = read(CONTRACTS / f"v{version}/qa_report.schema.json")
    qa = {k: qa[k] for k in [*schema["required"], "purpose"]}
    qa.update(schema_version=version, status="pending_visual_review", p0_count=0, p1_count=0)
    fields = schema["properties"]["pages"]["items"]["required"]
    qa["pages"] = [{**{k: p[k] for k in fields}, "issues": []} for p in qa["pages"]]
    for name, doc in zip(FILES, (outline, spec, qa), strict=True):
        # Even a hard kill cannot leave an extra in-flight file inside the rollback inventory.
        temp = local(root.parent / "document.tmp")
        atomic(temp, doc)
        temp.replace(local(root / name))


def _check_stage(root):
    issues = validate.validate_outline(root / "02_outline.json")
    issues.extend(e for e in validate.validate_spec(root / "03_spec.json") if e.code != "OUTLINE_UNAPPROVED")
    issues.extend(validate.validate_qa(root, allow_pending=True))
    if issues:
        raise ValueError(" | ".join(f"{e.code}: {e.message}" for e in issues))
    spec = read(root / "03_spec.json")
    if spec["schema_version"] == DEVELOPMENT:
        report = read(root / "05_qa/qa_report.json")
        pages = [p["slide_number"] for p in report["pages"]]
        package = (root / "05_qa" / report["pptx_path"]).resolve()
        media_slots.check_media(root, spec, pages=pages, package=package)
        extra = [p["slide_number"] for p in spec["slides"]
                 if p.get("image_slots") and p["slide_number"] not in pages]
        if extra:
            media_slots.check_media(root, spec, pages=extra)


def _prepare(deck, tools, inputs):
    before = transaction._inventory(deck)
    if ACTIVE in before:
        raise ValueError("Orphaned active 1.2 batch")
    plan = project_changes(deck, inputs)
    if plan["status"] != "preview":
        raise ValueError(f"Expected a complete 1.1 preview. Missing inputs: {plan.get('missing', [])}")
    batch = local(deck / ".slot-migration" / uuid4().hex)
    batch.mkdir(parents=True)
    transaction._copy_tree(deck, batch / "before", before)
    for version in tools:
        dest = batch / "schemas" / version
        dest.mkdir(parents=True)
        for kind in FILES.values():
            name = f"{kind}.schema.json"
            shutil.copyfile(CONTRACTS / f"v{version}" / name, dest / name)
    stage = batch / "stage"
    transaction._copy_tree(batch / "before", stage, _without_reviews(before))
    _reset(stage, DEVELOPMENT, pages=plan["pages"])
    for kind, name in MANIFESTS.items():
        atomic(stage / name, {"schema_version": DEVELOPMENT, kind: plan["manifests"][kind]["after"]})
    _check_stage(stage)
    if before != transaction._inventory(deck):
        raise ValueError("Live project changed during staging")
    manifest = dict(batch_id=batch.name, tools=tools, plan=plan, before=before,
                    stage=transaction._inventory(stage), schemas=transaction._inventory(batch, ("schemas",)))
    atomic(batch / "manifest.json", manifest)
    state = dict(batch_id=batch.name, phase="applying", manifest_sha256=file_digest(batch / "manifest.json"))
    atomic(batch.parent / "current.json", state)
    return state


def _require_binding(deck, state):
    if read(deck / ACTIVE) != transaction._binding(state):
        raise ValueError("Mismatched active project and slot migration batch")


def _apply(deck, batch, state, data):
    live = transaction._inventory(deck)
    if ACTIVE in live:
        _require_binding(deck, state)
        live.pop(ACTIVE)
    retired = local(batch / "retired" / REVIEW)
    if retired.exists():
        if REVIEW in live:
            raise ValueError("Unexpected live approval during migration")
        live.update(transaction._inventory(batch / "retired", (REVIEW,)))
    before, stage = data["before"], data["stage"]
    writes = {name: value for name, value in stage.items() if name not in before or before[name] != value}
    # On interruption the project may contain either complete version of each changed file.
    for name, value in writes.items():
        if name in live and live[name] == value:
            if name in before:
                live[name] = before[name]
            else:
                del live[name]
    if live != before:
        raise ValueError("Live project changed during slot migration")
    if REVIEW in before and not retired.exists():
        retired.parent.mkdir(parents=True, exist_ok=True)
        local(deck / REVIEW).replace(retired)
    for name, value in sorted(writes.items()):
        target = local(deck / name)
        if value is None:
            target.mkdir(exist_ok=True)
            continue
        actual = file_digest(target) if target.exists() else None
        if actual == value:
            continue
        tmp = local(batch / "next.tmp")
        shutil.copyfile(local(batch / "stage" / name), tmp)
        actual = file_digest(local(target)) if target.exists() else None
        if actual != before.get(name) or file_digest(tmp) != value:
            raise ValueError(f"Changed migration input: {name}")
        tmp.replace(target)
    # A hard stop must not strand partial marker bytes inside the managed 06_output tree.
    marker = local(batch / "binding.tmp")
    atomic(marker, transaction._binding(state))
    marker.replace(local(deck / ACTIVE))
    if transaction._inventory(deck) != {**stage, ACTIVE: file_digest(deck / ACTIVE)}:
        raise ValueError("Published project differs from verified 1.2 stage")
    atomic(batch.parent / "current.json", {**state, "phase": "active"})
    return transaction._result("applied", batch)


def _start_rollback(deck, batch, state, data):
    old = batch / "before"
    # A cleaned or damaged 1.2 delivery can be retired. Reject a different project or mixed versions.
    require_current(deck)
    if any(read(deck / name)["schema_version"] != DEVELOPMENT
           or read(deck / name)["project_slug"] != read(old / name)["project_slug"]
           for name in ("02_outline.json", "03_spec.json")):
        raise ValueError("Expected the same upgraded project for rollback")
    restore = local(batch / "restore")
    if restore.exists():
        # The last attempt stopped before publishing the rolling_back pointer.
        # Keep its partial files outside the clean tree being verified now.
        restore.rename(local(batch / f"abandoned-restore-{uuid4().hex}"))
    transaction._copy_tree(old, restore, _without_reviews(data["before"]))
    _reset(restore, CURRENT)
    _check_stage(restore)
    snapshot = dict(batch_id=batch.name, active=transaction._inventory(deck), restore=transaction._inventory(restore))
    atomic(batch / "rollback.json", snapshot)
    state = {**state, "phase": "rolling_back", "rollback_sha256": file_digest(batch / "rollback.json")}
    atomic(batch.parent / "current.json", state)
    return state


def execute(deck: Path, *, development=False, apply=False, inputs=None, rollback=None, tool=None, recover=False):
    if sum((apply is True, rollback is not None, recover is True)) != 1:
        raise ValueError("Expected exactly one explicit migration action")
    tools = {CURRENT: registered_11(), DEVELOPMENT: "development"} if development is True else require_upgrade()
    recovery = "--development --recover" if development is True else "--recover"
    require_recovered(deck)
    pointer = local(deck / ".slot-migration/current.json")
    state = read(pointer) if pointer.exists() else None
    preparing = apply and (state is None or state["phase"] == "rolled_back")
    if preparing:
        state = _prepare(deck, tools, inputs)
    if state is None:
        raise ValueError("No 1.2 migration batch to restore")
    batch, data = transaction._verified_batch(pointer, state, tools)
    if state["phase"] == "active":
        _require_binding(deck, state)
    if rollback is not None:
        if rollback != batch.name or tool != tools[CURRENT]:
            raise ValueError("Expected the active batch and registered 1.1 tool revision")
        if state["phase"] == "active":
            state = _start_rollback(deck, batch, state, data)
        elif state["phase"] != "rolled_back":
            raise ValueError(f"Incomplete migration. Use {recovery}")
    if state["phase"] == "rolling_back" and (recover or rollback is not None):
        return transaction._rollback(deck, batch, state)
    if state["phase"] == "rolled_back":
        project_changes(deck)
        return transaction._result("rolled_back", batch)
    if state["phase"] == "active":
        if project_changes(deck)["status"] == "current":
            return transaction._result("current", batch)
    if state["phase"] == "applying" and (preparing or recover):
        return _apply(deck, batch, state, data)
    raise ValueError(f"Incomplete migration. Use {recovery}")
