"""T20 automation only. These registered projects and image exports are synthetic."""
from copy import deepcopy
import hashlib
import json
import shutil
import subprocess

import pytest

from scripts import render_qa
from test_e2e_workflow import _run_cli, REPO_ROOT
from test_fetch_media import image_bytes
from test_render_qa import fake_export
from test_v5_01_build import build, project
from test_v5_04_release_12 import activate, checkout, invoke, tools
from test_v5_01_gate2 import approve_pilot, pilot_review
from test_v5_01_signoff import export_three, sign
from test_v5_03_migrate import _snapshot, _write


@pytest.fixture(scope="module")
def registered(tmp_path_factory):
    deck, _ = project(tmp_path_factory.mktemp("handoff"))
    sources = deck / "01_sources"
    sources.mkdir()
    (sources / "KEY_FACTS_ANCHOR.md").write_text("Synthetic study", encoding="utf8")
    (sources / "counterexample.png").write_bytes(image_bytes("PNG"))
    with pytest.MonkeyPatch.context() as boundary:
        boundary.setattr("scripts.page_export.render_libreoffice", fake_export)
        pilot = build(deck, "--pilot")
        pilot_review(deck, render_qa.render_qa(pilot["pptx_path"], renderer="libreoffice"))
        approve_pilot(deck)
        build(deck)
        boundary.setattr("scripts.page_export.render_libreoffice", export_three)
        assert sign(deck)["status"] == "passed"
    return deck


@pytest.fixture
def deck(registered, tmp_path):
    return shutil.copytree(registered, tmp_path / "交接 副本")


@pytest.fixture
def record():
    data = dict(task_id="trial-17", active_seconds=70, waiting_seconds=40,
                revision_budget={"limit": 3, "used": 1}, roles=[
        dict(role=role, id=actor, model="fixture-1", pages=pages, writes=[])
        for role, actor, pages in [
            ("coordinator", "Owner", []), ("researcher", "Research", []),
            ("art_director", "Designer", [1, 2]), ("author", "Designer", [3]),
            ("critic", "Critic", [])]])
    data["roles"][1].update(counterexample="01_sources/counterexample.png",
                            writes=["01_sources/KEY_FACTS_ANCHOR.md", "01_sources/counterexample.png"])
    return data


@pytest.mark.parametrize("fault,match", [
    ("invented", "invented.png"), ("missing", "counterexample.png"), ("fake", "counterexample.png"),
    ("empty", "KEY_FACTS_ANCHOR"), ("undeclared", "counterexample"), ("researcher", "critic.*Research"),
])
def test_research_evidence_and_writer_must_be_real(deck, record, fault, match):
    from scripts.handoff import capture

    researcher = record["roles"][1]
    image = deck / researcher["counterexample"]
    if fault == "invented":
        researcher["writes"].append("01_sources/invented.png")
    elif fault == "missing":
        image.unlink()
    elif fault == "fake":
        image.write_bytes(b"not a picture")
    elif fault == "empty":
        (deck / "01_sources/KEY_FACTS_ANCHOR.md").write_text("  \n", encoding="utf8")
    elif fault == "undeclared":
        del researcher["counterexample"]
    else:
        record["roles"][4]["id"] = "  rEsEaRcH "
    with pytest.raises(ValueError, match=match):
        capture(deck, record)
    assert not (deck / ".handoff").exists()


def test_conflicting_assignments_stop_before_archiving(deck, record):
    from scripts.handoff import capture

    record["roles"].append(dict(role="author", id="Second", model="fixture-2", pages=[3], writes=[]))
    with pytest.raises(ValueError, match="slide 3.*Designer.*Second"):
        capture(deck, record)
    assert not (deck / ".handoff").exists()


def test_pilot_creators_can_split_pages_and_match_the_signed_review(deck, record, monkeypatch):
    from scripts.handoff import capture
    from scripts.review_packet import bind_review
    from test_v5_01_review import review_data

    monkeypatch.setattr("scripts.page_export.render_libreoffice", export_three)
    qa = render_qa.render_qa(deck, renderer="libreoffice", width=320, height=180)
    packet = bind_review(deck, qa, "Critic", ["Designer", "Owner", "Writer"], "Owner", "fresh_read_only")
    _write(deck / "final-review.json", review_data(packet))
    render_qa.record_visual_review(deck, render_id=qa["render_id"], status="passed",
                                   review_file=deck / "final-review.json")
    roles = record["roles"]
    roles[2]["pages"] = [1]
    roles[3]["id"] = "Writer"
    roles.append(dict(roles[2], id="Owner", pages=[2], writes=["04_slides/slide_02.svg"]))
    snap = capture(deck, record)["snapshot"]
    assert snap["owners"] == {"1": "Designer", "2": "Owner", "3": "Writer"}
    assert snap["recovery"]["next_step"] == "deliver"


