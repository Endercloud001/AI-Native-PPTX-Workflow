"""Bind each render to a single successful build and original slide order."""
from pathlib import Path
from uuid import uuid4

from scripts.playback import evidence_files
from scripts.project_io import atomic, digest, file_digest, local, now, read
from scripts.release_evidence import ReleaseInspection, build_inputs, audit_inputs

CHECKLIST = Path(__file__).resolve().parents[1] / "references/failure-modes-checklist.md"


def _entry(root, key):
    if not isinstance(key, str) or len(key) != 32 or not key.isalnum():
        raise ValueError("Bad attempt identifier")
    return read(root / f"{key}.json")


def current_build(deck, package, attempt=None):
    root = deck / "06_output/review/builds"
    release = None
    if package == deck / "06_output/deck.pptx" and (root / "latest-final.json").exists():
        release = ReleaseInspection(deck, "render")
    return _current_build(deck, package, attempt, release)


def _current_build(deck, package, attempt, release):
    if release is not None:
        if release.errors:
            raise ValueError(" | ".join(release.errors))
        if release.deck != deck or package != deck / "06_output/deck.pptx":
            raise ValueError("Expected the current final package")
    root = deck / "06_output/review/builds"
    matches = []
    for purpose in ("final", "pilot", "preview"):
        marker = local(root / f"latest-{purpose}.json")
        if not marker.exists():
            continue
        key = read(marker)["build_id"]
        record = _entry(root, key)
        if deck / record["pptx_path"] != package:
            continue
        matches.append((record["started_at"], key, purpose, record))
    if matches:
        _, key, purpose, record = max(matches)
        if attempt:
            attempt.entry.update(purpose=purpose, build_id=key, pages=record["pages"])
            atomic(attempt.path, attempt.entry)
        if record["build_id"] != key or record["purpose"] != purpose or record["status"] != "success":
            raise ValueError(f"Invalid or incomplete {purpose} build {key}")
        if release is not None:
            # Publication has already authenticated the bytes and every build input.
            if release.build != record:
                raise ValueError("Final publication changed during verification")
            return record
        if file_digest(package) != record["pptx_sha256"]:
            raise ValueError(f"Changed package: {package.name}")
        spec = read(deck / "03_spec.json")
        if record.get("native_audit") == "diagnostic":
            raise ValueError("A diagnostic build cannot be signed off")
        if audit_inputs(record, build_inputs(deck, spec, record["pages"])) != record["input_sha256"]:
            raise ValueError("Build inputs changed. Rebuild the package.")
        return record
    return None


def metadata(deck, package, record):
    spec = deck / "03_spec.json" if deck else None
    anchor = deck / "01_sources/KEY_FACTS_ANCHOR.md" if deck else None
    if spec and spec.is_file() and (version := read(spec).get("schema_version")) in ("1.1", "1.2"):
        from scripts.history import checklist
        checklist(version, CHECKLIST)
    return dict(build_id=record["build_id"] if record else None,
                purpose=record["purpose"] if record else "diagnostic",
                pptx_sha256=file_digest(package), checklist_sha256=file_digest(CHECKLIST),
                spec_sha256=digest({k: v for k, v in read(spec).items() if k != "pilot_approved_by_user"})
                if spec and spec.is_file() else None,
                anchor_sha256=file_digest(anchor) if anchor and anchor.is_file() else None)


def _immutable(report):
    fields = ("render_id", "build_id", "purpose", "pptx_path", "pptx_sha256", "spec_sha256",
              "anchor_sha256", "checklist_sha256", "checklist_ref", "contact_sheet_path",
              "contact_sheet_sha256", "rendered_at", "renderer", "fallback_warning", "static_warnings")
    if "playback" in report:
        fields += ("playback",)
    return {**{k: report[k] for k in fields},
            "pages": [{k: v for k, v in p.items() if k != "issues"} for p in report["pages"]]}


def check_render(deck, report, *, purposes=("pilot", "final")):
    return _check_render(deck, report, purposes)


class FinalRender:
    """Bind the authenticated release to the entire report, including review fields."""

    def __init__(self, release, report):
        _check_render(release.deck, report, ("final",), release=release)
        self.release = release
        self.report_sha256 = digest(report)


