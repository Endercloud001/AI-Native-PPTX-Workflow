"""#46. One temporary project from the registered 1.1 tools through 1.2 and back.

Only the local image providers, review replies and host exports are synthetic.
The migration, slot writers, native converter, publication and validators run for real.
"""
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from scripts import render_qa
from scripts.release_registry import registered_11
from test_render_qa import fake_export
from test_v5_01_build import build
from test_v5_01_gate1 import cli
from test_v5_01_gate2 import approve_pilot, pilot_review
from test_v5_01_signoff import export_three, sign
from test_v5_04_generate_slots import PUBLISH, TARGET, generate, variants
from test_v5_04_media_slots import call, read, save, sha, web_image
from test_v5_04_migrate_slots import APPLY, ASSETS, INPUTS, MEDIA, deck, migrate, original
from test_v5_04_source_identity import ROOT, ingest, manifest


def _registered_tools(tmp_path, revision):
    archive = tmp_path / "tools.zip"
    subprocess.run(["git", "archive", "--format=zip", "-o", archive, revision, "scripts", "contracts"],
                   cwd=ROOT, check=True)
    tools = tmp_path / "registered"
    with ZipFile(archive) as bundle:
        bundle.extractall(tools)

    def run(script, *args, ok=True):
        result = subprocess.run([sys.executable, "-X", "utf8", f"scripts/{script}.py", *args],
                                cwd=tools, capture_output=True, encoding="utf8")
        assert (result.returncode == 0) == ok, (result.stdout, result.stderr)
        return json.loads(result.stdout)

    return run


def _move_and_revise(deck, legacy):
    relative = "00_raw/北区 ‘周报’.md"
    (deck / relative).write_text("第一版现场记录", encoding="utf8")
    first, = legacy("ingest", deck / "00_raw", "--deck", deck)["added"]
    assert first["id"] == "S01" and Path(first["original_ref"]).is_absolute()
    moved = deck.rename(deck.parent / "联验 “搬迁后”")
    assert not ingest(moved)["added"]
    assert manifest(moved)["sources"] == [dict(first, original_ref=relative)]
    (moved / relative).write_text("修订版现场记录", encoding="utf8")
    revision = ingest(moved)
    updated, = revision["updated"]
    assert (updated["id"], updated["filename"]) == ("S01", first["filename"])
    assert updated["sha256"] == sha((moved / relative).read_bytes()) != first["sha256"]
    assert "复核引用" in revision["warnings"][0]["message"]
    source = (moved / "01_sources" / first["filename"]).read_text("utf8")
    assert relative in source and "修订版现场记录" in source
    (moved / "01_sources/KEY_FACTS_ANCHOR.md").write_text("Synthetic fixture", encoding="utf8")
    return moved


def _add_detail(deck, templates, sample):
    path = deck / "03_spec.json"
    spec = read(path)
    brand = templates / "lab"
    (brand / "assets").mkdir(parents=True)
    save(brand / "brand.json", {"template_name": "lab", "canvas": spec["canvas"]})
    (brand / "catalog.md").write_text("# Sample", encoding="utf8")
    (brand / "assets/main.png").write_bytes(sample)
    spec["theme"].update(source_type="user_template", template_dir="lab")
    first = spec["slides"][0]
    first["element_refs"] = ["assets/main.png"]
    first["image_slots"].append(dict(slot_id="detail", acquisition_mode="ai_generate",
                                     prompt="侧面细节", aspect_ratio="16:9", fallback_mode="vector_only"))
    save(path, spec)
    svg = deck / "04_slides" / first["output_svg"]
    detail = ('<image data-slot-id="detail" x="60" y="330" width="480" height="270" '
              'href="pending.png"/>')
    content = svg.read_text("utf8").replace('data-slot-id="main"', 'data-slot-id="main" data-template-ref="lab/main"')
    svg.write_text(content.replace("</svg>", detail + "</svg>"), encoding="utf8")


def _audit_main(deck, templates, match):
    audit = call("template_audit", deck, "--templates-root", templates)
    assert audit["declared_count"] == audit["marked_count"] == 1
    first = audit["pages"][0]
    row, = first["declarations"]
    assert row["slide_number"] == 1 and row["marked"] and row["matching_image_sha256"] == match
    assert row["asset_reused"] == bool(match) and first["layout"]["matches"] is None


def _check_pair(deck, package, expected):
    output = deck / "06_output"
    records = output / "review/builds"
    token = read(records / "current-final.json")["build_id"]
    assert token == package["build_id"] == read(records / "latest-final.json")["build_id"]
    record = read(records / f"{token}.json")
    assert (record["purpose"], record["status"], record["pages"]) == ("final", "success", [1, 2, 3])
    primary, backup = output / "deck.pptx", output / "deck_svg_backup.pptx"
    assert record["pptx_sha256"] == sha(primary.read_bytes())
    assert record["backup_sha256"] == sha(backup.read_bytes())
    slides = Presentation(primary).slides
    for slide, pictures in zip(slides, expected, strict=True):
        native = [s for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE]
        assert [s.image.blob for s in sorted(native, key=lambda s: s.left)] == pictures
    with ZipFile(backup) as archive:
        for n in record["pages"]:
            assert archive.read(f"ppt/media/svg{n}.svg") == (deck / f"04_slides/slide_{n:02}.svg").read_bytes()


