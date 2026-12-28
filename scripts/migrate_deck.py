"""Preview deck migration. Write operations require a registered 1.1 release."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.migration_transaction import execute, preview_migration
from scripts.release_registry import MigrationClosed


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
        try:
            report = execute(args.deck.resolve(), apply=args.apply, inputs=args.inputs,
                             rollback=args.rollback, tool=args.tool_version, recover=args.recover)
        except MigrationClosed as exc:
            report = {"status": "closed", "read_only": True, "can_apply": False,
                      "can_sign_off": False, "errors": [str(exc)]}
            print(json.dumps(report) if args.json else str(exc))
            return 2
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
