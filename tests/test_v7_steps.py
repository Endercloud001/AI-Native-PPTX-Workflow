"""Playback truth is drawn independently of native motion and target mapping."""
import json
import pytest
from PIL import Image, ImageDraw

from scripts import fulfillment, render_qa, build_pptx
from test_v6_release import candidate, upstream, fake_export, review
from v7_replay import replay


def test_future_region_blocks_even_when_current_target_changes(tmp_path):
    paths = []
    for i in range(3):
        frame = Image.new("RGB", (320, 180), "white")
        if i:
            ImageDraw.Draw(frame).rectangle((35, 30, 80, 70), fill="red")
        if i == 2:
            ImageDraw.Draw(frame).rectangle((200, 40, 250, 60), fill="blue")
        paths.append(tmp_path / f"{i}.png")
        frame.save(paths[-1])
    beats = [{"first": (.1, .1, .3, .5)}, {"later": (.6, .1, .9, .5)}]
    fulfillment.check_steps(paths, beats)
    with pytest.raises(ValueError, match="missing"):
        fulfillment.check_steps(paths[:-1], beats)
    with Image.open(paths[1]) as frame:
        ImageDraw.Draw(frame).rectangle((201, 42, 208, 50), fill="#F0F0F0")
        frame.save(paths[1])
    with pytest.raises(ValueError, match="EARLY_REVEAL.*later"):
        fulfillment.check_steps(paths, beats)


def test_archived_clicks(tmp_path):
    from scripts.project_io import file_digest
    from scripts.fulfillment import targets
    with replay(tmp_path) as rounds:
        totals = {}
        for label, deck in rounds.items():
            package = deck / "06_output/deck.pptx"
            plans = targets(package)
            totals[label] = sum(map(len, plans))
            if label == "T2":
                root = deck / "revision_01/fullshow"
                sha, log = json.loads((root / "log.json").read_bytes())
                assert sha == file_digest(package)
                assert len(log) == 56
                for n, beats in enumerate(plans, 1):
                    paths = []
                    for page, step, _, name, digest, *_ in log:
                        if page == n:
                            assert step == len(paths)
                            assert file_digest(root / name) == digest
                            paths.append(root / name)
                    try:
                        fulfillment.check_steps(paths, beats)
                    except ValueError as exc:
                        pytest.fail(f"page {n} {exc}")
        print(totals)
        assert totals in ({"CI": 0}, {"T1": 17, "T2": 38})



def test_independent_render_paths(candidate, monkeypatch):
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    package = build_pptx.build_deck(candidate, pilot=True)["pptx_path"]
    out = candidate / "05_qa"
    first = render_qa.render_qa(package, renderer="libreoffice", width=320, height=180)
    with (out / first["contact_sheet_path"]).open("rb") as held:
        second = render_qa.render_qa(package, renderer="libreoffice", width=320, height=180)
        assert held.read() == (out / first["contact_sheet_path"]).read_bytes()
    for report in (first, second):
        assert report["render_id"] in report["contact_sheet_path"]
        assert all(report["render_id"] in p["png_path"] for p in report["pages"])


@pytest.fixture
def animated(candidate):
    return build_animated(candidate)


def build_animated(candidate, after=None, last=None):
    from scripts.project_io import read, atomic
    spec = read(candidate / "03_spec.json")
    spec["slides"][0]["choreography"] = {
        "stage_0_visible": [],
        "beats": [{"beat": 1, "groups": ["left"]}, {"beat": 2, "groups": ["right"]}]}
    for beat, effect in zip(spec["slides"][0]["choreography"]["beats"], (after, last)):
        if effect:
            beat["after_effect"] = effect
    atomic(candidate / "03_spec.json", spec)
    svg = candidate / "04_slides" / spec["slides"][0]["output_svg"]
    svg.write_text(svg.read_text(encoding="utf8").replace("</svg>",
        '<g id="left"><rect x="100" y="400" width="200" height="100" fill="#FF0000"/></g>'
        '<g id="right"><rect x="800" y="400" width="200" height="100" fill="#0000FF"/></g></svg>'),
        encoding="utf8")
    build_pptx.build_deck(candidate, pilot=True)
    return candidate


