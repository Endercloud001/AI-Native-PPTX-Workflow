"""A pending replacement cannot invalidate the last recorded media by accident."""
from PIL import Image

from test_v5_04_media_slots import acquire, call, read, sample


def test_new_worker_image_can_be_adopted_after_an_independent_slot_is_published(tmp_path):
    deck = sample(tmp_path)
    src = tmp_path / "worker.png"
    Image.new("RGB", (800, 450), "navy").save(src)
    proposal = call("fetch_media", deck, "--slide", "1", "--local", src)
    first, = proposal["media"]
    assert not (deck / "04_slides/assets/media_manifest.json").exists()
    staged, = (deck / ".tmp/media-pending").glob("*.json")
    assert staged == deck / proposal["proposal_path"]
    Image.new("RGB", (800, 450), "orange").save(src)
    other, = acquire(deck, src, 2)["media"]
    args = (deck, "--adopt", staged.relative_to(deck))
    call("media_slots", *args, "--role", "author", ok=False)
    call("media_slots", *args, "--role", "coordinator")
    assert read(deck / "04_slides/assets/media_manifest.json")["media"] == [first, other]
    call("validate", "spec", deck / "03_spec.json")
    call("media_slots", *args, "--role", "coordinator", ok=False)


def _live(deck):
    return {name: (deck / name).read_bytes() for name in (
        "03_spec.json", "04_slides/slide_01.svg",
        "04_slides/assets/media_manifest.json", "04_slides/assets/assets_manifest.json")}


def test_worker_replacement_is_staged_without_touching_live_records(tmp_path):
    deck = sample(tmp_path)
    src = tmp_path / "swap.png"
    Image.new("RGB", (800, 450), "navy").save(src)
    acquire(deck, src)
    before = _live(deck)
    Image.new("RGB", (800, 450), "orange").save(src)
    row, = call("fetch_media", deck, "--slide", "1", "--local", src)["media"]
    assert _live(deck) == before
    staged, = (deck / ".tmp/media-pending").glob("*.json")
    assert read(staged)["media"][0]["final_sha256"] == row["final_sha256"]
    assert (deck / row["relative_path"]).is_file()


def test_duplicate_svg_binding_cannot_publish_half_a_replacement(tmp_path):
    deck = sample(tmp_path)
    src = tmp_path / "swap.png"
    Image.new("RGB", (800, 450), "navy").save(src)
    acquire(deck, src)
    svg = deck / "04_slides/slide_01.svg"
    svg.write_text(svg.read_text("utf8").replace("</svg>", '<image data-slot-id="main"/></svg>'),
                   encoding="utf8")
    before = _live(deck)
    Image.new("RGB", (800, 450), "orange").save(src)
    assert "main" in str(acquire(deck, src, ok=False))
    assert before == _live(deck)
