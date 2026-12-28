"""T17. Refresh one slot after signoff on a registered synthetic 1.2 final."""
import pytest
from PIL import Image
from pptx import Presentation

from scripts import render_qa
from scripts.approvals import gate1_record, gate2_record
from test_build_pptx import make_spec, write_spec, write_svg
from test_render_qa import fake_export
from test_v5_01_build import build
from test_v5_01_gate1 import cli
from test_v5_01_gate2 import approve_pilot, pilot_review
from test_v5_01_signoff import export_three, sign
from test_v5_04_media_slots import call, read, save, sha, web_image


COORDINATOR = ("--update-spec", "--role", "coordinator")
MANIFEST = "04_slides/assets/media_manifest.json"


def approved_project(deck, number, url):
    spec = make_spec(pilot_slides=[1, 2], pilot_approved_by_user=False)
    spec["schema_version"] = "1.2"
    outline = dict(schema_version="1.2", project_slug=spec["project_slug"], topic="图片刷新",
                   audience="测试团队", scenario="live_talk", language="zh-CN", target_slide_count=3,
                   narrative_arc="核对主图与对照图", approved_by_user=False, slides=[])
    for n, page in enumerate(spec["slides"], 1):
        title = page["action_title"]
        point = page["blocks"][0]["content"]["heading"]
        page.update(template_layout_ref="", layout_decision={
            "mode": "manual", "layout_id": page["layout_pattern"], "reason": "固定双图位置"})
        outline["slides"].append(dict(slide_number=n, section="A", page_type="content",
            action_title=title, key_points=[point], density="medium", source_refs=[],
            speaker_notes_hint="[NO_EXTERNAL_SOURCE] synthetic"))
        images = ""
        if n == number:
            page["image_slots"] = [
                dict(slot_id="main", acquisition_mode="web_photo", source_url=url, credit="Lab",
                     aspect_ratio="16:9", fallback_mode="vector_only"),
                dict(slot_id="side", acquisition_mode="local_asset",
                     aspect_ratio="16:9", fallback_mode="vector_only"),
            ]
            images = ('<image data-slot-id="main" x="60" y="300" width="560" height="315" href="main.png"/>'
                      '<image data-slot-id="side" x="660" y="300" width="560" height="315" href="side.png"/>')
        write_svg(deck, n, '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                  '<rect width="1280" height="720" fill="#fff"/>'
                  f'<text x="60" y="80" font-size="32" data-text-role="title">{title}</text>'
                  f'<text x="60" y="240" font-size="24" data-block-id="main-card">{point}</text>'
                  f'{images}</svg>')
    (deck / "01_sources").mkdir()
    (deck / "01_sources/KEY_FACTS_ANCHOR.md").write_text("Synthetic test", encoding="utf8")
    save(deck / "02_outline.json", outline)
    write_spec(deck, spec)
    token = cli(deck, "show-1")["snapshot"]
    return cli(deck, "approve-1", "--snapshot", token, "--reply", "批准大纲")


def sign_registered_final(deck, monkeypatch):
    pilot = build(deck, "--pilot")
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    pilot_review(deck, render_qa.render_qa(pilot["pptx_path"], renderer="libreoffice"))
    approve_pilot(deck)
    final = build(deck)
    monkeypatch.setattr("scripts.page_export.render_libreoffice", export_three)
    report = sign(deck)
    assert final["purpose"] == "final" and report["build_id"] == final["build_id"]
    assert report["schema_version"] == "1.2" and report["status"] == "passed"
    call("validate", "qa", deck)
    assert call("recover_delivery", deck)["next_step"] == "deliver"
    return gate2_record(deck)


