"""T17. Address individual images by their original page and slot."""
from xml.etree import ElementTree

import pytest
from PIL import Image
from pptx import Presentation

from test_build_pptx import make_deck, write_spec, write_svg
from test_v5_04_generated_main import image_service, resolve
from test_v5_04_media_slots import call, read, sha, web_image


COORDINATOR = ("--role", "coordinator", "--update-spec")
MANIFEST = "04_slides/assets/media_manifest.json"
SVG = "04_slides/slide_02.svg"


def pair(root, url):
    deck, spec = make_deck(root, pilot_slides=[2], pilot_approved_by_user=False)
    spec["schema_version"] = "1.2"
    spec["slides"][1]["image_slots"] = [
        dict(slot_id=name, acquisition_mode="web_photo", source_url=url,
             credit="Studio", aspect_ratio="16:9", fallback_mode="vector_only")
        for name in ("left", "right")
    ]
    write_spec(deck, spec)
    write_svg(deck, 2, """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">
      <rect width="1280" height="720" fill="#ffffff"/>
      <text x="80" y="80" font-size="42">Proof</text>
      <image data-slot-id="left" x="40" y="120" width="560" height="315" href="left.png"/>
      <image data-slot-id="right" x="680" y="120" width="560" height="315" href="right.png"/>
    </svg>""")
    return deck


def slots(deck):
    page = read(deck / "03_spec.json")["slides"][1]
    return {s["slot_id"]: s for s in page["image_slots"]}


def references(deck):
    return {img.get("data-slot-id"): img.get("href")
            for img in ElementTree.parse(deck / SVG).iter("{http://www.w3.org/2000/svg}image")}


def test_from_spec_selects_just_one_of_two_web_slots(tmp_path, web_image):
    url, raw, requests = web_image
    deck = pair(tmp_path, url)
    before = slots(deck)["right"]
    row, = call("fetch_media", deck, "--from-spec", "--slide", 2, "--slot-id", "left",
                *COORDINATOR)["media"]
    assert requests == ["/test.webp"]
    assert (row["slide_number"], row["slot_id"], row["source"]) == (2, "left", url)
    assert row["cache_key"] == sha(url.encode())
    assert row["raw_sha256"] == sha(raw.read_bytes())
    assert row["format"] == "PNG" and row["relative_path"].endswith(".png")
    assert row["final_sha256"] == sha((deck / row["relative_path"]).read_bytes())
    assert read(deck / MANIFEST)["media"] == [row]
    assert slots(deck)["right"] == before
    assert references(deck) == {"left": row["svg_href"], "right": "right.png"}


def test_changed_url_with_identical_bytes_drops_only_stale_credit(tmp_path, web_image):
    url, _, _ = web_image
    deck = pair(tmp_path, url)
    args = ("--from-spec", "--slide", 2, "--slot-id", "left", *COORDINATOR)
    old, = call("fetch_media", deck, *args)["media"]
    assert old["credit"] == "Studio"
    spec = read(deck / "03_spec.json")
    target = spec["slides"][1]["image_slots"][0]
    target.update(source_url=url + "?v=2", watermark_checked=True)
    write_spec(deck, spec)
    new, = call("fetch_media", deck, *args)["media"]
    assert old["final_sha256"] == new["final_sha256"]
    assert new["source"] == url + "?v=2" and new["cache_key"] != old["cache_key"]
    assert new.get("credit") is None
    assert "credit" not in slots(deck)["left"] and "watermark_checked" not in slots(deck)["left"]
    assert slots(deck)["right"]["credit"] == "Studio"
    spec = read(deck / "03_spec.json")
    spec["slides"][1]["image_slots"][0].update(source_url=url + "?v=3", credit="New studio")
    write_spec(deck, spec)
    new, = call("fetch_media", deck, *args)["media"]
    assert new["credit"] == slots(deck)["left"]["credit"] == "New studio"


def assert_native_images(deck, left, right):
    result = call("build_pptx", deck, "--pilot", "--allow-unapproved")
    slide, = Presentation(result["pptx_path"]).slides
    pictures = sorted((s for s in slide.shapes if s.shape_type == 13), key=lambda s: s.left)
    assert [s.image.blob for s in pictures] == [left, right]


