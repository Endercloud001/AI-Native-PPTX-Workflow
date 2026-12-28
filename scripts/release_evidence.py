"""Project-local inputs and publication records shared by build, render and QA."""
from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET

from scripts.outline_approval import gate1_record
from scripts.pilot_approval import _gate2_record, gate2_record
from scripts.project_io import atomic, digest, file_digest, local, now, read
from scripts.slide_inputs import check_approved_sizes, check_page, slide_inputs


def build_inputs(deck, spec, numbers):
    return _build_inputs(deck, spec, numbers, None)


def _build_inputs(deck, spec, numbers, verified):
    if verified is None:
        outline = read(deck / "02_outline.json")
        gate = gate1_record(deck, outline)
    else:
        outline, gate = verified
    selected = []
    for page, approved in zip(spec["slides"], outline["slides"], strict=True):
        svg = None
        if page["slide_number"] in numbers:
            selected.append(page)
            svg = local(deck / "04_slides" / page["output_svg"])
        check_page(page, approved, svg)
    spec = {k: v for k, v in spec.items() if k != "pilot_approved_by_user"}
    return digest({"gate1": gate, "spec": spec, "pages": numbers, "files": slide_inputs(deck, selected)})


def protect_output(deck, primary, backup):
    reserved = [deck / "06_output" / name for name in ("deck.pptx", "deck_svg_backup.pptx")]
    for target in filter(None, (primary, backup)):
        for path in reserved:
            if (str(target.resolve()).casefold() == str(path.resolve()).casefold()
                    or (target.exists() and path.exists() and target.samefile(path))):
                raise ValueError(f"Output reserved for final build: {target}")
        if target.suffix.lower() != ".pptx" or not target.is_relative_to(deck / "06_output"):
            raise ValueError(f"Expected a PPTX inside this project's 06_output: {target}")
        if target.is_relative_to(deck / "06_output/review"):
            raise ValueError("Review archives are reserved")


class BuildAttempt:
    def __init__(self, deck, token, purpose, plans, output):
        self.deck = deck
        self.root = local(deck / "06_output/review/builds")
        self.path = self.root / f"{token}.json"
        # Preserve even malformed source bytes for failed preflight attempts.
        files = [deck / "02_outline.json", deck / "03_spec.json", *(p.svg_path for p in plans)]
        initial = {p.relative_to(deck).as_posix(): file_digest(p) if local(p).is_file() else None
                   for p in files}
        self.record = dict(build_id=token, purpose=purpose, status="started",
                           pages=[plan.slide_number for plan in plans],
                           pptx_path=output.relative_to(deck).as_posix(), started_at=now(),
                           input_sha256=digest(initial))
        atomic(self.path, self.record)
        atomic(self.root / f"latest-{purpose}.json", {"build_id": token})

    def capture(self, spec):
        if self.record["purpose"] == "final":
            self.record["gate2"] = digest(gate2_record(self.deck))
        self.record["input_sha256"] = build_inputs(self.deck, spec, self.record["pages"])
        atomic(self.path, self.record)

    def recheck(self):
        if self.record["purpose"] == "final" and self.record["gate2"] != digest(gate2_record(self.deck)):
            raise ValueError("Gate 2 changed during assembly")
        spec = read(self.deck / "03_spec.json")
        if self.record["input_sha256"] != build_inputs(self.deck, spec, self.record["pages"]):
            raise ValueError("Build inputs changed during conversion. Rebuild before rendering.")

    def finish(self, output, backup, report):
        if (file_digest(output) != self.package_sha256
                or (backup and file_digest(backup) != self.backup_sha256)):
            raise ValueError("PPTX publication mismatch: staged and installed bytes differ")
        self.record.update(status="success", finished_at=now(), pptx_sha256=self.package_sha256,
                           backup_sha256=self.backup_sha256 if backup else None,
                           manual_review=report["native_text"]["manual_review"] + report["claim_evidence"]["manual_review"],
                           contrast_review=report["contrast"]["manual_review"],
                           landings=report["claim_evidence"]["landings"], density=report["density"])
        atomic(self.path, self.record)
        if self.record["purpose"] == "final":
            atomic(self.root / "current-final.json", {"build_id": self.record["build_id"],
                                                      "sha256": digest(self.record)})

    def fail(self, error):
        self.record.update(status="failed", finished_at=now(), error=str(error))
        atomic(self.path, self.record)