def test_missing_frames_block_choreography(animated, monkeypatch):
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    with pytest.raises(ValueError, match="capture-steps"):
        render_qa.render_qa(animated / "06_output/pilot.pptx", renderer="libreoffice",
                            width=320, height=180)


@pytest.fixture
def simulated(monkeypatch):
    from test_v5_01_signoff import export_three

    def simulate(engine, source, pages, width, height, timeout, **kwargs):
        count = len(kwargs["steps"])
        (fake_export if count == 2 else export_three)(source, pages, width, height, timeout)
        (pages.parent / "times.json").write_text(json.dumps(list(range(1, count+3))))
        for i in range(count+2):
            image = Image.new("RGB", (320, 180), "white")
            if i in (1, 2):
                ImageDraw.Draw(image).rectangle((26,101,74,124), fill="red")
            if i == 2:
                ImageDraw.Draw(image).rectangle((201,101,249,124), fill="blue")
            image.save(pages.parent / f"frame_{i}.png")
    monkeypatch.setattr("scripts.page_export.render_com", simulate)
    # Offline adapter never opens COM. A desktop batch may already own the real lock.
    from contextlib import nullcontext
    original = render_qa.exclusive
    monkeypatch.setattr(render_qa, "exclusive", lambda path, **kw:
                        nullcontext() if path.name == "desktop.lock" else original(path, **kw))


def test_gate2_archives_and_rechecks_steps(animated, upstream, simulated):
    from types import SimpleNamespace
    from scripts import approvals, render_evidence
    from pathlib import Path

    package = animated / "06_output/pilot.pptx"
    report = render_qa.render_qa(package, renderer="wps", capture_steps=True, width=320, height=180)
    assert len(report["playback"]["frames"]) == 4
    review(animated, report, upstream)
    shown = approvals.present(animated, SimpleNamespace(action="show-2"), 2)
    assert Path(shown["allsteps"]).is_file()
    assert len(shown["steps"]) == 4
    frame = animated / "05_qa" / report["playback"]["frames"][1]["path"]
    frame.write_bytes(b"tampered")
    with pytest.raises(ValueError):
        render_evidence.check_render(animated, report)
    Path(shown["steps"][0]["path"]).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="Damaged"):
        approvals.gate2_record(animated, pending=shown["snapshot"])


def test_final_coverage_rejects_removed_or_rehashed_leak(animated, upstream, simulated):
    from scripts.project_io import file_digest
    from test_v6_build import approve
    from scripts.recover_delivery import inspect_delivery

    def render(source):
        return render_qa.render_qa(source, renderer="wps", capture_steps=True, width=320, height=180)

    review(animated, render(animated / "06_output/pilot.pptx"), upstream)
    approve(animated, upstream, 2, "second")
    build_pptx.build_deck(animated)
    report = review(animated, render(animated), upstream, finalize=True)
    assert inspect_delivery(animated)["next_step"] == "deliver"
    stripped = report.copy()
    stripped.pop("playback")
    with pytest.raises(ValueError, match="missing playback"):
        fulfillment.coverage(animated, stripped)
    frame = report["playback"]["frames"][1]
    path = animated / "05_qa" / frame["path"]
    with Image.open(path) as image:
        ImageDraw.Draw(image).rectangle((222, 110, 230, 120), fill="blue")
        image.save(path)
    with pytest.raises(ValueError, match="Changed playback file: .*slide_01/step_01.png"):
        fulfillment.coverage(animated, report)
    frame["sha256"] = file_digest(path)
    with pytest.raises(ValueError, match="EARLY_REVEAL"):
        fulfillment.coverage(animated, report)
    assert inspect_delivery(animated)["next_step"] != "deliver"


def test_capture_directory_without_registration(animated, simulated):
    root = animated.parent / "diagnostic"
    (root / "06_output").mkdir(parents=True)
    (root / "06_output/deck.pptx").write_bytes((animated / "06_output/pilot.pptx").read_bytes())
    report = render_qa.render_qa(root, capture_steps=True, width=320, height=180)
    assert report["purpose"] == "diagnostic" and len(report["playback"]["frames"]) == 4


