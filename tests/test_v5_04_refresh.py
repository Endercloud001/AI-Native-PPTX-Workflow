"""T17. The network only participates in initial acquisition and explicit refresh."""
from PIL import Image

from test_v5_04_fetch_slots import COORDINATOR, MANIFEST, SVG, pair, references, slots, assert_native_images
from test_v5_04_media_slots import call, read, running_web_image, sha, web_image


def fetch(deck, *options, slot="left", ok=True):
    return call("fetch_media", deck, "--slide", 2, "--slot-id", slot, "--from-spec",
                *COORDINATOR, *options, ok=ok)


def live(deck):
    return [(deck / name).read_bytes() for name in ("03_spec.json", SVG, MANIFEST)]


def test_valid_cache_survives_network_shutdown_and_rechecks_width(tmp_path):
    with running_web_image(tmp_path) as (url, _, calls):
        deck = pair(tmp_path, url)
        original, = fetch(deck)["media"]
        assert len(calls) == 1
    before = live(deck)
    cached, = fetch(deck)["media"]
    assert cached["cache_hit"] and cached["final_sha256"] == original["final_sha256"]
    assert live(deck) == before
    assert "minimum" in str(fetch(deck, "--min-width", 1000, ok=False))
    assert "left" in str(fetch(deck, "--refresh", "--timeout", 0.5, ok=False))
    assert live(deck) == before


def test_changed_url_content_is_localized_and_cache_never_borrows_sibling_update(tmp_path, web_image):
    url, raw, calls = web_image
    deck = pair(tmp_path, url)
    old, = fetch(deck)["media"]
    other, = fetch(deck, slot="right")["media"]
    original = (deck / other["relative_path"]).read_bytes()
    call_count = len(calls)
    before = live(deck)
    Image.new("RGB", (800, 450), "red").save(raw)
    normal = fetch(deck)
    assert normal["media"][0]["cache_hit"] and not normal["changes"]
    assert len(calls) == call_count and live(deck) == before
    changed = fetch(deck, "--refresh")
    assert len(calls) == call_count + 1
    row, = changed["media"]
    assert not row["cache_hit"] and row["raw_sha256"] == sha(raw.read_bytes())
    assert row["final_sha256"] != old["final_sha256"]
    assert changed["changes"] == [dict(slide_number=2, slot_id="left", source=url,
        old_raw_sha256=old["raw_sha256"], raw_sha256=row["raw_sha256"],
        old_final_sha256=old["final_sha256"], final_sha256=row["final_sha256"])]
    assert "credit" not in slots(deck)["left"] and "prompt" not in slots(deck)["left"]
    assert references(deck) == {"left": row["svg_href"], "right": other["svg_href"]}
    after = live(deck)
    same = fetch(deck, "--refresh")
    assert not same["changes"] and len(calls) == call_count + 2 and live(deck) == after
    assert fetch(deck, slot="right")["media"][0]["final_sha256"] == other["final_sha256"]
    assert len(calls) == call_count + 2
    assert read(deck / MANIFEST)["media"][1] == dict(other, cache_hit=False)
    assert_native_images(deck, (deck / row["relative_path"]).read_bytes(), original)


def test_reencoded_identical_pixels_report_raw_change_without_misreporting_final(tmp_path, web_image):
    url, file, calls = web_image
    deck = pair(tmp_path, url)
    first, = fetch(deck)["media"]
    file.write_bytes(file.read_bytes() + b"extra container bytes")
    change, = fetch(deck, "--refresh")["changes"]
    assert len(calls) == 2 and change["raw_sha256"] != first["raw_sha256"]
    assert change["final_sha256"] == first["final_sha256"]


def test_coordinator_can_bind_a_cached_image_to_a_later_svg(tmp_path, web_image):
    url, _, calls = web_image
    deck = pair(tmp_path, url)
    first, = fetch(deck)["media"]
    path = deck / SVG
    path.write_bytes(path.read_bytes().replace(first["svg_href"].encode(), b"pending.png"))
    fetch(deck)
    assert references(deck)["left"] == first["svg_href"]
    assert len(calls) == 1
    path.write_bytes(path.read_bytes().replace(b'data-slot-id="right"', b'data-slot-id="left"'))
    assert "duplicate" in str(fetch(deck, ok=False))
