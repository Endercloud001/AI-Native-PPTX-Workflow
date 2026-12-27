"""Verify detached OpenSSH signatures against an administrator-owned trust root."""
import os
from pathlib import Path
import re
import subprocess

from scripts.approvals import digest, local, read, timestamp

INBOX = Path("C:/Program Files/PPTWorkflow/events") if os.name == "nt" else Path("/etc/ppt-workflow/events")
KEYGEN = "C:/Windows/System32/OpenSSH/ssh-keygen.exe" if os.name == "nt" else "/usr/bin/ssh-keygen"
CHANNEL = "production"
ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")


def project(deck):
    return digest(os.path.normcase(str(deck.resolve())))


def authenticate(data, raw, signature):
    principal = f'{data["project"]}.{data["kind"]}.{data["actor"]}'
    result = subprocess.run([KEYGEN, "-Y", "verify", "-f", str(local(INBOX / "allowed_signers")),
                             "-I", principal, "-n", "ppt-workflow-" + CHANNEL, "-s", str(local(signature))],
                            input=raw, capture_output=True)
    if result.returncode:
        raise ValueError("Unverified event signature or unauthorized actor")


def verify(deck, kind, event_id, binding):
    if not isinstance(event_id, str) or not ID.fullmatch(event_id):
        raise ValueError("Use --event with the upstream reply ID after presentation")
    path = local(INBOX / f"{event_id}.json")
    if not path.is_file():
        raise ValueError("Pending verification. Restore the signed upstream event and retry --event.")
    import json
    raw = path.read_bytes()
    data = json.loads(raw)
    if (not isinstance(data, dict) or data.get("id") != event_id or data.get("kind") != kind
            or data.get("channel") != CHANNEL or data.get("project") != project(deck)
            or not isinstance(data.get("actor"), str) or not ID.fullmatch(data["actor"])
            or not isinstance(data.get("text"), str) or not data["text"].strip()
            or digest(data.get("binding")) != digest(binding)):
        raise ValueError("Unrelated or invalid upstream event")
    at = timestamp(data["at"])
    if "shown_at" in binding and at <= timestamp(binding["shown_at"]):
        raise ValueError("Reply predates presentation")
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
        raise ValueError("Approval no longer matches signed event")

