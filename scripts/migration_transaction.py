"""Project-local migration journal and the registered 1.0 → 1.1 conversion."""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
import json
import os
from pathlib import Path
import re
import shutil
from uuid import uuid4

from jsonschema import Draft202012Validator

from scripts.project_lock import exclusive
from scripts.project_io import atomic, file_digest, local, read
from scripts.contract_versions import CONTRACTS, CURRENT, FILES, schema_dir
from scripts.release_registry import release_bytes, require_release


LEGACY_TOOL = "8c08936eebcc9860e7bf0c8a60214e7d494a9db1"
PROJECT = ("06_output", "05_qa", "04_slides", "03_spec.json", "02_outline.json", "01_sources", "00_raw")
ACTIVE = "06_output/.migration-active.json"
REVIEW = "06_output/review"


_RESETS = {
    "outline": ("approved_by_user", False),
    "spec": ("pilot_approved_by_user", False),
    "qa_report": ("status", "pending_visual_review"),
}


def _invalid_constant(value):
    raise ValueError(f"Invalid JSON number {value}")


def _read(deck: Path, file: str):
    path = deck / file
    if not path.is_relative_to(deck) or path.resolve() != path:
        raise ValueError(f"PATH: file must be inside the project without redirection: {file}")
    data = json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=_invalid_constant)
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data


def _schema(kind: str, version: str):
    root = schema_dir(version)
    return json.loads((root / f"{kind}.schema.json").read_text(encoding="utf-8"))


def _change(path, before, after):
    return {"path": path, "before": before, "after": after}


def _new_fields(old, new, prefix="$"):
    """Report schema additions once, independent of the number of slides."""
    previous = old.get("properties", {})
    for key, field in new.get("properties", {}).items():
        path = f"{prefix}.{key}"
        if key not in previous:
            yield path
        else:
            yield from _new_fields(previous[key], field, path)
    if "items" in old and "items" in new:
        yield from _new_fields(old["items"], new["items"], prefix + "[]")


def _validate_inputs(supplied, documents):
    """Only accept user facts keyed by original page and block, never approvals."""
    properties = _schema("outline", CURRENT)["properties"]
    claims = properties["slides"]["items"]["properties"]["required_claims"]
    design = _schema("spec", CURRENT)["properties"]["slides"]["items"]["properties"]
    block_fields = design["blocks"]["items"]["properties"]
    block = {
        "type": "object", "additionalProperties": False, "required": ["block_id", "evidence"],
        "properties": {
            "block_id": {"type": "string", "pattern": r"\S"},
            "evidence": block_fields.get("evidence", claims),
        },
    }
    page = {
        "type": "object", "additionalProperties": False, "required": ["slide_number"],
        "properties": {
            "slide_number": {"type": "integer", "minimum": 1},
            "required_claims": claims, "blocks": {"type": "array", "items": block},
            "layout_decision": design.get("layout_decision", {
                "type": "object", "required": ["reason"], "additionalProperties": False,
                "properties": {"reason": {"type": "string", "pattern": r"\S"},
                               "method": {"type": "string", "pattern": r"\S"}},
            }),
        },
    }
    schema = {
        "type": "object", "additionalProperties": False,
        "properties": {
            "pages": {"type": "array", "items": page},
            "build_purpose": {"enum": ["pilot", "preview", "final"]},
            "source_decisions": properties["source_decisions"],
        },
    }
    for error in Draft202012Validator(schema).iter_errors(supplied):
        raise ValueError(f"{error.json_path}: {error.message}")

    seen, ids = set(), set()
    for entry in supplied.get("pages", []):
        n = entry["slide_number"]
        if type(n) is not int or n > len(documents["outline"]["slides"]) or n in seen:
            raise ValueError(f"Unknown or duplicate slide_number {n}")
        seen.add(n)
        sources = documents["outline"]["slides"][n - 1]["source_refs"]
        local_claims = {}
        for claim in entry.get("required_claims", []):
            if claim["source_id"] not in sources or claim["claim_id"] in ids:
                raise ValueError(f"slide {n}: unknown source_id or duplicate claim_id {claim['claim_id']}")
            local_claims[claim["claim_id"]] = claim
            ids.add(claim["claim_id"])
        available = {b["block_id"] for b in documents["spec"]["slides"][n - 1]["blocks"]}
        for link in entry.get("blocks", []):
            if link["block_id"] not in available:
                raise ValueError(f"slide {n}: unknown or duplicate block_id {link['block_id']}")
            available.remove(link["block_id"])
            # An absent claim list is an actionable omission, even if the author
            # supplied evidence. Never reconstruct the list from block text.
            if not entry.get("required_claims"):
                continue
            for item in link["evidence"]:
                cid = item["claim_id"]
                claim = local_claims.pop(cid, None)
                if not claim:
                    raise ValueError(f"slide {n}: unknown or duplicate evidence claim_id {cid}")
                for key, value in claim.items():
                    if item.get(key) != value:
                        raise ValueError(f"slide {n} claim {cid}: incompatible evidence field {key}")


