"""T17. Independent generation and replacement of two pictures on one page."""
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import threading
from xml.etree import ElementTree as ET

import pytest
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from test_generate_assets import GENERATE_SCRIPT, clean_subprocess_env, make_deck, read_manifest, run_script
from test_v5_04_generated_main import generated_project, resolve
from test_v5_04_media_slots import call, read, save, sha

TARGET = ("--slide", "1", "--slot-id", "detail")
PUBLISH = ("--update-spec", "--role", "coordinator")


def generate(deck, env, *options, ok=True):
    result = run_script(GENERATE_SCRIPT, deck, *options, "--json", env=env)
    assert (result.returncode == 0) == ok, (result.stdout, result.stderr)
    return json.loads(result.stdout)


def two_slots(root):
    deck = generated_project(root)
    spec = read(deck / "03_spec.json")
    slots = spec["slides"][0]["image_slots"]
    slots.append(dict(slots[0], slot_id="detail"))
    save(deck / "03_spec.json", spec)
    (deck / "04_slides/slide_01.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
        '<text x="80" y="100" font-size="40">Two pictures</text>'
        '<image data-slot-id="main" x="60" y="180" width="560" height="315" href="main.png"/>'
        '<image data-slot-id="detail" x="660" y="180" width="560" height="315" href="detail.png"/>'
        '</svg>', encoding="utf8")
    return deck


@pytest.fixture
def variants():
    """The same provider request can return a different picture each time."""
    replies = []
    for color in ("blue", "orange", "green"):
        out = io.BytesIO()
        Image.new("RGB", (160, 90), color).save(out, "WEBP", lossless=True)
        replies.append(out.getvalue())
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            raw = replies[(len(requests) - 1) % len(replies)]
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"data": [{"b64_json": base64.b64encode(raw).decode()}]}).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        env = dict(clean_subprocess_env(), PPT_IMAGE_API_KEY="sk-fixture-secret", NO_PROXY="127.0.0.1",
                   PPT_IMAGE_BASE_URL=f"http://127.0.0.1:{server.server_port}", PPT_IMAGE_MODEL="fixture")
        try:
            yield env, replies, requests
        finally:
            server.shutdown()
            thread.join(timeout=5)


def rows(deck):
    return {r["slot_id"]: r for r in read_manifest(deck)["assets"] if r["slide_number"] == 1}


def check_pictures(deck, expected):
    svg = deck / "04_slides/slide_01.svg"
    images = {node.get("data-slot-id"): (svg.parent / node.get("href")).read_bytes()
              for node in ET.parse(svg).findall(".//{*}image")}
    assert images == expected
    report = call("build_pptx", deck, "--pilot", "--allow-unapproved")
    slide = Presentation(report["pptx_path"]).slides[0]
    pictures = [s for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE]
    assert [s.image.blob for s in sorted(pictures, key=lambda s: s.left)] == list(expected.values())


def test_same_prompt_does_not_merge_two_slots_or_overwrite_native_pictures(tmp_path, variants):
    deck = two_slots(tmp_path)
    env, replies, requests = variants
    report = resolve(deck, env)
    assert report["generated"] == 2 and len(requests) == 2
    records = rows(deck)
    assert set(records) == {"main", "detail"}
    slots = read(deck / "03_spec.json")["slides"][0]["image_slots"]
    assert [r["prompt"] for r in requests] == [s["prompt"] for s in slots]
    assert records["main"]["cache_key"] == records["detail"]["cache_key"]
    assert records["main"]["relative_path"] != records["detail"]["relative_path"]
    pngs = {}
    for slot, raw in zip(slots, replies[:2], strict=True):
        name = slot["slot_id"]
        row = records[name]
        assert row["relative_path"] == slot["resolved_asset_path"]
        pngs[name] = (deck / row["relative_path"]).read_bytes()
        assert pngs[name].startswith(b"\x89PNG")
        assert row["raw_sha256"] == slot["raw_sha256"] == sha(raw)
        assert row["final_sha256"] == slot["final_sha256"] == sha(pngs[name])
        assert row["cache_key"] == slot["cache_key"]
    check_pictures(deck, pngs)


