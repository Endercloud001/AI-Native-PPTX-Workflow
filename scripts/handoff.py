"""Check original-page ownership and compare interruption records without granting sign-off."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import re
import sys

from PIL import Image

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.project_io import atomic, digest, file_digest, local, now, read
from scripts.contract_versions import require_current
from scripts.migration_transaction import _inventory, _verified_batch
from scripts.recover_delivery import inspect_delivery
from scripts.render_evidence import check_render
from scripts.release_registry import _git, registered_11, ROOT


STEPS = ("gate1", "gate2", "build", "render", "review", "deliver")
ROLES = {"coordinator", "researcher", "art_director", "critic", "author"}


def _text(data, field):
    if not isinstance(data, dict) or not isinstance(data.get(field), str) or not data[field].strip():
        raise ValueError(f"Missing {field}")
    return data[field].strip()


def _relative(name):
    if (not isinstance(name, str) or ":" in name or "\\" in name
            or any(not part or part.endswith((" ", ".")) for part in name.split("/"))):
        raise ValueError(f"Unsafe project path: {name}")
    return name


def _permissions(record, spec, ready, files, prior):
    pilots = set(spec["pilot_slides"])
    paths = {page["slide_number"]: "04_slides/" + page["output_svg"] for page in spec["slides"]}
    if any(type(n) is not int or path not in {f"04_slides/slide_{n:02d}.svg", f"04_slides/slide_{n:03d}.svg"}
           for n, path in paths.items()):
        raise ValueError("Unexpected original slide filename")
    people, owners, writes = {}, {}, {}
    for person in record["roles"]:
        role, actor = (_text(person, key) for key in ("role", "id"))
        _text(person, "model")
        if role not in ROLES or (role in people and role not in ("author", "art_director")):
            raise ValueError(f"Unknown or repeated role {role}")
        people.setdefault(role, []).append(actor)
        for field in ("pages", "writes"):
            if not isinstance(person.get(field), list):
                raise ValueError(f"{actor}: missing {field}")
        allowed = {"author": set(paths) - pilots if ready else set(),
                   "art_director": pilots}.get(role, set())
        for n in person["pages"]:
            if type(n) is not int or n not in allowed:
                raise ValueError(f"{role} {actor} cannot claim slide {n} (check Gate 2 and pilots)")
            if n in owners:
                raise ValueError(f"Duplicate slide {n}: {owners[n]} and {actor}")
            owners[n] = actor
        deletes = person.get("deletes", [])
        if not isinstance(deletes, list):
            raise ValueError(f"{actor}: invalid deletes")
        for name in person["writes"] + deletes:
            _relative(name)
            permitted = (
                name in {paths[n] for n in person["pages"]}
                or role == "researcher" and name.startswith("01_sources/")
                or role == "art_director" and name.startswith("04_slides/assets/")
                or role == "coordinator" and (
                    name in ("02_outline.json", "03_spec.json")
                    or name.startswith(("05_qa/", "06_output/"))))
            if not permitted or name.casefold() in writes:
                raise ValueError(f"{role} {actor}: unauthorized or duplicate write {name}")
            if name in deletes:
                if not prior or not prior["files"].get(name) or name in files:
                    raise ValueError(f"{actor}: cannot verify deletion of {name}")
            elif not files.get(name):
                raise ValueError(f"{actor}: missing declared write {name}")
            writes[name.casefold()] = actor
    required = ROLES - {"author"} if not ready or set(paths) == pilots else ROLES
    if missing := required - people.keys():
        raise ValueError(f"Missing roles: {sorted(missing)}")
    for role in ("coordinator", "author", "art_director", "researcher"):
        for actor in people.get(role, []):
            if people["critic"][0].casefold() == actor.casefold():
                raise ValueError(f"Independent critic conflicts with {role} {actor}")
    if missing := (set(paths) if ready else pilots) - owners.keys():
        raise ValueError(f"Unassigned slide {min(missing)}")
    return {str(n): owner for n, owner in owners.items()}, writes


def _research(deck, record, files, prior):
    person = next(p for p in record["roles"] if p["role"].strip() == "researcher")
    anchor = "01_sources/KEY_FACTS_ANCHOR.md"
    photo = _relative(_text(person, "counterexample"))
    if not files.get(anchor) or not (deck / anchor).read_text(encoding="utf-8-sig").strip():
        raise ValueError(f"Missing or empty research findings: {anchor}")
    if not photo.startswith("01_sources/") or not files.get(photo):
        raise ValueError(f"Missing counterexample: {photo}")
    for name in (anchor, photo):
        if name not in person["writes"] and not (prior and name in prior["research"]):
            raise ValueError(f"Missing researcher declaration: {name}")
    try:
        with Image.open(deck / photo) as image:
            image.load()
    except (OSError, Image.DecompressionBombError, ValueError) as exc:
        raise ValueError(f"Invalid counterexample: {photo}") from exc
    return {name: files[name] for name in (anchor, photo)}


def _metrics(record, previous):
    _text(record, "task_id")
    if not isinstance(record.get("roles"), list):
        raise ValueError("Missing roles")
    budget = record.get("revision_budget")
    if not isinstance(budget, dict):
        raise ValueError("Missing revision_budget")
    for obj, keys in ((record, ("active_seconds", "waiting_seconds")), (budget, ("limit", "used"))):
        for key in keys:
            if type(obj.get(key)) is not int or obj[key] < 0:
                raise ValueError(f"Missing or invalid {key}")
    if budget["used"] > budget["limit"]:
        raise ValueError("Exceeded revision_budget")
    if previous:
        old = previous["record"]
        if old["task_id"] != record["task_id"]:
            raise ValueError("Different task_id")
        for key in ("active_seconds", "waiting_seconds"):
            if record[key] < old[key]:
                raise ValueError(f"Cannot reset {key}")
        if budget["used"] < old["revision_budget"]["used"]:
            raise ValueError("Cannot reset revision_budget.used")


def _evidence(deck, files):
    def metadata(name, default=None):
        return read(deck / name) if name in files else default

    root = "06_output/review/"
    qa = metadata("05_qa/qa_report.json", {})
    fields = ("schema_version", "status", "purpose", "build_id", "render_id", "p0_count",
              "p1_count", "open_red_lines", "page_reviews")
    return {
        "gate1": metadata(root + "gate1/current.json"),
        "gate2": metadata(root + "gate2/current.json"),
        "build": metadata(root + "builds/current-final.json"),
        "latest_build": metadata(root + "builds/latest-final.json"),
        "render": metadata(root + "renders/current.json"),
        "qa": {field: qa[field] for field in fields if field in qa},
        "repairs": metadata(root + "repairs.json"),
        "history": metadata(root + "issue_history.json", {"events": [], "unresolved": {}}),
    }


def _head(deck, task):
    return local(deck / ".handoff" / "heads" / f"{digest(task)}.json")


def _prior(deck, task, before):
    if before is not None and not re.fullmatch("[0-9a-f]{64}", before):
        raise ValueError("Expected prior handoff ID")
    archive = local(deck / ".handoff")
    # Follow explicit links, never capture timestamps or directory iteration order.
    children = {}
    prior = None
    for path in archive.glob("*.json"):
        data = read(path)
        if digest(data) != path.stem:
            raise ValueError(f"Changed prior handoff record: {path.name}")
        if _text(data["record"], "task_id") != task:
            continue
        parent = data["previous"]
        if parent in children:
            raise ValueError(f"Conflicting prior handoff records for task_id {task}: {parent}")
        children[parent] = path.stem
        if path.stem == before:
            prior = data
    latest = None
    while latest in children:
        latest = children.pop(latest)
    if children:
        raise ValueError(f"Missing prior handoff for task_id {task}: {list(children)}")
    # A second copy of the tip detects deletion of the last (or only) snapshot.
    # Older archives have no index. Their links still enforce the latest ID.
    head = _head(deck, task)
    if head.exists() and (not latest or read(head) != dict(task_id=task, id=latest)):
        raise ValueError(f"Missing or changed prior handoff for task_id {task}: {head.name}")
    if before != latest:
        if latest is None:
            raise ValueError(f"No prior handoff for task_id {task}: {before}")
        raise ValueError(f"Expected latest --before {latest} for task_id {task}")
    return prior


def _migration(deck, old, new):
    """Verify the original release pair or a rehearsal of this exact project."""
    from scripts.upgrade_registry import registered_versions

    if (old["version"], new["version"]) != ("1.1", "1.2"):
        raise ValueError("Unsupported handoff migration")
    pointer = deck / ".slot-migration/current.json"
    state = read(pointer)
    batch_id = state["batch_id"]
    if not re.fullmatch("[a-f0-9]{32}", batch_id):
        raise ValueError("Invalid slot migration batch")
    record = read(pointer.parent / batch_id / "manifest.json")
    versions = ({"1.1": registered_11(), "1.2": "development"}
                if record["tools"]["1.2"] == "development" else registered_versions())
    batch, manifest = _verified_batch(pointer, state, versions)
    active = "06_output/.slot-migration-active.json"
    if (state["phase"] != "active" or manifest["before"] != old["files"]
            or {**manifest["stage"], active: file_digest(deck / active)} != new["files"]
            or new["recovery"]["next_step"] != "gate1"
            or new["evidence"]["qa"].get("status") != "pending_visual_review"):
        raise ValueError("Migration does not match before/after snapshots or reset approvals")
    return batch.name


def _changes(old, new, writes, migration):
    if not old:
        return {}
    if old["project_slug"] != new["project_slug"]:
        raise ValueError("Different project_slug")
    a, b = old["files"], new["files"]
    changed = sorted(name for name in a.keys() | b.keys() if a.get(name) != b.get(name))
    missing = [p for p in changed if p.casefold() not in writes]
    if missing and not migration:
        raise ValueError(f"Missing writer for changed files: {missing}")
    return dict(files=changed, deleted=[p for p in changed if p not in b], migration=migration,
                roles=old["record"]["roles"] != new["record"]["roles"],
                fields=[key for key in ("commit", "skills", "owners", "version", "evidence", "recovery")
                        if old[key] != new[key]])


def _creators(record, prior, spec, files, owners, migration):
    """A reassignment alone cannot erase authorship of the SVG under review."""
    critic = next(p["id"].strip() for p in record["roles"] if p["role"].strip() == "critic")
    creators = {}
    for page in spec["slides"]:
        n = str(page["slide_number"])
        current = files.get("04_slides/" + page["output_svg"])
        old = prior["creators"].get(n) if prior else None
        if current and old and (migration or current == old["sha256"]):
            creators[n] = {"id": old["id"], "sha256": current}
        elif current and n in owners:
            creators[n] = {"id": owners[n], "sha256": current}
        if n in creators and creators[n]["id"].casefold() == critic.casefold():
            raise ValueError(f"Independent critic {critic} authored unchanged slide {n}")
    return creators


def _packet(deck, snapshot):
    """Match the active assignment even before the critic submits a review."""
    evidence = snapshot["evidence"]
    qa = evidence["qa"]
    rid = qa.get("render_id")
    if not rid or (evidence["render"] or {}).get("render_id") != rid:
        return None
    if not re.fullmatch("[0-9a-f]{32}", rid):
        raise ValueError("Invalid review render ID")
    if qa.get("purpose") == "pilot":
        try:
            check_render(deck, read(deck / "05_qa/qa_report.json"), purposes=("pilot",))
        except (ValueError, OSError, KeyError):
            return None  # Rebuild/rerender before assigning reviewers to stale images.
    elif "render" not in snapshot["recovery"]["valid"]:
        return None
    root = deck / "06_output/review"
    saved = read(root / "renders" / (rid + ".json"))
    path = local(root / "packets" / (rid + ".json"))
    if not path.exists():
        if saved.get("packet_sha256"):
            raise ValueError("Missing bound review packet")
        return None
    packet = read(path)
    if packet.get("render_id") != rid or saved.get("packet_sha256") != digest(packet):
        raise ValueError("Changed review packet")
    for person in snapshot["record"]["roles"]:
        role, actor = person["role"].strip(), person["id"].strip()
        if role in ("coordinator", "critic") and actor.casefold() != _text(packet, role).casefold():
            raise ValueError(f"Bound review names a different {role}: {packet[role]}")
    creators = snapshot["creators"]
    numbers = [str(page["slide_number"]) for page in saved["evidence"]["pages"]]
    if missing := set(numbers) - creators.keys():
        raise ValueError(f"Missing review authors for slides {sorted(missing)}")
    authors = {creators[n]["id"] for n in numbers}
    if {name.casefold() for name in authors} != {name.strip().casefold() for name in packet["authors"]}:
        raise ValueError(f"Bound review authors disagree with creators: {sorted(authors)}")
    return {key: packet[key] for key in ("packet_id", "render_id", "authors", "critic", "coordinator", "isolation")}


def capture(deck, record, before=None):
    """Record the task history. Delivery checks always use the live project."""
    deck = local(Path(deck).absolute())
    task = _text(record, "task_id")
    prior = _prior(deck, task, before)
    _metrics(record, prior)
    files = _inventory(deck)
    require_current(deck)
    spec = read(deck / "03_spec.json")
    recovery = inspect_delivery(deck)
    index = STEPS.index(recovery["next_step"])
    recovery.update(valid=list(STEPS[:index]), redo=list(STEPS[index:-1]))
    owners, writes = _permissions(record, spec, index >= 2, files, prior)
    research = _research(deck, record, files, prior)
    skills = {prefix + "skills/ppt-workflow/SKILL.md": file_digest(
        ROOT / prefix / "skills/ppt-workflow/SKILL.md") for prefix in ("", ".agents/", ".claude/")}
    if len(set(skills.values())) != 1:
        raise ValueError("Entry skill mirrors differ")
    snapshot = dict(previous=before, recorded_at=now(), record=deepcopy(record),
                    project_slug=spec["project_slug"], version=spec["schema_version"],
                    commit=_git("rev-parse", "HEAD").decode().strip(), skills=skills,
                    files=files, owners=owners, research=research,
                    evidence=_evidence(deck, files), recovery=recovery)
    migration = _migration(deck, prior, snapshot) if prior and prior["version"] != snapshot["version"] else None
    snapshot["creators"] = _creators(record, prior, spec, files, owners, migration)
    snapshot["evidence"]["packet"] = _packet(deck, snapshot)
    changes = _changes(prior, snapshot, writes, migration)
    if files != _inventory(deck):
        raise ValueError("Project changed during capture")
    token = digest(snapshot)
    path = deck / ".handoff" / f"{token}.json"
    atomic(path, snapshot)
    try:
        atomic(_head(deck, task), dict(task_id=task, id=token))
    except (OSError, ValueError):
        path.unlink()
        raise
    return dict(id=token, snapshot=snapshot, changes=changes, can_sign_off=False)


def _materials(deck, record):
    from scripts.outline_approval import gate1_record
    from scripts.pilot_approval import gate2_record
    from scripts.issue_ledger import load_ledger
    from scripts.plan_validation import validate_spec
    from scripts.media_slots import slots_for, check_resolved_inputs
    from scripts.critic_packets import status

    require_current(deck)
    spec = read(deck / "03_spec.json")
    if spec["schema_version"] != "1.3":
        raise ValueError("Candidate assignments require 1.3")
    if errors := validate_spec(deck / "03_spec.json"):
        raise ValueError(" | ".join(i.message for i in errors))
    outline = read(deck / "02_outline.json")
    first = gate1_record(deck, outline)
    check_resolved_inputs(deck, spec)
    anchor = local(deck / "01_sources/KEY_FACTS_ANCHOR.md")
    if not anchor.read_text(encoding="utf8").strip():
        raise ValueError("Empty anchor")
    pilots = set(spec["pilot_slides"])
    owners, occupied, files, intervals = {}, {}, {}, []
    _text(record, "task_id")
    _text(record, "coordinator")
    second = None
    for person in record["roles"]:
        actor, role = _text(person, "id"), _text(person, "role")
        start, stop = person["interval"]
        if any(type(n) is not int for n in (start, stop)) or start < 0 or stop <= start:
            raise ValueError("Invalid work interval")
        slots = occupied.setdefault(actor.casefold(), [])
        if any(start < b and stop > a for a, b in slots):
            raise ValueError("One person cannot run simultaneous assignments")
        slots.append((start, stop))
        intervals.append((start, stop))
        expected = set()
        for n in person["pages"]:
            if type(n) is not int or not 1 <= n <= len(spec["slides"]) or str(n) in owners:
                raise ValueError("Overlapping or unknown original page")
            if role != ("art_director" if n in pilots else "author"):
                raise ValueError("Wrong stage or page ownership")
            if n not in pilots:
                second = gate2_record(deck)
            page = spec["slides"][n-1]
            from scripts.template_measure import require_ready
            require_ready(outline, page)
            owners[str(n)] = actor
            name = _relative("04_slides/" + page["output_svg"])
            if name not in (f"04_slides/slide_{n:02d}.svg", f"04_slides/slide_{n:03d}.svg"):
                raise ValueError("Original page and author output differ")
            expected.add(name)
            for slot in slots_for(page):
                if slot.get("acquisition_mode") != "vector_only":
                    if not (asset := slot.get("resolved_asset_path")):
                        raise ValueError(f"Pending media on page {n}")
                    files[asset] = file_digest(deck / _relative(asset))
        if not expected or sorted(expected) != sorted(person["writes"]):
            raise ValueError("Only assigned SVGs can be written. Coordinator owns shared state.")
    if not intervals:
        raise ValueError("No assignments")
    end = elapsed = total = 0
    for start, stop in sorted(intervals):
        elapsed += max(0, stop - max(end, start))
        total += stop - start
        end = max(end, stop)
    from scripts.design_cards import advice
    pages = [page for page in outline["slides"] if str(page["slide_number"]) in owners]
    cards = advice(pages, record.get("complexity", {})) if record.get("design_cards") is True else []
    return dict(cards=cards, owners=owners, elapsed=elapsed, overlap=total-elapsed, media=files,
                anchor=file_digest(anchor), spec=digest(spec), gate1=digest(first), gate2=digest(second),
                pending=load_ledger(deck)[1]["unresolved"], dispatches=status(deck), review="pending",
                can_sign_off=False, revision=_git("rev-parse", "HEAD").decode().strip())


def assign(deck, record, before=None):
    from scripts.project_lock import exclusive
    root = local(deck / ".handoff/assignments")
    require_current(deck)
    with exclusive(root / "lock"):
        head = root / "current.json"
        if (read(head)["id"] if head.exists() else None) != before:
            raise ValueError("Use the latest assignment ID")
        attempt = 1
        if before:
            old = read(root / f"{before}.json")
            if digest(old) != before:
                raise ValueError("Changed previous assignment")
            attempt += old["attempt"]
        data = dict(record=record, previous=before, attempt=attempt, **_materials(deck, record))
        token = digest(data)
        atomic(root / f"{token}.json", data)
        atomic(head, {"id": token})
        return dict(data, id=token)


def resume(deck, token):
    root = local(deck / ".handoff/assignments")
    if not re.fullmatch("[a-f0-9]{64}", token) or read(root / "current.json") != {"id": token}:
        raise ValueError("Stale assignment")
    data = read(root / f"{token}.json")
    if digest(data) != token or data != {**data, **_materials(deck, data["record"])}:
        raise ValueError("Assignment inputs changed. Reassign before authoring.")
    return dict(data, id=token)



def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("deck", type=Path)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--assign", help="1.3 project-relative page assignments")
    options.add_argument("--resume", help="Recheck the latest 1.3 assignment by digest")
    options.add_argument("--record", help="Project-relative JSON assignment record")
    parser.add_argument("--before", help="ID of the record before interruption")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        deck = local(args.deck.absolute())
        if args.resume:
            result = resume(deck, args.resume)
        elif args.assign:
            result = assign(deck, read(deck / _relative(args.assign)), args.before)
        else:
            result = capture(deck, read(deck / _relative(args.record)), args.before)
    except (ValueError, KeyError, TypeError, OSError, AttributeError, IndexError) as exc:
        result = dict(errors=[str(exc)], can_sign_off=False)
    print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2))
    return int("errors" in result)


if __name__ == "__main__":
    raise SystemExit(main())