def _plan_inputs(documents, supplied, result):
    contracts, missing = result["contracts"], result["missing"]
    purpose = result["build_purpose"] = supplied.get("build_purpose")
    if purpose is None:
        missing.append({"contract": "qa_report", "path": "$.purpose",
                        "reason": "明确旧包的构建用途，不能按文件名或页数推断。"})
    else:
        contracts["qa_report"]["changes"].append(_change("$.purpose", None, purpose))
    if "source_decisions" in supplied:
        contracts["outline"]["changes"].append(
            _change("$.source_decisions", None, supplied["source_decisions"]))

    pages = {p["slide_number"]: p for p in supplied.get("pages", [])}
    for i, (slide, design) in enumerate(zip(documents["outline"]["slides"],
                                            documents["spec"]["slides"], strict=True)):
        n = slide["slide_number"]
        prefix = f"$.slides[{i}]"
        page = pages.get(n, {})
        factual = slide["source_refs"] and slide["page_type"] not in {
            "cover", "ending", "section_divider", "toc"
        }
        claims = page.get("required_claims", [])
        has_evidence = any(b["evidence"] for b in page.get("blocks", []))
        if claims:
            contracts["outline"]["changes"].append(_change(prefix + ".required_claims", None, claims))
        elif factual or has_evidence:
            missing.append({"contract": "outline", "path": prefix + ".required_claims",
                            "slide_number": n, "reason": "逐项登记出处、数字、单位、时间范围及限制。"})

        def need(field, reason):
            missing.append({"contract": "spec", "path": prefix + "." + field, "slide_number": n,
                            "planned": "$.slides[]." + field not in contracts["spec"]["new_fields"],
                            "reason": reason})

        changes = contracts["spec"]["changes"]
        if "template_layout_ref" not in design:
            changes.append(_change(prefix + ".template_layout_ref", None, ""))
        if "layout_decision" in page:
            changes.append(_change(prefix + ".layout_decision", None, page["layout_decision"]))
        else:
            need("layout_decision", "提供选用的版式及理由。")
        blocks = {b["block_id"]: b for b in page.get("blocks", [])}
        linked = set()
        for j, block in enumerate(design["blocks"]):
            evidence = blocks.get(block["block_id"], {}).get("evidence", [])
            if evidence and claims:
                changes.append(_change(f"{prefix}.blocks[{j}].evidence", None, evidence))
                linked.update(e["claim_id"] for e in evidence)
        unlinked = [claim["claim_id"] for claim in claims if claim["claim_id"] not in linked]
        if unlinked or (factual and not claims and not has_evidence):
            need("blocks[].evidence", "按原页将必留项关联到内容块。" + " ".join(unlinked))
    result.update(status="needs_input" if missing else "preview", reapprove=["gate1", "gate2"])