def test_refresh_changes_only_the_selected_picture_and_keeps_old_bytes(tmp_path, variants):
    deck = two_slots(tmp_path)
    env, replies, requests = variants
    resolve(deck, env)
    original = rows(deck)
    before = {name: (deck / row["relative_path"]).read_bytes() for name, row in original.items()}
    spec_path = deck / "03_spec.json"
    spec = read(spec_path)
    main, detail = spec["slides"][0]["image_slots"]
    detail.update(credit="Old photo", watermark_checked=True)
    save(spec_path, spec)
    cached = generate(deck, clean_subprocess_env(), *TARGET, *PUBLISH)
    assert cached["cached"] == 1 and cached["assets"][0]["slot_id"] == "detail"
    assert len(requests) == 2
    live = generate(deck, env, *TARGET, "--refresh", *PUBLISH)
    assert live["generated"] == 1 and live["cached"] == 0 and len(requests) == 3
    assert requests[-1]["prompt"] == detail["prompt"]
    updated = rows(deck)
    assert updated["main"] == original["main"]
    assert updated["detail"]["raw_sha256"] == sha(replies[2])
    assert updated["detail"]["cache_key"] == original["detail"]["cache_key"]
    assert updated["detail"]["final_sha256"] != original["detail"]["final_sha256"]
    assert all((deck / row["relative_path"]).read_bytes() == before[name]
               for name, row in original.items())
    current_main, current_detail = read(spec_path)["slides"][0]["image_slots"]
    assert current_main == main
    assert "credit" not in current_detail and "watermark_checked" not in current_detail
    check_pictures(deck, {"main": before["main"],
                          "detail": (deck / updated["detail"]["relative_path"]).read_bytes()})


@pytest.mark.parametrize("options, expected", [
    (("--slide", "1"), "--slot-id"),
    (("--slot-id", "detail"), "--slide"),
    (("--refresh",), "--slide"),
    (("--slide", "2", "--slot-id", "detail"), "slide 2 slot detail"),
    (("--slide", "1", "--slot-id", "unknown"), "slide 1 slot unknown"),
    (TARGET, "slide 1 slot detail"),
    (("--slide", "1", "--slot-id", "main", "--update-spec"), "--role coordinator"),
])
def test_invalid_target_never_falls_back_to_bulk_generation(tmp_path, options, expected):
    deck = two_slots(tmp_path)
    spec_path = deck / "03_spec.json"
    spec = read(spec_path)
    spec["slides"][0]["image_slots"][1]["acquisition_mode"] = "local_asset"
    save(spec_path, spec)
    before = spec_path.read_bytes()
    report = generate(deck, clean_subprocess_env(), *options, ok=False)
    assert expected in report["error"]
    assert spec_path.read_bytes() == before
    assert not (deck / "04_slides/assets").exists()


def test_targeting_does_not_reinterpret_a_legacy_project(tmp_path):
    deck, _ = make_deck(tmp_path)
    before = (deck / "03_spec.json").read_bytes()
    report = generate(deck, clean_subprocess_env(), *TARGET, "--refresh", *PUBLISH, ok=False)
    assert "1.2" in report["error"]
    assert (deck / "03_spec.json").read_bytes() == before
    assert not (deck / "04_slides/assets").exists()


def test_alternate_12_spec_cannot_overwrite_the_live_project(tmp_path):
    deck = two_slots(tmp_path)
    alternate = deck / "work-in-progress.json"
    proposed = read(deck / "03_spec.json")
    proposed["slides"][0]["image_slots"][1]["prompt"] = "An unpublished draft"
    save(alternate, proposed)
    before = {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()}
    report = generate(alternate, clean_subprocess_env(), *TARGET, *PUBLISH, ok=False)
    assert "03_spec.json" in report["error"]
    assert before == {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()}


def test_worker_refresh_cannot_publish_a_replacement_or_change_existing_bytes(tmp_path, variants):
    deck = two_slots(tmp_path)
    env, replies, requests = variants
    resolve(deck, env)
    main = rows(deck)["main"]
    before = {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()}
    report = generate(deck, env, *TARGET, "--refresh")
    fresh, = report["assets"]
    assert not report["spec_updated"] and fresh["raw_sha256"] == sha(replies[2])
    assert all(path.read_bytes() == data for path, data in before.items())
    staged, = (deck / ".tmp/media-pending").glob("*.json")
    assert report["proposal_path"] == staged.relative_to(deck).as_posix()
    record, = read(staged)["assets"]
    assert record["slot_id"] == "detail"
    assert record["final_sha256"] == sha((deck / fresh["relative_path"]).read_bytes())
    adopted = call("media_slots", deck, "--adopt", report["proposal_path"], "--role", "coordinator")
    assert adopted["spec_updated"] and len(requests) == 3
    assert rows(deck) == {"main": main, "detail": record}
    check_pictures(deck, {"main": (deck / main["relative_path"]).read_bytes(),
                          "detail": (deck / record["relative_path"]).read_bytes()})