@pytest.mark.parametrize("role,pages,actor,match", [
    ("art_director", [1], "Second", "slide 1.*Designer.*Second"),
    ("art_director", [2], "Critic", "critic.*art_director Critic"),
    ("coordinator", [], "Second", "repeated role coordinator"),
    ("researcher", [], "Second", "repeated role researcher"),
    ("critic", [], "Second", "repeated role critic"),
])
def test_more_pilot_creators_do_not_relax_other_roles(deck, record, role, pages, actor, match):
    from scripts.handoff import capture

    record["roles"][2]["pages"] = [1]
    record["roles"].append(dict(role=role, id=actor, model="fixture-2", pages=pages, writes=[]))
    with pytest.raises(ValueError, match=match):
        capture(deck, record)
    assert not (deck / ".handoff").exists()


@pytest.mark.parametrize("index,patch,match", [
    (3, {"writes": ["03_spec.json"], "model": "replacement-2"}, "author.*03_spec.json"),
    (3, {"writes": ["04_slides/slide_01.svg"]}, "author.*slide_01.svg"),
    (3, {"pages": [1]}, "author.*slide 1"),
    (2, {"pages": [3]}, "art_director.*slide 3"),
    (4, {"id": " designer ", "model": "different-model"}, "critic.*Designer"),
    (4, {"writes": ["05_qa/qa_report.json"]}, "critic.*05_qa"),
    (1, {"writes": ["06_output/deck.pptx"]}, "researcher.*06_output"),
    (1, {"writes": ["01_sources/../03_spec.json"]}, "03_spec.json"),
    (1, {"model": ""}, "model"),
    (3, {"pages": []}, "slide 3"),
])
def test_model_switch_never_grants_permission(deck, record, index, patch, match):
    from scripts.handoff import capture

    record["roles"][index].update(patch)
    with pytest.raises(ValueError, match=match):
        capture(deck, record)
    assert not (deck / ".handoff").exists()


def _run(deck, record, *args, code=0):
    _write(deck / "record.json", record)
    result = _run_cli("handoff.py", deck, "--record", "record.json", *args, "--json")
    assert result.returncode == code, (result.stdout, result.stderr)
    return json.loads(result.stdout)


def test_signed_project_rechecked_after_a_model_switch_and_lost_png(deck, record):
    asset = "01_sources/counterexample.png"
    record["roles"][1]["writes"] = [asset, "01_sources/KEY_FACTS_ANCHOR.md"]
    initial = _snapshot(deck)
    before = _run(deck, record)
    snap = before["snapshot"]
    assert snap["commit"] == subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True).strip()
    skills = ["skills/ppt-workflow/SKILL.md", ".agents/skills/ppt-workflow/SKILL.md",
              ".claude/skills/ppt-workflow/SKILL.md"]
    assert snap["skills"] == {p: hashlib.sha256((REPO_ROOT / p).read_bytes()).hexdigest() for p in skills}
    assert snap["owners"] == {"1": "Designer", "2": "Designer", "3": "Designer"}
    assert snap["files"][asset] == initial[asset]
    assert snap["record"] == record and snap["recovery"]["next_step"] == "deliver"
    assert snap["evidence"]["qa"]["status"] == "passed"
    for field in ("gate1", "gate2", "build", "render", "history"):
        assert snap["evidence"][field]
    second = deepcopy(record)
    second["roles"][3]["model"] = "fixture-2"
    second["waiting_seconds"] += 30
    after = _run(deck, second, "--before", before["id"])
    assert after["changes"]["roles"] and after["changes"]["files"] == []
    assert after["snapshot"]["recovery"]["next_step"] == "deliver"
    assert after["snapshot"]["previous"] == before["id"]
    assert not after["can_sign_off"]
    png = "05_qa/pages/slide_03.png"
    (deck / png).unlink()
    second["roles"][0]["deletes"] = [png]
    lost = _run(deck, second, "--before", after["id"])
    assert lost["changes"]["files"] == [png]
    assert lost["changes"]["deleted"] == [png]
    assert lost["snapshot"]["recovery"]["redo"] == ["render", "review"]
    assert lost["snapshot"]["recovery"]["valid"] == ["gate1", "gate2", "build"]
    remaining = _snapshot(deck)
    assert all(remaining.get(p) == value for p, value in initial.items() if value and p != png)


