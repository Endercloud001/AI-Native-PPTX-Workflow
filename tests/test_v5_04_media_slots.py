"""T17. Exercise development contracts from the CLI through actual embedded media."""
from copy import deepcopy
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

import pytest
from PIL import Image
from pptx import Presentation

from test_build_pptx import make_deck, write_spec, write_svg
from test_e2e_workflow import _run_cli


def call(script, *args, ok=True):
    result = _run_cli(script + ".py", *args, "--json")
    assert (result.returncode == 0) == ok, (result.stdout, result.stderr)
    return json.loads(result.stdout)


def read(path):
    return json.loads(path.read_bytes())


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def sample(root, mode="local_asset"):
    deck, spec = make_deck(root, slide_count=3, pilot_approved_by_user=False)
    spec["schema_version"] = "1.2"
    for page in spec["slides"][:2]:
        n = page["slide_number"]
        page["image_slots"] = [dict(slot_id="main", acquisition_mode=mode,
            aspect_ratio="16:9", fallback_mode="vector_only")]
        write_svg(deck, n, '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                  '<rect width="1280" height="720" fill="#fff"/>'
                  f'<text x="80" y="100" font-size="42">Media check {n}</text>'
                  '<image data-slot-id="main" x="80" y="180" width="640" height="360" href="pending.png"/>'
                  '</svg>')
    write_spec(deck, spec)
    return deck


def test_development_spec_is_opt_in_and_keeps_other_rules(tmp_path):
    deck = sample(tmp_path)
    path = deck / "03_spec.json"
    call("validate", "spec", path)
    spec = read(path)
    slots = spec["slides"][0]["image_slots"]
    slots.append(deepcopy(slots[0]))
    save(path, spec)
    result = str(call("validate", "spec", path, ok=False))
    assert "main" in result and "slide" in result and "duplicate" in result.lower()
    slots.pop()
    spec["slides"][0]["surprise"] = "unsupported"
    save(path, spec)
    assert "surprise" in str(call("validate", "spec", path, ok=False))


def test_11_single_image_read_only_maps_to_main(tmp_path):
    from scripts.media_slots import slots_for
    deck, spec = make_deck(tmp_path)
    page = spec["slides"][1]
    page["image_slot"] = dict(prompt="proof", aspect_ratio="16:9", fallback_mode="vector_only")
    write_spec(deck, spec)
    original = (deck / "03_spec.json").read_bytes()
    call("validate", "spec", deck / "03_spec.json")
    assert slots_for(page) == [dict(page["image_slot"], slot_id="main")]
    assert "slot_id" not in page["image_slot"]
    assert (deck / "03_spec.json").read_bytes() == original


def acquire(deck, image, n=1, *, ok=True):
    return call("fetch_media", deck, "--slide", str(n), "--local", image, "--role",
                "coordinator", "--update-spec", ok=ok)


def test_new_manifests_prove_actual_original_pages_and_images(tmp_path):
    deck = sample(tmp_path)
    src = tmp_path / "sample.webp"
    path = deck / "03_spec.json"
    before = path.read_bytes()
    Image.new("RGB", (800, 450), "#328399").save(src)
    assert "coordinator" in str(call("fetch_media", deck, "--slide", "1", "--local", src,
                                      "--update-spec", ok=False))
    assert path.read_bytes() == before
    for number, color in enumerate(["#328399", "#dba422"], 1):
        Image.new("RGB", (800, 450), color).save(src)
        row, = acquire(deck, src, number)["media"]
        assert row["raw_sha256"] == sha(src.read_bytes())
        assert row["final_sha256"] == sha((deck / row["relative_path"]).read_bytes())
        assert row["cache_key"] and row["slot_id"] == "main"
        assert row["relative_path"].endswith(".png")
        slot, = read(path)["slides"][number-1]["image_slots"]
        assert slot["resolved_asset_path"] == row["relative_path"]
        assert row["svg_href"] in (deck / f"04_slides/slide_{number:02}.svg").read_text("utf8")
    assets = deck / "04_slides/assets"
    rows = read(assets / "media_manifest.json")
    assert rows["schema_version"] == "1.2"
    assert [(r["slide_number"], r["slot_id"]) for r in rows["media"]] == [(1, "main"), (2, "main")]
    assert read(assets / "assets_manifest.json") == {"schema_version": "1.2", "assets": []}
    call("validate", "spec", path)
    build = call("build_pptx", deck, "--pilot", "--allow-unapproved")
    slides = Presentation(build["pptx_path"]).slides
    for slide, row in zip(slides, rows["media"], strict=True):
        assert row["final_sha256"] in [sha(s.image.blob) for s in slide.shapes if s.shape_type == 13]
    report = call("render_qa", build["pptx_path"], "--out-dir", deck / "05_qa")
    assert report["schema_version"] == "1.2" and report["slide_count"] == 2
    call("validate", "qa", deck, "--allow-pending")
    for issue in ("missing", "wrong_slot", "bad_hash", "mixed"):
        modified = deepcopy(rows)
        if issue == "missing":
            modified["media"].pop()
        elif issue == "wrong_slot":
            modified["media"][1]["slot_id"] = "left"
        elif issue == "bad_hash":
            modified["media"][1]["final_sha256"] = "0" * 64
        else:
            modified["schema_version"] = "1.0"
        save(assets / "media_manifest.json", modified)
        errors = call("validate", "spec", path, ok=False)["errors"]
        assert "media_manifest.json" in str(errors) or "main" in str(errors)
        call("build_pptx", deck, "--pilot", "--allow-unapproved", ok=False)


