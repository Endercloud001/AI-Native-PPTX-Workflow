"""#73. Isolated three-source fixture for real pilot and final builds."""
from copy import deepcopy
import os
from pathlib import Path
from zipfile import ZipFile

from PIL import Image, ImageDraw
from pptx import Presentation
import pytest

from scripts import approvals as a, build_pptx, layout_decision, layout_fit, validate
from scripts.template_preselect import calibrate
from test_validate import write
from test_v6_events import upstream, outline, spec
from test_v6_skeleton import prepare_original
from test_v6_template_measure import make_toc, run, TITLES

START = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
QUESTION = "哪组水草会产生更多气泡？"
CONDITIONS = ["两组水草等量", "水温和时长相同", "甲组接受光照", "乙组放在暗处"]
ANSWER = ["甲组气泡较多", "本次观察中，光照组气泡数更多"]
PANELS = [(55, 156, 341, 460), (425, 156, 800, 460)]


def slot(name, x, y, width, height=68):
    return dict(slot_id=name, rect=[x, y, width, height], padding=[0, 4, 0, 4],
                baseline=y+46, max_lines=1)


def source(deck, name, task, slots, panels, art, canvas):
    root = deck / "01_sources/templates"
    folder = root / name
    (folder / "layouts").mkdir(parents=True)
    (folder / "elements").mkdir()
    (folder / "assets").mkdir()
    write(folder / "brand.json", dict(template_name=name, canvas=canvas))
    ref = "layouts/layout_02.svg"
    # Both additional libraries intentionally have a page named layout_02.
    if task == "prediction":
        for i, (x, y, w, h) in enumerate(panels):
            pic = Image.new("RGB", (w, h), "#e4eaf0")
            ImageDraw.Draw(pic).text((w-180, h-34), "POWERPOINT SHOWCASE", fill="#172940")
            pic.save(folder / f"assets/panel-{i}.png")
            art += f'<image x="{x}" y="{y}" width="{w}" height="{h}" href="../assets/panel-{i}.png"/>'
        texture = Image.new("RGB", (144, 12), "#19617D")
        draw = ImageDraw.Draw(texture)
        for x in range(0, 144, 12):
            draw.line((x, 11, x+8, 0), fill="#a8cdd7", width=3)
        texture.save(folder / "assets/texture.png")
        band = '<image id="band" x="64" y="18" width="144" height="12" href="../assets/texture.png"/>'
        art += band
        write(folder / "elements/decor_02_08.svg", START + band + "</svg>")
    write(folder / ref, START + art + "</svg>")
    geometry = dict(layout_id="02", template_layout_ref=ref, reading_task=task, relation="independent",
                    main_visual=[0, 0, 1280, 720], reserved=[], title_slot=slot("title", 60, 42, 1155),
                    slots=slots)
    calibration = calibrate(root, name, geometry)
    filename = f"01_sources/{task}.json"
    write(deck / filename, calibration)
    return dict(role="structure", required=True, source=calibration["source"], calibration=filename)