def test_migration_preserves_history_but_revokes_old_authority(deck, record):
    from scripts.handoff import capture
    from scripts.slot_migration_transaction import execute

    first = capture(deck, record)
    assert first["snapshot"]["recovery"]["next_step"] == "deliver"
    migrated = execute(deck, development=True, apply=True)
    assert migrated["status"] == "applied"
    with pytest.raises(ValueError, match="author.*slide 3.*Gate 2"):
        capture(deck, record, first["id"])
    record["roles"][3]["pages"] = []
    after = capture(deck, record, first["id"])
    assert after["changes"]["migration"] == migrated["batch_id"]
    assert "owners" in after["changes"]["fields"]
    assert after["snapshot"]["version"] == "1.2"
    assert after["snapshot"]["recovery"]["redo"] == ["gate1", "gate2", "build", "render", "review"]
    proof = after["snapshot"]["evidence"]
    assert proof["qa"]["status"] == "pending_visual_review"
    assert all(proof[key] is None for key in ("gate1", "gate2", "build", "render"))
    prior = json.loads((deck / ".handoff" / (first["id"] + ".json")).read_bytes())
    assert prior["evidence"]["qa"]["status"] == "passed"
    assert not after["can_sign_off"]


def test_registered_upgrade_can_resume_without_reinterpreting_it_as_a_rehearsal(
        deck, record, checkout, monkeypatch):
    from scripts import release_registry
    from scripts.handoff import capture

    first = capture(deck, record)
    root, registration = checkout
    activate(root, registration)
    result = invoke(root, deck, "--apply")
    (root / "scripts/later_reader.py").write_bytes(b"# A later tool can read history only.")
    record["roles"][3]["pages"] = []
    monkeypatch.setattr(release_registry, "ROOT", root)
    from scripts.upgrade_registry import require_upgrade
    with pytest.raises(release_registry.MigrationClosed):
        require_upgrade()
    second = capture(deck, record, first["id"])
    assert second["changes"]["migration"] == result["batch_id"]
    assert second["snapshot"]["recovery"]["next_step"] == "gate1"
    assert second["can_sign_off"] is False


def test_migration_does_not_erase_author_of_rebound_nonpilot_svg(deck, record, monkeypatch):
    from scripts.fetch_media import fetch_media
    from scripts.handoff import capture
    from scripts.review_packet import bind_review
    from scripts.slot_migration_transaction import execute
    from test_v5_01_review import review_data

    raw = deck / "00_raw/texture.png"
    raw.parent.mkdir()
    raw.write_bytes(image_bytes("PNG"))
    item, = fetch_media(deck, slide=3, local=raw, credit="Synthetic", update_spec=True)["media"]
    svg = deck / "04_slides/slide_03.svg"
    link = f'<image href="{item["svg_href"]}" x="600" y="200" width="480" height="270"/>'
    svg.write_text(svg.read_text("utf8").replace("</svg>", link + "</svg>"), encoding="utf8")
    build(deck)
    monkeypatch.setattr("scripts.page_export.render_libreoffice", export_three)
    qa = render_qa.render_qa(deck, renderer="libreoffice", width=320, height=180)
    packet = bind_review(deck, qa, "Critic", ["Designer", "Writer"], "Owner", "fresh_read_only")
    _write(deck / "final-review.json", review_data(packet))
    render_qa.record_visual_review(deck, render_id=qa["render_id"], status="passed",
                                   review_file=deck / "final-review.json")
    record["roles"][3]["id"] = "Writer"
    first = capture(deck, record)
    assert first["snapshot"]["recovery"]["next_step"] == "deliver"
    execute(deck, development=True, apply=True)
    assert 'data-slot-id="main"' in svg.read_text("utf8")
    record["roles"][3].update(id="Replacement", pages=[])
    after = capture(deck, record, first["id"])
    expected = hashlib.sha256(svg.read_bytes()).hexdigest()
    assert expected != first["snapshot"]["creators"]["3"]["sha256"]
    assert after["snapshot"]["creators"]["3"] == dict(id="Writer", sha256=expected)
    record["roles"][4]["id"] = "Writer"
    with pytest.raises(ValueError, match="critic.*Writer.*slide 3"):
        capture(deck, record, after["id"])


