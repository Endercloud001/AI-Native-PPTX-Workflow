"""T22/T23. Rehearse a 1.1 project using both legacy writers and a native package."""
import base64
import json
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZipFile

import pytest

from scripts import fetch_media, generate_assets, render_qa
from test_build_pptx import write_spec
from test_e2e_workflow import _run_cli
from test_fetch_media import FakeGet, FakeStreamResponse, image_bytes
from test_generate_assets import FakeResponse
from test_render_qa import fake_export
from test_v5_01_build import build, project
from test_v5_01_gate1 import cli as approve
from test_v5_03_migrate import _snapshot, _write
from test_v5_03_migrate_transaction import interrupt_at
from test_v5_04_media_slots import read, sha


MEDIA = "04_slides/assets/media_manifest.json"
ASSETS = "04_slides/assets/assets_manifest.json"
INPUTS = ("--inputs", "proof.json")
APPLY = ("--development", "--apply", *INPUTS)
URL = "https://example.org/source.webp"
TOOL = "4390cf52f67cb2b0a1134ba5528a56a67a76a91e"


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    deck, spec = project(tmp_path_factory.mktemp("source"))
    raw = deck / "00_raw"
    raw.mkdir()
    web = image_bytes("WEBP")
    generated = image_bytes("WEBP", size=(320, 180))
    (raw / "web.webp").write_bytes(web)
    (raw / "ai.webp").write_bytes(generated)
    _write(deck / "proof.json", {"pages": [
        {"slide_number": 1, "raw_path": "00_raw/web.webp"},
        {"slide_number": 2, "raw_path": "00_raw/ai.webp", "model": "fixture-model"},
    ]})
    for page, mode in zip(spec["slides"], ("web_photo", "ai_generate")):
        page["image_slot"] = dict(prompt="封面配图", aspect_ratio="16:9",
                                  fallback_mode="vector_only", acquisition_mode=mode)
    write_spec(deck, spec)
    with pytest.MonkeyPatch.context() as boundary:
        boundary.setattr(fetch_media.requests, "get", FakeGet(FakeStreamResponse(web)))
        fetch_media.fetch_media(deck, slide=1, url=URL, credit="来源 A", update_spec=True)
        response = FakeResponse(payload={"data": [{"b64_json": base64.b64encode(generated).decode()}]})
        boundary.setattr(generate_assets.requests, "post", lambda *a, **kw: response)
        result = generate_assets.generate_assets(deck, update_spec=True, env={
            "PPT_IMAGE_API_KEY": "fixture-secret", "PPT_IMAGE_MODEL": "fixture-model"})
        assert result["generated"] == 1
        for page in read(deck / "03_spec.json")["slides"][:2]:
            svg = deck / "04_slides" / page["output_svg"]
            href = page["image_slot"]["resolved_asset_path"].split("/", 1)[1]
            image = f'<image href="{href}" x="600" y="200" width="480" height="270"/>'
            svg.write_text(svg.read_text("utf8").replace("</svg>", image + "</svg>"), encoding="utf8")
        pilot = build(deck, "--pilot")
        boundary.setattr("scripts.page_export.render_libreoffice", fake_export)
        render_qa.render_qa(Path(pilot["pptx_path"]), out_dir=deck / "05_qa", renderer="libreoffice")
    return deck


@pytest.fixture
def deck(original, tmp_path):
    return shutil.copytree(original, tmp_path / "隔离 “副本”")


def migrate(deck, *flags, status=0):
    result = _run_cli("migrate_slots.py", deck, *flags, "--json")
    assert result.returncode == status, (result.stdout, result.stderr)
    assert "Traceback" not in result.stderr
    return json.loads(result.stdout)