def test_no_key_does_not_borrow_a_different_slots_picture_or_remove_it(tmp_path, variants):
    deck = two_slots(tmp_path)
    env, _, requests = variants
    generate(deck, env, "--slide", 1, "--slot-id", "main", *PUBLISH)
    main = rows(deck)["main"]
    png = (deck / main["relative_path"]).read_bytes()
    report = generate(deck, clean_subprocess_env(), *TARGET, *PUBLISH)
    assert report["status"] == "degraded_to_vector_only" and report["reason"] == "missing_api_key"
    assert report["generated"] == report["cached"] == 0 and len(requests) == 1
    assert rows(deck)["main"] == main
    fallback = rows(deck)["detail"]
    assert fallback["status"] == "degraded_to_vector_only"
    assert not any(fallback.get(k) for k in ("relative_path", "raw_sha256", "final_sha256"))
    check_pictures(deck, {"main": png})


def test_broken_refresh_does_not_register_a_png_header_as_a_picture(tmp_path, variants):
    deck = two_slots(tmp_path)
    env, replies, _ = variants
    resolve(deck, env)
    main = rows(deck)["main"]
    replies[2] = b"\x89PNG\r\n\x1a\ntruncated"
    report = generate(deck, env, *TARGET, "--refresh", *PUBLISH)
    assert report["reason"] == "invalid_image_payload"
    assert report["generated"] == 0 and report["degraded"] == 1
    assert rows(deck)["main"] == main
    assert rows(deck)["detail"]["relative_path"] is None
    detail = read(deck / "03_spec.json")["slides"][0]["image_slots"][1]
    assert not {"resolved_asset_path", "cache_key", "raw_sha256", "final_sha256"} & detail.keys()
    check_pictures(deck, {"main": (deck / main["relative_path"]).read_bytes()})


def test_retry_after_vector_fallback_restores_the_right_hand_picture(tmp_path, variants):
    deck = two_slots(tmp_path)
    env, _, requests = variants
    generate(deck, env, "--slide", 1, "--slot-id", "main", *PUBLISH)
    main = rows(deck)["main"]
    generate(deck, clean_subprocess_env(), *TARGET, *PUBLISH)
    svg = deck / "04_slides/slide_01.svg"
    assert ET.parse(svg).find('.//{*}image[@data-slot-id="detail"]') is None
    retry = generate(deck, env, *TARGET, *PUBLISH)
    assert retry["generated"] == 1 and len(requests) == 2
    assert rows(deck)["main"] == main
    restored = ET.parse(svg).find('.//{*}image[@data-slot-id="detail"]')
    assert restored is not None
    assert [restored.get(k) for k in ("x", "y", "width", "height")] == ["660", "180", "560", "315"]
    check_pictures(deck, {"main": (deck / main["relative_path"]).read_bytes(),
                          "detail": (deck / rows(deck)["detail"]["relative_path"]).read_bytes()})


def test_new_prompt_replaces_generated_evidence_beside_a_registered_local_photo(tmp_path, variants):
    deck = two_slots(tmp_path)
    env, replies, requests = variants
    resolve(deck, env)
    original = rows(deck)
    source = tmp_path / "studio.webp"
    Image.new("RGB", (800, 450), "navy").save(source)
    photo, = call("fetch_media", deck, "--slide", 1, "--slot-id", "main", "--local", source,
                  "--credit", "Studio", *PUBLISH)["media"]
    assert rows(deck) == {"detail": original["detail"]}
    spec_path = deck / "03_spec.json"
    spec = read(spec_path)
    main, detail = spec["slides"][0]["image_slots"]
    assert main["credit"] == "Studio" and "prompt" not in main
    detail.update(prompt="A different image", credit="Old author", watermark_checked=True)
    save(spec_path, spec)
    report = generate(deck, env, *TARGET, *PUBLISH)
    assert report["generated"] == 1 and requests[-1]["prompt"] == "A different image"
    replacement = rows(deck)["detail"]
    for field in ("prompt_hash", "cache_key", "raw_sha256", "final_sha256"):
        assert replacement[field] != original["detail"][field]
    assert replacement["raw_sha256"] == sha(replies[2])
    new_main, new_detail = read(spec_path)["slides"][0]["image_slots"]
    assert new_main == main and new_detail["prompt"] == "A different image"
    assert not {"credit", "watermark_checked"} & new_detail.keys()
    assert read(deck / "04_slides/assets/media_manifest.json")["media"] == [photo]
    check_pictures(deck, {"main": (deck / photo["relative_path"]).read_bytes(),
                          "detail": (deck / replacement["relative_path"]).read_bytes()})
