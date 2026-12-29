"""#92. Public CLI, SVG, package and host journal contracts."""
import json
import sqlite3
import sys
from zipfile import ZipFile

import pytest
from lxml import etree as ET

from scripts import approvals as a, layout_decision, template_skeleton
from test_v6_skeleton import selected_toc, spec, outline, upstream, plain_page


def test_reselection_only_invalidates_pilot_members(selected_toc):
    path = selected_toc / "03_spec.json"
    a.atomic(path, dict(a.read(path), pilot_approved_by_user=True))
    for n, retained in [(3, True), (1, False)]:
        assert layout_decision.main([str(selected_toc), "--slide", str(n),
                                     "--manual", "wide", "--reason", "使用宽列"]) == 0
        assert a.read(path)["pilot_approved_by_user"] is retained


def test_mixed_reply_keeps_gate_closed_and_separates_actions(tmp_path):
    from test_v6_defaults import start, respond, cli
    deck = tmp_path / "garden"
    reply = "补充：请使用新字体。\n\n同意大纲。"
    result = respond(deck, start(deck), reply)
    assert result["decision"] == "clarify" and result["reply"] == reply
    assert not a.read(deck / "02_outline.json")["approved_by_user"]
    assert "补充" in result["guidance"]["supplement"]
    assert "同意大纲" in result["guidance"]["approval"]
    fresh = cli("approvals", "show-1", deck)
    assert respond(deck, fresh, "同意大纲")["decision"] == "approve"


def test_section_skeleton_centers_on_frame_not_padding(tmp_path, outline, spec, upstream, capsys):
    from test_v6_skeleton import make_skeleton_toc, calibrate
    from test_v6_template_measure import handoff

    def prepare(deck, outline, spec):
        outline["slides"][1]["page_type"] = "section_divider"
        root = deck / "01_sources/templates"
        geo = a.read(deck / "01_sources/toc.json")["layout"]
        geo.update(reserved=[], skeleton_kind="list_strip")
        geo["title_slot"].update(rect=[60, 230, 510, 120], baseline=310)
        for i, slot in enumerate(geo["slots"]):
            slot.update(rect=[690, 90 + 130*i, 420, 85], baseline=150 + 130*i)
        frame = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                 '<rect x="15" y="20" width="580" height="680" stroke="#132D46" fill="none"/></svg>')
        for ref in ["layouts/layout_15.svg", "elements/decor_15_01.svg"]:
            (root / "试点" / ref).write_text(frame, encoding="utf8")
        calibration = calibrate(root, "试点", geo)
        a.atomic(deck / "01_sources/toc.json", calibration)
        outline["visual_strategy"]["template_duties"][0].update(
            source=calibration["source"], required_features=["纵向条目"])

    deck = make_skeleton_toc(tmp_path, outline, spec, upstream, capsys, prepare=prepare)
    result = template_skeleton.generate(deck, 2)
    assert handoff(deck, capsys)["skeleton"]["skeleton_kind"] == "list_strip"
    title = ET.parse(str(deck / result["svg"])).find(".//*[@data-text-role='title']")
    assert title.get("text-anchor") == "middle" and abs(float(title.get("x")) - 305) <= 2
    from scripts.build_pptx import build_deck
    from scripts.native_delivery import inspect_package
    from pptx import Presentation
    plain_page(deck, 1)
    package = build_deck(deck, pilot=True)["pptx_path"]
    shape = next(s for s in Presentation(package).slides[1].shapes if s.name == "toc-title")
    assert abs((shape.left + shape.width / 2) / 9525 - 305) <= 2
    assert inspect_package(deck, package, [1, 2])["pages"][1]["toc"]["kind"] == "list_strip"


def test_only_speaker_copy_reaches_final_package(selected_toc, upstream, monkeypatch, capsys):
    from test_v6_pilot import cycle

    deck = selected_toc
    (deck / "01_sources/KEY_FACTS_ANCHOR.md").write_text("四章试点", encoding="utf8")
    instruction = "把左框标题居中，保留 13px 留白"
    spec = a.read(deck / "03_spec.json")
    spec["slides"][1]["author_notes"] = instruction
    a.atomic(deck / "03_spec.json", spec)
    template_skeleton.generate(deck, 2)
    plain_page(deck, 1)
    capsys.readouterr()
    assert layout_decision.main([str(deck), "--slide", "2", "--handoff"]) == 0
    assert json.loads(capsys.readouterr().out)["author_notes"] == instruction

    def finish(deck):
        assert layout_decision.main([str(deck), "--slide", "3", "--manual", "wide",
                                     "--reason", "使用宽列"]) == 0
        plain_page(deck, 3)

    package = cycle(deck, upstream, monkeypatch, finish)
    with ZipFile(package) as archive:
        notes = archive.read("ppt/notesSlides/notesSlide2.xml").decode("utf8")
        assert spec["slides"][1]["speaker_notes"] in notes
        assert all(instruction.encode() not in archive.read(name) for name in archive.namelist())


