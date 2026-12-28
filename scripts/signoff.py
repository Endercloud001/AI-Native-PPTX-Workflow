"""Final release verification, separate from the ability to review a pilot."""
from scripts.outline_approval import gate1_record
from scripts.pilot_approval import gate2_record
from scripts.project_io import atomic, digest, local, read
from scripts.issue_history import unresolved_blockers
from scripts.release_evidence import ReleaseInspection
from scripts.render_evidence import FinalRender
from scripts.review_packet import _assess_review


def basis(deck):
    return _basis(gate1_record(deck, read(deck / "02_outline.json")), gate2_record(deck))


def _basis(first, second):
    return {"gate1": digest(first), "gate2": digest(second)}


def final_errors(deck, report, *, verify_receipt=True, candidate=None):
    release = ReleaseInspection(deck.resolve(), "final")
    try:
        rendered = FinalRender(release, report)
    except (KeyError, TypeError, ValueError, OSError, AttributeError, IndexError) as exc:
        return [*release.errors, f"Invalid final evidence: {exc}"]
    return _final_errors(rendered, report, verify_receipt=verify_receipt, candidate=candidate)


def _final_errors(rendered, report, *, verify_receipt=True, candidate=None):
    release = rendered.release
    deck = release.deck
    errors = []
    try:
        if verify_receipt and local(deck / "06_output/review/score-intent.json").exists():
            raise ValueError("Incomplete score commit. Retry the original review request.")
        if rendered.report_sha256 != digest(report):
            raise ValueError("QA report changed during inspection")
        lines, packet, comparisons = _assess_review(deck, report, report["review"], build=release.build)
        errors.extend(lines)
        errors.extend(unresolved_blockers(deck, report, candidate=candidate))
        if report.get("schema_version") == "1.3":
            from scripts.fulfillment import _coverage
            from scripts.native_delivery import inspect_package
            if local(deck / "06_output/review/rejected" / (report["build_id"] + ".json")).exists():
                errors.append("Unresolved red lines for this build")
            native = inspect_package(deck, deck / "06_output/deck.pptx", release.build["pages"],
                                     legacy="native_audit" not in release.build)
            if native["pptx_sha256"] != report["pptx_sha256"]:
                raise ValueError("Package changed during native inspection")
            result = _coverage(deck, report, release.gate1, packet=packet, comparisons=comparisons,
                               contributions=native["contribution"])
            if not result["ready"]:
                errors.append(f"Required template duties not fulfilled: {result['missing']}")
        if report["approval_basis"] != _basis(release.gate1, release.gate2):
            errors.append("Changed approval basis")
        if report.get("open_red_lines") or report["p0_count"]:
            errors.append("Open red lines or blocking issues")
        if verify_receipt:
            receipt = read(deck / "06_output/review/reviews" / (report["render_id"] + ".json"))
            if report.get("schema_version") == "1.3" and receipt != dict(
                    sha256=digest(report), render_id=report["render_id"], sealed=True,
                    build_id=report["build_id"], packet_id=report["review"]["packet_id"],
                    pptx_sha256=report["pptx_sha256"]):
                errors.append("V6 package has no matching final seal")
            if receipt.get("sha256") != digest(report):
                errors.append("Report differs from the coordinator's review record")
    except (KeyError, TypeError, ValueError, OSError, AttributeError, IndexError) as exc:
        errors.append(f"Invalid final evidence: {exc}")
    return errors


def repair_state(deck):
    path = local(deck / "06_output/review/repairs.json")
    state = read(path) if path.exists() else {}
    gate = gate2_record(deck)["snapshot"]
    head = local(path.parent / "repairs" / (gate + ".json"))
    if head.exists() and read(head).get("sha256") != digest(state):
        raise ValueError("Missing or inconsistent repair history")
    if state.get("gate2") != gate:
        state = {"gate2": gate, "round": 0, "blockers": []}
    elif not head.exists():
        raise ValueError("Missing repair history marker")
    return path, state


def save_repair_state(path, state):
    atomic(path.parent / "repairs" / (state["gate2"] + ".json"), {"sha256": digest(state)})
    atomic(path, state)


def start_repair(deck):
    path, state = repair_state(deck)
    if not state["blockers"]:
        raise ValueError("Automatic repair requires a reviewed final with original-page blockers")
    if state["round"] >= 2:
        raise ValueError("Automatic repair limit reached: " + " | ".join(state["blockers"]))
    root = deck / "06_output/review"
    if (state["render_id"] != read(root / "renders/current.json")["render_id"]
            or state["build_id"] != read(root / "builds/latest-final.json")["build_id"]):
        raise ValueError("Stale automatic repair request")
    state["round"] += 1
    state["blockers"] = []
    save_repair_state(path, state)
    return state["round"]


def decide(deck, report, requested, candidate=None):
    blockers = report["open_red_lines"] + unresolved_blockers(deck, report, candidate=candidate)
    if report["purpose"] != "final":
        if requested == "passed":
            raise ValueError("Pilot review cannot grant final sign-off")
        if blockers:
            report["status"] = "needs_fix"
        return
    path, state = repair_state(deck)
    state.update(render_id=report["render_id"], build_id=report["build_id"], blockers=[])
    if blockers or report["p0_count"]:
        state["blockers"] = blockers
        report["status"] = "needs_fix"
    elif requested == "passed":
        report.update(approval_basis=basis(deck), page_reviews=[
            {"slide_number": page["slide_number"],
             "finding": page["red_lines"]["template_and_claims"]["evidence"]}
            for page in sorted(report["review"]["pages"], key=lambda row: row["slide_number"])])
        if errors := final_errors(deck, report, verify_receipt=False, candidate=candidate):
            raise ValueError(" | ".join(errors))
        report["status"] = "passed"
        state.update(round=0, blockers=[])
    if candidate is None:
        save_repair_state(path, state)
    else:
        return path, state
