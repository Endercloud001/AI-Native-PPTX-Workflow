"""T17. A generated main image keeps its provenance through native packaging."""
import base64
import hashlib
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from test_generate_assets import (
    BUILD_SCRIPT, GENERATE_SCRIPT, SCRIPTS, VALIDATE_SCRIPT, clean_subprocess_env,
    make_deck, make_svg, read_manifest, run_script,
)


def generated_project(tmp_path):
    deck, spec = make_deck(tmp_path)
    spec["schema_version"] = "1.2"
    page = spec["slides"][0]
    page["image_slots"] = [dict(page.pop("image_slot"), slot_id="main",
                                acquisition_mode="ai_generate")]
    (deck / "03_spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    return deck


@pytest.fixture
def image_service():
    original = io.BytesIO()
    Image.new("RGB", (160, 90), (20, 60, 200)).save(original, "WEBP", lossless=True)
    raw = original.getvalue()
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"data": [{"b64_json": base64.b64encode(raw).decode()}]}).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        env = clean_subprocess_env()
        env.update(PPT_IMAGE_API_KEY="sk-fixture-secret", PPT_IMAGE_MODEL="fixture-model",
                   PPT_IMAGE_BASE_URL=f"http://127.0.0.1:{server.server_port}", NO_PROXY="127.0.0.1")
        try:
            yield env, raw, requests
        finally:
            server.shutdown()
            thread.join(timeout=5)


def resolve(deck, env):
    result = run_script(GENERATE_SCRIPT, deck, "--update-spec", "--role", "coordinator",
                        "--json", env=env)
    assert result.returncode == 0, (result.stderr, result.stdout)
    return json.loads(result.stdout)


def test_generated_slot_write_requires_explicit_coordinator(tmp_path):
    deck = generated_project(tmp_path)
    spec = deck / "03_spec.json"
    before = spec.read_bytes()
    result = run_script(GENERATE_SCRIPT, deck, "--update-spec", "--json", env=clean_subprocess_env())
    assert result.returncode != 0
    assert "--role coordinator" in json.loads(result.stdout)["error"]
    assert spec.read_bytes() == before
    assert not (deck / "04_slides/assets").exists()