def setup_story(deck, outline, spec):
    prepare_original(deck, outline, spec)
    strategy = outline["visual_strategy"]
    strategy["template_mode"] = "template_fusion"
    toc, = strategy["template_duties"]
    toc.update(target_slides=[1])
    nav_slots = [slot(f"chapter{i}", 64+292*i, 370, 260) for i in range(4)]
    old = '<text x="64" y="88" font-size="32">235 COMPLETED 旧章名</text>'
    for i, s in enumerate(nav_slots):
        x = s["rect"][0]
        old += (f'<rect x="{x}" y="328" width="260" height="12" fill="#19617D"/>'
                f'<text x="{x+4}" y="416" font-size="28">示例章节{i+1}</text>')
    nav = source(deck, "进度", "navigation", nav_slots, [], old, spec["canvas"])
    nav.update(duty_id="nav", reuse="original", target_slides=[2, 3, 4, 5],
               required_features=["四段横向导航", "当前章节与已完成章节分别可读"])
    experiment = source(deck, "对照", "prediction",
                        [slot(k, x, y, w) for k, x, y, w in [
                            ("same1", 75, 250, 300), ("same2", 75, 338, 300),
                            ("light", 459, 208, 345), ("dark", 858, 208, 340),
                            ("result", 459, 411, 730), ("conclusion", 459, 501, 730)]],
                        PANELS, '<text x="64" y="88" font-size="32">预测实验示例</text>', spec["canvas"])
    experiment.update(duty_id="experiment", reuse="adapted", target_slides=[6],
                      reason="舍弃两块自带样例文字的位图，沿用框架和纹理，重建原生面板。",
                      required_features=["左右栏顶端对齐，宽度为341和800", "先给条件，再点击揭示结果与结论"])
    strategy["template_duties"] = [toc, nav, experiment]
    outline.update(target_slide_count=6, language="zh-CN", topic="光合作用课堂模拟")
    spec.update(pilot_slides=[1, 2, 6], motion=dict(default_animation="none", default_transition="none",
                                                   animation_trigger="on-click"))
    page_one = deepcopy(outline["slides"][1])
    page_one.update(slide_number=1)
    toc_spec = deepcopy(spec["slides"][1])
    toc_spec.update(slide_number=1, output_svg="slide_01.svg", speaker_notes="按四区顺序读出四个章节。请学生先猜测光照会改变水草的什么表现。")
    outline["slides"] = [page_one]
    spec["slides"] = [toc_spec]
    for n in range(2, 7):
        last = n == 6
        key = "experiment" if last else "nav"
        title = QUESTION if last else f"第{n-1}章　{TITLES[n-2]}"
        shown = CONDITIONS if last else TITLES
        chapter = dict(slide_number=n, section=key, page_type="comparison" if last else "section_divider",
                       action_title=title, density="low", key_points=shown, source_refs=[])
        content = shown + ANSWER if last else shown
        page = dict(slide_number=n, action_title=title, output_svg=f"slide_{n:02}.svg",
                    layout_pattern="prediction" if last else "navigation", duty_refs=[key],
                    template_layout_ref="layouts/layout_02.svg",
                    blocks=[dict(block_id=f"b{i}", kind="text_card", content=dict(text=text))
                            for i, text in enumerate(content, 1)],
                    speaker_notes=f"现在进入第{n-1}章。请学生定位当前色条，复述已经完成的章节，再讨论本章的问题。")
        if last:
            chapter.update(must_show=CONDITIONS, prediction_answers=ANSWER,
                           speaker_notes_hint="[NO_EXTERNAL_SOURCE] 自制课堂模拟，两组观察数据不作实测引用。")
            page.update(template_elements=[dict(duty_id=key, element_ref="elements/decor_02_08.svg")],
                        group_animations={"result-reveal": dict(effect="entrance_appear", trigger="on-click")},
                        speaker_notes="这是自制课堂模拟。先请学生说出两组共同条件，停顿后点击一次，再比较气泡数量和结论。")
        outline["slides"].append(chapter)
        spec["slides"].append(page)
    write(deck / "01_sources/KEY_FACTS_ANCHOR.md", "# 自制光合作用模拟\n" + "\n".join(TITLES + CONDITIONS + ANSWER))


def make_story(deck, outline, spec, upstream, capsys):
    """Gate 1 test event, six real selections, then only original pages 1/2/6."""
    make_toc(deck, outline, spec, upstream, capsys, prepare=setup_story)
    return measure_story(deck, capsys)


def measure_story(deck, capsys):
    from scripts import template_skeleton, template_story
    directory = deck / "04_slides/measurements"
    directory.mkdir(parents=True, exist_ok=True)
    for n in range(1, 7):
        report = directory / f"fit-{n}.json"
        extra = []
        if n != 1:
            style = write(directory / "story-style.json", dict(title=dict(size_px=40, weight=700),
                                                               body=dict(size_px=28, weight=400)))
            extra = ["--style", style]
        measured = run(layout_fit, ["measure", deck, "--slide", n, "--output", report, *extra], capsys)
        assert measured["candidates"], measured.get("rejected")
        run(layout_decision, [deck, "--slide", n, "--select", "15" if n == 1 else "02",
                              "--report", report, "--reason", "保留原版阅读顺序，标题与正文分槽实测"], capsys)
    assert not validate.validate_spec(deck / "03_spec.json", check_templates=True)
    template_skeleton.generate(deck, 1)
    for n in (2, 6):
        template_story.generate(deck, n)
    return deck


def finish_story(deck):
    """Run only after the actual Gate 2 test event, never at initial selection."""
    from scripts import template_story
    for n in (3, 4, 5):
        template_story.generate(deck, n)
    return deck