def test_undeclared_real_write_and_missing_basis_are_blocked(deck, record):
    from scripts.handoff import capture

    token = capture(deck, record)["id"]
    spec = deck / "03_spec.json"
    spec.write_bytes(spec.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="writer.*03_spec.json"):
        capture(deck, record, token)
    old = deck / ".handoff" / (token + ".json")
    old.write_bytes(b"{}")
    damaged = _snapshot(deck)
    with pytest.raises(ValueError, match="prior handoff"):
        capture(deck, record, token)
    assert _snapshot(deck) == damaged


@pytest.mark.parametrize("missing", ["task_id", "revision_budget", "active_seconds", "waiting_seconds"])
def test_missing_record_names_the_field(deck, record, missing):
    from scripts.handoff import capture

    del record[missing]
    with pytest.raises(ValueError, match=missing):
        capture(deck, record)


def test_three_digit_filename_still_belongs_to_original_page(deck, record):
    from scripts.handoff import capture

    spec = json.loads((deck / "03_spec.json").read_bytes())
    spec["slides"][2]["output_svg"] = "slide_003.svg"
    _write(deck / "03_spec.json", spec)
    folder = deck / "04_slides"
    (folder / "slide_03.svg").rename(folder / "slide_003.svg")
    record["roles"][3]["writes"] = ["04_slides/slide_003.svg"]
    result = capture(deck, record)
    assert result["snapshot"]["owners"]["3"] == "Designer"
    assert result["snapshot"]["recovery"]["next_step"] == "build"


def test_signed_qa_cannot_be_relabelled_with_a_different_author(deck, record):
    from scripts.handoff import capture

    record["roles"][3]["id"] = "Unrecorded"
    with pytest.raises(ValueError, match="review.*Unrecorded"):
        capture(deck, record)


def test_swapping_roles_cannot_hide_the_author_of_unchanged_pages(deck, record):
    from scripts.handoff import capture

    first = capture(deck, record)
    (deck / "05_qa/contact_sheet.png").unlink()
    record["roles"][0]["deletes"] = ["05_qa/contact_sheet.png"]
    record["roles"][2]["id"] = record["roles"][3]["id"] = "Replacement"
    record["roles"][4]["id"] = "Designer"
    with pytest.raises(ValueError, match="critic.*Designer.*slide 1"):
        capture(deck, record, first["id"])


def test_omitting_before_cannot_restart_a_task_and_erase_authorship(deck, record):
    first = _run(deck, record)
    (deck / "05_qa/contact_sheet.png").unlink()
    record["roles"][2]["id"] = record["roles"][3]["id"] = "Replacement"
    record["roles"][4]["id"] = "Designer"
    archive = _snapshot(deck / ".handoff")
    error = _run(deck, record, code=1)
    assert "--before" in str(error["errors"]) and first["id"] in str(error["errors"])
    assert not error["can_sign_off"] and _snapshot(deck / ".handoff") == archive


def test_only_latest_record_of_the_same_task_can_resume(deck, record):
    from scripts.handoff import capture

    first = capture(deck, record)["id"]
    other = dict(record, task_id="another-task")
    unrelated = capture(deck, other)["id"]
    advanced = dict(record, active_seconds=250, waiting_seconds=500,
                    revision_budget={"limit": 3, "used": 2})
    latest = capture(deck, advanced, first)["id"]
    archive = _snapshot(deck / ".handoff")
    for old in (first, unrelated, None):
        with pytest.raises(ValueError, match=latest):
            capture(deck, record, old)
    for key in ("active_seconds", "waiting_seconds", "revision_budget"):
        with pytest.raises(ValueError, match=key):
            capture(deck, {**advanced, key: record[key]}, latest)
    assert _snapshot(deck / ".handoff") == archive
    assert capture(deck, other, unrelated)["snapshot"]["previous"] == unrelated
    assert capture(deck, advanced, latest)["snapshot"]["previous"] == latest