def test_preview_lists_every_mapping_and_missing_original_proof_without_writing(deck):
    before = _snapshot(deck)
    plan = migrate(deck)
    assert plan["read_only"] and not plan["can_sign_off"] and not plan["can_apply"]
    assert plan["status"] == "needs_input"
    assert {(m["slide_number"], m["field"]) for m in plan["missing"]} == {
        (1, "raw_path"), (2, "raw_path"), (2, "model")}
    assert set(plan["contracts"]) == {"outline", "spec", "qa_report"}
    for item in plan["contracts"].values():
        assert (item["current_version"], item["target_version"]) == ("1.1", "1.2")
    for kind in ("assets", "media"):
        change = plan["manifests"][kind]
        assert (change["current_version"], change["target_version"]) == ("1.0", "1.2")
        assert change["before"] == read(deck / f"04_slides/assets/{kind}_manifest.json")[kind]
    first, second, last = plan["pages"]
    for n, row in enumerate((first, second), 1):
        assert row["slide_number"] == n
        assert row["image_slots"] == [dict(row["image_slot"], slot_id="main")]
    assert last["image_slot"] is None and last["image_slots"] == []
    assert _snapshot(deck) == before


def test_preview_checks_real_provider_input_and_legacy_cache_identity(deck):
    before = _snapshot(deck)
    plan = migrate(deck, *INPUTS)
    assert plan["status"] == "preview" and not plan["missing"]
    for i, (kind, raw) in enumerate((("media", "web.webp"), ("assets", "ai.webp"))):
        row, = plan["manifests"][kind]["after"]
        slot, = plan["pages"][i]["image_slots"]
        assert row["slot_id"] == slot["slot_id"] == "main"
        assert slot["raw_sha256"] == row["raw_sha256"] == sha((deck / "00_raw" / raw).read_bytes())
        assert row["relative_path"] == slot["resolved_asset_path"]
        assert slot["final_sha256"] == row["final_sha256"] == sha((deck / row["relative_path"]).read_bytes())
        assert row["raw_sha256"] != row["final_sha256"]
        assert row["cache_key"] == slot["cache_key"]
        if kind == "media":
            assert row["cache_key"] == sha(URL.encode()) and slot["source_url"] == URL
            assert row["credit"] == slot["credit"] == "来源 A"
        else:
            assert row["model"] == "fixture-model" and row["provider"] == "openai"
            assert row["cache_key"][:12] in Path(row["relative_path"]).stem
    assert _snapshot(deck) == before


@pytest.mark.parametrize("bad", ["raw_path", "model", "source", "unexpected", "escape", "prompt_hash",
                                 "metadata", "duplicate", "credit", "unbound", "manifest", "wrong_version"])
def test_bad_legacy_provenance_never_becomes_a_ready_preview(deck, bad):
    inputs = read(deck / "proof.json")
    media = read(deck / MEDIA)
    item, = media["media"]
    if bad == "raw_path":
        inputs["pages"][0]["raw_path"] = "00_raw/ai.webp"
    elif bad == "escape":
        inputs["pages"][1]["raw_path"] = "../other/image.webp"
    elif bad == "model":
        inputs["pages"][1]["model"] = "unknown"
    elif bad == "unexpected":
        inputs["pages"][0]["approved_by_user"] = True
    elif bad == "source":
        item["source"] += "#changed"
    elif bad == "credit":
        item["credit"] = "替换来源"
    elif bad == "metadata":
        item["height"] = 42
    elif bad == "duplicate":
        media["media"].append(item)
    elif bad == "unbound":
        item["relative_path"] = "04_slides/assets/other.png"
    elif bad == "manifest":
        (deck / ASSETS).unlink()
    elif bad == "wrong_version":
        media["schema_version"] = "1.2"
    else:
        generated = read(deck / ASSETS)
        generated["assets"][0]["prompt_hash"] = "0" * 64
        _write(deck / ASSETS, generated)
    _write(deck / "proof.json", inputs)
    _write(deck / MEDIA, media)
    before = _snapshot(deck)
    assert migrate(deck, *INPUTS, status=1)["errors"]
    assert _snapshot(deck) == before


