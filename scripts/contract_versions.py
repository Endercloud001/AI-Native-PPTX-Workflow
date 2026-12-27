"""Version guard shared by project readers and writers. No implicit upgrades."""
import json
from pathlib import Path

CURRENT = "1.1"
CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"
FILES = {"02_outline.json": "outline", "03_spec.json": "spec",
         "05_qa/qa_report.json": "qa_report"}


def project_conflicts(deck, *, report=None, spec=None, exclude=None):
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
        if version != CURRENT:
            yield path, f"Expected {CURRENT}, found {version!r}. Legacy projects are read-only."
            continue
        schema = json.loads((CONTRACTS / f"{kind}.schema.json").read_text(encoding="utf-8"))
        extra = set(data) - schema["properties"].keys()
        if extra:
            yield path, f"Unknown top-level fields: {sorted(extra)}"


def require_current(deck, *, report=None, spec=None):
    errors = [f"{path}: {msg}" for path, msg in project_conflicts(deck, report=report, spec=spec)]
    if errors:
        raise ValueError(" | ".join(errors))