def preview_migration(deck: Path, *, inputs: str | None = None) -> dict:
    """Inspect known project paths only. No migration artifacts are created."""
    root = deck.resolve()
    contracts, documents, errors = {}, {}, []
    result = {"read_only": True, "can_sign_off": False, "can_apply": False,
              "status": "invalid", "contracts": contracts, "build_purpose": None,
              "missing": [], "reapprove": [], "errors": errors}
    for file, kind in FILES.items():
        entry = contracts[kind] = {"file": file, "current_version": None,
                                   "target_version": CURRENT, "changes": [], "action": "inspect",
                                   "new_fields": []}
        try:
            doc = _read(root, file)
            version = doc.get("schema_version")
            entry["current_version"] = version
            if not isinstance(version, str) or version not in ("1.0", CURRENT):
                raise ValueError(f"unsupported $.schema_version {version!r}")
            documents[kind] = doc
            schema = _schema(kind, version)
            for issue in Draft202012Validator(schema).iter_errors(doc):
                errors.append(f"{file} {issue.json_path}: {issue.message}")
            if version != CURRENT:
                entry["new_fields"] = sorted(_new_fields(schema, _schema(kind, CURRENT)))
                field, reset = _RESETS[kind]
                entry["action"] = "archive_and_rerender" if kind == "qa_report" else "reapprove"
                entry["changes"] = [_change("$.schema_version", version, CURRENT),
                                    _change(f"$.{field}", doc.get(field), reset)]
        except (OSError, ValueError, RuntimeError) as exc:
            errors.append(f"{file}: {exc}")
    versions = {doc["schema_version"] for doc in documents.values()}
    if len(versions) > 1:
        result["status"] = "conflict"
        errors.append("VERSION_MISMATCH: " + ", ".join(
            f"{entry['file']}={entry['current_version']}" for entry in contracts.values()))
    if errors:
        return result
    outline, spec = documents["outline"], documents["spec"]
    if outline["project_slug"] != spec["project_slug"]:
        errors.append("PROJECT_MISMATCH: 02_outline.json and 03_spec.json have different project_slug")
    expected = list(range(1, outline["target_slide_count"] + 1))
    for kind, file in (("outline", "02_outline.json"), ("spec", "03_spec.json")):
        if [p["slide_number"] for p in documents[kind]["slides"]] != expected:
            errors.append(f"PAGE_MISMATCH: {file} slide_number sequence differs from target_slide_count")
    for page in spec["slides"]:
        block_ids = set()
        for block in page["blocks"]:
            bid = block["block_id"]
            if not bid.strip() or bid in block_ids:
                errors.append(f"03_spec.json slide {page['slide_number']}: empty or duplicate block_id {bid!r}")
            block_ids.add(bid)
    if errors:
        return result
    if versions == {CURRENT}:
        result["status"] = "current"
        result["build_purpose"] = documents["qa_report"].get("purpose")
        return result
    try:
        supplied = _read(root, inputs) if inputs else {}
        _validate_inputs(supplied, documents)
        _plan_inputs(documents, supplied, result)
    except (OSError, ValueError, RuntimeError) as exc:
        errors.append(f"Migration inputs: {exc}")
    return result


def _check_documents(deck, docs):
    from scripts.claim_evidence import check_claim_plan
    from scripts.outline_approval import gate1_content
    from scripts.plan_validation import check_layout_plan
    from scripts.slide_inputs import check_page

    for name, data in docs.items():
        for issue in Draft202012Validator(_schema(name, CURRENT)).iter_errors(data):
            raise ValueError(f"{name} {issue.json_path}: {issue.message}")
    outline, spec = docs["outline"], docs["spec"]
    gate1_content(deck, outline)
    errors = check_claim_plan(outline, spec) + check_layout_plan(spec)
    if errors:
        raise ValueError(" | ".join(errors))
    for page, original in zip(spec["slides"], outline["slides"], strict=True):
        check_page(page, original, None)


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


