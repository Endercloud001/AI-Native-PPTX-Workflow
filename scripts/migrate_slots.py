"""Preview a 1.1 → 1.2 media migration. Production writes require both registered releases (#46)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from zipfile import BadZipFile

from lxml import etree
from pptx.exc import PackageNotFoundError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.release_registry import MigrationClosed
from scripts.slot_migration_transaction import MANIFESTS, bind_svg, execute, project_changes, require_recovered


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
