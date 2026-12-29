"""Read only public critic replies and tool activity. Never modify a project here."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import sqlite3
from time import monotonic

from scripts.project_io import local, timestamp

DSH_ROOT = Path.home() / ".dsh/sessions"
ORCA_DB = Path(os.getenv("APPDATA", str(Path.home()))) / "orca/agent-session-domain.db"
MAX_BYTES = 64 * 1024 * 1024


class RejectedReply(ValueError):
    """A bound but unusable public reply must not disappear on transcription fallback."""

    def __init__(self, reason, candidates):
        super().__init__(reason)
        self.candidates = candidates


def parse(text):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate key in independent reply")
        return result

    def finite(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("Non-finite number in independent reply")
        return number

    return json.loads(text, object_pairs_hook=unique, parse_constant=finite, parse_float=finite)


def differences(left, right, path="$"):
    """Preserve array order and JSON types (in particular true != 1)."""
    if type(left) is not type(right):
        return [path]
    if isinstance(left, dict):
        return [entry for k in sorted(left.keys() | right.keys())
                for entry in ([f"{path}.{k}"] if k not in left or k not in right
                              else differences(left[k], right[k], f"{path}.{k}"))]
    if isinstance(left, list):
        return [entry for i in range(max(len(left), len(right)))
                for entry in ([f"{path}[{i}]"] if i >= min(len(left), len(right))
                              else differences(left[i], right[i], f"{path}[{i}]"))]
    return [] if left == right else [path]


def _bounded(deadline, size):
    if monotonic() > deadline or size > MAX_BYTES:
        raise ValueError("Host log exceeded the time or byte limit")


def _dsh(session, deadline):
    try:
        import zstandard
    except ImportError as exc:
        raise ValueError("Missing optional zstandard decoder. Use a transcribed file.") from exc
    paths = list(DSH_ROOT.glob(f"*/{session}/session.v4.jsonl.zstd"))
    if len(paths) != 1:
        raise ValueError("Missing or ambiguous dsh session")
    path = local(paths[0])
    _bounded(deadline, path.stat().st_size)
    payload = bytearray()
    try:
        with path.open("rb") as src, zstandard.ZstdDecompressor().stream_reader(src) as reader:
            while chunk := reader.read(256 * 1024):
                payload.extend(chunk)
                _bounded(deadline, len(payload))
    except zstandard.ZstdError as exc:
        raise ValueError("Cannot decode dsh session") from exc
    rows = iter(payload.splitlines())
    header = json.loads(next(rows, b"{}"))
    if header.get("id") != session or header.get("type") != "session":
        raise ValueError("Wrong dsh session")
    calls = {}
    for seq, line in enumerate(rows):
        _bounded(deadline, len(payload))
        row = json.loads(line)
        data = row.get("data", {})
        at = row["time"]
        if row["seq"] != seq:
            yield "unknown", seq, at, None
        if row["type"] == "tool/call":
            calls[data["callId"]] = (row["seq"], data["name"], data["arguments"])
        elif row["type"] == "tool/result":
            msg = data["message"]
            n, name, args = calls.pop(msg["toolCallId"], (seq, "", "{}"))
            if msg.get("isError") is False:
                yield "tool", n, at, (name, json.loads(args) if isinstance(args, str) else args)
            elif msg.get("isError") is not True:
                yield "unknown", n, at, None
        elif row["type"] == "assistant/message":
            if calls:
                yield "unknown", seq, at, None
            for block in data["message"]["content"]:
                if block.get("type") == "text":
                    yield "reply", row["seq"], at, block["text"]


def _codex_child(conn, session, deadline, parent, size):
    # Orca can publish the child result solely on a parent roster item. Project
    # only the named child's public block, never sibling text or private detail.
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                        "AND name='journal_item_subagent_names'").fetchone():
        return
    sql = """SELECT i.session_id, i.ordinal, json_extract(i.payload_json,'$.observedAt'),
                    json_extract(b.value,'$.lastMessage')
             FROM journal_item_subagent_names AS n
             JOIN journal_items AS i USING(session_id, epoch, item_id)
             JOIN json_each(i.payload_json,'$.body.blocks') AS b
             WHERE n.subagent_id=? AND n.hidden=0 AND i.hidden=0 AND i.kind='message'
               AND i.subagent_row=1 AND i.message_role IN ('assistant','system')
               AND json_extract(b.value,'$.type')='subagent'
               AND json_extract(b.value,'$.id')=n.subagent_id
               AND json_extract(b.value,'$.state')='completed'
               AND json_type(b.value,'$.lastMessage')='text'
             ORDER BY i.ordinal"""
    for owner, ordinal, observed, text in conn.execute(sql, (session,)):
        size += len(text.encode())
        _bounded(deadline, size)
        if parent is not None and parent != owner:
            raise ValueError("Ambiguous Orca task identity")
        parent = owner
        yield "reply", ordinal, observed, text


def _orca(session, deadline):
    # A child task can be embedded in the parent journal. Never read other agents' text.
    sql = """SELECT session_id, ordinal, payload_json FROM journal_items
             WHERE (producer_agent_id=? OR (session_id=? AND producer_agent_id IS NULL))
               AND (kind='tool-call' OR (kind='message' AND message_role='assistant'))
             ORDER BY ordinal"""
    try:
        with closing(sqlite3.connect(local(ORCA_DB).as_uri()+"?mode=ro", uri=True, timeout=2)) as conn:
            conn.set_progress_handler(lambda: int(monotonic() > deadline), 1000)
            if hasattr(conn, "setlimit"):
                conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_BYTES)
            size, parent, direct = 0, None, set()
            if any(row[1] == "hidden" for row in conn.execute("PRAGMA table_info(journal_items)")):
                sql = sql.replace("ORDER BY ordinal", "AND hidden=0 ORDER BY ordinal")
            for owner, n, raw in conn.execute(sql, (session, session)):
                size += len(raw.encode())
                _bounded(deadline, size)
                if parent is not None and owner != parent:
                    raise ValueError("Ambiguous Orca task identity")
                parent = owner
                row = json.loads(raw)
                if (row.get("agentId") or owner) != session:
                    raise ValueError("Mismatched Orca sender")
                body, at = row["body"], row["observedAt"]
                if body["kind"] == "message" and body.get("role") == "assistant":
                    for block in body["blocks"]:
                        if block.get("type") == "text":
                            direct.add(block["text"])
                            yield "reply", n, at, block["text"]
                elif body.get("state") == "completed":
                    name, args = body["name"], body["input"]
                    if name == "send_message":
                        direct.add(args["Message"])
                        yield "reply", n, at, args["Message"]
                    else:
                        yield "tool", n, at, (name, args)
                elif body.get("state") not in ("failed", "denied"):
                    yield "unknown", n, at, None
            for event in _codex_child(conn, session, deadline, parent, size):
                # A completed roster can mirror an already recorded child reply.
                if event[-1] not in direct:
                    yield event
    except sqlite3.Error as exc:
        raise ValueError(f"Orca read-only journal unavailable: {exc}") from exc


def audit(deck, packet, reads, complete):
    files = packet["attachments"]
    allowed = {(deck / pair[0]).resolve() for pair in [*files["images"], files["anchor"], files.get("allsteps")] if pair}
    allowed.add((Path(__file__).resolve().parents[1] / files["checklist"][0]).resolve())
    if "design_checklist" in packet:
        allowed.add((Path(__file__).resolve().parents[1] / packet["design_checklist"][0]).resolve())
    violations = []
    for n, raw in reads:
        path = (deck / raw).resolve()
        if path not in allowed:
            violations.append(dict(ordinal=n, path=str(path), stage="observation"))
    return dict(status="contaminated" if violations else "clean" if complete else "unknown",
                violations=violations, reads=[dict(ordinal=n, path=p) for n, p in reads])


def read_reply(source, binding):
    """Session identity is a host ID, never a path or an approximate label match."""
    host, session = source
    packet, deck, kind = binding["packet"], binding["deck"], binding["kind"]
    if (host not in ("dsh", "orca") or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", session)
            or session != packet["context"] or kind not in ("observation", "comparison", "amendment", "supplement")):
        raise ValueError("Expected exact assigned host session and review stage")
    threshold = timestamp(binding.get("opened_at", packet["issued_at"]))
    reads, matches = [], []
    # Neither journal proves absence of inherited context. Never label these logs clean.
    events = (_dsh if host == "dsh" else _orca)(session, monotonic()+10)
    for typ, n, at, value in events:
        if typ == "tool" and kind == "observation":
            name, args = value
            if name in ("read", "read_file", "read_image", "view_image") and isinstance(args, dict):
                if path := args.get("file_path") or args.get("path"):
                    reads.append((n, path))
        if typ != "reply":
            continue
        observed = (datetime.fromtimestamp(at/1000, timezone.utc) if isinstance(at, (int, float))
                    else timestamp(at))
        if not threshold <= observed <= datetime.now(timezone.utc):
            continue
        try:
            body = parse(value)
        except ValueError:
            if packet["packet_id"] in value:
                raise RejectedReply(f"Malformed host reply at ordinal {n}", [dict(ordinal=n, text=value)])
            continue
        if not isinstance(body, dict) or body.get("packet_id") != packet["packet_id"]:
            continue
        if body.get("context") != session:
            raise RejectedReply(f"Wrong host context at ordinal {n}", [dict(ordinal=n, text=value)])
        key = {"comparison": "comparisons", "observation": "pages",
               "amendment": "reclassifications", "supplement": "first_sha256"}[kind]
        if key not in body or kind == "comparison" and body.get("opened_at") != binding["opened_at"]:
            continue
        matches.append(dict(text=value, provenance="host_extracted", host=host,
                            source_session_id=session, message_ordinal=n, observed_at=observed.isoformat(),
                            raw_sha256=sha256(value.encode()).hexdigest(), read_audit=audit(deck, packet, reads, False)))
    if len(matches) > 1:
        raise RejectedReply(f"ambiguous {kind} reply. Ordinals: {[m['message_ordinal'] for m in matches]}", matches)
    if not matches:
        raise ValueError(f"Missing {kind} reply for assigned session and time window")
    return matches[0]