def start_final(deck, token):
    # A malformed next input must still invalidate a previously delivered package.
    root = local(deck / "06_output/review/builds")
    if not (root / "latest-final.json").exists():
        from scripts.contract_versions import require_current
        require_current(deck)
    atomic(root / "latest-final.json", {"build_id": token})
    initial = {name: file_digest(deck / name) if local(deck / name).is_file() else None
               for name in ("02_outline.json", "03_spec.json")}
    atomic(root / (token + ".json"), {"build_id": token, "purpose": "final", "status": "started",
                                     "input_sha256": digest(initial),
                                     "started_at": now(), "pages": [], "pptx_path": "06_output/deck.pptx"})


def fail_final(deck, token, error):
    path = deck / "06_output/review/builds" / (token + ".json")
    record = read(path)
    record.update(status="failed", error=str(error), finished_at=now())
    atomic(path, record)


def check_release(deck: Path, purpose: str) -> list[str]:
    """List all applicable Gate 1, Gate 2 and current package errors."""
    return ReleaseInspection(deck, purpose).errors


class ReleaseInspection:
    """One live read of the gates and publication, scoped to a single traversal."""

    def __init__(self, deck, purpose):
        from scripts.publish_pair import publication_blockers
        if purpose not in {"build", "render", "final"}:
            raise ValueError("Unknown release check")
        self.deck = deck
        self.errors = publication_blockers(deck / "06_output/deck.pptx")
        self.gate1_error = self.gate2_error = None
        approved = None
        try:
            outline = read(deck / "02_outline.json")
            self.gate1 = gate1_record(deck, outline)
            approved = outline, self.gate1
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.gate1_error = str(exc)
            self.errors.append(f"Gate 1: {exc}")
        self.build = _published_build(deck, self.errors, approved) if purpose != "build" else None
        try:
            self.gate2 = _gate2_record(deck, approved)
            if self.build is not None and digest(self.gate2) != self.build["gate2"]:
                self.errors.append("Gate 2 approval changed after publication")
        except ValueError as exc:
            self.gate2_error = str(exc)
            self.errors.append(f"Gate 2 pilot_approved_by_user and archive required: {exc}")


def _published_build(deck, errors, approved):
    """Check the package and return its publication record for this inspection."""
    root = deck / "06_output/review/builds"
    try:
        key = read(root / "latest-final.json")["build_id"]
        if not isinstance(key, str) or len(key) != 32 or not key.isalnum():
            raise ValueError("Invalid final build_id")
        record = read(root / (key + ".json"))
        if record["status"] != "success":
            errors.append(f"Final build incomplete or failed: {key}")
        else:
            try:
                pointer = read(root / "current-final.json")
                if (pointer != {"build_id": key, "sha256": digest(record)}
                        or record["purpose"] != "final" or record["build_id"] != key):
                    errors.append("Final build publication mismatch")
            except (ValueError, OSError) as exc:
                errors.append(f"Final publication pointer: {exc}")
            package = deck / "06_output/deck.pptx"
            if not package.is_file() or file_digest(package) != record["pptx_sha256"]:
                errors.append("Missing or changed package deck.pptx")
            spec = read(deck / "03_spec.json")
            numbers = list(range(1, len(spec["slides"])+1))
            if (numbers != record["pages"]
                    or _build_inputs(deck, spec, numbers, approved) != record["input_sha256"]):
                errors.append("Final inputs or original page order changed. Rebuild before rendering.")
            if not isinstance(record["gate2"], str):
                raise ValueError("Invalid Gate 2 approval digest")
            return record
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as exc:
        errors.append(f"Final build evidence: {exc}")
    return None
