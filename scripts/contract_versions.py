"""Version guard shared by project readers and writers. No implicit upgrades."""
import json
from pathlib import Path

CURRENT = "1.1"
DEVELOPMENT = "1.2"
CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"
FILES = {"02_outline.json": "outline", "03_spec.json": "spec",
         "05_qa/qa_report.json": "qa_report"}


def schema_dir(version):
    return CONTRACTS / "v1.2" if version == DEVELOPMENT else CONTRACTS


def project_version(deck, *, spec=None, report=None):
    """Only an explicit project contract selects the development format."""
    paths = [spec, *((deck / name) for name in FILES if deck), report]
    for path in paths:
        if path and path.is_file():
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict) and data.get("schema_version") == DEVELOPMENT:
                return DEVELOPMENT
            return CURRENT
    return CURRENT


def project_conflicts(deck, *, report=None, spec=None, exclude=None, expected=None):
    expected = expected or project_version(deck, spec=spec, report=report)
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
        extra = set(data) - schema["properties"].keys()
        if extra:
            yield path, f"Unknown top-level fields: {sorted(extra)}"
    if deck:
        for name in ("media_manifest.json", "assets_manifest.json"):
            path = deck / "04_slides/assets" / name
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8-sig"))
                value = data.get("schema_version") if isinstance(data, dict) else None
                if (expected == DEVELOPMENT and value != DEVELOPMENT) or (
                        expected == CURRENT and value == DEVELOPMENT):
                    yield path, f"Media manifest version {value!r} does not match project {expected}"


def require_current(deck, *, report=None, spec=None):
    errors = [f"{path}: {msg}" for path, msg in project_conflicts(deck, report=report, spec=spec)]
    if errors:
        raise ValueError(" | ".join(errors))