def test_mixed_outline_and_spec_cannot_select_the_writer(tmp_path):
    from test_v5_01_build import project

    deck, spec = project(tmp_path)
    spec["schema_version"] = "1.2"
    write_spec(deck, spec)
    before = (deck / "03_spec.json").read_bytes()
    result = call("validate", "spec", deck / "03_spec.json", ok=False)
    assert "VERSION_MISMATCH" in str(result)
    call("generate_assets", deck, "--update-spec", "--role", "coordinator", ok=False)
    assert before == (deck / "03_spec.json").read_bytes()


@pytest.fixture
def web_image(tmp_path):
    with running_web_image(tmp_path) as fixture:
        yield fixture


@contextmanager
def running_web_image(tmp_path):
    img = tmp_path / "web.webp"
    Image.new("RGB", (800, 450), "#318245").save(img)
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "image/webp")
            self.end_headers()
            self.wfile.write(img.read_bytes())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as httpd:
        worker = threading.Thread(target=httpd.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{httpd.server_port}/test.webp", img, calls
        finally:
            httpd.shutdown()
            worker.join(timeout=5)


def test_download_main_with_outline_and_qa_rejects_inconsistent_records(tmp_path, web_image):
    url, raw, calls = web_image
    deck = sample(tmp_path, "web_photo")
    path = deck / "03_spec.json"
    spec = read(path)
    spec["slides"][0]["image_slots"][0].update(source_url=url, credit="Test lab")
    spec["slides"][1].pop("image_slots")
    write_svg(deck, 2)
    save(path, spec)
    item, = call("fetch_media", deck, "--from-spec", "--role", "coordinator", "--update-spec")["media"]
    assert calls == ["/test.webp"]
    assert item["source"] == url and item["credit"] == "Test lab"
    assert item["cache_key"] == sha(url.encode()) and item["raw_sha256"] == sha(raw.read_bytes())
    assert item["raw_sha256"] != item["final_sha256"]
    outline = dict(schema_version="1.2", project_slug=spec["project_slug"], topic="试验",
                   audience="测试员", scenario="live_talk", language="zh-CN", target_slide_count=3,
                   narrative_arc="按页验证图像", approved_by_user=False, slides=[
                       dict(slide_number=i, section="A", page_type="content", action_title=p["action_title"],
                            key_points=["合成样例"], density="medium", source_refs=[],
                            speaker_notes_hint="[NO_EXTERNAL_SOURCE] fixture")
                       for i, p in enumerate(spec["slides"], 1)])
    save(deck / "02_outline.json", outline)
    call("validate", "outline", deck / "02_outline.json")
    call("validate", "spec", path, "--allow-unapproved")
    result = call("build_pptx", deck, "--pilot", "--allow-unapproved")
    assert item["final_sha256"] in [sha(s.image.blob) for s in
        Presentation(result["pptx_path"]).slides[0].shapes if s.shape_type == 13]
    report = call("render_qa", result["pptx_path"], "--out-dir", deck / "05_qa")
    assert report["schema_version"] == "1.2" and report["status"] == "pending_visual_review"
    call("validate", "qa", deck, "--allow-pending")
    m = deck / "04_slides/assets/media_manifest.json"
    original = read(m)
    for key in ("source", "cache_key", "raw_sha256", "credit", "relative_path"):
        changed = deepcopy(original)
        changed["media"][0][key] = "0" * 64 if key == "cache_key" else "bad"
        save(m, changed)
        assert "main" in str(call("validate", "qa", deck, "--allow-pending", ok=False))
    m.unlink()
    before = (deck / "05_qa/qa_report.json").read_bytes()
    call("render_qa", result["pptx_path"], "--out-dir", deck / "05_qa", ok=False)
    assert before == (deck / "05_qa/qa_report.json").read_bytes()


def test_from_spec_targets_an_original_page_and_rejects_unacquired_pilot(tmp_path, web_image):
    url, _, calls = web_image
    deck = sample(tmp_path, "web_photo")
    spec = read(deck / "03_spec.json")
    for p in spec["slides"][:2]:
        p["image_slots"][0]["source_url"] = url
    write_spec(deck, spec)
    result = call("fetch_media", deck, "--from-spec", "--slide", "2", "--credit", "New credit",
                  "--role", "coordinator", "--update-spec")
    assert calls == ["/test.webp"]
    assert [(r["slide_number"], r["credit"]) for r in result["media"]] == [(2, "New credit")]
    write_svg(deck, 1)
    failure = call("build_pptx", deck, "--pilot", "--allow-unapproved", ok=False)
    assert "slide 1 slot main" in str(failure)


def test_repeat_import_without_credit_preserves_consistent_attribution(tmp_path):
    deck = sample(tmp_path)
    image = tmp_path / "credit.png"
    Image.new("RGB", (800, 450), "#328399").save(image)
    call("fetch_media", deck, "--slide", "1", "--local", image, "--credit", "A",
         "--update-spec", "--role", "coordinator")
    acquire(deck, image)
    call("validate", "spec", deck / "03_spec.json")
    assert read(deck / "04_slides/assets/media_manifest.json")["media"][0]["credit"] == "A"


def test_no_legacy_manifest_written_before_spec_exists(tmp_path):
    save(tmp_path / "02_outline.json", {"schema_version": "1.2"})
    image = tmp_path / "first.png"
    Image.new("RGB", (800, 450), "navy").save(image)
    error = call("fetch_media", tmp_path, "--slide", "1", "--local", image, ok=False)
    assert "03_spec.json" in str(error)
    assert not (tmp_path / "04_slides").exists()