def test_registered_11_move_upgrade_refresh_publish_and_rollback(deck, tmp_path, web_image, variants, monkeypatch):
    revision = registered_11()
    legacy = _registered_tools(tmp_path, revision)
    deck = _move_and_revise(deck, legacy)
    legacy("validate", "qa", deck, "--allow-pending", "--json")
    old_pilot = (deck / "06_output/pilot.pptx").read_bytes()
    plan = migrate(deck, *INPUTS)
    assert plan["status"] == "preview"
    batch = deck / ".slot-migration" / migrate(deck, *APPLY)["batch_id"]
    history = read(batch / "manifest.json")
    assert history["tools"]["1.1"] == revision and history["plan"] == plan
    assert (batch / "before/06_output/pilot.pptx").read_bytes() == old_pilot
    assert not read(deck / "02_outline.json")["approved_by_user"]
    assert not read(deck / "03_spec.json")["pilot_approved_by_user"]
    assert read(deck / "05_qa/qa_report.json")["status"] == "pending_visual_review"
    for name in ("02_outline.json", "03_spec.json", "05_qa/qa_report.json", ASSETS, MEDIA):
        assert read(deck / name)["schema_version"] == "1.2"
    for n, kind, name in [(1, "media", MEDIA), (2, "assets", ASSETS)]:
        row, = read(deck / name)[kind]
        assert (row["slide_number"], row["slot_id"]) == (n, "main")
        assert row == plan["manifests"][kind]["after"][0]
    preserved, = read(deck / ASSETS)["assets"]
    page_two = (deck / preserved["relative_path"]).read_bytes()
    token = cli(deck, "show-1")["snapshot"]
    cli(deck, "approve-1", "--snapshot", token, "--reply", "批准大纲")

    url, raw, hits = web_image
    main = ("--slide", 1, "--slot-id", "main", *PUBLISH)
    before, = call("fetch_media", deck, *main, "--url", url)["media"]
    assert before["raw_sha256"] == sha(raw.read_bytes())
    templates = tmp_path / "templates"
    _add_detail(deck, templates, (deck / before["relative_path"]).read_bytes())
    env, replies, requests = variants
    result, = generate(deck, env, *TARGET, *PUBLISH)["assets"]
    detail, other = read(deck / ASSETS)["assets"]
    assert other == preserved and detail.items() <= result.items()
    assert (detail["slide_number"], detail["slot_id"]) == (1, "detail")
    assert requests[0]["prompt"] == "侧面细节" and detail["raw_sha256"] == sha(replies[0])
    generated = (deck / detail["relative_path"]).read_bytes()
    assert detail["final_sha256"] == sha(generated)
    _audit_main(deck, templates, [before["final_sha256"]])
    Image.new("RGB", (800, 450), "orange").save(raw)
    cached, = call("fetch_media", deck, *main, "--from-spec")["media"]
    assert cached["cache_hit"] and hits == ["/test.webp"]
    assert cached["final_sha256"] == before["final_sha256"]
    refreshed = call("fetch_media", deck, *main, "--from-spec", "--refresh")
    after, = refreshed["media"]
    assert hits == ["/test.webp"] * 2 and len(requests) == 1
    assert refreshed["changes"][0]["old_raw_sha256"] == before["raw_sha256"]
    assert after["raw_sha256"] == sha(raw.read_bytes()) != before["raw_sha256"]
    photo = (deck / after["relative_path"]).read_bytes()
    assert after["final_sha256"] == sha(photo) != before["final_sha256"]
    assert read(deck / MEDIA)["media"] == [after]
    assert read(deck / ASSETS)["assets"] == [detail, preserved]
    assert "prompt" not in read(deck / "03_spec.json")["slides"][0]["image_slots"][0]
    _audit_main(deck, templates, [])

    pilot = build(deck, "--pilot", "--templates-root", templates)
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    pilot_review(deck, render_qa.render_qa(pilot["pptx_path"], renderer="libreoffice"))
    approve_pilot(deck)
    package = build(deck, "--templates-root", templates)
    _check_pair(deck, package, [[generated, photo], [page_two], []])
    monkeypatch.setattr("scripts.page_export.render_libreoffice", export_three)
    assert sign(deck)["build_id"] == package["build_id"]
    call("validate", "qa", deck)

    restored = migrate(deck, "--development", "--rollback", batch.name, "--tool-version", revision)
    assert restored["status"] == "rolled_back" and not restored["can_sign_off"]
    assert (deck / "06_output/pilot.pptx").read_bytes() == old_pilot
    assert (batch / "revoked/06_output/deck.pptx").is_file()
    legacy("validate", "qa", deck, "--allow-pending", "--json")
    assert "QA_STATUS" in str(legacy("validate", "qa", deck, "--json", ok=False))
