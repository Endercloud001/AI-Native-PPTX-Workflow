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
