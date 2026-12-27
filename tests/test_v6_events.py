import json
import pytest
from scripts import approvals as a
from test_validate import outline, spec, write
from test_v5_01_gate1 import project, cli


@pytest.fixture
def gate(project):
    deck, op, sp, data = project
    for path in [op, sp]:
        write(path, dict(a.read(path), schema_version="1.3"))
    return deck, cli(deck, "show-1")


def test_cannot_type_reply(gate):
    deck, shown = gate
    cli(deck, "approve-1", "--snapshot", shown["snapshot"], "--reply", "同意", ok=False)
    cli(deck, "approve-1", "--snapshot", shown["snapshot"], "--event", "made-up", ok=False)
    assert not a.read(deck / "02_outline.json")["approved_by_user"]


@pytest.fixture
def upstream(tmp_path, monkeypatch):
    from scripts import trusted_events as t
    protected = tmp_path / "protected"
    protected.mkdir()
    monkeypatch.setattr(t, "INBOX", protected)
    monkeypatch.setattr(t, "CHANNEL", "fixture")
    monkeypatch.setattr(t, "authenticate", lambda *_: None)
    def send(deck, kind, identity, binding, text, **updates):
        event = dict(project=t.project(deck), kind=kind, id=identity, actor="reader", at=a.now(),
                     binding=binding, text=text, channel="fixture", context="separate", can_view=True)
        event.update(updates)
        write(protected / (identity + ".json"), event)
        return event
    return send


@pytest.mark.parametrize("bad", ["early", "project", "gate", "snapshot", "actor", "channel", "reply", "id", None])
def test_reply_object(gate, upstream, bad):
    deck, shown = gate
    binding = shown["binding"]
    event = upstream(deck, "decision", "one", binding, "同意")
    if bad in ("gate", "snapshot", "reply"):
        event["binding"][bad] = "changed"
    elif bad == "early":
        event["at"] = binding["shown_at"]
    elif bad:
        event[bad] = "" if bad == "actor" else "wrong"
    from scripts import trusted_events as t
    write(t.INBOX / "one.json", event)
    status = a.main(["approve-1", str(deck), "--snapshot", shown["snapshot"], "--event", "one"])
    assert status == int(bool(bad))
    if not bad:
        op = a.read(deck / "02_outline.json")
        assert a.gate1_record(deck, op)["event"] == event
        t.INBOX.joinpath("one.json").unlink()
        with pytest.raises((ValueError, OSError)):
            a.gate1_record(deck, op)

def test_detached_signature(gate, tmp_path, monkeypatch):
    import subprocess
    from scripts import trusted_events as t
    deck, shown = gate
    box = tmp_path / "signed"
    box.mkdir()
    monkeypatch.setattr(t, "INBOX", box)
    monkeypatch.setattr(t, "CHANNEL", "fixture")
    key = box / "key"
    subprocess.run([t.KEYGEN, "-t", "ed25519", "-q", "-N", "", "-f", key], check=True)
    principal = t.project(deck) + ".decision.reader"
    (box / "allowed_signers").write_text(principal + " " + key.with_suffix(".pub").read_text())
    event = dict(channel="fixture", project=t.project(deck), actor="reader", kind="decision", id="one",
                 binding=shown["binding"], at=a.now(), text="同意")
    path = box / "one.json"
    write(path, event)
    subprocess.run([t.KEYGEN, "-Y", "sign", "-f", key, "-n", "ppt-workflow-fixture", path], check=True)
    assert t.verify(deck, "decision", "one", shown["binding"]) == event
    monkeypatch.setattr(t, "CHANNEL", "production")
    with pytest.raises(ValueError):
        t.verify(deck, "decision", "one", shown["binding"])
    write(path, dict(event, channel="production"))
    with pytest.raises(ValueError):
        t.verify(deck, "decision", "one", shown["binding"])