def check_stage(stage):
    """Require structural validation of every staged contract before changing live files."""
    from scripts import validate

    issues = validate.validate_outline(stage / "02_outline.json")
    issues.extend(e for e in validate.validate_spec(stage / "03_spec.json") if e.code != "OUTLINE_UNAPPROVED")
    issues.extend(validate.validate_qa(stage, allow_pending=True))
    if issues:
        raise ValueError(" | ".join(f"{e.code}: {e.message}" for e in issues))


def _new_batch(pointer, before, tools):
    deck = pointer.parent.parent
    batch = local(pointer.parent / uuid4().hex)
    batch.mkdir(parents=True)
    _copy_tree(deck, batch / "before", before)
    for version in tools:
        directory = CONTRACTS / f"v{version}"
        dest = batch / "schemas" / version
        dest.mkdir(parents=True)
        for kind in FILES.values():
            shutil.copyfile(directory / f"{kind}.schema.json", dest / f"{kind}.schema.json")
    return batch


def _prepare(deck, inputs, _before):
    plan = preview_migration(deck, inputs=inputs)
    docs, assets = _projected(deck, plan)
    return plan, partial(_stage, deck, docs, assets)


def _stage(deck, docs, assets, batch):
    stage = batch / "stage"
    for name in assets:
        target = local(stage / name)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local(batch / "before" / name), target)
    for name, kind in FILES.items():
        atomic(stage / name, docs[kind])
    staged = {kind: _read(stage, name) for name, kind in FILES.items()}
    _check_documents(deck, staged)
    check_stage(stage)


def _publish_batch(deck, batch, tools, plan, before):
    """Expose a recoverable journal only after staging and validating the full plan."""
    if before != _inventory(deck):
        raise ValueError("Project changed while preparing migration")
    manifest = {"batch_id": batch.name, "tools": tools,
                "plan": plan, "before": before, "stage": _inventory(batch / "stage"),
                "schemas": _inventory(batch, ("schemas",))}
    atomic(batch / "manifest.json", manifest)
    state = {"batch_id": batch.name, "phase": "applying",
             "manifest_sha256": file_digest(batch / "manifest.json")}
    atomic(batch.parent / "current.json", state)
    return state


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


def without_reviews(inventory):
    return {name: value for name, value in inventory.items()
            if name != REVIEW and not name.startswith(REVIEW + "/")}


def _require_binding(deck, state, active):
    marker = local(deck / active)
    if not marker.is_file() or read(marker) != _binding(state):
        raise ValueError("Mismatched active project and migration batch")


def _apply_batch(deck, batch, state, active, before, stage):
    """Publish only the verified delta. Both inputs describe entire managed trees."""
    live = _inventory(deck)
    if active in live:
        _require_binding(deck, state, active)
        live.pop(active)
    retired = local(batch / "retired" / REVIEW)
    if retired.exists():
        if REVIEW in live:
            raise ValueError("Unexpected live approval during migration")
        live.update(_inventory(batch / "retired", (REVIEW,)))
    writes = {name: value for name, value in stage.items() if name not in before or before[name] != value}
    # On interruption the project may contain either complete version of each changed file.
    for name, value in writes.items():
        if name in live and live[name] == value:
            if name in before:
                live[name] = before[name]
            else:
                del live[name]
    if live != before:
        raise ValueError("Live project changed since the preview. Cannot resume.")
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
    atomic(marker, _binding(state))
    marker_sha256 = file_digest(marker)
    marker.replace(local(deck / active))
    if _inventory(deck) != {**stage, active: marker_sha256}:
        raise ValueError("Published project differs from verified migration stage")
    atomic(batch.parent / "current.json", {**state, "phase": "active"})
    return _result("applied", batch)


def restore_copy(batch, inventory):
    """A crash before rolling_back can leave an untrusted partial restore."""
    restore = local(batch / "restore")
    if restore.exists():
        restore.rename(local(batch / f"abandoned-restore-{uuid4().hex}"))
    _copy_tree(batch / "before", restore, inventory)
    return restore


