"""Read the maintainer's 1.1 acceptance record. Never infer approval from a deck."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess

from scripts.contract_versions import CURRENT, FILES

ROOT = Path(__file__).resolve().parents[1]
RECORD = "contracts/v1.1/release.json"
TOOL_PATHS = ("scripts", "third_party/ppt_master/scripts", "requirements.txt", "contracts/*.schema.json",
              "skills/ppt-workflow/SKILL.md", ".agents/skills/ppt-workflow/SKILL.md",
              ".claude/skills/ppt-workflow/SKILL.md")
CHECKS = ("batch_01", "batch_02", "batch_03", "full_suite", "gate_1", "gate_2",
          "pilot_review", "final_review", "final_validation", "native_edit", "manual_layout",
          "required_claim", "local_contrast", "fm_04", "density", "wrong_package",
          "stale_review", "small_body", "skill_mirrors")


class MigrationClosed(ValueError):
    """Write entry is unavailable. The default preview is unaffected."""


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate fields in release record")
    return fields


def _acceptance(record):
    if (not isinstance(record, dict) or set(record) != {"schema_version", "tool_revision", "status", "verification"}
            or record["schema_version"] != CURRENT or CURRENT != "1.1" or record["status"] != "passed"):
        raise ValueError("Expected passed 1.1 release record")
    revision = record["tool_revision"]
    if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Expected full tool_revision")
    checks = record["verification"]
    if not isinstance(checks, dict):
        raise ValueError("Expected verification records")
    failures = []
    for key in CHECKS:
        check = checks.get(key)
        if (not isinstance(check, dict) or set(check) != {"status", "evidence"}
                or check["status"] != "passed" or not isinstance(check["evidence"], str)
                or not check["evidence"].strip()):
            failures.append(key)
    if failures or set(checks) != set(CHECKS):
        raise ValueError("Invalid verification: " + ", ".join(failures + sorted(set(checks) - set(CHECKS))))
    return revision


def _git(*args):
    # A checkout or hook invoking the CLI may point Git at a different project.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    result = subprocess.run(["git", *args], cwd=ROOT, env=env, capture_output=True)
    if result.returncode:
        raise ValueError(f"Cannot verify {args[0]} in this checkout. Use the registered release with history.")
    return result.stdout


def release_bytes(path):
    """Compare checked-out text across Git's CRLF and LF working trees."""
    if path.resolve() != path:
        raise ValueError(f"Redirected release file: {path}")
    return path.read_bytes().replace(b"\r\n", b"\n")


def registered_11() -> str:
    """Prove the archived 1.1 release without enabling this checkout to write 1.0 projects."""
    try:
        record = release_bytes(ROOT / RECORD)
        revision = _acceptance(json.loads(record, object_pairs_hook=_unique_fields))
        if _git("show", f"HEAD:{RECORD}").replace(b"\r\n", b"\n") != record:
            raise ValueError("Uncommitted 1.1 release record")
        activations = _git("log", "--no-renames", "--diff-filter=A", "--format=%H",
                           "HEAD", "--", RECORD).decode().splitlines()
        if len(activations) != 1:
            raise ValueError("Expected a single original 1.1 release record")
        activation = activations[0]
        if _git("show", f"{activation}:{RECORD}").replace(b"\r\n", b"\n") != record:
            raise ValueError("Changed 1.1 release record")
        _git("merge-base", "--is-ancestor", revision, activation)
        for kind in FILES.values():
            name = f"contracts/v1.1/{kind}.schema.json"
            frozen = release_bytes(ROOT / name)
            if frozen != _git("show", f"{revision}:{name}").replace(b"\r\n", b"\n"):
                raise ValueError(f"Different frozen 1.1 contract: {name}")
            if CURRENT == "1.1" and frozen != release_bytes(ROOT / "contracts" / f"{kind}.schema.json"):
                raise ValueError(f"Different active 1.1 contract: {kind}")
        return revision
    except (OSError, ValueError, RuntimeError) as exc:
        raise MigrationClosed(f"Unverified 1.1 release (#37): {exc}") from exc


def require_release() -> str:
    try:
        revision = registered_11()
        changes = _git("diff", "--no-ext-diff", "--name-only", revision, "--", *TOOL_PATHS)
        additions = _git("ls-files", "--others", "--exclude-standard", "--", *TOOL_PATHS)
        if changes or additions:
            raise ValueError(f"Different tools or contracts from {revision}: "
                             + (changes + additions).decode(errors="replace").strip())
        return revision
    except (OSError, ValueError, RuntimeError) as exc:
        raise MigrationClosed(f"--apply / --recover / --rollback closed (#37): {exc}") from exc
