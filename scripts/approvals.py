"""Record separate presentation and explicit replies at the two approval gates."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import re
from pathlib import Path
import sys
import time
from uuid import uuid4
from xml.etree.ElementTree import ParseError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import contract_versions
from scripts.source_audit import audit_sources


def digest(data):
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def local(path):
    if path.resolve() != path.absolute():
        raise ValueError(f"Redirected project file: {path}")
    return path


def read(path):
    return json.loads(local(path).read_text(encoding="utf-8-sig"))


def atomic(path, data):
    local(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        for delay in (0.1, 0.3, None):
            try:
                tmp.replace(path)
                break
            except OSError as exc:
                if getattr(exc, "winerror", None) != 32 or delay is None:
                    raise
                time.sleep(delay)
    finally:
        tmp.unlink(missing_ok=True)


def now():
    return datetime.now(timezone.utc).isoformat()


def timestamp(value):
    at = datetime.fromisoformat(value)
    if at.tzinfo is None or at > datetime.now(timezone.utc):
        raise ValueError("Missing timezone or future timestamp")
    return at


def gate1_content(deck, outline):
    content = outline.copy()
    content.pop("approved_by_user", None)
    audit = audit_sources(deck, content)
    if audit["errors"]:
        raise ValueError(" | ".join(audit["errors"]))
    ids = set()
    for slide in content["slides"]:
        claims = slide.get("required_claims", [])
        if slide["source_refs"] and slide["page_type"] not in {"cover", "ending", "section_divider", "toc"} and not claims:
            raise ValueError(f"slide {slide['slide_number']}: missing required_claims")
        for claim in claims:
            if claim["source_id"] not in slide["source_refs"] or claim["claim_id"] in ids:
                raise ValueError(f"slide {slide['slide_number']}: duplicate or unreferenced claim {claim['claim_id']}")
            ids.add(claim["claim_id"])
    if outline.get("schema_version") == "1.3":
        from scripts.template_duties import approval_basis
        audit["template_basis"] = approval_basis(deck, content)
    return {"outline": content, **audit}


def changed(old, new, path=""):
    if isinstance(old, dict) and isinstance(new, dict):
        for k in sorted(set(old) | set(new)):
            if k not in old or k not in new:
                yield f"{path}.{k}"
            else:
                yield from changed(old[k], new[k], f"{path}.{k}")
    elif isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        for i, (a, b) in enumerate(zip(old, new)):
            yield from changed(a, b, f"{path}[{i}]")
    elif old != new:
        yield path


def approved_reply(reply, gate=1):
    return isinstance(reply, str) and reply.strip().rstrip("。！!.").casefold() in {
        "批准", "同意", "确认通过", "通过", *({"同意大纲", "批准大纲"} if gate == 1 else {"批准样稿", "同意样稿", "批准样页"}), "approved", "i approve", "approve",
    }


_OBJECT = {1: r"(?:大纲|提纲|纲要|框架)", 2: r"(?:样页|样张|样稿|样片|试做页|示例页)"}
_ASSENT = (r"(?:(?:同意|批准|认可|接受|确认(?:通过)?|通过|赞成|满意|可以|行"
           r"|没(?:有)?(?:什么|啥|任何)?(?:问题|意见|异议|毛病)|不错|没错|合适)了?"
           r"|好(?:的|嘞)?|(?:做得|挺|很|蛮)好(?:的)?|ok(?:ay)?|yes|approved?|👍)")
_USE = (r"(?:可以|请|那就|就|继续)?(?:按(?:照)?|照着?|用|定|采纳)"
        r"(?:这(?:一?[个版份]|样)?|当前|目前|上面)(?:的)?(?:方案|版本|风格|设计|内容|思路|方向)?")
_AMBIGUOUS = re.compile(
    r"""[?？“”「」『』"'‘’>：:\x60]|如果|是否|能否|要是|除非|只有|只要|前提|的话|吗|(?<!这)么"""
    r"|难道|怎么|哪能|说|引用|转述|假如|假设")