def test_generated_main_tracks_provider_bytes_through_native_picture(tmp_path, image_service):
    deck = generated_project(tmp_path)
    env, raw, requests = image_service
    svg = deck / "04_slides/slide_01.svg"
    svg.write_text(make_svg(1, image_href="assets/pending.png").replace(
        "<image ", '<image data-slot-id="main" '), encoding="utf-8")
    report = resolve(deck, env)
    assert report["generated"] == 1
    slot, = json.loads((deck / "03_spec.json").read_bytes())["slides"][0]["image_slots"]
    request, = requests
    assert request["prompt"] == slot["prompt"]
    manifest = read_manifest(deck)
    assert manifest["schema_version"] == "1.2"
    row, = manifest["assets"]
    assert (row["slide_number"], row["slot_id"], row["status"]) == (1, "main", "generated")
    assert (row["provider"], row["model"], row["aspect_ratio"]) == ("openai", "fixture-model", "16:9")
    assert len(row["prompt_hash"]) == len(row["cache_key"]) == 64
    assert env["PPT_IMAGE_API_KEY"] not in json.dumps([manifest, report])
    assert row["relative_path"] == slot["resolved_asset_path"]
    for key in ("cache_key", "raw_sha256", "final_sha256"):
        assert row[key] == slot[key]
    image = ET.parse(svg).find('.//{*}image[@data-slot-id="main"]')
    asset = deck / row["relative_path"]
    assert svg.parent / image.attrib["href"] == asset
    png = asset.read_bytes()
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert row["raw_sha256"] == hashlib.sha256(raw).hexdigest()
    assert row["final_sha256"] == hashlib.sha256(png).hexdigest() != row["raw_sha256"]
    build = run_script(BUILD_SCRIPT, deck, "--pilot", "--allow-unapproved", "--json")
    assert build.returncode == 0, (build.stderr, build.stdout)
    package = Path(json.loads(build.stdout)["pptx_path"])
    picture, = [shape for shape in Presentation(package).slides[0].shapes
                if shape.shape_type == MSO_SHAPE_TYPE.PICTURE]
    assert picture.image.blob == png
    out = deck / "05_qa"
    render = run_script(SCRIPTS / "render_qa.py", package, "--out-dir", out, "--renderer", "auto", "--json")
    assert render.returncode == 0, (render.stderr, render.stdout)
    qa = json.loads((out / "qa_report.json").read_bytes())
    assert qa["schema_version"] == "1.2" and qa["status"] == "pending_visual_review"
    with Image.open(out / qa["pages"][0]["png_path"]) as page:
        red, green, blue = page.convert("RGB").getpixel((int(page.width * 0.73), page.height // 2))
        assert blue > 160 and green < 100 and red < 50
    validation = run_script(VALIDATE_SCRIPT, "qa", deck, "--allow-pending", "--json")
    assert validation.returncode == 0, (validation.stderr, validation.stdout)


def test_cached_image_keeps_actual_provider_but_a_new_model_has_a_new_key(tmp_path, image_service):
    deck = generated_project(tmp_path)
    env, _, requests = image_service
    assert resolve(deck, env)["generated"] == 1
    original, = read_manifest(deck)["assets"]
    offline = resolve(deck, clean_subprocess_env())
    assert offline["cached"] == 1
    assert read_manifest(deck)["assets"] == [dict(original, status="cached")]
    assert len(requests) == 1

    changed = resolve(deck, dict(env, PPT_IMAGE_MODEL="another-model"))
    assert changed["generated"] == 1
    replaced, = read_manifest(deck)["assets"]
    assert [r["model"] for r in requests] == ["fixture-model", "another-model"]
    assert replaced["model"] == changed["assets"][0]["model"] == "another-model"
    assert replaced["cache_key"] != original["cache_key"]
    assert replaced["prompt_hash"] == original["prompt_hash"]


@pytest.mark.parametrize("damage", ["changed_bytes", "missing_raw_sha256", "wrong_raw_sha256", "wrong_cache_key"])
def test_modified_generation_cannot_be_relabelled_as_a_cache_hit(tmp_path, image_service, damage):
    deck = generated_project(tmp_path)
    env, _, requests = image_service
    assert resolve(deck, env)["generated"] == 1
    manifest = deck / "04_slides/assets/assets_manifest.json"
    data = read_manifest(deck)
    row, = data["assets"]
    if damage == "changed_bytes":
        Image.new("RGB", (160, 90), "red").save(deck / row["relative_path"])
    elif damage == "missing_raw_sha256":
        del row["raw_sha256"]
    elif damage == "wrong_raw_sha256":
        row["raw_sha256"] = "0" * 64
    else:
        row["cache_key"] = "0" * 64
    manifest.write_text(json.dumps(data), encoding="utf-8")
    before = manifest.read_bytes()
    result = run_script(GENERATE_SCRIPT, deck, "--update-spec", "--role", "coordinator", "--json", env=env)
    assert result.returncode != 0
    assert "main" in json.loads(result.stdout)["error"]
    assert manifest.read_bytes() == before
    assert len(requests) == 1


def test_unconfigured_main_stays_vector_only_and_records_the_reason(tmp_path):
    deck = generated_project(tmp_path)
    svg = deck / "04_slides/slide_01.svg"
    svg.write_text(make_svg(1, image_href="assets/pending.png").replace(
        "<image ", '<image data-slot-id="main" '), encoding="utf-8")
    report = resolve(deck, clean_subprocess_env())
    assert report["status"] == "degraded_to_vector_only" and report["degraded"] == 1
    row, = read_manifest(deck)["assets"]
    assert (row["slot_id"], row["status"], row["fallback_reason"]) == (
        "main", "degraded_to_vector_only", "missing_api_key"
    )
    assert not any(row.get(key) for key in ("relative_path", "raw_sha256", "final_sha256"))
    assert ET.parse(svg).find(".//{*}image") is None
    slot, = json.loads((deck / "03_spec.json").read_bytes())["slides"][0]["image_slots"]
    assert "resolved_asset_path" not in slot and slot["prompt"]
    validation = run_script(VALIDATE_SCRIPT, "spec", deck / "03_spec.json", "--json")
    assert validation.returncode == 0, (validation.stderr, validation.stdout)


def test_missing_main_record_cannot_erase_existing_image_offline(tmp_path, image_service):
    deck = generated_project(tmp_path)
    env, _, requests = image_service
    svg = deck / "04_slides/slide_01.svg"
    svg.write_text(make_svg(1, image_href="assets/pending.png").replace(
        "<image ", '<image data-slot-id="main" '), encoding="utf-8")
    resolve(deck, env)
    manifest = deck / "04_slides/assets/assets_manifest.json"
    manifest.write_text('{"schema_version":"1.2","assets":[]}', encoding="utf-8")
    before = {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()}
    response = run_script(GENERATE_SCRIPT, deck, "--update-spec", "--role", "coordinator",
                          "--json", env=clean_subprocess_env())
    assert response.returncode != 0 and "main" in response.stdout
    assert before == {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()}
    assert len(requests) == 1


def test_offline_main_reuse_keeps_each_pages_own_model(tmp_path, image_service):
    deck = generated_project(tmp_path)
    env, _, _ = image_service
    resolve(deck, env)
    first, = read_manifest(deck)["assets"]
    spec_path = deck / "03_spec.json"
    first_page = json.loads(spec_path.read_bytes())["slides"][0]
    resolve(deck, dict(env, PPT_IMAGE_MODEL="another-model"))
    second, = read_manifest(deck)["assets"]
    # Two valid, independently generated main images have the same prompt and aspect.
    spec = json.loads(spec_path.read_bytes())
    spec["slides"][1]["image_slots"] = first_page["image_slots"]
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    manifest = deck / "04_slides/assets/assets_manifest.json"
    rows = [second, dict(first, slide_number=2)]
    manifest.write_text(json.dumps({"schema_version": "1.2", "assets": rows}), encoding="utf-8")
    validation = run_script(VALIDATE_SCRIPT, "spec", spec_path, "--json")
    assert validation.returncode == 0, (validation.stderr, validation.stdout)
    assert resolve(deck, clean_subprocess_env())["cached"] == 2
    assert read_manifest(deck)["assets"] == [dict(row, status="cached") for row in rows]
    assert json.loads(spec_path.read_bytes()) == spec