@pytest.mark.parametrize("effect", ["hide-on-next-click", {"type": "dim", "color": "#808080"}, "hide"])
def test_native_after_effect_pixels(candidate, effect):
    from pptx import Presentation
    from scripts.motion_audit import native_motion
    package = build_animated(candidate, effect, "hide-on-next-click") / "06_output/pilot.pptx"
    root = Presentation(package).slides[0].element
    assert root.xpath(".//p:cTn[@afterEffect='1']/@masterRel") == [
        "sameClick" if effect == "hide" else "nextClick", "nextClick"]
    assert native_motion(root)["units"]["events"] == [[1, "left", "entr"], [2, "right", "entr"]]
    beats = fulfillment.targets(package)[0]
    assert len(beats) == 2

    def frame(n, left="white", right="white", stray=False):
        path = candidate / f"{n}.png"
        image = Image.new("RGB", (320, 180), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle((30, 105, 70, 120), fill=left)
        draw.rectangle((205, 105, 245, 120), fill=right)
        if stray:
            draw.point((160, 40), fill="black")
        image.save(path)
        return path

    start, first = frame(0), frame(1, "red")
    color = "gray" if isinstance(effect, dict) else "white"
    if effect == "hide":
        with pytest.raises(ValueError, match="unexpected"):
            fulfillment.check_steps([start, first, frame(2, color, "blue")], beats)
        return
    fulfillment.check_steps([start, first, frame(2, color, "blue")], beats)
    with pytest.raises(ValueError, match="missing change in right"):
        fulfillment.check_steps([start, first, frame(2, color)], beats)
    with pytest.raises(ValueError, match="unexpected"):
        fulfillment.check_steps([start, first, frame(2, color, "blue", True)], beats)
    with pytest.raises(ValueError, match="EARLY_REVEAL"):
        fulfillment.check_steps([start, frame(1, "red", "blue"), frame(2, color)], beats)


def test_publication_identifies_changed_frame(animated, simulated, monkeypatch):
    original = render_qa.make_contact_sheet

    def tamper(paths, output, *args, **kwargs):
        original(paths, output, *args, **kwargs)
        if output.name == "allsteps.png":
            paths[1].write_bytes(b"changed before publication")

    monkeypatch.setattr(render_qa, "make_contact_sheet", tamper)
    with pytest.raises(ValueError, match="Changed playback file: .*slide_01/step_01.png"):
        render_qa.render_qa(animated / "06_output/pilot.pptx", renderer="wps",
                            capture_steps=True, width=320, height=180)


def split_group(candidate, effect, edge=None):
    from scripts.project_io import read, atomic
    spec = read(candidate / "03_spec.json")
    slide = spec["slides"][0]
    slide["choreography"] = {"stage_0_visible": [], "beats": [
        {"beat": 1, "groups": ["split"], "after_effect": effect},
        {"beat": 2, "groups": ["blue"]},
        {"beat": 3, "groups": ["green"], "after_effect": "hide-on-next-click"}]}
    atomic(candidate / "03_spec.json", spec)
    svg = candidate / "04_slides" / slide["output_svg"]
    svg.write_text(svg.read_text("utf8").replace("</svg>", """
      <g id="split" fill="#FF0000">
        <rect x="128" y="144" width="128" height="144"/>
        <rect x="640" y="144" width="128" height="144"/>
      </g>
      <g id="blue"><rect x="896" y="144" width="128" height="144" fill="#0000FF"/></g>
      <g id="green"><rect x="384" y="144" width="128" height="144" fill="#008000"/></g>
    </svg>"""), "utf8")
    package = build_pptx.build_deck(candidate, pilot=True)["pptx_path"]
    beats = fulfillment.targets(package)[0]
    assert len(beats) == 3

    def frame(n, *, leak=False, missing=False, stray=False):
        path = candidate / f"click-{n}.png"
        image = Image.new("RGB", (320, 180), "white")
        draw = ImageDraw.Draw(image)
        if n == 1 or (n >= 2 and isinstance(effect, dict)):
            for x in (32, 160):
                draw.rectangle((x, 36, x+31, 71), fill="red" if n == 1 else "gray")
            if edge:
                draw.point(edge, fill="#ff8080" if n == 1 else "#c0c0c0")
        if n >= 2 and not missing:
            draw.rectangle((224, 36, 255, 71), fill="blue")
        if n == 3 or leak:
            draw.rectangle((96, 36, 111 if leak else 127, 71), fill="green")
        if stray:
            draw.point((80, 50), fill="black")
        image.save(path)
        return path

    return beats, frame


@pytest.mark.parametrize("effect", ["hide-on-next-click", {"type": "dim", "color": "#808080"}])
@pytest.mark.parametrize("edge", [(31, 50), (192, 50), (40, 35), (40, 72)])
def test_deferred_antialiasing_on_each_edge(candidate, effect, edge):
    beats, frame = split_group(candidate, effect, edge)
    fulfillment.check_steps([frame(n) for n in range(4)], beats)


@pytest.mark.parametrize("effect", ["hide-on-next-click", {"type": "dim", "color": "#808080"}])
def test_deferred_group_gap_does_not_cover_future_pixels(candidate, effect):
    beats, frame = split_group(candidate, effect)
    paths = [frame(n) for n in range(4)]
    fulfillment.check_steps(paths, beats)
    with pytest.raises(ValueError, match="missing change in blue"):
        frame(2, missing=True)
        fulfillment.check_steps(paths, beats)
    with pytest.raises(ValueError, match="step 2: EARLY_REVEAL green"):
        frame(2, leak=True)
        fulfillment.check_steps(paths, beats)
    with pytest.raises(ValueError, match="step 2: unexpected change"):
        frame(2, stray=True)
        fulfillment.check_steps(paths, beats)


def test_deferred_hide_can_overlap_the_incoming_shape(tmp_path):
    from scripts.playback import Beat
    first, second = Beat(), Beat()
    first["red"] = second.deferred["red"] = (.1, .2, .6, .4)
    second["blue"] = (.5, .2, .8, .4)
    paths = []
    for n in range(3):
        image = Image.new("RGB", (320, 180), "white")
        if n == 1:
            ImageDraw.Draw(image).rectangle((32, 36, 191, 71), fill="red")
        if n == 2:
            ImageDraw.Draw(image).rectangle((160, 36, 255, 71), fill="blue")
        paths.append(tmp_path / f"overlap-{n}.png")
        image.save(paths[-1])
    fulfillment.check_steps(paths, [first, second])


@pytest.mark.parametrize("point", [(192, 50), (40, 72)])
@pytest.mark.parametrize("step", [1, 2])
def test_touching_future_target_precedes_edge_tolerance(tmp_path, point, step):
    from scripts.playback import Beat
    first, second, third = Beat(), Beat(), Beat()
    first["red"] = second.deferred["red"] = (.1, .2, .6, .4)
    second["blue"] = (.7, .2, .8, .4)
    x, y = point
    third["green"] = (x/320, y/180, (x+8)/320, (y+8)/180)
    if step == 2:
        # A separate simultaneous target supplies prior ink at this fringe pixel.
        first["label"] = third["green"]
    paths = []
    for n in range(4):
        image = Image.new("RGB", (320, 180), "white")
        draw = ImageDraw.Draw(image)
        if n == 1:
            draw.rectangle((32, 36, 63, 71), fill="red")
            draw.point(point, fill="black" if step == 2 else "green")
        if n >= 2:
            draw.rectangle((224, 36, 255, 71), fill="blue")
            draw.point(point, fill="green")
        if n == 3:
            draw.rectangle((x, y, x+7, y+7), fill="green")
        paths.append(tmp_path / f"touch-{n}.png")
        image.save(paths[-1])
    with pytest.raises(ValueError, match=f"step {step}: EARLY_REVEAL green"):
        fulfillment.check_steps(paths, [first, second, third])


def test_deferred_fringe_clips_at_canvas_edges(tmp_path):
    from scripts.playback import Beat
    first, second = Beat(), Beat()
    first["corners"] = second.deferred["corners"] = (0, 0, 1, 1)
    second["blue"] = (.4, .4, .6, .6)
    paths = []
    for n in range(3):
        image = Image.new("RGB", (320, 180), "white")
        draw = ImageDraw.Draw(image)
        if n == 1:
            draw.point([(0, 0), (319, 0), (0, 179), (319, 179)], fill="red")
        if n == 2:
            draw.point((160, 90), fill="blue")
        paths.append(tmp_path / f"canvas-{n}.png")
        image.save(paths[-1])
    fulfillment.check_steps(paths, [first, second])
    draw.point((0, 1), fill="black")
    image.save(paths[-1])
    with pytest.raises(ValueError, match="unexpected change"):
        fulfillment.check_steps(paths, [first, second])
