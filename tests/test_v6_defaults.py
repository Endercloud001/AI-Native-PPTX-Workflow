"""Replay engineering conversations only. Never consume an actual user's deck or reply."""
import json
import sys

import pytest

from scripts import approvals as a, contract_versions as versions, trusted_events as events
from test_build_pptx import make_spec
from test_e2e_workflow import _run_cli
from test_v5_01_review import review_data
from test_validate import outline, spec

REQUEST = "制作一份 PPT，讲清楚菜园轮值怎么交接。"
COPY = [
    ("菜园轮值怎么交接", "交班前先看水桶，再看值班本"),
    ("浇完水要给下一班留多少", "交班时桶里至少留 5 升水"),
    ("把异常写进值班本", "留下日期、地块和漏水位置"),
]


def cli(command, *args, ok=True):
    result = _run_cli(command + ".py", *args)
    assert (result.returncode == 0) == ok, (command, args, result.stdout, result.stderr)
    if ok and result.stdout.strip():
        return json.loads(result.stdout)


def start(deck, *, signed=False):
    assert versions.project_version(deck) == "1.3"
    raw = deck / "00_raw"
    raw.mkdir(parents=True)
    (raw / "handbook.md").write_text(COPY[1][1], encoding="utf8")
    result = _run_cli("ingest.py", raw, "--deck", deck)
    assert not result.returncode, result.stderr
    sources = deck / "01_sources"
    (sources / "KEY_FACTS_ANCHOR.md").write_text(f"K01 | {COPY[1][1]} | [S01]", encoding="utf8")
    slides = [dict(slide_number=n, section="轮值", page_type=kind, action_title=title,
                   key_points=[point], density="low", source_refs=["S01"] if n == 2 else [])
              for n, ((title, point), kind) in enumerate(zip(COPY, ["cover", "content", "ending"]), 1)]
    slides[1]["required_claims"] = [dict(claim_id="K01", source_id="S01", locator=COPY[1][1],
        statement=COPY[1][1], numbers=["5"], unit="升", time_range="交班时", limitations=["至少"])]
    draft = sources / "draft.json"
    a.atomic(draft, dict(project_slug="garden", topic=REQUEST, audience="轮值同学",
                         scenario="training", language="zh-CN", target_slide_count=3,
                         narrative_arc="先看现场，再交接记录", slides=slides))
    cli("contract_versions", "init", deck, "--outline", draft, *(["--signed"] if signed else []))
    cli("validate", "outline", deck/"02_outline.json", "--sources-dir", sources, "--json")
    return cli("approvals", "show-1", deck)


def respond(deck, shown, reply, ok=True):
    return cli("approvals", f'approve-{shown["binding"]["gate"]}', deck,
               "--snapshot", shown["snapshot"], "--reply", reply, ok=ok)


@pytest.mark.parametrize("signed", [False, True])
def test_project_pins_evidence_mode(tmp_path, signed, monkeypatch):
    deck = tmp_path / "garden"
    shown = start(deck, signed=signed)
    mode = "signed" if signed else "local"
    assert shown["evidence_mode"] == mode
    op = deck/"02_outline.json"
    doc = a.read(op)
    assert doc["schema_version"] == "1.3" and doc["approved_by_user"] is False
    assert doc["visual_strategy"]["pilot_policy"] == "representative"
    a.atomic(op, {**doc, "evidence_mode": "local" if signed else "signed"})
    cli("approvals", "show-1", deck, ok=False)
    a.atomic(op, doc)
    cli("approvals", "approve-1", deck, "--snapshot", shown["snapshot"], "--event", "missing", ok=False)
    if signed:
        respond(deck, shown, "大纲通过", ok=False)
        assert not a.read(op)["approved_by_user"]
        a.atomic(op, dict(doc, evidence_mode="local"))
        a.atomic(deck/".workflow.json", dict(schema_version=doc["schema_version"], evidence_mode="local"))
        cli("approvals", "show-1", deck, ok=False)
        respond(deck, shown, "大纲通过", ok=False)
        return
    monkeypatch.setenv("PPT_DISABLE_13_WRITES", "1")
    respond(deck, shown, "大纲通过", ok=False)
    monkeypatch.delenv("PPT_DISABLE_13_WRITES")
    change = respond(deck, shown, "可以，但先改一下标题")
    assert change["decision"] == "modify" and not a.read(op)["approved_by_user"]
    doc["slides"][0]["action_title"] = "交班前看哪里"
    a.atomic(op, doc)
    revised = cli("approvals", "show-1", deck)
    respond(deck, shown, "同意", ok=False)
    reply = "  大纲没问题，按这个做吧！  "
    record = respond(deck, revised, reply)
    assert record["reply"] == reply and record["event"]["channel"] == "local"
    assert record == respond(deck, revised, reply) == a.gate1_record(deck, a.read(op))
    pointer = deck/"06_output/review/gate1/current.json"
    a.atomic(pointer, None)
    respond(deck, revised, reply, ok=False)
    pointer.unlink()
    assert respond(deck, revised, reply) == record
    binding = revised["binding"]
    for field, value in [("gate", 2), ("snapshot", shown["snapshot"]), ("project", events.project(tmp_path))]:
        with pytest.raises(ValueError):
            events.verify(deck, "decision", record["event"]["id"], {**binding, field: value})
    event = deck / "06_output/review/local" / (record["event"]["id"] + ".json")
    a.atomic(event, dict(record["event"], text="不通过"))
    with pytest.raises(ValueError):
        a.gate1_record(deck, a.read(op))
    a.atomic(event, record["event"])
    (deck / ".workflow.json").unlink()
    with pytest.raises(ValueError):
        a.gate1_record(deck, a.read(op))