@pytest.fixture
def story(tmp_path, outline, spec, upstream, capsys):
    return make_story(tmp_path, outline, spec, upstream, capsys)


def test_pilot_real_native_reveal_and_columns(story):
    from scripts import template_story as story_api
    from scripts.template_contribution import audit_contributions
    with pytest.raises(ValueError):
        finish_story(story)
    assert not (story / "04_slides/slide_03.svg").exists()
    built = build_pptx.build_deck(story, pilot=True)
    assert built["slides_built"] == [1, 2, 6]
    package = Path(built["pptx_path"])
    assert not audit_contributions(story, package=package, numbers=[1, 2, 6])["errors"]
    result = story_api.audit(story, package, [1, 2, 6])
    assert result["navigation"] == [{"slide_number": 2, "current": 1, "completed": 0}]
    assert result["prediction"]["widths"] == [341, 800]
    assert result["prediction"]["native_click"] is True
    assert result["prediction"]["host_timing"] == "unverified"
    assert result["prediction"]["original_textures"] == 1
    assert result["prediction"]["rebuilt_panels"] == 2
    for old in ("235", "COMPLETED", "旧章名", "POWERPOINT SHOWCASE"):
        assert old not in "".join(s.text for pg in Presentation(str(package)).slides
                                  for s in pg.shapes if s.has_text_frame)
    changed = package.with_name("early.pptx")
    with ZipFile(package) as src, ZipFile(changed, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "ppt/slides/slide3.xml":
                assert b'nodeType="clickEffect"' in data
                data = data.replace(b'nodeType="clickEffect"', b'nodeType="afterEffect"')
            dst.writestr(name, data)
    with pytest.raises(ValueError, match="click"):
        story_api.audit(story, changed, [1, 2, 6])
    old_panel_example(story)


def old_panel_example(deck):
    """Keep an explicitly unsignable before/after pair for the isolated WPS check."""
    from lxml import etree as et
    from scripts import render_qa
    from scripts.ppt_master_runtime import convert_svgs_to_native_pptx
    from scripts.template_skeleton import _original

    folder = deck / ".tmp/bitmap-comparison"
    folder.mkdir(parents=True, exist_ok=True)
    page = deck / "04_slides/slide_06.svg"
    old = _original(deck / "01_sources/templates/对照/layouts/layout_02.svg")
    bad = _original(page)
    panels = [i for i in old.iter("{*}image") if int(i.get("height")) >= 300]
    assert len(panels) == 2
    for n, node in enumerate(panels, 1):
        previous, = bad.xpath(f'//*[@id="panel-{n}"]')
        previous.getparent().replace(previous, node)
    invalid = folder / "before.svg"
    invalid.write_bytes(et.tostring(bad, encoding="utf-8"))
    package = convert_svgs_to_native_pptx([invalid, page], folder / "comparison.pptx", resource_root=deck)
    before, after = Presentation(str(package)).slides
    assert [sum(sh.shape_type == 13 for sh in slide.shapes) for slide in (before, after)] == [3, 1]
    if os.getenv("V6_TEST_HOST") == "1":
        rendered = render_qa.render_qa(package, out_dir=folder / "view", width=1280, height=720)
        assert len(rendered["pages"]) == 2


def test_wrong_progress_and_extra_bitmap_are_rejected(story):
    from scripts import template_story as s
    for page, old, new in [(2, "已完成 0 章", "已完成 1 章"),
                           (6, 'id="result-reveal"', 'id="result-hidden"'),
                           (6, 'width="341"', 'width="350"')]:
        path = story / f"04_slides/slide_{page:02}.svg"
        raw = path.read_text("utf8")
        assert old in raw
        write(path, raw.replace(old, new, 1))
        assert s.check_svg(story, page)
        write(path, raw)


def synthetic_reference(deck, sources, targets):
    """A synthetic image only for automated test events, never host evidence."""
    for original, target in zip(sources, targets, strict=True):
        image = Image.new("RGB", (320, 180), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle((15, 15, 304, 164), outline="#19617D", width=2)
        draw.text((25, 65), f"fixture {original.stem}", fill="#132D46")
        image.save(target)
    return ["fixture"] * len(sources)


def synthetic_comparison(deck, report, packet, event, send):
    import json
    from scripts import template_comparison as tc

    binding = tc.open_comparison(deck, report)
    rows = synthetic_rows(deck, report, binding)
    token = "compare" + report["render_id"]
    send(deck, "comparison", token, binding, json.dumps(dict(comparisons=rows)), actor="viewer")
    return tc.receive_comparison(deck, report, token)


def synthetic_rows(deck, report, binding):
    rows = []
    for pair in binding["pairs"]:
        n = pair["slide_number"]
        location, detail = {
            "toc": ("画布中心", "水平线与垂直线在正中交叉，章名分布在四个象限"),
            "nav": ("标题下方四段色条", f"第{n-1}段标出当前章，右侧显示已完成{n-2}章"),
            "experiment": ("左侧控制条件和右侧预测结果", "左窄右宽，两个面板顶部水平对齐，题目在面板上方"),
        }[pair["duty_id"]]
        rows.append(dict(duty_id=pair["duty_id"], slide_number=n, features=[
            dict(feature=f, result="pass", location=location, observation=detail)
            for f in pair["required_features"]]))
    # Isolated host-boundary input. Never treat this pair as actual playback evidence.
    if report["purpose"] == "final":
        from scripts.release_evidence import file_digest
        for row in rows:
            if row["duty_id"] != "experiment":
                continue
            rec = dict(host="WPS", slide_number=6, pptx_sha256=report["pptx_sha256"], click_ms=1500,
                       first_answer_visible=False, revealed_together=True, origin="synthetic")
            for state, ms, color in [("first",1200,"white"), ("revealed",1700,"navy")]:
                path = deck / f"fixture-{report['render_id']}-{state}.png"
                Image.new("RGB", (320,180), color).save(path)
                rec[state] = dict(ms=ms, path=path.name, sha256=file_digest(path))
            row["playback"] = rec
    return rows


def test_six_page_formal_build_after_bound_comparison(story, upstream, monkeypatch):
    from scripts import template_story, render_qa
    from test_v6_release import review, export_three, approve

    monkeypatch.setattr("scripts.page_export.render_libreoffice", export_three)
    monkeypatch.setattr("scripts.comparison_evidence.render_originals", synthetic_reference)
    pilot = build_pptx.build_deck(story, pilot=True)
    report = render_qa.render_qa(pilot["pptx_path"], renderer="libreoffice", width=320, height=180)
    review(story, report, upstream, compare=synthetic_comparison)
    approve(story, upstream, 2, "storyPilot")
    finish_story(story)
    final = build_pptx.build_deck(story)
    assert final["slides_built"] == [1, 2, 3, 4, 5, 6]
    audit = template_story.audit(story, final["pptx_path"])
    assert [(row["current"], row["completed"]) for row in audit["navigation"]] == [
        (1, 0), (2, 1), (3, 2), (4, 3)]
    spec = a.read(story / "03_spec.json")
    presentation = Presentation(str(final["pptx_path"]))
    for page, slide in zip(spec["slides"], presentation.slides, strict=True):
        assert page["speaker_notes"] == slide.notes_slide.notes_text_frame.text.strip()


def test_playback_requires_the_same_package_ordered_distinct_frames(tmp_path):
    from scripts.template_story import _playback, file_digest

    package = write(tmp_path / "sample.pptx", "synthetic digest only")
    record = dict(host="WPS", pptx_sha256=file_digest(package), slide_number=6, click_ms=1550)
    for name, ms, color in [("first", 1510, "red"), ("revealed", 1610, "blue")]:
        path = tmp_path / f"{name}.png"
        Image.new("RGB", (320, 180), color).save(path)
        record[name] = dict(path=path.name, ms=ms, sha256=file_digest(path))
    assert _playback(tmp_path, package, 6, record) == "reported_not_verified"
    single = {k: v for k, v in record.items() if k != "first"}
    assert _playback(tmp_path, package, 6, single) == "unverified"
    for fault in [dict(pptx_sha256="bad"), dict(slide_number=2), dict(click_ms=1122),
                  dict(revealed=dict(record["first"], ms=1610))]:
        with pytest.raises(ValueError):
            _playback(tmp_path, package, 6, dict(record, **fault))
    write(tmp_path / "first.png", "changed")
    with pytest.raises(ValueError):
        _playback(tmp_path, package, 6, record)