def retain_migrated_web_slot(deck):
    """A 1.1 import keeps its URL-based filename, optional prompt and shorter manifest."""
    manifest = read(deck / MANIFEST)
    main = manifest["media"][0]
    original = deck / main["relative_path"]
    legacy = original.with_name(f'media_{main["cache_key"][:12]}.png')
    original.rename(legacy)
    main["relative_path"] = legacy.relative_to(deck).as_posix()
    main.pop("svg_href")
    save(deck / MANIFEST, manifest)
    spec = read(deck / "03_spec.json")
    slot = spec["slides"][0]["image_slots"][0]
    slot.update(resolved_asset_path=main["relative_path"], prompt="Legacy photo brief")
    write_spec(deck, spec)
    svg = deck / "04_slides/slide_01.svg"
    svg.write_bytes(svg.read_bytes().replace(original.name.encode(), legacy.name.encode()))


@pytest.mark.parametrize("number, next_step", [(1, "gate2"), (3, "build")])
def test_same_url_refresh_invalidates_only_affected_evidence(tmp_path, web_image, monkeypatch,
                                                            number, next_step):
    url, webp, requests = web_image
    deck = tmp_path / "registered"
    gate1 = approved_project(deck, number, url)
    args = ("--from-spec", "--slide", number, "--slot-id", "main", *COORDINATOR)
    old, = call("fetch_media", deck, *args)["media"]
    local = tmp_path / "side.webp"
    Image.new("RGB", (800, 450), "navy").save(local)
    side, = call("fetch_media", deck, "--slide", number, "--slot-id", "side",
                 "--local", local, *COORDINATOR)["media"]
    if number == 1:
        retain_migrated_web_slot(deck)
    side_slot = read(deck / "03_spec.json")["slides"][number - 1]["image_slots"][1]
    gate2 = sign_registered_final(deck, monkeypatch)
    assert requests == ["/test.webp"]

    protected = {deck / name: (deck / name).read_bytes() for name in (
        "03_spec.json", MANIFEST, f"04_slides/slide_{number:02}.svg", "05_qa/qa_report.json")}
    same = call("fetch_media", deck, *args, "--refresh")
    assert requests == ["/test.webp"] * 2
    assert same["changes"] == [] and not same["spec_updated"]
    assert all(p.read_bytes() == original for p, original in protected.items())
    assert call("recover_delivery", deck)["next_step"] == "deliver"

    Image.new("RGB", (800, 450), "orange").save(webp)
    cached, = call("fetch_media", deck, *args)["media"]
    assert requests == ["/test.webp"] * 2
    assert cached["cache_hit"] and cached["final_sha256"] == old["final_sha256"]
    assert all(p.read_bytes() == original for p, original in protected.items())
    assert call("recover_delivery", deck)["next_step"] == "deliver"

    refreshed = call("fetch_media", deck, *args, "--refresh")
    assert refreshed["next_step"] == next_step
    new, = refreshed["media"]
    assert requests == ["/test.webp"] * 3
    assert new["source"] == url and new["raw_sha256"] == sha(webp.read_bytes())
    assert new["final_sha256"] != old["final_sha256"]
    assert read(deck / MANIFEST)["media"] == [new, side]
    main, sibling = read(deck / "03_spec.json")["slides"][number - 1]["image_slots"]
    assert "prompt" not in main and sibling == side_slot
    assert sha((deck / side["relative_path"]).read_bytes()) == side["final_sha256"]
    assert gate1_record(deck, read(deck / "02_outline.json")) == gate1
    call("validate", "qa", deck, ok=False)
    assert call("recover_delivery", deck)["next_step"] == next_step
    if next_step == "gate2":
        assert "Gate 2" in str(build(deck, ok=False)["errors"])
    else:
        assert gate2_record(deck) == gate2
        rebuilt = build(deck)
        page = Presentation(rebuilt["pptx_path"]).slides[number - 1]
        assert [sha(s.image.blob) for s in page.shapes if s.shape_type == 13] == [
            new["final_sha256"], side["final_sha256"]]
        assert call("recover_delivery", deck)["next_step"] == "render"
        call("validate", "qa", deck, ok=False)
