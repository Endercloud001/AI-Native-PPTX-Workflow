"""#69. Offline four-zone SVG and its editable, independently inspected native objects."""
from pathlib import Path
import json

from lxml import etree as ET
import pytest
from pptx import Presentation

from scripts import approvals as a, build_pptx, layout_decision, validate
from scripts.template_preselect import calibrate
from test_v6_template_measure import make_toc, fit, select, handoff, TITLES, HEADING
from test_v6_events import upstream, outline, spec
from test_validate import write


def prepare_original(deck, outline, spec):
    root = deck / "01_sources/templates"
    folder = root / "试点"
    original = folder / "layouts/layout_15.svg"
    image = '<image id="mark" href="../assets/logo.png" x="1192" y="645" width="24" height="24"/>'
    geometry = a.read(deck / "01_sources/toc.json")["layout"]
    samples = []
    for i, (slot, number) in enumerate(zip(geometry["slots"], "ⅠⅡⅢⅣ"), 1):
        x, y = slot["rect"][0] + 9.6, slot["baseline"]
        samples.append(f'<text x="{x}" y="{y-68}" font-size="30" fill="#19617D">{number}</text>'
                       f'<text x="{x}" y="{y}" font-size="44">内容介绍{i}</text>')
    original.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                        '<rect width="1280" height="720" fill="#FFFFFF"/>'
                        '<line x1="-80" y1="360" x2="1400" y2="360" stroke="#19617D" stroke-width="2"/>'
                        '<line x1="640" y1="-90" x2="640" y2="830" stroke="#19617D" stroke-width="2"/>'
                        '<text x="56" y="62" font-size="32">原版目录示例</text>'
                        + "".join(samples) + image + "</svg>", encoding="utf-8")
    elements = folder / "elements"
    elements.mkdir()
    (elements / "decor_15_01.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">' + image + '</svg>',
        encoding="utf-8")
    calibration = calibrate(root, "试点", geometry)
    write(deck / "01_sources/toc.json", calibration)
    outline["visual_strategy"]["template_duties"][0]["source"] = calibration["source"]
    spec["theme"]["palette"].update(bg_primary="#FFFFFF", text_primary="#132D46", accent_primary="#19617D")
    spec["pilot_slides"] = [1, 2]
    spec["slides"][1]["template_elements"] = [{"duty_id": "toc", "element_ref": "elements/decor_15_01.svg"}]
    for n, page in enumerate(spec["slides"], 1):
        page["speaker_notes"] = f"第 {n} 页。请读出本页标题，结合课堂上的示例说明要点，再请大家核对关键词。"


def make_skeleton_toc(deck, outline, spec, upstream, capsys, *, prepare=None):
    def setup(deck, outline, spec):
        prepare_original(deck, outline, spec)
        if prepare:
            prepare(deck, outline, spec)
    make_toc(deck, outline, spec, upstream, capsys, prepare=setup)
    fit(deck, capsys)
    select(deck, capsys)
    return deck


def plain_page(deck, number):
    page = a.read(deck / "03_spec.json")["slides"][number - 1]
    path = deck / "04_slides" / page["output_svg"]
    path.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                    '<rect width="1280" height="720" fill="#FFFFFF"/>'
                    f'<text id="title" x="90" y="132" font-size="48" font-family="Microsoft YaHei" '
                    f'data-text-role="title" fill="#132D46">{page["action_title"]}</text></svg>',
                    encoding="utf-8")


@pytest.fixture
def selected_toc(tmp_path, outline, spec, upstream, capsys):
    return make_skeleton_toc(tmp_path, outline, spec, upstream, capsys)


def test_imported_crop_names_the_native_picture_not_the_inner_image(selected_toc):
    from scripts.template_skeleton import generate
    deck = selected_toc
    element = deck / "01_sources/templates/试点/elements/decor_15_01.svg"
    element.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
        '<svg x="1192" y="645" width="24" height="24" viewBox="0 0 0.8 1" overflow="hidden" '
        'preserveAspectRatio="none"><image href="../assets/logo.png" x="0" y="0" width="1" '
        'height="1" preserveAspectRatio="none"/></svg></svg>', encoding="utf8")
    svg = deck / generate(deck, 2)["svg"]
    plain_page(deck, 1)
    package = build_pptx.build_deck(deck, pilot=True)["pptx_path"]
    assert "toc-image-1-1" in {s.name for s in Presentation(package).slides[1].shapes}
    tree = ET.parse(str(svg))
    image = tree.find(".//{*}image")
    assert image.get("id") is None
    image.set("id", "misplaced")
    tree.write(str(svg), encoding="utf-8")
    assert "CROP_IMAGE_ID" in {e.code for e in validate.validate_svg(svg)}


