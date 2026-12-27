"""#65. Real CLI, isolated images, published and proposed multi-slot placements."""
import pytest
from PIL import Image, ImageDraw

from test_e2e_workflow import _run_cli
from test_v5_04_fetch_slots import COORDINATOR, MANIFEST, SVG, pair
from test_v5_04_media_slots import call, read, running_web_image, save


def local_pair(tmp_path):
    deck = pair(tmp_path, "http://127.0.0.1:1/unused.webp")
    source = deck / "sheet.png"
    Image.new("RGB", (310, 100), "grey").save(source)
    return deck, source


def local_args(source, slot="left", x=0):
    # Released 1.2 defaults to a width floor of 640. Opt into its small-image mode.
    return ("--slide", 2, "--slot-id", slot, "--local", source, "--min-width", 1,
            "--crop", x, 0, x + 155, 100)


def test_report_uses_effective_crop_and_original_page_before_svg_exists(tmp_path_factory):
    deck, source = local_pair(tmp_path_factory.mktemp("box"))
    (deck / SVG).unlink()
    args = (*local_args(source), "--target-box", 42, 120, 513, 300)
    report = call("fetch_media", deck, *args)
    assert not report["spec_updated"] and not (deck / MANIFEST).exists()
    review, = report["placement_reviews"]
    assert (review["slide_number"], review["slot_id"]) == (2, "left")
    assert review["effective_px"] == [155, 100]
    assert review["target_box"] == [42, 120, 513, 300]
    assert review["scale"] == pytest.approx(513 / 155)
    assert review["status"] == "review" and review["placement_id"]
    human = _run_cli("fetch_media.py", deck, *args)
    assert human.returncode == 0
    assert all(word in human.stdout for word in ("slide 2 slot left", "155x100", "513x300", "3.31", "复看"))
    unknown, = call("fetch_media", deck, *local_args(source))["placement_reviews"]
    assert unknown["status"] == "unknown" and unknown["placement_id"] is None
    assert unknown["scale"] is None and unknown["target_box"] is None


def test_exception_cannot_follow_slot_crop_bytes_or_moved_target(tmp_path):
    deck, source = local_pair(tmp_path)
    path = deck / SVG
    # Same bytes and box in both slots. Only their IDs distinguish the placements.
    path.write_bytes(path.read_bytes().replace(b'x="680"', b'x="40"').replace(b'width="560"', b'width="513"'))

    def acquire(slot="left", x=0, exception=()):
        result = call("fetch_media", deck, *local_args(source, slot, x), *exception, *COORDINATOR)
        return result["placement_reviews"][0]

    first = acquire()
    assert first["status"] == "review" and first["target_box"] == [40, 120, 513, 315]
    exception = ("--review-exception", first["placement_id"], "原图中的单线在放大图上仍可分辨")
    unchanged = acquire(exception=exception)
    assert unchanged["status"] == "exception" and unchanged["reason"] == exception[-1]
    assert acquire("right", exception=exception)["status"] == "review"
    assert acquire(x=155, exception=exception)["status"] == "review"
    assert len({item["final_sha256"] for item in read(deck / MANIFEST)["media"]}) == 1
    original = path.read_bytes()
    path.write_bytes(original.replace(b'x="40"', b'x="40" preserveAspectRatio="xMinYMin slice"'))
    assert acquire(exception=exception)["status"] == "review"
    path.write_bytes(original)
    path.write_bytes(path.read_bytes().replace(b'x="40"', b'x="41"'))
    assert acquire(exception=exception)["status"] == "review"
    path.write_bytes(path.read_bytes().replace(b'x="41"', b'x="40"'))
    source.write_bytes(source.read_bytes() + b"other-container")
    assert acquire(exception=exception)["status"] == "review"


def test_offline_batch_recomputes_each_svg_placement_without_changing_records(tmp_path):
    with running_web_image(tmp_path) as (url, _, calls):
        deck = pair(tmp_path, url)
        call("fetch_media", deck, "--from-spec", *COORDINATOR)
        assert calls
    snapshot = (deck / MANIFEST).read_bytes()
    path = deck / SVG
    path.write_bytes(path.read_bytes().replace(b'data-slot-id="right"', b'data-slot-id="right" transform="scale(2)"'))
    result = call("fetch_media", deck, "--from-spec", *COORDINATOR)
    assert all(row["cache_hit"] for row in result["media"])
    left, right = result["placement_reviews"]
    assert left["status"] == "within_target" and left["target_box"][2] == 560
    assert right["status"] == "review" and right["target_box"][2] == 1120
    assert (deck / MANIFEST).read_bytes() == snapshot


def test_small_logo_and_line_art_remain_usable(tmp_path):
    deck, source = local_pair(tmp_path)
    spec = deck / "03_spec.json"
    save(spec, dict(read(spec), schema_version="1.3"))
    (deck / SVG).unlink()
    art = Image.new("RGB", (80, 80), "white")
    ImageDraw.Draw(art).line((0, 0, 79, 79), fill="black", width=3)
    art.save(source)
    for name, side, status in [("left", 25, "within_target"), ("right", 512, "review")]:
        report = call("fetch_media", deck, "--slide", 2, "--slot-id", name, "--local", source,
                      "--target-box", 18, 32, side, side, *COORDINATOR)
        assert report["placement_reviews"][0]["status"] == status
    assert len(read(deck / MANIFEST)["media"]) == 2
    assert read(deck / MANIFEST)["schema_version"] == "1.3"
    call("validate", "spec", spec)


def test_candidate_defaults_to_advice_for_155px_photo(tmp_path):
    deck, _ = local_pair(tmp_path)
    spec = deck / "03_spec.json"
    save(spec, dict(read(spec), schema_version="1.3"))
    path = deck / SVG
    path.write_bytes(path.read_bytes().replace(b'width="560"', b'width="513"'))
    image = deck / "photo.jpg"
    Image.linear_gradient("L").resize((155, 100)).save(image)
    args = ("--slide", 2, "--slot-id", "left", "--local", image, *COORDINATOR)
    result = call("fetch_media", deck, *args)
    review, = result["placement_reviews"]
    assert review["effective_px"] == [155, 100] and review["status"] == "review"
    assert review["scale"] == pytest.approx(513 / 155)
    assert "minimum width" in call("fetch_media", deck, *args, "--min-width", 640, ok=False)["error"]


@pytest.mark.parametrize("args", [
    ("--target-box", 0, 0, "nan", 30),
    ("--target-box", 0, 0, 0, 30),
    ("--review-exception", "f" * 64, " "),
])
def test_invalid_review_argument_never_publishes(tmp_path, args):
    deck, source = local_pair(tmp_path)
    call("fetch_media", deck, *local_args(source), *args, *COORDINATOR, ok=False)
    assert not (deck / "04_slides/assets").exists()