def test_orca_completed_child_public_message_only(tmp_path, monkeypatch):
    from scripts import critic_source as source
    from scripts.project_io import now
    from contextlib import closing

    db = tmp_path / "host.db"
    monkeypatch.setattr(source, "ORCA_DB", db)
    packet = dict(context="child", packet_id="ab"*16, issued_at=now(),
                  attachments=dict(images=[], anchor=None, checklist=["check.md", "0"]))
    binding = dict(packet=packet, deck=tmp_path, kind="observation")
    text = json.dumps(dict(packet_id=packet["packet_id"], context="child", pages=[]))
    with closing(sqlite3.connect(db)) as con:
        con.execute("CREATE TABLE journal_items(session_id,producer_agent_id,ordinal,kind,"
                    "message_role,payload_json,epoch,item_id,hidden,subagent_row)")
        con.execute("CREATE TABLE journal_item_subagent_names(session_id,epoch,item_id,subagent_id,hidden)")
        blocks = [dict(type="subagent", id="other", state="completed", lastMessage=text),
                  dict(type="subagent", id="child", state="completed", lastMessage=text),
                  dict(type="text", text=text)]
        row = dict(observedAt=now(), body=dict(kind="message", role="assistant", blocks=blocks))
        con.execute("INSERT INTO journal_items VALUES ('parent',NULL,41,'message','assistant',?,'e','i',0,1)",
                    (json.dumps(row),))
        con.execute("INSERT INTO journal_item_subagent_names VALUES ('parent','e','i','child',0)")
        progress = dict(agentId="child", observedAt=now(), body=dict(
            kind="message", role="assistant", blocks=[dict(type="text", text="Checking the image")]))
        con.execute("INSERT INTO journal_items VALUES ('parent','child',40,'message','assistant',?,'e','p',0,0)",
                    (json.dumps(progress),))
        con.commit()
    original = db.read_bytes()
    reply = source.read_reply(("orca", "child"), binding)
    assert reply["provenance"] == "host_extracted" and reply["text"] == text
    assert reply["read_audit"]["status"] == "unknown"
    with pytest.raises(ValueError):
        source.read_reply(("orca", "other"), dict(binding, packet=dict(packet, context="other")))
    assert db.read_bytes() == original


def test_logged_json_preserves_failed_raw_process_and_both_shapes(tmp_path, monkeypatch):
    from scripts.run_logged import run_json, main
    failed = tmp_path / "bad"
    decode = json.loads

    def observe_decode(raw):
        assert (failed / "stdout").read_bytes() == raw
        assert (failed / "stderr").read_bytes() == b"\xff"
        assert decode((failed / "process.json").read_bytes()) == {"exit_code": 7}
        return decode(raw)

    with monkeypatch.context() as patch, pytest.raises(json.JSONDecodeError):
        patch.setattr(json, "loads", observe_decode)
        run_json([sys.executable, "-B", "-c",
                  "import sys;sys.stdout.buffer.write(b'{');sys.stderr.buffer.write(bytes([255]));sys.exit(7)"],
                 failed)
    assert (failed / "stdout").read_bytes() == b"{"
    assert (failed / "stderr").read_bytes() == b"\xff"
    assert a.read(failed / "process.json")["exit_code"] == 7
    for n, value in enumerate([{"ok": True}, [1, 2]]):
        assert run_json([sys.executable, "-B", "-c", f"print({json.dumps(value)!r})"],
                        tmp_path / str(n)) == (0, value)
    log = tmp_path / "recovery"
    assert main([str(log), "recover_delivery", str(tmp_path), "--json"]) == 0
    assert a.read(log / "stdout")["next_step"] != "deliver"


def test_astra_navigation_and_reselection(tmp_path):
    from pptx import Presentation
    from v7_replay import replay
    with replay(tmp_path) as rounds:
        for label, deck in rounds.items():
            if label == "CI":
                pytest.skip("Astra navigation frames require local replay")
            plan = a.read(deck / "03_spec.json")
            outline = a.read(deck / "02_outline.json")
            axes, centered = {}, []
            for page, source in zip(plan["slides"], outline["slides"], strict=True):
                if source["page_type"] not in {"toc", "section_divider"}:
                    continue
                n = page["slide_number"]
                duty = next(item for item in outline["visual_strategy"]["template_duties"]
                            if n in item["target_slides"] and item.get("calibration"))
                geo = a.read(deck / duty["calibration"])["layout"]
                root = ET.parse(str(deck / "04_slides" / page["output_svg"])).getroot()
                axes[n] = template_skeleton.title_axis(root, geo["title_slot"]["rect"],
                                                      [slot["rect"] for slot in geo["slots"]])
                title = root.find(".//*[@data-text-role='title']")
                if title.get("text-anchor") == "middle" and abs(float(title.get("x")) - axes[n]) <= 2:
                    centered.append(n)
            assert axes == {2: 242.5, 6: 242.5, 10: 242.5, 15: 242.5}
            assert centered == ([] if label == "T1" else [6, 10, 15])
            doc = Presentation(deck / "06_output/deck.pptx")
            leaked = [n for n, slide in enumerate(doc.slides, 1)
                      if "中轴居中" in slide.notes_slide.notes_text_frame.text]
            assert leaked == ([] if label == "T1" else [2, 6, 10, 15])
            for n in [18, 2]:
                decision = plan["slides"][n-1]["layout_decision"]
                report = a.read(deck / "04_slides/measurements" / (decision["report_sha256"] + ".json"))
                assert plan["pilot_approved_by_user"]
                layout_decision.apply_selection(plan, n, decision["layout_id"], "重新核对", report)
                assert plan["pilot_approved_by_user"] == (n == 18)


def test_accidentally_pasting_author_instruction_blocks_export(selected_toc):
    from scripts.plan_validation import validate_spec
    path = selected_toc / "03_spec.json"
    spec = a.read(path)
    page = spec["slides"][1]
    page["author_notes"] = "左框标题居中"
    page["speaker_notes"] += "\n左框标题居中。"
    a.atomic(path, spec)
    assert "AUTHOR_NOTES_LEAK" in {issue.code for issue in validate_spec(path)}
