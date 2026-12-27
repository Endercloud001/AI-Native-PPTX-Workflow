"""Project-local inputs and publication records shared by build, render and QA."""
from __future__ import annotations

import hashlib
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from scripts.approvals import atomic, digest, gate1_record, gate2_record, local, now, read


def file_digest(path):
    return hashlib.sha256(local(path).read_bytes()).hexdigest()


def slide_inputs(deck, pages):
    slides = deck / "04_slides"
    files = {}
    for page in pages:
        path = local(slides / page["output_svg"])
        files[path.name] = file_digest(path)
        root = ET.parse(path).getroot()
        for image in root.iter():
            if image.tag.rsplit("}", 1)[-1] != "image":
                continue
            ref = image.get("href") or image.get("{http://www.w3.org/1999/xlink}href", "")
            if ref.lower().startswith("data:"):
                continue
            name = unquote(ref.split("#")[0].split("?")[0])
            asset = (slides / name).resolve()
            if not asset.is_relative_to(slides):
                raise ValueError(f"Asset outside slide directory: {name}")
            files[asset.relative_to(slides).as_posix()] = file_digest(asset)
    return files


def _words(obj):
    if isinstance(obj, list):
        for value in obj:
            yield from _words(value)
    elif isinstance(obj, dict):
        for value in obj.values():
            yield from _words(value)
    elif isinstance(obj, (str, int, float)):
        yield str(obj)


def _compact(text):
    return "".join(text.split())


def _painted_text(node, inline=False, painted=True):
    tag = node.tag.rsplit("}", 1)[-1]
    if tag in {"defs", "clipPath", "metadata", "mask", "pattern", "symbol", "marker", "title", "desc"}:
        return
    props = dict(node.attrib)
    for rule in node.get("style", "").split(";"):
        if ":" in rule:
            key, value = rule.split(":", 1)
            props[key.strip()] = value.strip()
    if "fill" in props and props["fill"] != "inherit":
        painted = props["fill"].strip().lower() not in {"none", "transparent"}
    if props.get("display") == "none" or props.get("visibility") in {"hidden", "collapse"}:
        return
    for key in ("opacity", "fill-opacity"):
        if key in props and props[key] != "inherit" and float(props[key].rstrip("%")) <= 0:
            return
    if tag == "text" or inline:
        parts = [node.text or ""] if painted else []
        for child in node:
            parts.extend(_painted_text(child, inline=True, painted=painted))
            if painted:
                parts.append(child.tail or "")
        yield _compact("".join(parts))
    else:
        for child in node:
            yield from _painted_text(child, painted=painted)


def _check_page(page, approved, svg):
    n = page["slide_number"]
    if approved["slide_number"] != n or page["action_title"] != approved["action_title"]:
        raise ValueError(f"Gate 1 slide {n}: action_title or page order changed")
    content = [_compact(s) for b in page["blocks"] for s in _words(b["content"])]
    for point in approved["key_points"]:
        if _compact(point) not in content:
            raise ValueError(f"Gate 1 slide {n}: missing block content {point!r}")
    if svg:
        root = ET.parse(svg).getroot()
        visible = set(_painted_text(root))
        for phrase in approved.get("must_show", []):
            if not any(_compact(phrase) in text for text in visible):
                raise ValueError(f"Gate 1 slide {n}: missing visible condition {phrase!r}")
        for text in [approved["action_title"], *approved["key_points"]]:
            if _compact(text) not in visible:
                raise ValueError(f"Gate 1 slide {n}: missing SVG text {text!r}")


def build_inputs(deck, spec, numbers):
    outline = read(deck / "02_outline.json")
    gate = gate1_record(deck, outline)
    selected = []
    for page, approved in zip(spec["slides"], outline["slides"], strict=True):
        svg = None
        if page["slide_number"] in numbers:
            selected.append(page)
            svg = local(deck / "04_slides" / page["output_svg"])
        _check_page(page, approved, svg)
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
    from scripts.publish_pair import publication_blockers
    errors = publication_blockers(deck / "06_output/deck.pptx")
    try:
        gate1_record(deck, read(deck / "02_outline.json"))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        errors.append(f"Gate 1: {exc}")
    try:
        gate2_record(deck)
    except ValueError as exc:
        errors.append(f"Gate 2 pilot_approved_by_user and archive required: {exc}")
    if purpose == "build":
        return errors
    if purpose not in {"render", "final"}:
        raise ValueError("Unknown release check")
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
            if numbers != record["pages"] or build_inputs(deck, spec, numbers) != record["input_sha256"]:
                errors.append("Final inputs or original page order changed. Rebuild before rendering.")
            if digest(gate2_record(deck)) != record["gate2"]:
                errors.append("Gate 2 approval changed after publication")
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as exc:
        errors.append(f"Final build evidence: {exc}")
    return errors


def check_approved_sizes(outline, plans, native_text):
    """Enforce role floors even when the SVG labels an approved sentence as a folio."""
    for plan in plans:
        n = plan.slide_number
        page = outline["slides"][n-1]
        runs = [r for r in native_text["runs"] if r["slide_number"] == n]
        text, ranges = "", []
        for run in runs:
            start = len(text)
            text += _compact(run["text"])
            ranges.append((start, len(text), run))
        for phrase, floor in [(page["action_title"], 18), *((p, 12) for p in page["key_points"])]:
            term = _compact(phrase)
            pos = text.find(term)
            if pos < 0:
                raise ValueError(f"Gate 1 slide {n}: missing approved native text {phrase!r}")
            while pos >= 0:
                for start, end, run in ranges:
                    if start < pos + len(term) and pos < end:
                        run["min_pt"] = max(run["min_pt"], floor)
                        if run["font_pt"] is None or run["font_pt"] < floor:
                            raise ValueError(f"FM-01 slide {n} block {run['block_id']}: "
                                             f"approved text {phrase!r} requires {floor} pt")
                pos = text.find(term, pos + 1)