def plan(deck, shown):
    outline = shown["outline"]
    spec = make_spec(pilot_approved_by_user=False)
    spec.update(schema_version=outline["schema_version"], project_slug=outline["project_slug"])
    for page, (title, point) in zip(spec["slides"], COPY):
        page.update(action_title=title, speaker_notes=f"请大家在交班时现场核对。{point}，交班人和接班人一起确认。",
                    template_layout_ref="", layout_decision=dict(mode="manual",
                    layout_id=page["layout_pattern"], reason="菜园交接，每页一个可核对的动作"))
        page["blocks"][0]["content"] = {"text": point}
    spec["slides"][1]["blocks"][0]["evidence"] = outline["slides"][1]["required_claims"]
    a.atomic(deck/"03_spec.json", spec)
    cli("validate", "spec", deck/"03_spec.json", "--outline", deck/"02_outline.json", "--check-templates", "--json")


def write_pages(deck, pilot):
    folder = deck / "04_slides"
    folder.mkdir(exist_ok=True)
    for n in ([1, 2] if pilot else [3]):
        title, point = COPY[n-1]
        heading, body = (40, 84) if n == 2 else (56, 40)
        (folder / f"slide_{n:02}.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
            '<rect width="1280" height="720" fill="#F4F6EF"/>'
            '<rect x="82" y="150" width="100" height="9" fill="#B34922"/>'
            f'<text x="80" y="258" font-family="Microsoft YaHei" font-size="{heading}" fill="#163B32" '
            f'data-text-role="title">{title}</text>'
            f'<text x="82" y="420" font-family="Microsoft YaHei" font-size="{body}" fill="#245344" '
            f'data-block-id="main-card">{point}</text></svg>', encoding="utf8")


def author(deck, pilot):
    write_pages(deck, pilot)
    cli("validate", "svg", deck/"04_slides", "--spec", deck/"03_spec.json", "--json")
    result = cli("build_pptx", deck, *(["--pilot"] if pilot else []), "--json")
    assert result["is_native_editable"] and result["notes_written"]
    report = cli("render_qa", deck/"06_output/pilot.pptx" if pilot else deck, "--json")
    cli("validate", "qa", deck, "--for-review", "--json")
    return report


def test_default_two_slots_reach_native_pilot(tmp_path):
    from PIL import Image
    from pptx import Presentation
    from scripts.release_evidence import file_digest
    import hashlib

    deck = tmp_path / "garden"
    shown = start(deck)
    assert respond(deck, shown, "没问题，可以继续了")["decision"] == "approve"
    plan(deck, shown)
    sp = deck / "03_spec.json"
    data = a.read(sp)
    hero = data["slides"][0]
    hero["layout_pattern"] = hero["layout_decision"]["layout_id"] = "hero_photo"
    slots = ["bucket", "logbook"]
    hero["image_slots"] = [dict(slot_id=k, acquisition_mode="local_asset",
                                aspect_ratio="16:9", fallback_mode="vector_only") for k in slots]
    a.atomic(sp, data)
    write_pages(deck, True)
    svg = deck/"04_slides/slide_01.svg"
    pictures = "".join(f'<image data-slot-id="{key}" x="{x}" y="460" width="384" height="216" '
                       'href="pending.png"/>' for x, key in zip([82, 520], slots))
    svg.write_text(svg.read_text("utf8").replace("</svg>", pictures + "</svg>"), encoding="utf8")
    expected = set()
    for key, color in zip(slots, ["navy", "teal"]):
        image = deck / f"{key}.png"
        Image.new("RGB", (400, 225), color).save(image)
        result = cli("fetch_media", deck, "--slide", 1, "--slot-id", key, "--local", image,
                     "--role", "coordinator", "--update-spec", "--json")
        expected.add(file_digest(deck/result["media"][0]["relative_path"]))
    manifest = a.read(deck/"04_slides/assets/media_manifest.json")
    assert manifest["schema_version"] == shown["outline"]["schema_version"]
    assert {row["slot_id"] for row in manifest["media"]} == set(slots)
    result = cli("build_pptx", deck, "--pilot", "--json")
    page = Presentation(result["pptx_path"]).slides[0]
    assert len(expected) == 2
    assert {hashlib.sha256(s.image.blob).hexdigest() for s in page.shapes if s.shape_type == 13} == expected