def test_local_only_project_moves_offline_without_a_generation_log(tmp_path, monkeypatch):
    deck, spec = project(tmp_path)
    raw = deck / ".tmp/texture.png"
    raw.parent.mkdir()
    raw.write_bytes(image_bytes("PNG"))
    item, = fetch_media.fetch_media(deck, slide=2, local=raw, credit="原图署名", update_spec=True)["media"]
    svg = deck / "04_slides/slide_02.svg"
    link = f'<image href="{item["svg_href"]}" x="600" y="200" width="480" height="270"/>'
    svg.write_text(svg.read_text("utf8").replace("</svg>", link + "</svg>"), encoding="utf8")
    pilot = build(deck, "--pilot")
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    render_qa.render_qa(Path(pilot["pptx_path"]), out_dir=deck / "05_qa", renderer="libreoffice")
    moved = deck.rename(tmp_path / "副本")
    before = _snapshot(moved)
    plan = migrate(moved)
    assert plan["status"] == "preview" and _snapshot(moved) == before
    row, = plan["manifests"]["media"]["after"]
    assert row["cache_key"] == row["raw_sha256"] == row["final_sha256"] == item["sha256"]
    assert row["credit"] == "原图署名" and row["source"] == ".tmp/texture.png"
    assert plan["manifests"]["assets"]["current_version"] is None
    assert plan["manifests"]["assets"]["after"] == []


@pytest.mark.parametrize("fault,diagnostic", [
    ("version", "VERSION_MISMATCH"), ("purpose", "purpose"), ("missing", "SVG"),
    ("duplicate", "SVG"), ("layout", "layout"), ("review", "qa_report"),
    ("pair", "publication"), ("renumber", "slide"), ("missing_record", "assets_manifest"),
])
def test_preview_identifies_inconsistent_project_before_staging(deck, fault, diagnostic):
    if fault == "pair":
        (deck / "06_output/.deck.pptx.publish.json").write_text("{}", encoding="utf8")
    elif fault in {"missing", "duplicate"}:
        svg = deck / "04_slides/slide_02.svg"
        text = svg.read_text("utf8")
        image = text[text.index("<image"):text.index("</svg>")]
        svg.write_text(text.replace(image, "" if fault == "missing" else image * 2), encoding="utf8")
    else:
        name, field = {
            "version": ("02_outline.json", "schema_version"),
            "purpose": ("05_qa/qa_report.json", "purpose"),
            "layout": ("03_spec.json", "layout_decision"),
            "review": ("05_qa/qa_report.json", "slide_count"),
            "renumber": ("03_spec.json", "slide_number"),
            "missing_record": (ASSETS, "assets"),
        }[fault]
        doc = read(deck / name)
        if fault == "purpose":
            doc.pop("purpose")
        elif fault == "layout":
            del doc["slides"][0][field]
        elif fault == "renumber":
            doc["slides"][1][field] = 1
        else:
            doc[field] = {"version": "1.2", "review": 4, "missing_record": []}[fault]
        _write(deck / name, doc)
    before = _snapshot(deck)
    assert diagnostic in str(migrate(deck, *INPUTS, status=1)["errors"])
    assert before == _snapshot(deck)


def test_explicit_development_apply_publishes_the_reviewed_plan(deck):
    before = _snapshot(deck)
    assert migrate(deck, "--development", "--apply", status=1)["errors"]
    assert before == _snapshot(deck)
    plan = migrate(deck, *INPUTS)
    result = migrate(deck, *APPLY)
    assert result["status"] == "applied" and not result["can_sign_off"]
    batch = deck / ".slot-migration" / result["batch_id"]
    record = read(batch / "manifest.json")
    assert record["tools"]["1.1"] == TOOL
    assert record["plan"] == plan
    assert _snapshot(batch / "before") == {k: v for k, v in before.items() if k != "proof.json"}
    assert not (deck / "06_output/review").exists()
    for name in ("02_outline.json", "03_spec.json", "05_qa/qa_report.json", MEDIA, ASSETS):
        assert read(deck / name)["schema_version"] == "1.2"
    assert not read(deck / "02_outline.json")["approved_by_user"]
    spec = read(deck / "03_spec.json")
    assert not spec["pilot_approved_by_user"]
    for page, converted in zip(spec["slides"][:2], plan["pages"][:2], strict=True):
        assert "image_slot" not in page and page["image_slots"] == converted["image_slots"]
        assert 'data-slot-id="main"' in (deck / "04_slides" / page["output_svg"]).read_text("utf8")
    report = read(deck / "05_qa/qa_report.json")
    assert report["status"] == "pending_visual_review"
    assert not ({"render_id", "build_id", "review", "reviewed_at", "page_reviews"} & report.keys())
    assert _run_cli("validate.py", "qa", deck, "--allow-pending").returncode == 0
    assert _run_cli("validate.py", "qa", deck).returncode != 0
    after = _snapshot(deck)
    assert migrate(deck, *APPLY)["status"] == migrate(deck)["status"] == "current"
    assert _snapshot(deck) == after


