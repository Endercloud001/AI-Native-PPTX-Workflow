"""Record separate presentation and explicit replies at the two approval gates."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from uuid import uuid4
from xml.etree.ElementTree import ParseError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import contract_versions
from scripts.project_lock import commit_lock
from scripts.outline_approval import (accepted, approved_reply, changed, gate1_content,
                                      gate1_record, interpret, verify_current)
from scripts.pilot_approval import gate2_content, gate2_record
from scripts.project_io import atomic, digest, file_digest, local, now, read, timestamp


def gate1(deck, args, *, checked=None):
    from scripts.plan_validation import validate_outline

    for name in [*contract_versions.FILES, "01_sources/manifest.json", "06_output/review/gate1"]:
        local(deck / name)
    contract_versions.require_current(deck)
    path = deck / "02_outline.json"
    errors = validate_outline(path)
    if errors:
        raise ValueError(" | ".join(f"{e.path}: {e.message}" for e in errors))
    outline = read(path)
    root = deck / "06_output/review/gate1"
    if args.action == "show-1":
        content = gate1_content(deck, outline)
        if outline.get("schema_version") == "1.3":
            if checked is None:
                from scripts.comparison_evidence import probe_duties
                probe_duties(deck, outline)
                checked = digest(content)
            if checked != digest(gate1_content(deck, read(path))) or checked != digest(content):
                raise ValueError("Gate 1 inputs changed during original page conversion")
        token = uuid4().hex
        shown = dict(snapshot=token, shown_at=now(), digest=digest(content), content=content)
        changes = {}
        if outline["schema_version"] == "1.3":
            from scripts.template_duties import diff, duties, measure_duties
            current = root / "current.json"
            previous = read(root / read(current)["snapshot"] / "shown.json")["content"]["outline"] if current.exists() else {}
            if (previous.get("schema_version") == "1.3" and
                    previous.get("evidence_mode", "signed") != outline.get("evidence_mode", "signed")):
                raise ValueError("Cannot change the evidence policy of a displayed project")
            if previous:
                prior = measure_duties(duties(previous), set())
                shown["previous_denominator"] = dict(snapshot=read(current)["snapshot"],
                    pairs=prior["pairs"][1] if prior["pairs"] else None,
                    duties=prior["duties"][1] if prior["duties"] else None)
            changes = shown["changes"] = diff(previous, content["outline"])
        risk = {}
        if outline["schema_version"] == "1.3":
            from scripts.layout_diversity import template_warnings
            if warnings := list(template_warnings(path, outline)):
                risk["layout_warnings"] = warnings
                shown["layout_warnings"] = warnings
            from scripts.font_pairing import RISK_REPLY, risk_sample
            request = getattr(args, "font_request", None) or ""
            principles = outline.get("visual_strategy", {}).get("principles", "")
            directions = principles if isinstance(principles, str) else " ".join(principles)
            sample = risk_sample(request) or risk_sample(directions) or risk_sample(outline["topic"])
            if sample:
                target = root / token / "font-sample.svg"
                risk["font_risk"] = dict(sample=target.relative_to(deck).as_posix(),
                    message="展示字体可能把 T 读成 C。请展示样条，仅在封面或章首使用，正文用 Segoe UI，命令用 Cascadia Mono。",
                    confirmation=RISK_REPLY, sample_digest=digest(sample))
                shown.update(risk)
        with commit_lock(deck, "display Gate 1"):
            if read(path) != outline or gate1_content(deck, outline) != content:
                raise ValueError("Gate 1 inputs changed before display")
            if "font_risk" in risk:
                local(target).parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(sample.encode("utf8"))
            atomic(root / token / "shown.json", shown)
            if outline["schema_version"] == "1.3":
                atomic(root / "display.json", {"snapshot": token, "sha256": digest(shown)})
            atomic(root / "current.json", {"snapshot": token})
            outline["approved_by_user"] = False
            atomic(path, outline)
        return {"snapshot": token, "outline": outline, **risk, **({"changes": changes} if changes else {}), "source_audit": {
            k: v for k, v in content.items() if k != "outline"}, "status": "awaiting_user"}
    if outline["schema_version"] == "1.3":
        raise ValueError("Use the 1.3 decision publisher")
    if not approved_reply(args.reply):
        raise ValueError("Gate 1 requires explicit approval after presentation")
    shown = gate1_record(deck, outline, pending=args.snapshot)
    record = dict(snapshot=args.snapshot, digest=shown["digest"], reply=args.reply, approved_at=now())
    if timestamp(record["approved_at"]) <= timestamp(shown["shown_at"]):
        raise ValueError("Approval must follow presentation")
    atomic(root / args.snapshot / "approval.json", record)
    outline["approved_by_user"] = record.get("decision", "approve") == "approve"
    atomic(path, outline)
    return record


def approved_pilot_snapshot(deck, report):
    from scripts.issue_history import unresolved_blockers
    from scripts.render_evidence import check_render
    from scripts.review_packet import validate_review

    if local(deck / "06_output/review/score-intent.json").exists():
        raise ValueError("Incomplete score commit. Retry the original review request.")
    build = check_render(deck, report, purposes=("pilot",))
    receipt = read(deck / "06_output/review/reviews" / (report["render_id"] + ".json"))
    if receipt["sha256"] != digest(report):
        raise ValueError("Changed review report")
    blockers = validate_review(deck, report, report["review"]) + unresolved_blockers(deck, report)
    if report["p0_count"] or blockers or report["status"] != "pending_visual_review":
        raise ValueError("Gate 2: pilot needs correction. " + " | ".join(blockers))
    return build


def gate2(deck, args):
    import shutil

    contract_versions.require_current(deck)
    path = deck / "03_spec.json"
    spec = read(path)
    root = local(deck / "06_output/review/gate2")
    if args.action == "show-2":
        out = deck / "05_qa"
        report = read(out / "qa_report.json")
        build = approved_pilot_snapshot(deck, report)
        content = gate2_content(deck)
        token = uuid4().hex
        archive = root / token
        files = {"pilot.pptx": deck / build["pptx_path"], "qa_report.json": out / "qa_report.json",
                 "packet.json": deck / "06_output/review/packets" / (report["render_id"] + ".json"),
                 "contact_sheet.png": out / report["contact_sheet_path"]}
        pages = {f"pages/slide_{i:02d}.png": page for i, page in enumerate(report["pages"], 1)}
        files.update({name: out / page["png_path"] for name, page in pages.items()})
        from scripts.playback import evidence_files
        playback = evidence_files(report)
        files.update({name: out / name for name in playback})
        hashes = {}
        for name, source in files.items():
            target = local(archive / name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(local(source), target)
            hashes[name] = file_digest(target)
        if (hashes["pilot.pptx"] != report["pptx_sha256"]
                or hashes["contact_sheet.png"] != report["contact_sheet_sha256"]
                or any(hashes[name] != p["png_sha256"] for name, p in pages.items())
                or any(hashes[name] != sha for name, sha in playback.items())
                or read(archive / "qa_report.json") != report):
            raise ValueError("Pilot changed during archival")
        comparisons = []
        disclosure = {}
        if playback:
            proof = report["playback"]
            disclosure.update(allsteps=str(archive / proof["path"]),
                              steps=[dict(f, path=str(archive / f["path"])) for f in proof["frames"]])
        if spec["schema_version"] == contract_versions.CANDIDATE:
            from scripts.template_comparison import archive_pilot
            from scripts.critic_packets import evidence_summary
            disclosure["evidence_summary"] = evidence_summary(deck, report["review"]["packet_id"])
            comparisons = archive_pilot(deck, archive, report, hashes)
        with commit_lock(deck, "archive Gate 2"):
            if (read(out / "qa_report.json") != report or read(path) != spec
                    or gate2_content(deck) != content or approved_pilot_snapshot(deck, report) != build):
                raise ValueError("Pilot evidence changed during archival")
            shown = dict(snapshot=token, shown_at=now(), content=content, archive=hashes)
            atomic(archive / "shown.json", shown)
            if spec["schema_version"] == "1.3":
                atomic(root / "display.json", {"snapshot": token, "sha256": digest(shown)})
            atomic(root / "current.json", {"snapshot": token, "sha256": digest(shown)})
            spec["pilot_approved_by_user"] = False
            atomic(path, spec)
        return dict(snapshot=token, status="awaiting_user", contact_sheet=str(archive / "contact_sheet.png"),
                    **disclosure,
                    **({"pilot_coverage": content["pilot_coverage"]} if "pilot_coverage" in content else {}),
                    **({"comparisons": comparisons} if comparisons else {}),
                    pages=[dict(slide_number=p["slide_number"], path=str(archive / name))
                           for name, p in pages.items()])
    if spec["schema_version"] == "1.3":
        raise ValueError("Use the 1.3 decision publisher")
    if not approved_reply(args.reply, 2):
        raise ValueError("Gate 2 requires explicit approval of the displayed pilot")
    shown = gate2_record(deck, pending=args.snapshot)
    record = dict(snapshot=args.snapshot, digest=digest(shown), reply=args.reply, approved_at=now())
    if timestamp(record["approved_at"]) <= timestamp(shown["shown_at"]):
        raise ValueError("Approval must follow presentation")
    atomic(root / args.snapshot / "approval.json", record)
    spec["pilot_approved_by_user"] = record.get("decision", "approve") == "approve"
    atomic(path, spec)
    return record


def submit(deck, args, gate):
    from scripts.project_lock import exclusive
    from scripts.trusted_events import decision, presentation, record as transcript
    root = deck / f"06_output/review/gate{gate}"
    contract_versions.require_current(deck)
    with exclusive(root / "publish.lock"):
        token = args.snapshot
        if not token.isalnum() or len(token) != 32:
            raise ValueError("Invalid presentation ID")
        archive = root / token
        current = root / "current.json"
        state = None
        if current.exists():
            state = read(current)
            if not isinstance(state, dict) or token != state.get("snapshot"):
                raise ValueError("Wrong presentation")
        shown = read(archive / "shown.json")
        display = dict(snapshot=token, sha256=digest(shown))
        is_local = contract_versions.evidence_mode(deck) == "local"
        if is_local or state is None or (root / "display.json").exists():
            if read(root / "display.json") != display:
                raise ValueError("Superseded or changed display")
        receipt = archive / "approval.json"
        intent = archive / "intent.json"
        event_id = getattr(args, "event", None)
        if is_local:
            reply = getattr(args, "reply", None)
            if event_id or not reply:
                raise ValueError("Use the user's verbatim --reply for this local presentation")
            prior = read(intent)["event"] if intent.exists() else None
            event_id = (prior["id"] if prior and prior["text"] == reply else
                        transcript(deck, "decision", presentation(deck, gate, shown), reply))
        elif not event_id:
            raise ValueError("Signed project requires --event")
        if state is None:
            saved = read(receipt)
            if (saved != read(intent) or saved["event"] != decision(deck, gate, shown, event_id)
                    or (archive / "conflicts").exists()):
                raise ValueError("Cannot recover the latest decision")
            state = dict(display, decision=digest(saved))
            atomic(current, state)
        try:
            event = decision(deck, gate, shown, event_id)
        except (ValueError, OSError):
            if receipt.exists() and event_id == read(receipt)["event"]["id"]:
                atomic(archive / "conflicts" / "unverified.json", {"event_id": event_id, "at": now()})
            raise
        path, flag = (("02_outline.json", "approved_by_user") if gate == 1
                      else ("03_spec.json", "pilot_approved_by_user"))
        target = deck / path
        doc = read(target)
        if doc["schema_version"] != "1.3" or (archive / "conflicts").exists():
            raise ValueError("Wrong version or unresolved decision conflict")
        if gate == 1:
            gate1_record(deck, doc, pending=token, replay=True)
        else:
            gate2_record(deck, pending=token, replay=True)
        if intent.exists():
            record = read(intent)
            if record["event"] != event:
                atomic(archive / "conflicts" / (digest(event) + ".json"), event)
                raise ValueError("Conflicting decision. Present a new snapshot.")
        else:
            if receipt.exists() or "decision" in state or doc.get(flag):
                raise ValueError("Missing original decision. Do not reconstruct approval.")
            verdict = interpret(event["text"], gate)
            if gate == 1 and "font_risk" in shown and verdict == "approve":
                from scripts.font_pairing import RISK_REPLY
                if event["text"].strip() != RISK_REPLY:
                    raise ValueError("字体风险需要二次确认。请展示混排样条并记录用户原话。")
            record = dict(snapshot=token, digest=shown["digest"] if gate == 1 else digest(shown),
                          event=event, reply=event["text"], parser="1.3", decision=verdict,
                          requested_change=event["text"] if verdict == "modify" else None, approved_at=now())
            atomic(intent, record)
        if "decision" in state and (state["decision"] != digest(record) or not receipt.exists()):
            raise ValueError("Missing or changed committed receipt")
        if receipt.exists() and read(receipt) != record:
            raise ValueError("Changed receipt")
        with commit_lock(deck, f"approve Gate {gate}"):
            contract_versions.require_current(deck)
            if read(root / "current.json") != state or read(target) != doc or read(archive / "shown.json") != shown:
                raise ValueError("Presentation changed during submission")
            if gate == 1:
                gate1_record(deck, doc, pending=token, replay=True)
            else:
                gate2_record(deck, pending=token, replay=True)
            if (record["snapshot"] != token or record["parser"] != "1.3" or record["reply"] != event["text"]
                    or record["decision"] != interpret(event["text"], gate)
                    or record["digest"] != (shown["digest"] if gate == 1 else digest(shown))
                    or timestamp(record["approved_at"]) < timestamp(event["at"])
                    or decision(deck, gate, shown, event_id) != event):
                raise ValueError("Invalid or superseded submission")
            if not receipt.exists():
                atomic(receipt, record)
            approved = record["decision"] == "approve"
            if doc.get(flag) != approved:
                atomic(target, {**doc, flag: approved})
            if "decision" not in state:
                atomic(root / "current.json", {**state, "decision": digest(record)})
        return record


def present(deck, args, gate):
    from scripts.project_lock import exclusive
    from scripts.trusted_events import presentation
    root = deck / f"06_output/review/gate{gate}"
    contract_versions.require_current(deck)
    if gate == 1:
        from scripts.comparison_evidence import probe_duties
        from scripts.plan_validation import validate_outline
        path = deck / "02_outline.json"
        if errors := validate_outline(path):
            raise ValueError(" | ".join(f"{e.path}: {e.message}" for e in errors))
        outline = read(path)
        checked = digest(gate1_content(deck, outline))
        probe_duties(deck, outline)
    with exclusive(root / "publish.lock"):
        mode = contract_versions.evidence_mode(deck)
        result = gate1(deck, args, checked=checked) if gate == 1 else gate2(deck, args)
        result["evidence_mode"] = mode
        result["buttons"] = [result.get("font_risk", {}).get("confirmation", "同意"), "要求修改", "不通过"]
        result["binding"] = presentation(deck, gate, read(root / result["snapshot"] / "shown.json"))
        return result



def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="action")
    for action in ("show-1", "approve-1", "show-2", "approve-2"):
        cmd = commands.add_parser(action)
        cmd.add_argument("deck", type=Path)
        if action == "show-1":
            cmd.add_argument("--font-request", help="Verbatim font direction for the Gate 1 comparison")
        if action.startswith("approve"):
            cmd.add_argument("--snapshot", required=True)
            source = cmd.add_mutually_exclusive_group(required=True)
            source.add_argument("--reply")
            source.add_argument("--event")
    args = parser.parse_args(argv)
    try:
        deck = args.deck.resolve()
        gate = int(args.action[-1])
        candidate = contract_versions.project_version(deck) == contract_versions.CANDIDATE
        if candidate:
            result = (submit if args.action.startswith("approve") else present)(deck, args, gate)
        else:
            result = (gate1 if gate == 1 else gate2)(deck, args)
    except (ValueError, OSError, KeyError, TypeError, ParseError) as exc:
        print(json.dumps({"ok": False, "errors": [str(exc)]}, ensure_ascii=False))
        return 1
    if result.get("decision") == "clarify":
        target = "大纲" if gate == 1 else "样页"
        result["guidance"] = {
            "supplement": "本次未批准。请单独发送补充说明，待修改后重新展示。",
            "approval": f"核对重新展示的{target}后，请单独回复「同意{target}」或展示时要求的确认语。",
        }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
