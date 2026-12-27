"""Record separate presentation and explicit replies at the two approval gates."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from uuid import uuid4

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import contract_versions
from scripts.source_audit import audit_sources


def digest(data):
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def local(path):
    if path.resolve() != path.absolute():
        raise ValueError(f"Redirected project file: {path}")
    return path


def read(path):
    return json.loads(local(path).read_text(encoding="utf-8-sig"))


def atomic(path, data):
    local(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def now():
    return datetime.now(timezone.utc).isoformat()


def timestamp(value):
    at = datetime.fromisoformat(value)
    if at.tzinfo is None or at > datetime.now(timezone.utc):
        raise ValueError("Missing timezone or future timestamp")
    return at


def gate1_content(deck, outline):
    content = outline.copy()
    content.pop("approved_by_user", None)
    audit = audit_sources(deck, content)
    if audit["errors"]:
        raise ValueError(" | ".join(audit["errors"]))
    ids = set()
    for slide in content["slides"]:
        claims = slide.get("required_claims", [])
        if slide["source_refs"] and slide["page_type"] not in {"cover", "ending", "section_divider", "toc"} and not claims:
            raise ValueError(f"slide {slide['slide_number']}: missing required_claims")
        for claim in claims:
            if claim["source_id"] not in slide["source_refs"] or claim["claim_id"] in ids:
                raise ValueError(f"slide {slide['slide_number']}: duplicate or unreferenced claim {claim['claim_id']}")
            ids.add(claim["claim_id"])
    return {"outline": content, **audit}


def changed(old, new, path=""):
    if isinstance(old, dict) and isinstance(new, dict):
        for k in sorted(set(old) | set(new)):
            if k not in old or k not in new:
                yield f"{path}.{k}"
            else:
                yield from changed(old[k], new[k], f"{path}.{k}")
    elif isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        for i, (a, b) in enumerate(zip(old, new)):
            yield from changed(a, b, f"{path}[{i}]")
    elif old != new:
        yield path


def approved_reply(reply):
    return isinstance(reply, str) and reply.strip().rstrip("。！!.").casefold() in {
        "批准", "同意", "确认通过", "通过", "同意大纲", "批准大纲", "approved", "i approve", "approve",
    }


def gate1_record(deck, outline, *, pending=None):
    root = deck / "06_output/review/gate1"
    token = read(root / "current.json")["snapshot"]
    if not isinstance(token, str) or len(token) != 32 or not token.isalnum():
        raise ValueError("Invalid Gate 1 snapshot")
    if pending is not None and pending != token:
        raise ValueError("Gate 1 presentation changed")
    archive = root / token
    shown = read(archive / "shown.json")
    presented = timestamp(shown["shown_at"])
    content = gate1_content(deck, outline)
    if shown["snapshot"] != token or digest(shown["content"]) != shown["digest"]:
        raise ValueError("Damaged Gate 1 archive")
    if digest(content) != shown["digest"]:
        raise ValueError("Gate 1 changed: " + ", ".join(changed(shown["content"], content)))
    if pending is None:
        approval = read(archive / "approval.json")
        if (outline.get("approved_by_user") is not True or not approved_reply(approval["reply"])
                or approval["snapshot"] != token or approval["digest"] != shown["digest"]
                or timestamp(approval["approved_at"]) <= presented):
            raise ValueError("Gate 1 approval missing or stale")
        return approval
    if (archive / "approval.json").exists():
        raise ValueError("Already approved")
    return shown


def gate1(deck, args):
    from scripts import validate

    for name in [*contract_versions.FILES, "01_sources/manifest.json", "06_output/review/gate1"]:
        local(deck / name)
    contract_versions.require_current(deck)
    path = deck / "02_outline.json"
    errors = validate.validate_outline(path)
    if errors:
        raise ValueError(" | ".join(f"{e.path}: {e.message}" for e in errors))
    outline = read(path)
    root = deck / "06_output/review/gate1"
    if args.action == "show-1":
        content = gate1_content(deck, outline)
        token = uuid4().hex
        shown = dict(snapshot=token, shown_at=now(), digest=digest(content), content=content)
        atomic(root / token / "shown.json", shown)
        atomic(root / "current.json", {"snapshot": token})
        outline["approved_by_user"] = False
        atomic(path, outline)
        return {"snapshot": token, "outline": outline, "source_audit": {
            k: v for k, v in content.items() if k != "outline"}, "status": "awaiting_user"}
    if not approved_reply(args.reply):
        raise ValueError("Gate 1 requires explicit approval after presentation")
    shown = gate1_record(deck, outline, pending=args.snapshot)
    record = dict(snapshot=args.snapshot, digest=shown["digest"], reply=args.reply, approved_at=now())
    if timestamp(record["approved_at"]) <= timestamp(shown["shown_at"]):
        raise ValueError("Approval must follow presentation")
    atomic(root / args.snapshot / "approval.json", record)
    outline["approved_by_user"] = True
    atomic(path, outline)
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="action")
    for action in ("show-1", "approve-1"):
        cmd = commands.add_parser(action)
        cmd.add_argument("deck", type=Path)
        if action.startswith("approve"):
            cmd.add_argument("--snapshot", required=True)
            cmd.add_argument("--reply", required=True)
    args = parser.parse_args(argv)
    try:
        result = gate1(args.deck.resolve(), args)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(json.dumps({"ok": False, "errors": [str(exc)]}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
