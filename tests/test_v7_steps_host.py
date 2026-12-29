"""Real slideshow only. render_qa owns desktop.lock throughout both exports."""
import json
import os
import subprocess
import sys

import pytest
from PIL import Image

from test_v7_steps import animated, candidate, upstream
from scripts.project_io import file_digest


@pytest.mark.skipif(os.environ.get("V6_TEST_HOST") != "1", reason="requires WPS desktop")
def test_wps_capture_twice(animated):
    package = animated.parent / "sample.pptx"
    package.write_bytes((animated / "06_output/pilot.pptx").read_bytes())
    out = package.parent / "05_qa"

    def capture():
        result = subprocess.run([sys.executable, "-B", "scripts/render_qa.py", str(package),
                                 "--capture-steps", "--renderer", "wps", "--json"],
                                capture_output=True, encoding="utf8")
        assert result.returncode == 0, (result.stderr, result.stdout)
        report = json.loads(result.stdout)
        assert report["pptx_sha256"] == file_digest(package)
        (package.parent / (report["render_id"] + ".json")).write_text(result.stdout, encoding="utf8")
        frames = report["playback"]["frames"]
        assert [(f["slide_number"], f["step"]) for f in frames] == [(1,0),(1,1),(1,2),(2,0)]
        assert all(file_digest(out / row["path"]) == row["sha256"] for row in frames)
        assert all(a["monotonic_ns"] < b["monotonic_ns"] for a, b in zip(frames, frames[1:]))
        assert file_digest(out / report["playback"]["path"]) == report["playback"]["sha256"]
        colors = []
        for row in frames[:3]:
            with Image.open(out / row["path"]) as image:
                colors.append([image.getpixel((int(image.width*x/1280), round(image.height/2 + image.width*90/1280)))
                               for x in (200, 900)])
        white = (255,255,255)
        assert colors == [[white,white],[(255,0,0),white],[(255,0,0),(0,0,255)]]
        print(out / report["playback"]["path"], report["pptx_sha256"], colors)
        return report

    first = capture()
    with (out / first["pages"][0]["png_path"]).open("rb"), (out / first["playback"]["path"]).open("rb"):
        second = capture()
    assert first["render_id"] != second["render_id"]
    assert first["playback"]["path"] != second["playback"]["path"]


@pytest.mark.skipif(os.environ.get("V6_TEST_HOST") != "1", reason="requires WPS desktop")
@pytest.mark.parametrize("effect", ["hide-on-next-click", {"type": "dim", "color": "#808080"}])
def test_wps_after_effect(candidate, effect):
    from test_v7_steps import build_animated
    from scripts.render_qa import render_qa
    deck = build_animated(candidate, effect)
    report = render_qa(deck / "06_output/pilot.pptx", renderer="wps", capture_steps=True)
    colors = []
    for row in report["playback"]["frames"][:3]:
        with Image.open(deck / "05_qa" / row["path"]) as frame:
            colors.append([frame.getpixel((round(frame.width*x/1280),
                                           round(frame.height/2 + frame.width*90/1280)))
                           for x in (200, 900)])
    print(effect, report["render_id"], colors)
    white = (255, 255, 255)
    after = white if effect == "hide-on-next-click" else (128, 128, 128)
    assert colors == [[white, white], [(255, 0, 0), white], [after, (0, 0, 255)]]