def interpret(reply, gate):
    """Accept a complete affirmative utterance. Unknown clauses never disappear."""
    text = reply.strip().casefold().replace("按你说的", "按这个")
    if not text or _AMBIGUOUS.search(text):
        return "clarify"
    if re.search(r"不(?:予|能|要|太)?(?:通过|同意|批准|行|可以|接受|满意)|拒绝|否决|反对|先别|暂停|别继续", text):
        return "reject"
    text = re.sub(r"(?:不用|无需|不需要)(?:再)?(?:修改|改动|调整|改)(?:了)?(?=$|[。，！,!\s])", "没问题", text)
    if re.search(r"改|换|调整|删|补|加上|修订|重做|重排|重来|挪|去掉|缩小|放大", text):
        return "modify"
    target = _OBJECT[gate]
    subject = rf"(?:(?:这(?:一?[版个份]|次)?|当前|本次)?(?:的)?{target}(?:效果|内容)?|这一?版|这个方案)"
    next_item = _OBJECT[2] if gate == 1 else (
        r"(?:整稿|全稿|(?:全套|整套)(?:ppt)?|完整(?:版|稿|的?ppt)|剩下的|后续(?:页面)?|正式稿|成稿|全文)")
    # 吧 after a judgment asks for confirmation. Only a directive can take it.
    # Keep 了 attached to its predicate: 做完了 reports a state, 可以继续了 grants permission.
    assent = (rf"(?:我(?:觉得|看|认为)?|已经?|都)?{subject}?"
              rf"(?:我|也|都|已经?|完全|很|非常|确认)?{_ASSENT}(?:{subject}了?)?")
    action = r"(?:制作|做|出|生成|完成|往下做|做完|做下去|做完剩余)"
    destination = rf"(?:{next_item}|下一步|下个阶段)"
    # A production verb alone is a fragment. Require either forward intent
    # or an explicit next deliverable appropriate to the current gate.
    onward = (rf"(?:(?:继续|往下|接着|推进){action}?{destination}?"
              rf"|开始{action}{destination}?|(?:开始|进入|进行|{action}){destination}|下一步)")
    directive = (rf"(?:(?:可以|请|麻烦你?|那就|就|直接|咱们|你)?{onward}"
                 rf"|{_USE}{target}?(?:来|办|执行|{action}|{onward})?"
                 rf"|就这样(?:继续)?|就这么[定做办])吧?")
    affirmative = re.compile(rf"(?:{assent}|{directive}|可以{onward}了)[啦啊呀哦👍]*")
    clauses = re.split(r"[,，。.!！、;；\r\n]+", text)
    parts = [re.sub(r"\s+", "", c).replace("iapprove", "approve").replace("looksgood", "ok")
             for c in clauses if c.strip()]
    return "approve" if parts and all(affirmative.fullmatch(c) for c in parts) else "clarify"


def accepted(approval, gate, version):
    if version != contract_versions.CANDIDATE:
        return approved_reply(approval["reply"], gate)
    return (approval["parser"] == "1.3" and approval["decision"] == "approve"
            and interpret(approval["reply"], gate) == "approve")


def gate1_record(deck, outline, *, pending=None, replay=False):
    root = deck / "06_output/review/gate1"
    token = read(root / "current.json")["snapshot"]
    if not isinstance(token, str) or len(token) != 32 or not token.isalnum():
        raise ValueError("Invalid Gate 1 snapshot")
    if pending is not None and pending != token:
        raise ValueError("Gate 1 presentation changed")
    archive = root / token
    shown = read(archive / "shown.json")
    presented = timestamp(shown["shown_at"])
    content = gate1_content(deck, outline)
    if shown["snapshot"] != token or digest(shown["content"]) != shown["digest"]:
        raise ValueError("Damaged Gate 1 archive")
    if digest(content) != shown["digest"]:
        raise ValueError("Gate 1 changed: " + ", ".join(changed(shown["content"], content)))
    if pending is None:
        approval = read(archive / "approval.json")
        if outline["schema_version"] == contract_versions.CANDIDATE:
            verify_current(archive, approval)
            from scripts.trusted_events import check
            check(deck, 1, shown, approval)
        if (outline.get("approved_by_user") is not True or not accepted(approval, 1, outline["schema_version"])
                or approval["snapshot"] != token or approval["digest"] != shown["digest"]
                or timestamp(approval["approved_at"]) <= presented):
            raise ValueError("Gate 1 approval missing or stale")
        return approval
    if not replay and (archive / "approval.json").exists():
        raise ValueError("Already approved")
    return shown