def assign(deck, critic, *args, ok=True):
    return cli("review_packet", deck, "--author", "maker", "--critic", critic, "--coordinator", "owner",
               "--isolation", "fresh_read_only", "--can-view", *args, "--json", ok=ok)


def simulated_review(deck, report, pilot):
    # Replay messages, not a live independent viewer. Real host and unmodified sign-off checks.
    assign(deck, "maker", ok=False)
    if pilot:
        old = assign(deck, "replay-offline")
        packet = assign(deck, "replay-pilot", "--supersedes", old["packet_id"], "--reason", "模拟断线")
        assert cli("review_packet", deck, "--status")[0]["state"] == "revoked"
        cli("approvals", "show-2", deck, ok=False)
    else:
        packet = assign(deck, "replay-final")
    assert packet["required_pages"] == [p["slide_number"] for p in report["pages"]]
    path = deck/"replay.json"
    rows = [dict(slide_number=p["slide_number"], png_sha256=p["png_sha256"],
                 viewed_px=[p["width"], p["height"]], object=COPY[p["slide_number"]-1][0],
                 location="左上", observation="模拟回放，标题在橙色短线下方，正文另起一行", issues=[])
            for p in packet["page_facts"]]
    if pilot:
        a.atomic(path, dict(packet_id=old["packet_id"], context=old["context"], pages=rows))
    cli("review_packet", deck, "--observe-file", path, ok=False)
    a.atomic(path, dict(packet_id=packet["packet_id"], context=packet["context"], pages=rows))
    event = cli("review_packet", deck, "--observe-file", path)
    assert event["channel"] == "local" and event["text"].encode("utf8") == path.read_bytes()
    item = cli("review_packet", deck, "--observe-file", path, "--inspect")
    assert item["event_id"] == event["id"] and item["status"] == "ready" and item["pages"] == rows
    review = dict(review_data(packet), observation_id=event["id"])
    review["pages"][1]["anchors"] = [dict(claim_id="K01", block_id="main-card", visible=True,
                                          location="标题下方", evidence=COPY[1][1])]
    path = deck / "coordinator.json"
    a.atomic(path, review)
    return cli("render_qa", deck, "--record-review", "--render-id", report["render_id"], "--review-file",
               path, "--status", "pending_visual_review" if pilot else "passed", "--json")


def clarify_then_redisplay(deck, shown, question):
    gate = shown["binding"]["gate"]
    path, flag = (("02_outline.json", "approved_by_user") if gate == 1
                  else ("03_spec.json", "pilot_approved_by_user"))
    record = respond(deck, shown, question)
    assert record["decision"] == "clarify" and record["reply"] == question
    assert a.read(deck/path)[flag] is False
    assert cli("recover_delivery", deck, "--json")["next_step"] == f"gate{gate}"
    fresh = cli("approvals", f"show-{gate}", deck)
    assert fresh["snapshot"] != shown["snapshot"]
    respond(deck, shown, "同意", ok=False)
    return fresh