def _start_rollback(deck, batch, state, manifest):
    if preview_migration(deck)["status"] != "current":
        raise ValueError("Only a consistent upgraded project can be rolled back")
    old = batch / "before"
    if _read(old, "02_outline.json")["project_slug"] != _read(deck, "02_outline.json")["project_slug"]:
        raise ValueError("Snapshot belongs to a different project")
    restore = restore_copy(batch, manifest["before"])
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
    return _publish_rollback(deck, batch, state)


def _publish_rollback(deck, batch, state):
    snapshot = {"batch_id": batch.name, "active": _inventory(deck), "restore": _inventory(batch / "restore")}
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


@dataclass(frozen=True)
class _Migration:
    """The schema-specific parts of an upgrade. Journal transitions are shared."""
    directory: str
    active: str
    source_version: str
    prepare: Callable[[Path, str | None, dict], tuple[dict, Callable[[Path], None]]]
    start_rollback: Callable[[Path, Path, dict, dict], dict]
    preview: Callable[[Path], dict]


def _journal_state(pointer):
    if not pointer.exists():
        return None
    state = read(pointer)
    if not isinstance(state, dict):
        raise ValueError("Invalid migration journal")
    return state


def _run_migration(deck, migration, tools, *, apply, inputs, rollback, tool, recover, recovery="--recover"):
    pointer = local(deck / migration.directory / "current.json")
    state = _journal_state(pointer)
    preparing = apply and (state is None or state["phase"] == "rolled_back")
    legacy = migration.source_version == "1.0"
    if preparing:
        before = _inventory(deck)
        if migration.active in before:
            raise ValueError("Conflicting active migration batch")
        plan, populate = migration.prepare(deck, inputs, before)
    elif state is None:
        raise ValueError("No migration batch to restore")
    # Both upgrades share one lock outside the trees exchanged on rollback.
    # Read-only previews and invalid first attempts never create a lock file.
    with exclusive(deck / ".migration.lock"):
        if _journal_state(pointer) != state:
            raise ValueError("Migration batch changed during preparation")
        if preparing:
            if legacy and state is not None:
                _verified_batch(pointer, state, tools)
            batch = _new_batch(pointer, before, tools)
            populate(batch)
            state = _publish_batch(deck, batch, tools, plan, before)
        batch, data = _verified_batch(pointer, state, tools)
        if state["phase"] == "active":
            _require_binding(deck, state, migration.active)
        if rollback is not None:
            if rollback != batch.name or tool != tools[migration.source_version]:
                raise ValueError("Expected current batch ID and matching legacy tool revision")
            if state["phase"] == "active":
                state = migration.start_rollback(deck, batch, state, data)
            elif state["phase"] != "rolled_back":
                raise ValueError(f"Incomplete migration. Use {recovery}")
        if state["phase"] == "rolling_back" and (recover or rollback is not None):
            return _rollback(deck, batch, state)
        if state["phase"] == "rolled_back":
            if not legacy:
                migration.preview(deck)
            return _result("rolled_back", batch)
        if state["phase"] == "active" and migration.preview(deck)["status"] == "current":
            return _result("current", batch)
        if state["phase"] == "applying" and (preparing or recover):
            stage = data["stage"]
            if legacy:
                # A 1.1 stage contains the three replacements plus read-only QA assets.
                stage = without_reviews(data["before"])
                stage.update({name: data["stage"][name] for name in FILES})
            return _apply_batch(deck, batch, state, migration.active, data["before"], stage)
        raise ValueError(f"Incomplete migration. Use {recovery}")


def _require_action(apply, rollback, recover):
    if sum((apply is True, rollback is not None, recover is True)) != 1:
        raise ValueError("Expected exactly one explicit migration action")


def execute(deck: Path, *, apply=False, inputs=None, rollback=None, tool=None, recover=False):
    _require_action(apply, rollback, recover)
    tools = {"1.0": LEGACY_TOOL, CURRENT: require_release()}
    migration = _Migration(".migration", ACTIVE, "1.0", _prepare, _start_rollback, preview_migration)
    return _run_migration(deck, migration, tools, apply=apply, inputs=inputs, rollback=rollback,
                          tool=tool, recover=recover)