def test_webp_and_local_crop_keep_distinct_files_and_native_references(tmp_path, web_image):
    url, _, _ = web_image
    deck = pair(tmp_path, url)
    source = deck / "双幅.webp"
    sheet = Image.new("RGB", (1280, 360), "red")
    sheet.paste("blue", (640, 0, 1280, 360))
    sheet.save(source, lossless=True)
    left, = call("fetch_media", deck, "--slide", 2, "--slot-id", "left", "--url", url,
                 "--credit", "Studio", *COORDINATOR)["media"]
    crop = [640, 0, 1280, 360]
    right, = call("fetch_media", deck, "--slide", 2, "--slot-id", "right", "--local", source,
                  "--crop", *crop, "--credit", "Local", *COORDINATOR)["media"]
    assert read(deck / MANIFEST)["media"] == [left, right]
    assert right["slide_number"] == 2 and right["slot_id"] == "right"
    assert right["raw_sha256"] == sha(source.read_bytes())
    assert right["crop"] == slots(deck)["right"]["crop"] == crop
    assert right["source"] == source.name and right["source_type"] == "local"
    assert right["cache_key"] != right["raw_sha256"]
    assert references(deck) == {"left": left["svg_href"], "right": right["svg_href"]}
    left_png = (deck / left["relative_path"]).read_bytes()
    right_png = (deck / right["relative_path"]).read_bytes()
    assert right["final_sha256"] == sha(right_png)
    with Image.open(deck / right["relative_path"]) as img:
        assert (img.format, img.size, img.getpixel((0, 0))) == ("PNG", (640, 360), (0, 0, 255))
    assert_native_images(deck, left_png, right_png)

    # Repeating the same source must not silently replace a crop with the complete sheet.
    repeated = call("fetch_media", deck, "--slide", 2, "--slot-id", "right",
                    "--local", source, *COORDINATOR)
    assert not repeated["spec_updated"]
    repeated_row, = repeated["media"]
    assert repeated_row["crop"] == crop and repeated_row["credit"] == "Local"
    assert repeated_row["relative_path"] == right["relative_path"]
    protected = slots(deck)["right"]
    original_record = read(deck / MANIFEST)["media"][1]

    replacement, = call("fetch_media", deck, "--slide", 2, "--slot-id", "left",
                        "--local", source, "--crop", 0, 0, 640, 360, *COORDINATOR)["media"]
    assert replacement["cache_key"] != right["cache_key"]
    assert replacement["raw_sha256"] == right["raw_sha256"]
    assert replacement["final_sha256"] not in (left["final_sha256"], right["final_sha256"])
    assert not {"source_url", "credit", "watermark_checked", "prompt"} & slots(deck)["left"].keys()
    assert slots(deck)["right"] == protected
    assert read(deck / MANIFEST)["media"] == [replacement, original_record]
    assert (deck / right["relative_path"]).read_bytes() == right_png
    assert references(deck) == {"left": replacement["svg_href"], "right": right["svg_href"]}
    assert_native_images(deck, (deck / replacement["relative_path"]).read_bytes(), right_png)


@pytest.mark.parametrize("args, message", [
    (("--slide", 2, "--local", "absent.webp"), "specify --slot-id"),
    (("--slide", 2, "--from-spec"), "specify --slot-id"),
    (("--slot-id", "left", "--from-spec"), "--slide"),
    (("--slide", 2, "--slot-id", "other", "--from-spec"), "slide 2 slot other"),
    (("--slide", 2, "--slot-id", "other", "--local", "absent.webp"), "slide 2 slot other"),
    (("--slide", 2, "--slot-id", "left", "--from-spec", "--crop", 0, 0, 700, 400), "--local"),
])
def test_ambiguous_and_invalid_targets_fail_before_io(tmp_path, args, message):
    deck = pair(tmp_path, "http://127.0.0.1:1/unreachable.webp")
    before = {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()}
    result = call("fetch_media", deck, *args, *COORDINATOR, ok=False)
    assert message in result["error"]
    assert before == {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()}


@pytest.mark.parametrize("crop", [
    (0, 0, 801, 450), (-1, 10, 800, 450), (0, 10, 800, 10), (0, 0, 639, 360),
])
def test_invalid_crop_never_pads_or_bypasses_minimum_width(tmp_path, crop):
    deck = pair(tmp_path, "http://127.0.0.1:1/unreachable.webp")
    source = tmp_path / "img.webp"
    Image.new("RGB", (800, 450), "red").save(source)
    before = (deck / "03_spec.json").read_bytes()
    result = call("fetch_media", deck, "--slide", 2, "--slot-id", "left", "--local",
                  source, "--crop", *crop, *COORDINATOR, ok=False)
    assert "slide 2 slot left" in result["error"]
    assert "crop" in result["error"] or "minimum width" in result["error"]
    assert (deck / "03_spec.json").read_bytes() == before
    assert not (deck / "04_slides/assets").exists()


def test_switch_generated_to_local_removes_prompt_and_only_its_own_generation(tmp_path, image_service):
    deck = pair(tmp_path, "http://127.0.0.1:1/unreachable.webp")
    spec = read(deck / "03_spec.json")
    for slot in spec["slides"][1]["image_slots"]:
        slot.update(acquisition_mode="ai_generate", prompt="Draw " + slot["slot_id"])
        slot.pop("source_url")
        slot.pop("credit")
    write_spec(deck, spec)
    env, _, _ = image_service
    resolve(deck, env)
    generated = deck / "04_slides/assets/assets_manifest.json"
    left, right = read(generated)["assets"]
    right_spec = slots(deck)["right"]
    old_png = (deck / right["relative_path"]).read_bytes()
    local = tmp_path / "local.webp"
    Image.new("RGB", (800, 450), "orange").save(local)
    args = ("--slide", 2, "--slot-id", "left", "--local", local)
    before = {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()}
    worker = call("fetch_media", deck, *args, "--role", "worker")
    assert not worker["spec_updated"]
    assert all(p.read_bytes() == data for p, data in before.items())
    photo, = call("fetch_media", deck, *args, *COORDINATOR)["media"]
    assert photo["raw_sha256"] == photo["cache_key"] == sha(local.read_bytes())
    assert read(generated)["assets"] == [right]
    assert read(deck / MANIFEST)["media"] == [photo]
    assert slots(deck)["right"] == right_spec
    assert "prompt" not in slots(deck)["left"]
    assert slots(deck)["left"]["acquisition_mode"] == "local_asset"
    assert left["final_sha256"] != photo["final_sha256"]
    assert_native_images(deck, (deck / photo["relative_path"]).read_bytes(), old_png)


def test_legacy_project_cannot_silently_ignore_slot_or_crop(tmp_path):
    deck, _ = make_deck(tmp_path)
    before = (deck / "03_spec.json").read_bytes()
    for args in (("--slot-id", "left"), ("--crop", 0, 0, 640, 360)):
        error = call("fetch_media", deck, "--slide", 2, "--local", "missing.webp",
                     *args, *COORDINATOR, ok=False)
        assert "1.2" in error["error"]
    assert (deck / "03_spec.json").read_bytes() == before
    assert not (deck / "04_slides/assets").exists()