@pytest.fixture
def command(capsys, deck):
    """Run the same entry point with fault injection restricted to filesystem calls."""
    from scripts import migrate_slots

    def invoke(*flags, status=0):
        code = migrate_slots.main([str(deck), "--development", *flags, "--json"])
        output = capsys.readouterr()
        assert code == status, output.out + output.err
        return json.loads(output.out)
    return invoke


@pytest.mark.parametrize("interrupted", [False, True])
def test_rollback_revokes_new_output_and_reopens_legacy_documents_unsigned(deck, command, monkeypatch, interrupted):
    original = _snapshot(deck)
    result = command("--apply", *INPUTS)
    batch = deck / ".slot-migration" / result["batch_id"]
    _write(deck / "06_output/review/renders/current.json", {"render_id": "new-run"})
    (deck / "06_output/deck.pptx").write_bytes(b"new package")
    (deck / "00_raw/web.webp").write_bytes(b"changed after migration")
    args = ("--rollback", batch.name, "--tool-version", TOOL)
    if interrupted:
        with monkeypatch.context() as boundary:
            interrupt_at(boundary, deck / "05_qa")
            assert "simulated" in str(command(*args, status=1)["errors"])
        assert not (deck / "06_output/review").exists()
        assert _run_cli("validate.py", "qa", deck, "--allow-pending").returncode != 0
        result = command("--recover")
    else:
        result = command(*args)
    assert result["status"] == "rolled_back" and not result["can_sign_off"]
    assert (batch / "revoked/06_output/deck.pptx").read_bytes() == b"new package"
    assert (batch / "revoked/06_output/review/renders/current.json").is_file()
    assert not (deck / "06_output/review").exists()
    for name in ("00_raw/web.webp", "04_slides/slide_02.svg", MEDIA, ASSETS, "06_output/pilot.pptx"):
        assert sha((deck / name).read_bytes()) == original[name]
    assert read(deck / "03_spec.json")["schema_version"] == "1.1"
    assert "image_slot" in read(deck / "03_spec.json")["slides"][1]
    assert not read(deck / "02_outline.json")["approved_by_user"]
    assert not read(deck / "03_spec.json")["pilot_approved_by_user"]
    assert read(deck / "05_qa/qa_report.json")["status"] == "pending_visual_review"
    assert _run_cli("validate.py", "qa", deck).returncode != 0
    before = _snapshot(deck)
    assert command(*args)["status"] == "rolled_back"
    assert _snapshot(deck) == before


