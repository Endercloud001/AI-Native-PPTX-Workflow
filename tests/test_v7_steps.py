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
    from scripts.project_io import read, atomic
    spec = read(candidate / "03_spec.json")
    spec["slides"][0]["choreography"] = {
        "stage_0_visible": [],
        "beats": [{"beat": 1, "groups": ["left"]}, {"beat": 2, "groups": ["right"]}]}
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
