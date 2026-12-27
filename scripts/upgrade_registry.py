"""Verify the 1.1 → 1.2 release pair before opening production writes (#46)."""
from __future__ import annotations

import json
import re

from scripts import release_registry as registry
from scripts.contract_versions import CURRENT, DEVELOPMENT, FILES


RECORD = "contracts/v1.2/release.json"
CHECKS = ("relocation", "source_revision", "main_slot", "mixed_media", "slot_refresh",
          "template_audit", "paired_publication", "recovery", "rollback", "batch_04",
          "full_suite", "gate_1", "gate_2", "pilot_review", "final_review",
          "final_validation", "wrong_package", "stale_review", "small_body")


def _acceptance(record, previous):
    fields = {"schema_version", "tool_revision", "previous_tool_revision", "status", "verification"}
    if (not isinstance(record, dict) or set(record) != fields or record["status"] != "passed"
            or record["schema_version"] != DEVELOPMENT or DEVELOPMENT != "1.2"):
        raise ValueError("Expected a passed 1.2 release record with both tool revisions")
    if record["previous_tool_revision"] != previous:
        raise ValueError(f"Expected previous_tool_revision from the 1.1 release: {previous}")
    revision = record["tool_revision"]
    if not isinstance(revision, str) or not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("Expected a full 1.2 tool_revision")
    checks = record["verification"]
    if not isinstance(checks, dict):
        raise ValueError("Expected verification records")
    invalid = sorted(set(checks) - set(CHECKS))
    for name in CHECKS:
        check = checks.get(name)
        if (not isinstance(check, dict) or set(check) != {"status", "evidence"}
                or check["status"] != "passed" or not isinstance(check["evidence"], str)
                or not check["evidence"].strip()):
            invalid.append(name)
    if invalid:
        raise ValueError("Invalid 1.2 verification: " + ", ".join(invalid))
    return revision


def registered_versions() -> dict[str, str]:
    """Read the immutable release pair for historical comparison only."""
    try:
        previous = registry.registered_11()
        raw = registry.release_bytes(registry.ROOT / RECORD)
        revision = _acceptance(json.loads(raw, object_pairs_hook=registry._unique_fields), previous)
        git = registry._git
        history = git("log", "--no-renames", "--format=%H", "HEAD", "--", RECORD).decode().splitlines()
        if len(history) != 1 or git("show", f"HEAD:{RECORD}").replace(b"\r\n", b"\n") != raw:
            raise ValueError("Expected a single committed, unchanged 1.2 release record")
        git("merge-base", "--is-ancestor", revision, history[0])
        if (git("show", f"{revision}:{registry.RECORD}").replace(b"\r\n", b"\n")
                != registry.release_bytes(registry.ROOT / registry.RECORD)):
            raise ValueError("1.2 candidate must include the registered 1.1 release")
        for kind in FILES.values():
            name = f"contracts/v1.2/{kind}.schema.json"
            schema = registry.release_bytes(registry.ROOT / name)
            if (schema != git("show", f"{revision}:{name}").replace(b"\r\n", b"\n")
                    or json.loads(schema)["properties"]["schema_version"]["const"] != DEVELOPMENT):
                raise ValueError(f"Different or incomplete 1.2 contract: {name}")
        return {CURRENT: previous, DEVELOPMENT: revision}
    except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
        raise registry.MigrationClosed(f"Unverified 1.2 registration: {exc}") from exc


def require_upgrade() -> dict[str, str]:
    """Only the registered tools may publish or roll back a migration."""
    try:
        versions = registered_versions()
        revision = versions[DEVELOPMENT]
        git = registry._git
        paths = (*registry.TOOL_PATHS, "contracts/v1.2/*.schema.json")
        changes = (git("diff", "--no-ext-diff", "--name-only", revision, "HEAD", "--", *paths)
                   + git("diff", "--no-ext-diff", "--name-only", revision, "--", *paths)
                   + git("ls-files", "--others", "--exclude-standard", "--", *paths))
        if changes:
            raise ValueError(f"Different tools or contracts from {revision}: "
                             + changes.decode(errors="replace").strip())
        return versions
    except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
        raise registry.MigrationClosed(f"Production 1.2 upgrade closed (#46). {exc}. "
                                       "--development requires an isolated copy.") from exc