@pytest.mark.parametrize("fault", ["resume", "stage", "live", "schema", "snapshot"])
def test_interrupted_switch_is_not_signable_or_resumable_from_different_bytes(
        deck, command, monkeypatch, fault):
    with monkeypatch.context() as boundary:
        interrupt_at(boundary, deck / MEDIA)
        assert "simulated" in str(command("--apply", *INPUTS, status=1)["errors"])
    assert read(deck / ASSETS)["schema_version"] == "1.2"
    assert read(deck / MEDIA)["schema_version"] == "1.0"
    assert not (deck / "06_output/review").exists()
    assert "migration" in str(command(status=1)["errors"])
    assert _run_cli("validate.py", "qa", deck, "--allow-pending").returncode != 0
    state = read(deck / ".slot-migration/current.json")
    batch = deck / ".slot-migration" / state["batch_id"]
    if fault == "resume":
        before = _snapshot(deck)
        assert "--recover" in str(command("--apply", *INPUTS, status=1)["errors"])
        assert before == _snapshot(deck)
        assert command("--recover")["status"] == "applied"
        assert read(deck / MEDIA)["schema_version"] == "1.2"
        assert command()["status"] == "current"
    else:
        path = {"stage": batch / "stage" / MEDIA, "live": deck / "03_spec.json",
                "schema": batch / "schemas/1.1/outline.schema.json",
                "snapshot": batch / "before" / ASSETS}[fault]
        path.write_bytes(b"{}")
        before = _snapshot(deck)
        assert command("--recover", status=1)["errors"]
        assert before == _snapshot(deck)


def test_rollback_rejects_wrong_batch_revision_or_mixed_manifests(deck, command):
    batch = command("--apply", *INPUTS)["batch_id"]
    for token, tool in [("a"*32, TOOL), (batch, "b"*40), (batch, TOOL)]:
        if (token, tool) == (batch, TOOL):
            _write(deck / MEDIA, dict(schema_version="1.0", media=[]))
        before = _snapshot(deck)
        result = command("--rollback", token, "--tool-version", tool, status=1)
        assert result["errors"] and _snapshot(deck) == before


def test_vector_fallback_migrates_without_inventing_image_provenance(tmp_path, monkeypatch):
    deck, spec = project(tmp_path)
    spec["slides"][0]["image_slot"] = dict(prompt="图形", aspect_ratio="16:9", fallback_mode="vector_only")
    write_spec(deck, spec)
    generated = generate_assets.generate_assets(deck, update_spec=True, env={})
    assert generated["degraded"] == 1
    pilot = build(deck, "--pilot")
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    render_qa.render_qa(Path(pilot["pptx_path"]), out_dir=deck / "05_qa", renderer="libreoffice")
    old, = read(deck / ASSETS)["assets"]
    assert migrate(deck, "--development", "--apply")["status"] == "applied"
    row, = read(deck / ASSETS)["assets"]
    assert row == dict(old, slot_id="main") and row["fallback_reason"]
    slot, = read(deck / "03_spec.json")["slides"][0]["image_slots"]
    assert "resolved_asset_path" not in slot and "raw_sha256" not in slot


def test_rollback_quarantines_unusable_output_after_cleanup(deck, command):
    batch = command("--apply", *INPUTS)["batch_id"]
    shutil.rmtree(deck / "05_qa")
    (deck / ASSETS).unlink()
    image = read(deck / MEDIA)["media"][0]["relative_path"]
    (deck / image).write_bytes(b"broken")
    result = command("--rollback", batch, "--tool-version", TOOL)
    assert result["status"] == "rolled_back"
    assert (deck / ".slot-migration" / batch / "revoked" / image).read_bytes() == b"broken"
    assert (deck / ASSETS).is_file()
    assert read(deck / "05_qa/qa_report.json")["schema_version"] == "1.1"


def test_changed_native_picture_blocks_preview_and_application_before_writing(deck, command):
    from pptx import Presentation
    from pptx.util import Inches

    pilot = deck / "06_output/pilot.pptx"
    replaced = Presentation()
    for _ in range(2):
        slide = replaced.slides.add_slide(replaced.slide_layouts[6])
        slide.shapes.add_picture(str(deck / read(deck / MEDIA)["media"][0]["relative_path"]),
                                 Inches(1), Inches(1))
    replaced.save(pilot)
    snapshot = _snapshot(deck)
    for flags in (INPUTS, APPLY):
        assert "slide 2" in str(command(*flags, status=1)["errors"])
        assert _snapshot(deck) == snapshot