@pytest.mark.skipif(sys.platform != "win32", reason="Production Windows desktop renderer")
def test_default_cli_host(tmp_path):
    deck = tmp_path / "garden"
    shown = clarify_then_redisplay(deck, start(deck), "大纲通过了吧，")
    assert respond(deck, shown, "通过大纲，请继续制作样张。")["decision"] == "approve"
    plan(deck, shown)
    pilot = author(deck, True)
    simulated_review(deck, pilot, True)
    shown = clarify_then_redisplay(deck, cli("approvals", "show-2", deck), "样页没问题吧，继续制作吧")
    assert respond(deck, shown, "样页挺好，就这样继续吧")["decision"] == "approve"
    final = author(deck, False)
    assert cli("recover_delivery", deck, "--json")["next_step"] != "deliver"
    simulated_review(deck, final, False)
    cli("validate", "qa", deck, "--json")
    assert cli("recover_delivery", deck, "--json")["next_step"] == "deliver"
    page = deck/"04_slides/slide_03.svg"
    old = page.read_bytes()
    page.write_bytes(old + b" ")
    cli("validate", "qa", deck, "--json", ok=False)
    assert cli("recover_delivery", deck, "--json")["next_step"] != "deliver"
    page.write_bytes(old)
    assert cli("recover_delivery", deck, "--json")["next_step"] == "deliver"


def test_local_template_replay(tmp_path, outline, spec, capsys, monkeypatch):
    """Three original templates. Simulated export, reviewer and playback, real checks."""
    from scripts import critic_packets, render_qa, review_packet, template_comparison as tc
    from scripts.build_pptx import build_deck
    from scripts.fulfillment import coverage
    from scripts.template_preselect import preselect
    from test_v6_pilot import export, reference
    from test_v6_story import setup_story, measure_story, finish_story, synthetic_rows
    from test_v6_template_measure import plan_toc
    from test_v6_critic_observations import pages_for
    deck = tmp_path
    plan_toc(deck, outline, spec, prepare=setup_story)
    sources = deck/"01_sources"
    duties = outline["visual_strategy"]["template_duties"]
    calibrations = [deck/d["calibration"] for d in duties]
    assert not (deck/"02_outline.json").exists()
    for duty, path in zip(duties, calibrations):
        layout = a.read(path)["layout"]
        task = dict(sources=[d["source"] for d in duties], canvas=spec["canvas"],
                    reading_task=layout["reading_task"], relation=layout["relation"],
                    estimated_blocks=len(layout["slots"]))
        assert preselect(sources/"templates", task, calibrations)["preferred"]["source"] == duty["source"]
    draft = sources/"draft.json"
    outline.pop("schema_version")
    a.atomic(draft, outline)
    versions.initialize(deck, draft)
    shown = cli("approvals", "show-1", deck)
    assert respond(deck, shown, "大纲没问题，按这个做吧")["decision"] == "approve"
    spec.update(schema_version=shown["outline"]["schema_version"])
    a.atomic(deck/"03_spec.json", spec)
    measure_story(deck, capsys)
    monkeypatch.setattr("scripts.page_export.render_libreoffice", export)
    monkeypatch.setattr("scripts.comparison_evidence.render_originals", reference)
    for pilot in (True, False):
        if not pilot:
            finish_story(deck)
        package = build_deck(deck, pilot=pilot)["pptx_path"]
        report = render_qa.render_qa(package, renderer="libreoffice", width=320, height=180)
        packet = review_packet.bind_review(deck, report, "replay-" + report["purpose"],
            ["writer"], "owner", "fresh_read_only", can_view=True)
        path = deck/"reply.json"
        echo = dict(packet_id=packet["packet_id"], context=packet["context"])
        a.atomic(path, dict(**echo, pages=pages_for(packet)))
        event = critic_packets.receive(deck, report, reply_file=path)
        binding = tc.open_comparison(deck, report)
        rows = synthetic_rows(deck, report, binding)
        a.atomic(path, dict(**echo, comparisons=rows))
        with pytest.raises(ValueError):
            tc.receive_comparison(deck, report, reply_file=path)
        a.atomic(path, dict(**echo, opened_at=binding["opened_at"], comparisons=rows))
        tc.receive_comparison(deck, report, reply_file=path)
        a.atomic(path, dict(review_data(packet), observation_id=event["id"]))
        reviewed = render_qa.record_visual_review(deck, render_id=report["render_id"], review_file=path,
                                                  status=None if pilot else "passed")
        if pilot:
            shown = cli("approvals", "show-2", deck)
            assert len(shown["comparisons"]) == 3
            assert shown["pilot_coverage"]["deferred"] == [["nav", n] for n in (3, 4, 5)]
            assert respond(deck, shown, "通过样页")["decision"] == "approve"
    assert coverage(deck, reviewed)["pairs"] == [6, 6]
    assert cli("recover_delivery", deck, "--json")["next_step"] == "deliver"
    (deck/"06_output/review/local"/(event["id"] + ".json")).unlink()
    assert cli("recover_delivery", deck, "--json")["next_step"] != "deliver"
