"""Version guard shared by project readers and writers. No implicit upgrades."""
import os
import hashlib
import json
from pathlib import Path
import re

STRUCTURAL = frozenset({"cover", "toc", "section_divider", "ending"})
CURRENT = "1.1"  # Registered 1.0 -> 1.1 migration target, not the new-deck default.
DEVELOPMENT = "1.2"
CANDIDATE = "1.3"
DEFAULT = CANDIDATE
MULTI = (DEVELOPMENT, CANDIDATE)
CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"
FILES = {"02_outline.json": "outline", "03_spec.json": "spec",
         "05_qa/qa_report.json": "qa_report"}


def schema_dir(version):
    if version not in ("1.0", CURRENT, *MULTI):
        raise ValueError(f"Unknown or missing schema_version {version!r}")
    return CONTRACTS if version == CURRENT else CONTRACTS / f"v{version}"


def require_writable(version):
    if version == CANDIDATE and os.environ.get("PPT_DISABLE_13_WRITES", "0") != "0":
        raise ValueError("1.3 writes disabled. Preserve evidence and use validate.py for readback.")


def project_version(deck, *, spec=None, report=None, default=DEFAULT):
    """Default only when no boundary exists. Never repair a missing version."""
    paths = [spec, *((deck / name) for name in FILES if deck), report]
    for path in paths:
        if path and path.is_file():
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            version = data.get("schema_version") if isinstance(data, dict) else None
            schema_dir(version)
            return version
    return default


def evidence_mode(deck):
    """Pre-policy 1.3 archives require signatures, even if the inbox is unavailable."""
    path = deck / "02_outline.json"
    outline = json.loads(path.read_bytes()) if path.exists() else {}
    if not isinstance(outline, dict):
        raise ValueError("Invalid outline for evidence policy")
    pin = deck / ".workflow.json"
    if not pin.exists() and not pin.is_symlink() and "evidence_mode" not in outline:
        return "signed"
    mode = outline.get("evidence_mode")
    allowed = [dict(schema_version=DEFAULT, evidence_mode=mode)]
    if mode == "local":
        allowed.append(dict(schema_version=DEFAULT, evidence_mode=mode, review_protocol="host-v1"))
    if (mode not in ("signed", "local") or outline.get("schema_version") != DEFAULT
            or pin.resolve() != pin.absolute() or not pin.is_file()
            or json.loads(pin.read_bytes()) not in allowed):
        raise ValueError("Missing or conflicting project evidence policy")
    return mode


def check_migration(deck, *, expected=None, structural=False):
    """Reject historical roots and detect a live tree swapped across batches."""
    deck = deck.resolve()
    if any(part.casefold() in {".slot-migration", ".migration"} for part in deck.parts):
        if structural and deck.name in ("stage", "restore"):
            return
        raise ValueError(f"Read-only migration history cannot be a live project: {deck}")
    marker = deck / ".slot-migration/current.json"
    binding = deck / "06_output/.slot-migration-active.json"
    if not marker.exists() and not marker.is_symlink():
        if binding.exists() or binding.is_symlink():
            raise ValueError("Missing .slot-migration/current.json for upgraded output")
        return
    if marker.resolve() != marker or binding.resolve() != binding:
        raise ValueError("Redirected slot migration state")
    state = json.loads(marker.read_text(encoding="utf-8-sig"))
    phase = state.get("phase") if isinstance(state, dict) else None
    if phase not in ("active", "rolled_back"):
        raise ValueError(f"Incomplete 1.2 migration ({phase!r}). Run migrate_slots.py --recover")
    token = state.get("batch_id")
    if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError("Invalid migration batch")
    manifest = marker.parent / token / "manifest.json"
    if manifest.resolve() != manifest or hashlib.sha256(manifest.read_bytes()).hexdigest() != state.get("manifest_sha256"):
        raise ValueError("Different slot migration manifest")
    if (expected or project_version(deck)) != ("1.2" if phase == "active" else "1.1"):
        raise ValueError("Project version disagrees with its migration batch")
    if phase == "active":
        label = {k: state[k] for k in ("batch_id", "manifest_sha256")}
        if not binding.is_file() or label != json.loads(binding.read_text(encoding="utf-8-sig")):
            raise ValueError("Missing or changed active slot migration binding")
    elif binding.exists():
        raise ValueError("Rolled-back project still has active 1.2 output")


