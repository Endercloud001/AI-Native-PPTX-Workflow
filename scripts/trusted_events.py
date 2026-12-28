"""Replay project-local conversation records or verify detached OpenSSH events."""
import json
import os
from pathlib import Path
import re
import subprocess

from scripts.project_io import atomic, digest, local, now, read, timestamp
from scripts.contract_versions import evidence_mode, require_writable, DEFAULT

INBOX = Path("C:/Program Files/PPTWorkflow/events") if os.name == "nt" else Path("/etc/ppt-workflow/events")
KEYGEN = "C:/Windows/System32/OpenSSH/ssh-keygen.exe" if os.name == "nt" else "/usr/bin/ssh-keygen"
CHANNEL = "production"
ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")


def project(deck):
    return digest(os.path.normcase(str(deck.resolve())))


def _path(deck, event_id):
    return local(deck / "06_output/review/local" / f"{event_id}.json")


def record(deck, kind, binding, text, **fields):
    """A content-addressed transcript, never a claim of authenticated identity."""
    require_writable(DEFAULT)
    if evidence_mode(deck) != "local" or not isinstance(text, str) or not text.strip():
        raise ValueError("Expected a nonempty local message in a local project")
    data = dict(channel="local", kind=kind, project=project(deck), binding=binding,
                text=text, at=now(), **fields)
    event_id = "local-" + digest(data)
    atomic(_path(deck, event_id), dict(id=event_id, **data))
    return event_id


def authenticate(data, raw, signature):
    principal = f'{data["project"]}.{data["kind"]}.{data["actor"]}'
    result = subprocess.run([KEYGEN, "-Y", "verify", "-f", str(local(INBOX / "allowed_signers")),
                             "-I", principal, "-n", "ppt-workflow-" + CHANNEL, "-s", str(local(signature))],
                            input=raw, capture_output=True, timeout=10)
    if result.returncode:
        raise ValueError("Unverified event signature or unauthorized actor")


def verify(deck, kind, event_id, binding):
    if not isinstance(event_id, str) or not ID.fullmatch(event_id):
        raise ValueError("Use --event with the upstream reply ID after presentation")
    transcript = evidence_mode(deck) == "local"
    path = _path(deck, event_id) if transcript else local(INBOX / f"{event_id}.json")
    if not path.is_file():
        if transcript:
            raise ValueError("Missing local conversation record")
        raise ValueError("Pending verification. Restore the signed upstream event and retry --event.")
    raw = path.read_bytes()
    data = json.loads(raw)
    if (not isinstance(data, dict) or data.get("id") != event_id or data.get("kind") != kind
            or data.get("channel") != ("local" if transcript else CHANNEL) or data.get("project") != project(deck)
            or not isinstance(data.get("text"), str) or not data["text"].strip()
            or digest(data.get("binding")) != digest(binding)):
        raise ValueError("Unrelated or invalid upstream event")
    at = timestamp(data["at"])
    if "shown_at" in binding and at <= timestamp(binding["shown_at"]):
        raise ValueError("Reply predates presentation")
    if transcript:
        if event_id != "local-" + digest({k: v for k, v in data.items() if k != "id"}):
            raise ValueError("Changed local conversation record")
    else:
        if not isinstance(data.get("actor"), str) or not ID.fullmatch(data["actor"]):
            raise ValueError("Invalid upstream actor")
        authenticate(data, raw, path.with_suffix(".json.sig"))
    return data


def presentation(deck, gate, shown):
    return dict(project=project(deck), gate=gate, snapshot=shown["snapshot"], sha256=digest(shown),
                shown_at=shown["shown_at"], reply=f'gate-{gate}-{shown["snapshot"]}')


def decision(deck, gate, shown, event_id):
    return verify(deck, "decision", event_id, presentation(deck, gate, shown))


def check(deck, gate, shown, receipt):
    event = decision(deck, gate, shown, receipt["event"]["id"])
    if (event != receipt["event"] or receipt["reply"] != event["text"]
            or timestamp(receipt["approved_at"]) < timestamp(event["at"])):
        raise ValueError("Approval no longer matches the original event")
