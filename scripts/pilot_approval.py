"""Verify the pilot, original comparisons and decision against the live plan."""
from xml.etree.ElementTree import ParseError

from scripts import contract_versions
from scripts.outline_approval import accepted, gate1_record, verify_current
from scripts.project_io import digest, file_digest, local, read, timestamp


def gate2_content(deck):
    return _gate2_content(deck, None)


def _gate2_content(deck, approved):
    from scripts.slide_inputs import check_page, slide_inputs
    from scripts.plan_validation import load_spec

    outline = read(deck / "02_outline.json")
    if approved is None:
        gate = gate1_record(deck, outline)
    else:
        prior, gate = approved
        current = read(deck / "06_output/review/gate1/current.json")
        if prior != outline or current["snapshot"] != gate["snapshot"]:
            raise ValueError("Gate 1 changed during verification")
    # Validate the live outline again with the plan, including the approval and media.
    spec, errors = load_spec(deck / "03_spec.json")
    if errors:
        raise ValueError("Gate 2: " + " | ".join(e.message for e in errors))
    pages = sorted(set(spec["pilot_slides"]))
    for page, original in zip(spec["slides"], outline["slides"], strict=True):
        svg = local(deck / "04_slides" / page["output_svg"])
        check_page(page, original, svg if svg.exists() else None)
    plans = [spec["slides"][n-1] for n in pages]
    style = {k: v for k, v in spec.items() if k not in ("slides", "pilot_approved_by_user", "pilot_slides")}
    content = {"gate1": digest(gate), "style": style, "pages": pages, "plans": plans,
               "files": slide_inputs(deck, plans)}
    if outline["schema_version"] == contract_versions.CANDIDATE:
        from scripts.template_duties import require_pilot
        if coverage := require_pilot(outline, pages):
            content["pilot_coverage"] = coverage
    return content


def gate2_record(deck, *, pending=None, replay=False):
    return _gate2_record(deck, None, pending=pending, replay=replay)


def _gate2_record(deck, approved, *, pending=None, replay=False):
    root = deck / "06_output/review/gate2"
    try:
        content = _gate2_content(deck, approved)
        token = read(root / "current.json")["snapshot"]
        if not isinstance(token, str) or len(token) != 32 or not token.isalnum():
            raise ValueError("Invalid snapshot")
        archive = root / token
        shown = read(archive / "shown.json")
        presented = timestamp(shown["shown_at"])
        if digest(shown) != read(root / "current.json")["sha256"]:
            raise ValueError("Changed presentation manifest")
        if shown["snapshot"] != token or shown["content"] != content:
            raise ValueError("Gate 2 inputs changed")
        expected = {"pilot.pptx", "qa_report.json", "contact_sheet.png", "packet.json",
                    *(f"pages/slide_{i:02d}.png" for i in range(1, len(content["pages"])+1))}
        if content["style"]["schema_version"] == contract_versions.CANDIDATE:
            from scripts.comparison_evidence import archive_names
            from scripts.playback import evidence_files
            expected.update(archive_names(deck, archive))
            expected.update(evidence_files(read(archive / "qa_report.json")))
        if expected != set(shown["archive"]):
            raise ValueError("Incomplete pilot archive")
        for name, value in shown["archive"].items():
            if file_digest(archive / name) != value:
                raise ValueError(f"Damaged pilot archive: {name}")
        archived = read(archive / "qa_report.json")
        render_id = archived["render_id"]
        receipt = read(root.parent / "reviews" / (render_id + ".json"))
        if (receipt.get("sha256") != digest(archived)
                or (root.parent / "rejected" / (archived["build_id"] + ".json")).exists()
                or read(root.parent / "packets" / (render_id + ".json")) != read(archive / "packet.json")):
            raise ValueError("A later review superseded the displayed pilot")
        if pending is not None:
            if token != pending or (not replay and (archive / "approval.json").exists()):
                raise ValueError("Expired presentation")
            return shown
        approval = read(archive / "approval.json")
        if content["style"]["schema_version"] == contract_versions.CANDIDATE:
            verify_current(archive, approval)
            from scripts.trusted_events import check
            check(deck, 2, shown, approval)
        if (not read(deck / "03_spec.json").get("pilot_approved_by_user")
                or approval["snapshot"] != token or approval["digest"] != digest(shown)
                or not accepted(approval, 2, content["style"]["schema_version"])
                or timestamp(approval["approved_at"]) <= presented):
            raise ValueError("Invalid reply or approval digest")
        return approval
    except (OSError, KeyError, ValueError, TypeError, IndexError, ParseError) as exc:
        raise ValueError(f"Gate 2: {exc}") from exc