def test_intervening_edit_is_never_overwritten_during_publication(deck, command, monkeypatch):
    copy = shutil.copyfile
    target = deck / "03_spec.json"

    def edit(source, destination, *a, **kw):
        if Path(source).name == target.name and Path(destination).name == "next.tmp":
            target.write_bytes(b"intervening edit")
        return copy(source, destination, *a, **kw)

    monkeypatch.setattr(shutil, "copyfile", edit)
    assert command("--apply", *INPUTS, status=1)["errors"]
    assert target.read_bytes() == b"intervening edit"


def test_new_pilot_requires_a_fresh_reply_and_rollback_opens_with_real_11_validator(deck, tmp_path):
    batch = migrate(deck, *APPLY)["batch_id"]
    build(deck, "--pilot", ok=False)
    token = approve(deck, "show-1")["snapshot"]
    approve(deck, "approve-1", "--snapshot", token, "--reply", "同意")
    pilot = build(deck, "--pilot")
    rendered = _run_cli("render_qa.py", pilot["pptx_path"], "--out-dir", deck / "05_qa", "--json")
    assert rendered.returncode == 0, rendered.stdout + rendered.stderr
    report = json.loads(rendered.stdout)
    assert report["status"] == "pending_visual_review" and report["schema_version"] == "1.2"
    assert report["build_id"] == pilot["build_id"]
    build(deck, ok=False)
    migrate(deck, "--development", "--rollback", batch, "--tool-version", TOOL)
    archive = tmp_path / "registered.zip"
    subprocess.run(["git", "archive", "--format=zip", "-o", str(archive), TOOL, "scripts", "contracts"],
                   cwd=Path(__file__).resolve().parents[1], check=True)
    checkout = tmp_path / "registered"
    with ZipFile(archive) as bundle:
        bundle.extractall(checkout)
    for flags, code in [(["--allow-pending"], 0), ([], 1)]:
        result = subprocess.run([sys.executable, "-X", "utf8", "scripts/validate.py", "qa", str(deck),
                                 *flags, "--json"], cwd=checkout, encoding="utf8", capture_output=True)
        assert result.returncode == code, result.stdout + result.stderr
        if code:
            assert "QA_STATUS" in result.stdout


def test_unregistered_programmatic_entry_requires_development_copy_and_one_explicit_action(deck, monkeypatch):
    from scripts import upgrade_registry
    from scripts.slot_migration_transaction import execute

    # Keep this negative case independent of any real maintainer approval.
    monkeypatch.setattr(upgrade_registry, "RECORD", "contracts/v1.2/unregistered.json")
    before = _snapshot(deck)
    for args in ({"apply": True}, {"development": True}, {"development": True, "apply": True, "recover": True}):
        with pytest.raises(ValueError):
            execute(deck, inputs="proof.json", **args)
    assert _snapshot(deck) == before


def test_rollback_can_retry_after_a_crash_during_restore_preparation(deck, command):
    batch = deck / ".slot-migration" / command("--apply", *INPUTS)["batch_id"]
    # The process stopped before the rolling_back pointer was published.
    partial = batch / "restore/05_qa/.qa_report.json.interrupted.tmp"
    partial.parent.mkdir(parents=True)
    partial.write_bytes(b"partial")
    report = command("--rollback", batch.name, "--tool-version", TOOL)
    assert report["status"] == "rolled_back"
    assert not (deck / "05_qa" / partial.name).exists()
    assert read(deck / "05_qa/qa_report.json")["status"] == "pending_visual_review"


@pytest.mark.parametrize("name", ["06_output/pilot.pptx", "05_qa/pages/slide_02.png", "05_qa/contact_sheet.png"])
def test_unchanged_picture_slots_cannot_hide_swapped_delivery_evidence(deck, command, name):
    target = deck / name
    target.write_bytes(target.read_bytes() + b"replacement")
    before = _snapshot(deck)
    assert target.name in str(command("--apply", *INPUTS, status=1)["errors"])
    assert _snapshot(deck) == before