def gate1(deck, args):
    from scripts import validate

    for name in [*contract_versions.FILES, "01_sources/manifest.json", "06_output/review/gate1"]:
        local(deck / name)
    contract_versions.require_current(deck)
    path = deck / "02_outline.json"
    errors = validate.validate_outline(path)
    if errors:
        raise ValueError(" | ".join(f"{e.path}: {e.message}" for e in errors))
    outline = read(path)
    root = deck / "06_output/review/gate1"
    if args.action == "show-1":
        content = gate1_content(deck, outline)
        token = uuid4().hex
        shown = dict(snapshot=token, shown_at=now(), digest=digest(content), content=content)
        changes = {}
        if outline["schema_version"] == "1.3":
            from scripts.template_duties import diff
            current = root / "current.json"
            previous = read(root / read(current)["snapshot"] / "shown.json")["content"]["outline"] if current.exists() else {}
            if (previous.get("schema_version") == "1.3" and
                    previous.get("evidence_mode", "signed") != outline.get("evidence_mode", "signed")):
                raise ValueError("Cannot change the evidence policy of a displayed project")
            from scripts.fulfillment import measure
            from scripts.template_duties import duties
            if previous:
                prior = measure(duties(previous), set())
                shown["previous_denominator"] = dict(snapshot=read(current)["snapshot"],
                    pairs=prior["pairs"][1] if prior["pairs"] else None,
                    duties=prior["duties"][1] if prior["duties"] else None)
            changes = shown["changes"] = diff(previous, content["outline"])
        atomic(root / token / "shown.json", shown)
        if outline["schema_version"] == "1.3":
            atomic(root / "display.json", {"snapshot": token, "sha256": digest(shown)})
        atomic(root / "current.json", {"snapshot": token})
        outline["approved_by_user"] = False
        atomic(path, outline)
        return {"snapshot": token, "outline": outline, **({"changes": changes} if changes else {}), "source_audit": {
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


def gate2_content(deck):
    from scripts.release_evidence import _check_page, slide_inputs
    from scripts.validate import validate_spec

    spec = read(deck / "03_spec.json")
    outline = read(deck / "02_outline.json")
    gate = gate1_record(deck, outline)
    errors = validate_spec(deck / "03_spec.json")
    if errors:
        raise ValueError("Gate 2: " + " | ".join(e.message for e in errors))
    pages = sorted(set(spec["pilot_slides"]))
    for page, original in zip(spec["slides"], outline["slides"], strict=True):
        svg = local(deck / "04_slides" / page["output_svg"])
        _check_page(page, original, svg if svg.exists() else None)
    plans = [spec["slides"][n-1] for n in pages]
    style = {k: v for k, v in spec.items() if k not in ("slides", "pilot_approved_by_user", "pilot_slides")}
    return {"gate1": digest(gate), "style": style, "pages": pages, "plans": plans,
            "files": slide_inputs(deck, plans)}


def gate2_record(deck, *, pending=None, replay=False):
    from scripts.release_evidence import file_digest

    root = deck / "06_output/review/gate2"
    try:
        content = gate2_content(deck)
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
            from scripts.template_comparison import archive_names
            expected.update(archive_names(deck, archive))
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


def approved_pilot_snapshot(deck, report):
    from scripts.issue_history import unresolved_blockers
    from scripts.render_evidence import check_render
    from scripts.review_packet import validate_review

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
    from scripts.release_evidence import file_digest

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
                 "contact_sheet.png": out / "contact_sheet.png"}
        files.update({page["png_path"]: out / page["png_path"] for page in report["pages"]})
        hashes = {}
        for name, source in files.items():
            target = local(archive / name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(local(source), target)
            hashes[name] = file_digest(target)
        if (hashes["pilot.pptx"] != report["pptx_sha256"]
                or hashes["contact_sheet.png"] != report["contact_sheet_sha256"]
                or any(hashes[p["png_path"]] != p["png_sha256"] for p in report["pages"])
                or read(archive / "qa_report.json") != report):
            raise ValueError("Pilot changed during archival")
        comparisons = []
        if spec["schema_version"] == contract_versions.CANDIDATE:
            from scripts.template_comparison import archive_pilot
            comparisons = archive_pilot(deck, archive, report, hashes)
        shown = dict(snapshot=token, shown_at=now(), content=content, archive=hashes)
        atomic(archive / "shown.json", shown)
        if spec["schema_version"] == "1.3":
            atomic(root / "display.json", {"snapshot": token, "sha256": digest(shown)})
        atomic(root / "current.json", {"snapshot": token, "sha256": digest(shown)})
        spec["pilot_approved_by_user"] = False
        atomic(path, spec)
        return dict(snapshot=token, status="awaiting_user", contact_sheet=str(archive / "contact_sheet.png"),
                    **({"comparisons": comparisons} if comparisons else {}),
                    pages=[dict(slide_number=p["slide_number"], path=str(archive / p["png_path"]))
                           for p in report["pages"]])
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


def verify_current(archive, approval):
    state = read(archive.parent / "current.json")
    if read(archive.parent / "display.json") != dict(snapshot=archive.name, sha256=digest(read(archive / "shown.json"))):
        raise ValueError("Unverified latest display")
    if ((archive / "conflicts").exists() or state.get("decision") != digest(approval)
            or read(archive / "intent.json") != approval):
        raise ValueError("Missing, conflicting or incomplete decision. Recheck the original message.")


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
            record = dict(snapshot=token, digest=shown["digest"] if gate == 1 else digest(shown),
                          event=event, reply=event["text"], parser="1.3", decision=verdict,
                          requested_change=event["text"] if verdict == "modify" else None, approved_at=now())
            atomic(intent, record)
        if "decision" in state and (state["decision"] != digest(record) or not receipt.exists()):
            raise ValueError("Missing or changed committed receipt")
        if receipt.exists() and read(receipt) != record:
            raise ValueError("Changed receipt")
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
    with exclusive(root / "publish.lock"):
        mode = contract_versions.evidence_mode(deck)
        result = (gate1 if gate == 1 else gate2)(deck, args)
        result["evidence_mode"] = mode
        result["buttons"] = ["同意", "要求修改", "不通过"]
        result["binding"] = presentation(deck, gate, read(root / result["snapshot"] / "shown.json"))
        return result



def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="action")
    for action in ("show-1", "approve-1", "show-2", "approve-2"):
        cmd = commands.add_parser(action)
        cmd.add_argument("deck", type=Path)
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
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
