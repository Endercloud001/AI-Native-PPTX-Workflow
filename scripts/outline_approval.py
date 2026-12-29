"""Read the approved outline and interpret decisions for both presentation gates."""
import re

from scripts import contract_versions
from scripts.project_io import digest, local, read, timestamp
from scripts.source_audit import audit_sources


def gate1_content(deck, outline):
    content = outline.copy()
    content.pop("approved_by_user", None)
    audit = audit_sources(deck, content)
    if audit["errors"]:
        raise ValueError(" | ".join(audit["errors"]))
    ids = set()
    for slide in content["slides"]:
        claims = slide.get("required_claims", [])
        if slide["source_refs"] and slide["page_type"] not in contract_versions.STRUCTURAL and not claims:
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
    from scripts.font_pairing import RISK_REPLY
    if gate == 1 and reply.strip() == RISK_REPLY:
        return "approve"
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
    if "font_risk" in shown:
        sample = local(archive / "font-sample.svg").read_text("utf8")
        if digest(sample) != shown["font_risk"]["sample_digest"]:
            raise ValueError("Changed font sample")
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


def verify_current(archive, approval):
    state = read(archive.parent / "current.json")
    if read(archive.parent / "display.json") != dict(snapshot=archive.name, sha256=digest(read(archive / "shown.json"))):
        raise ValueError("Unverified latest display")
    if ((archive / "conflicts").exists() or state.get("decision") != digest(approval)
            or read(archive / "intent.json") != approval):
        raise ValueError("Missing, conflicting or incomplete decision. Recheck the original message.")
