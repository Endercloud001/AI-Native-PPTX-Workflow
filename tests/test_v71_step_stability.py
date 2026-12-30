from PIL import Image, ImageDraw
import pytest
from scripts.page_export import _stable_frame
from scripts.fulfillment import check_steps


def frame(value):
    image = Image.new("RGB", (320,180), "white")
    ImageDraw.Draw(image).rectangle((3,150,30,175), fill=(value,)*3)
    return image


@pytest.mark.parametrize("values", [[100,255,255], [10,20,30,40]])
def test_settle_or_return_last(monkeypatch, values):
    images = [frame(v) for v in values]
    sleeps = []
    monkeypatch.setattr("scripts.page_export.time.sleep", sleeps.append)
    assert _stable_frame(iter(images).__next__) is images[-1]
    assert 0 < sum(sleeps) <= 1.5


def test_lower_left_leak_still_blocks(tmp_path):
    paths = []
    for i in range(3):
        image = frame(255 if not i else 0)
        if i:
            ImageDraw.Draw(image).rectangle((200,30,240,60), fill="red")
        paths.append(tmp_path / f"{i}.png")
        image.save(paths[-1])
    with pytest.raises(ValueError, match="EARLY_REVEAL"):
        check_steps(paths, [{"a": (.6,.1,.8,.4)}, {"b": (0,.8,.15,1)}])


@pytest.mark.parametrize("values", [(100, 150, 255, 255), (100, 100, 255, 255)])
def test_toolbar_inside_letterboxed_slide_can_pause_before_fading(monkeypatch, values):
    # 2560x1600 WPS window, 80px bars. Entire toolbar is above window H-90.
    images = []
    for value in values:
        im = Image.new("RGB", (2560, 1600), "black")
        draw = ImageDraw.Draw(im)
        draw.rectangle((0, 80, 2559, 1519), fill="white")
        draw.rectangle((0, 1417, 388, 1489), fill=(value,)*3)
        images.append(im)
    sleeps = []
    monkeypatch.setattr("scripts.page_export.time.sleep", sleeps.append)
    assert _stable_frame(iter(images).__next__) is images[-1]
    assert sum(sleeps) <= 1.5


def test_initially_stationary_toolbar_stays_on_watch_until_last_probe(monkeypatch):
    sleeps = []
    monkeypatch.setattr("scripts.page_export.time.sleep", sleeps.append)
    images = [frame(v) for v in (130, 130, 130, 255)]
    assert _stable_frame(iter(images).__next__) is images[-1]
    assert sum(sleeps) <= 1.5


def test_previous_frame_only_shortens_wait_and_never_replaces_new_content(monkeypatch):
    sleeps = []
    monkeypatch.setattr("scripts.page_export.time.sleep", sleeps.append)
    previous = frame(255)
    clean = [frame(255), frame(255)]
    assert _stable_frame(iter(clean).__next__, previous) is clean[-1]
    images = [frame(0) for _ in range(4)]
    assert _stable_frame(iter(images).__next__, previous) is images[-1]
    assert images[-1].getpixel((5, 155)) == (0, 0, 0)


def test_capture_budget_includes_each_frame_unless_explicit(tmp_path, monkeypatch, capsys):
    from contextlib import nullcontext
    from pptx import Presentation
    from scripts import render_qa

    path = tmp_path / "long.pptx"
    package = Presentation()
    for _ in range(50):
        package.slides.add_slide(package.slide_layouts[6])
    package.save(path)
    monkeypatch.setattr(render_qa, "exclusive", lambda *a, **kw: nullcontext())
    monkeypatch.setattr("scripts.fulfillment.targets", lambda *a: [[{}]] + [[] for _ in range(49)])
    seen = []
    def observe(engine, source, pages, width, height, timeout, **kwargs):
        seen.append((timeout, kwargs.get("steps")))
        raise TimeoutError("observed deadline")
    monkeypatch.setattr("scripts.page_export.render_com", observe)
    for flags in ([], ["--capture-steps", "--timeout", "120"],
                  ["--capture-steps", "--timeout", "5.5"], ["--capture-steps"]):
        assert render_qa.main([str(path), "--renderer", "wps", *flags]) == 1
        assert "observed deadline" in capsys.readouterr().err
    assert seen[0] == (120, None)
    assert [t for t, _ in seen[1:3]] == [120, 5.5]
    timeout, steps = seen[-1]
    assert len(steps) == 50 and sum(steps) == 1
    assert timeout >= 120 + 2.5 + 50*1.25 + 51*1.5