def project_conflicts(deck, *, report=None, spec=None, exclude=None, expected=None, structural=False):
    if deck:
        try:
            check_migration(deck, expected=expected, structural=structural)
        except (OSError, ValueError) as exc:
            yield deck / ".slot-migration/current.json", str(exc)
            return
    try:
        expected = expected or project_version(deck, spec=spec, report=report)
    except ValueError as exc:
        # Collect all corrupt boundary files for recovery instead of losing the later paths.
        paths = [spec, *((deck / name) for name in FILES if deck), report]
        for path in dict.fromkeys(paths):
            if path and path.is_file():
                try:
                    project_version(None, spec=path)
                except ValueError as invalid:
                    yield path, str(invalid)
        return
    if expected == "1.0":
        yield deck or spec or report, "Legacy projects are read-only."
        return
    if deck and ((deck / ".workflow.json").exists() or expected == DEFAULT):
        try:
            evidence_mode(deck)
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            yield deck / ".workflow.json", str(exc)
    paths = {deck / name: kind for name, kind in FILES.items()} if deck else {}
    if spec:
        paths[spec] = "spec"
    if report:
        paths[report] = "qa_report"
    for path, kind in paths.items():
        if path == exclude or not path.is_file():
            continue
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        version = data.get("schema_version") if isinstance(data, dict) else None
        if version != expected:
            yield path, f"Expected {expected}, found {version!r}. Legacy projects are read-only."
            continue
        schema = json.loads((schema_dir(version) / f"{kind}.schema.json").read_text(encoding="utf-8"))
        if version == CANDIDATE:
            from jsonschema import Draft202012Validator
            for error in Draft202012Validator(schema).iter_errors(data):
                yield path, f"{error.json_path}: {error.message}"
        extra = set(data) - schema["properties"].keys()
        if extra:
            yield path, f"Unknown top-level fields: {sorted(extra)}"
    if deck:
        for name in ("media_manifest.json", "assets_manifest.json"):
            path = deck / "04_slides/assets" / name
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8-sig"))
                value = data.get("schema_version") if isinstance(data, dict) else None
                if expected == CANDIDATE and isinstance(data, dict):
                    kind = name.split("_")[0]
                    if set(data) != {"schema_version", kind} or not isinstance(data.get(kind), list):
                        yield path, "Invalid candidate media manifest fields"
                if (expected in MULTI and value != expected) or (
                        expected == CURRENT and value not in (None, "1.0", CURRENT)):
                    yield path, f"Media manifest version {value!r} does not match project {expected}"


def require_current(deck, *, report=None, spec=None):
    errors = [f"{path}: {msg}" for path, msg in project_conflicts(deck, report=report, spec=spec)]
    if errors:
        raise ValueError(" | ".join(errors))
    require_writable(project_version(deck, spec=spec, report=report))


def initialize(deck, source, *, signed=False):
    from scripts.project_io import atomic, local, read
    from scripts.project_lock import exclusive
    from jsonschema import Draft202012Validator
    require_writable(DEFAULT)
    data = read(source)
    if not isinstance(data, dict):
        raise ValueError("Expected a new outline object")
    data.setdefault("schema_version", DEFAULT)
    data.setdefault("approved_by_user", False)
    strategy = data.setdefault("visual_strategy", {})
    if isinstance(strategy, dict):
        strategy.setdefault("pilot_policy", "representative")
    mode = "signed" if signed else "local"
    if data.setdefault("evidence_mode", mode) != mode:
        raise ValueError("Conflicting evidence mode")
    schema = json.loads((schema_dir(DEFAULT) / "outline.schema.json").read_bytes())
    if errors := list(Draft202012Validator(schema).iter_errors(data)):
        raise ValueError(errors[0].message)
    if data["approved_by_user"] is not False:
        raise ValueError("New outlines must start without approval")
    local(deck)
    with exclusive(deck / ".candidate.lock"):
        if any((deck / name).exists() for name in (*FILES, "04_slides", "06_output",
                                                    ".migration", ".slot-migration")):
            raise ValueError("Refusing to replace a project or migrate historical evidence")
        require_writable(DEFAULT)
        pin = deck / ".workflow.json"
        policy = dict(schema_version=DEFAULT, evidence_mode=mode)
        if pin.exists() and read(pin) != policy:
            raise ValueError("Cannot change existing project policy")
        atomic(pin, policy)
        atomic(deck / "02_outline.json", data)


if __name__ == "__main__":
    import argparse
    import sys
    sys.path.insert(0, str(CONTRACTS.parent))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init"])
    parser.add_argument("deck", type=Path)
    parser.add_argument("--outline", required=True, type=Path)
    parser.add_argument("--signed", action="store_true", help="Require externally signed events for this project")
    args = parser.parse_args()
    try:
        initialize(args.deck.absolute(), args.outline.absolute(), signed=args.signed)
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
