"""Synthetic public tool events. No user session data is part of this suite."""
import json
from hashlib import sha256
from pathlib import Path
import sqlite3
from uuid import uuid4

import pytest

from scripts import critic_source as source
from scripts.project_io import now


@pytest.mark.parametrize("invalid", ['{"x":1,"x":1}', '{"x":NaN}', '{"x":Infinity}', '{"x":1e999}'])
def test_strict_parse(invalid):
    with pytest.raises(ValueError):
        source.parse(invalid)


def test_field_order_and_array_order():
    assert source.differences({"x": 1, "a": []}, {"a": [], "x": 1}) == []
    assert source.differences({"x": [True, 2]}, {"x": [1, 3]}) == ["$.x[0]", "$.x[1]"]


def test_orca_bound_public_message_and_stage(tmp_path, monkeypatch):
    session, agent = str(uuid4()), str(uuid4())
    db = tmp_path / "host.db"
    monkeypatch.setattr(source, "ORCA_DB", db)
    packet = dict(context=agent, packet_id="ab"*16, issued_at=now(), attachments={
        "images": [["05_qa/contact_sheet.png", "0"]], "anchor": ["anchor.md", "0"],
        "checklist": ["check.md", "0"]})
    body = dict(packet_id=packet["packet_id"], context=agent, pages=[])
    text = json.dumps(body, indent=2).replace("\n", "\r\n")
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE journal_items(session_id,producer_agent_id,ordinal,kind,message_role,payload_json)")
        def add(i, name, args, state="completed", who=agent):
            msg = {"agentId": who, "observedAt": now(), "body": {"name": name,
                   "input": args, "state": state, "kind": "tool-call"}}
            con.execute("INSERT INTO journal_items VALUES (?,?,?,?,?,?)",
                        (session, who, i, "tool-call", None, json.dumps(msg)))
            con.commit()
        add(1, "read_file", {"file_path": "03_spec.json"}, "failed")
        add(2, "send_message", {"Message": text}, who="other")
        add(3, "read_file", {"file_path": "05_qa/qa_report.json"})
        add(4, "send_message", {"Message": text})
        add(5, "read_file", {"file_path": "template.png"})
        origin = ("orca", agent)
        binding = dict(deck=tmp_path, packet=packet, kind="observation")
        reply = source.read_reply(origin, binding)
        assert reply["text"] == text
        assert reply["raw_sha256"] == sha256(text.encode()).hexdigest()
        assert reply["message_ordinal"] == 4
        assert reply["read_audit"]["status"] == "contaminated"
        assert [v["ordinal"] for v in reply["read_audit"]["violations"]] == [3]
        with pytest.raises(ValueError):
            source.read_reply(("orca", str(uuid4())), binding)
        add(6, "send_message", {"Message": text})
        with pytest.raises(ValueError, match="ambiguous"):
            source.read_reply(origin, binding)


def test_incomplete_logs_are_never_clean(tmp_path):
    packet = {"attachments": {"images": [["05_qa/sheet.png", "x"]], "anchor": ["a", "x"],
                              "checklist": ["check.md", "x"]}}
    assert source.audit(tmp_path, packet, [], False)["status"] == "unknown"