@pytest.mark.parametrize("fault", ["lost_root", "changed_root", "lost_latest", "lost_only"])
def test_damaged_or_missing_history_cannot_rewind_a_task(deck, record, fault):
    from scripts.handoff import capture

    first = capture(deck, record)["id"]
    last = first if fault == "lost_only" else capture(deck, dict(record, active_seconds=80), first)["id"]
    archive = deck / ".handoff"
    damaged = archive / ((first if "root" in fault else last) + ".json")
    if fault == "changed_root":
        damaged.write_bytes(b"{}")
    else:
        damaged.unlink()
    before = {"lost_latest": first, "lost_only": None}.get(fault, last)
    original = _snapshot(deck)
    with pytest.raises(ValueError, match="prior handoff"):
        capture(deck, dict(record, active_seconds=80), before)
    assert _snapshot(deck) == original


def test_snapshot_chain_still_controls_resumption_without_an_index(deck, record):
    from scripts.handoff import capture

    first = capture(deck, record)["id"]
    index, = (deck / ".handoff/heads").glob("*.json")
    original = index.read_bytes()
    latest = capture(deck, record, first)["id"]
    index.write_bytes(original)
    with pytest.raises(ValueError, match="prior handoff"):
        capture(deck, record, first)
    index.unlink()  # Legacy archives contain only the snapshots.
    for wrong in (None, first):
        with pytest.raises(ValueError, match=latest):
            capture(deck, record, wrong)
    assert capture(deck, record, latest)["snapshot"]["previous"] == latest


def test_cannot_read_assignment_outside_the_project(deck):
    result = _run_cli("handoff.py", deck, "--record", "../outside.json", "--json")
    assert result.returncode == 1
    assert "Unsafe project path" in str(json.loads(result.stdout)["errors"])


def test_deletions_must_exist_only_in_the_prior_inventory(deck, record):
    from scripts.handoff import capture

    token = capture(deck, record)["id"]
    coordinator = record["roles"][0]
    png = "05_qa/pages/slide_03.png"
    for name in [png, "05_qa/not-there.png"]:
        coordinator["deletes"] = [name]
        with pytest.raises(ValueError, match="cannot verify deletion"):
            capture(deck, record, token)
    (deck / png).unlink()
    coordinator.update(deletes=[], writes=[png])
    with pytest.raises(ValueError, match="missing declared write"):
        capture(deck, record, token)


@pytest.mark.parametrize("fault", ["authors", "critic", "coordinator", "tamper", "reassign"])
def test_pending_packet_is_bound_to_actual_creators(deck, record, monkeypatch, fault):
    from scripts.handoff import capture
    from scripts.review_packet import bind_review

    monkeypatch.setattr("scripts.page_export.render_libreoffice", export_three)
    qa = render_qa.render_qa(deck, renderer="libreoffice", width=320, height=180)
    assert qa["status"] == "pending_visual_review" and not qa.get("review")
    actors = dict(critic="Critic", authors=["Designer"], coordinator="Owner")
    if fault in actors:
        actors[fault] = ["Impostor"] if fault == "authors" else "Impostor"
    packet = bind_review(deck, qa, isolation="fresh_read_only", **actors)
    if fault == "tamper":
        path = deck / "06_output/review/packets" / (qa["render_id"] + ".json")
        _write(path, dict(packet, packet_id="changed"))
    if fault == "reassign":
        first = capture(deck, record)
        record["roles"][3]["id"] = "Replacement"
        current = capture(deck, record, first["id"])
        resumed = current["snapshot"]
        assert resumed["creators"]["3"]["id"] == "Designer"
        assert resumed["evidence"]["packet"]["packet_id"] == packet["packet_id"]
        bind_review(deck, qa, "Critic", ["Designer", "Replacement"], "Owner", "fresh_read_only")
        record["roles"][0]["writes"] = [
            f"06_output/review/{kind}/{qa['render_id']}.json" for kind in ("packets", "renders")]
        with pytest.raises(ValueError, match="review.*authors"):
            capture(deck, record, current["id"])
    else:
        with pytest.raises(ValueError, match="review.*" + ("packet" if fault == "tamper" else fault)):
            capture(deck, record)