def test_offline_packet_and_native_pilot(selected_toc, capsys):
    from scripts.template_skeleton import generate, audit_native_toc, check_svg
    from scripts import template_skeleton
    from scripts.template_contribution import audit_contributions

    deck = selected_toc
    result = generate(deck, 2)
    svg = deck / result["svg"]
    assert not validate.validate_svg(svg, spec=deck / "03_spec.json")
    assert not check_svg(deck, 2)
    assert "内容介绍" not in svg.read_text("utf-8")
    assert result["source"]["template_id"] == "试点"
    assert result["intersection"] == [640, 360]
    assert len(result["reserved"]) == 2 and len(result["slots"]) == 4
    original = deck / result["reference"]
    assert "内容介绍" in original.read_text("utf-8")
    assert "data:image/png;base64," in original.read_text("utf-8")
    assert "../assets" not in svg.read_text("utf-8")
    assert handoff(deck, capsys)["skeleton"]["svg"] == result["svg"]
    plain_page(deck, 1)
    built = build_pptx.build_deck(deck, pilot=True)
    package = Path(built["pptx_path"])
    assert built["slides_built"] == [1, 2]
    assert not audit_contributions(deck, package=package, numbers=[1, 2])["errors"]
    verified = audit_native_toc(package, 2, HEADING, TITLES)
    assert len(verified["text"]) == 9 and len(verified["lines"]) == 2
    capsys.readouterr()
    assert template_skeleton.main([str(deck), "--slide", "2", "--check", "--package", str(package),
                                   "--position", "2", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["native"] == verified
    prs = Presentation(str(package))
    target = next(shape for shape in prs.slides[1].shapes if shape.name == "chapter-2")
    target.text_frame.paragraphs[0].runs[0].text = "能量的转移"
    edited = deck / "06_output/after-edit.pptx"
    prs.save(edited)
    changed = list(TITLES)
    changed[1] = "能量的转移"
    after = audit_native_toc(edited, 2, HEADING, changed)
    assert after["lines"] == verified["lines"]
    assert after["text"] == {**verified["text"], "chapter-2": "能量的转移"}
    assert after["geometry"] == verified["geometry"]
    with pytest.raises(ValueError):
        audit_native_toc(edited, 2, HEADING, TITLES)
    separator = next(shape for shape in prs.slides[1].shapes if shape.width <= 1)
    separator.left += 9525
    prs.save(edited)
    with pytest.raises(ValueError, match="toc-vertical"):
        audit_native_toc(edited, 2, HEADING, changed)


@pytest.mark.parametrize("fault", ["merged", "missing_title", "sample", "hidden", "off_canvas", "asset",
                                   "cover", "wrong_slot", "missing_separator", "moved_separator"])
def test_damaged_outline_skeleton_is_rejected(selected_toc, fault):
    from scripts.template_skeleton import generate, check_svg

    deck = selected_toc
    path = deck / generate(deck, 2)["svg"]
    tree = ET.parse(str(path))
    node = tree.xpath("//*[@id='chapter-1']")[0]
    if fault == "merged":
        node.text = "Ⅰ" + node.text
    elif fault == "missing_title":
        title = tree.xpath("//*[@id='toc-title']")[0]
        title.getparent().remove(title)
    elif fault == "sample":
        ET.SubElement(tree.getroot(), "{http://www.w3.org/2000/svg}text", x="120", y="220").text = "内容介绍1"
    elif fault == "hidden":
        node.set("opacity", "0")
    elif fault == "off_canvas":
        node.set("x", "1310")
    elif fault == "asset":
        image = tree.xpath("//*[local-name()='image']")[0]
        image.set("href", "assets/missing.png")
    elif fault == "cover":
        ET.SubElement(tree.getroot(), "{http://www.w3.org/2000/svg}rect", width="1280", height="720", fill="#FFF")
    elif fault == "wrong_slot":
        node.set("data-slot-id", "s2")
    else:
        line = tree.xpath("//*[local-name()='line']")[0]
        if fault == "missing_separator":
            line.getparent().remove(line)
        else:
            line.set("x2", "800")
    tree.write(str(path), encoding="utf-8")
    assert check_svg(deck, 2)


def test_manual_adaptation_keeps_the_original_and_review_condition(tmp_path, outline, spec, upstream, capsys):
    from test_v6_template_measure import run

    def adapt(deck, outline, spec):
        prepare_original(deck, outline, spec)
        strategy = outline["visual_strategy"]
        strategy["template_mode"] = "template_fusion"
        duty = strategy["template_duties"][0]
        duty.update(reuse="adapted", reason="按原页四区在画布内重建越界线条")
        del duty["calibration"]
    deck = make_toc(tmp_path, outline, spec, upstream, capsys, prepare=adapt)
    run(layout_decision, [deck, "--slide", 2, "--manual", "15", "--reason", "改编保留十字"], capsys)
    packet = handoff(deck, capsys)
    assert packet["adaptation"]["source"]["template_layout_ref"] == "layouts/layout_15.svg"
    assert packet["adaptation"]["reason"] == "按原页四区在画布内重建越界线条"
    assert packet["adaptation"]["compare_render"] is True
    assert "measurement" not in packet


def test_real_build_rejects_a_displaced_separator(selected_toc):
    from scripts.template_skeleton import generate
    deck = selected_toc
    svg = deck / generate(deck, 2)["svg"]
    plain_page(deck, 1)
    tree = ET.parse(str(svg))
    line = tree.xpath("//*[@id='toc-vertical']")[0]
    line.set("x1", "648")
    line.set("x2", "648")
    tree.write(str(svg), encoding="utf-8")
    with pytest.raises(build_pptx.BuildError, match="toc-vertical"):
        build_pptx.build_deck(deck, pilot=True)


def test_strip_directory_across_handoff_build_and_readback(tmp_path, outline, spec, upstream, capsys):
    from scripts.template_skeleton import generate, check_svg
    from scripts.native_delivery import inspect_package

    def strip(deck, outline, spec):
        root = deck / "01_sources/templates"
        path = root / "试点/layouts/layout_15.svg"
        geometry = a.read(deck / "01_sources/toc.json")["layout"]
        spec["slides"][1].pop("template_elements")
        geometry.update(reserved=[], skeleton_kind="list_strip")
        labels = []
        for i, slot in enumerate(geometry["slots"]):
            y = 110 + 128 * i
            slot.update(rect=[70, y, 930, 72], baseline=y + 54)
            labels.append(f'<text x="80" y="{y+54}" font-size="44">目录{i}</text>')
        path.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">' +
                        "".join(labels) + "</svg>", encoding="utf8")
        calibration = calibrate(root, "试点", geometry)
        write(deck / "01_sources/toc.json", calibration)
        outline["visual_strategy"]["template_duties"][0].update(
            source=calibration["source"], required_features=["纵向条目"])
    deck = make_skeleton_toc(tmp_path, outline, spec, upstream, capsys, prepare=strip)
    result = generate(deck, 2)
    assert result["skeleton_kind"] == "list_strip"
    assert handoff(deck, capsys)["skeleton"]["skeleton_kind"] == "list_strip"
    assert not check_svg(deck, 2)
    plain_page(deck, 1)
    package = Path(build_pptx.build_deck(deck, pilot=True)["pptx_path"])
    assert inspect_package(deck, package, [1, 2])["pages"][1]["toc"]["kind"] == "list_strip"
    doc = Presentation(package)
    next(s for s in doc.slides[1].shapes if s.name == "chapter-2").top += 128 * 9525
    doc.save(package)
    with pytest.raises(ValueError, match="slot"):
        inspect_package(deck, package, [1, 2])
    tree = ET.parse(str(deck / result["svg"]))
    tree.xpath("//*[@id='chapter-2']")[0].set("y", "540")
    tree.write(str(deck / result["svg"]), encoding="utf8")
    assert check_svg(deck, 2)
