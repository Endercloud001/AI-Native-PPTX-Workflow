"""Preview deck migration. Write operations require a registered 1.1 release."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from jsonschema import Draft202012Validator

if __package__:
    from .contract_versions import CONTRACTS, CURRENT, FILES
else:
    from contract_versions import CONTRACTS, CURRENT, FILES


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
    root = CONTRACTS if version == CURRENT else CONTRACTS / "v1.0"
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


def _print_preview(result):
    print("只读预览，未修改项目。此命令不能升级或签收。")
    for entry in result["contracts"].values():
        version = entry["current_version"] or "未知"
        print(f"\n{entry['file']}    {version} → {entry['target_version']}")
        for change in entry["changes"]:
            before, after = (json.dumps(change[k], ensure_ascii=False) for k in ("before", "after"))
            print(f"  {change['path']}    {before} → {after}")
        if entry["new_fields"]:
            print("  新增字段    " + "、".join(entry["new_fields"]))
    if result["errors"]:
        for error in result["errors"]:
            print(f"冲突或错误    {error}")
    elif result["status"] == "current":
        print("\n三份契约均为目标版本，无迁移差异。")
    else:
        print("\n升级后须重新通过门 1 和门 2。旧 QA 只读归档，重新渲染后从待审开始。")
        for item in result["missing"]:
            label = "拟增字段" if item.get("planned") else "待补"
            page = f"原页 {item['slide_number']}    " if "slide_number" in item else ""
            print(f"{label}    {page}{item['contract']} {item['path']}    {item['reason']}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("deck", type=Path)
    parser.add_argument("--inputs", help="Optional JSON file relative to the project directory")
    parser.add_argument("--json", action="store_true")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true")
    action.add_argument("--recover", action="store_true")
    action.add_argument("--rollback", metavar="BATCH")
    parser.add_argument("--tool-version", help="Full matching legacy tool revision for rollback")
    args = parser.parse_args(argv)
    if args.apply or args.recover or args.rollback is not None:
        if not __package__:
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from scripts import migration_transaction
        if migration_transaction.RELEASE_11 is None:
            message = "--apply / --recover / --rollback closed pending 1.1 acceptance (#37)"
            report = {"status": "closed", "read_only": True, "can_apply": False,
                      "can_sign_off": False, "errors": [message]}
            print(json.dumps(report) if args.json else message)
            return 2
        try:
            report = migration_transaction.execute(args.deck.resolve(), apply=args.apply, inputs=args.inputs,
                                                   rollback=args.rollback, tool=args.tool_version,
                                                   recover=args.recover)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            report = {"status": "blocked", "can_sign_off": False, "errors": [str(exc)]}
        print(json.dumps(report, ensure_ascii=False, indent=None if args.json else 2))
        return int(bool(report.get("errors")))
    report = preview_migration(args.deck, inputs=args.inputs)
    if args.json:
        print(json.dumps(report))
    else:
        _print_preview(report)
    return int(bool(report["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