def _check_render(deck, report, purposes, *, release=None):
    deck = deck.resolve()
    root = deck / "06_output/review/renders"
    if report.get("purpose") not in purposes:
        raise ValueError("Expected a registered build for review")
    rid = read(root / "current.json")["render_id"]
    if report.get("render_id") != rid:
        raise ValueError("Stale render_id")
    record = _entry(root, rid)
    if record["status"] != "success" or record["render_id"] != rid:
        raise ValueError("Incomplete render_id")
    if _immutable(report) != record["evidence"]:
        raise ValueError("Render evidence or original page order changed")
    out = deck / "05_qa"
    package = (out / report["pptx_path"]).resolve()
    if not package.is_relative_to(deck / "06_output"):
        raise ValueError("Package outside project")
    build = (current_build(deck, package) if release is None else
             _current_build(deck, package, None, release))
    if not build or build["build_id"] != report["build_id"]:
        raise ValueError("Stale build_id")
    if build["pages"] != [p["slide_number"] for p in report["pages"]]:
        raise ValueError("Original page order changed")
    for k, expected in metadata(deck, package, build).items():
        if report[k] != expected:
            raise ValueError(f"Changed {k}")
    files = [(p["png_path"], p["png_sha256"]) for p in report["pages"]]
    files.append((report["contact_sheet_path"], report["contact_sheet_sha256"]))
    files.extend(evidence_files(report).items())
    for name, expected in files:
        path = (out / name).resolve()
        if not path.is_relative_to(out) or file_digest(path) != expected:
            raise ValueError(f"Changed render file: {name}")
    from scripts.contrast import render_targets, verify_auto_page
    for page in report["pages"]:
        if "auto_contrast_checks" in page:
            verify_auto_page(out / page["png_path"], page, render_targets(build, page))
    return build


class RenderAttempt:
    def __init__(self, deck, package, out):
        self.deck = deck
        self.package = package
        self.id = uuid4().hex
        self.build = None
        self.path = None
        self.entry = dict(status="started", render_id=self.id, started_at=now())
        if deck and out == deck / "05_qa":
            root = local(deck / "06_output/review/renders")
            self.path = root / f"{self.id}.json"
            atomic(self.path, self.entry)

    def bind(self):
        if self.path:
            self.entry.update(metadata(self.deck, self.package, None))
            atomic(self.path, self.entry)
            self.build = current_build(self.deck, self.package, self)
        self.info = metadata(self.deck, self.package, self.build)
        self.entry.update(self.info, pages=self.build["pages"] if self.build else [])
        if self.path:
            atomic(self.path, self.entry)

    def register(self):
        if self.path:
            atomic(self.path.parent / "current.json", {"render_id": self.id})

    def engine(self, name):
        if self.path:
            self.entry.setdefault("attempted_renderers", []).append(name)
            atomic(self.path, self.entry)

    def recheck(self):
        if self.path:
            if read(self.path.parent / "current.json") != {"render_id": self.id}:
                raise ValueError("STALE_ATTEMPT: superseded render")
            if self.info != metadata(self.deck, self.package, self.build):
                raise ValueError("Render inputs changed during export")
            if self.build and self.build != current_build(self.deck, self.package):
                raise ValueError("Build changed during export")

    def finish(self, report):
        if self.path:
            self.recheck()
            self.entry.update(status="success", evidence=_immutable(report), finished_at=now())
            atomic(self.path, self.entry)

    def fail(self, error):
        if self.path:
            self.entry.update(status="failed", error=str(error), finished_at=now())
            atomic(self.path, self.entry)


def attachments(report):
    if not report.get("anchor_sha256"):
        raise ValueError("Missing KEY_FACTS_ANCHOR.md")
    # V6 binds the spec digest without exposing its original-page paths.
    spec = [None if report.get("schema_version") == "1.3" else "03_spec.json", report["spec_sha256"]]
    extra = {}
    if proof := report.get("playback"):
        extra["allsteps"] = ["05_qa/" + proof["path"], proof["sha256"]]
    return {**extra, "anchor": ["01_sources/KEY_FACTS_ANCHOR.md", report["anchor_sha256"]],
            "spec": spec,
            "checklist": [report["checklist_ref"], report["checklist_sha256"]],
            "images": [["05_qa/" + report["contact_sheet_path"], report["contact_sheet_sha256"]]]
            + [["05_qa/" + p["png_path"], p["png_sha256"]] for p in report["pages"]]}
