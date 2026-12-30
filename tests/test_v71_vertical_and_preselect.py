from pathlib import Path
from pptx import Presentation
from pptx.oxml.ns import qn
from test_v6_skeleton import a, build_pptx, make_skeleton_toc, plain_page, outline, spec, upstream, calibrate
from scripts.template_skeleton import generate
from scripts.template_preselect import preselect

TITLE = "如何学习一个全新的概念呢"


def test_vertical_build(tmp_path, outline, spec, upstream, capsys):
    def prepare(deck, outline, spec):
        root = deck / "01_sources/templates"
        path = deck / "01_sources/toc.json"
        geo = a.read(path)["layout"]
        def probe():
            cal = a.read(path)
            req = dict(sources=[cal["source"]], canvas=cal["canvas"], estimated_blocks=4,
                       reading_task=geo["reading_task"], relation=geo["relation"], action_title=TITLE)
            return preselect(root, req, [path])["directory_compatibility"][0]
        assert probe()["kind"] == "cross_quadrant"
        spec["slides"][1].pop("template_elements")
        geo.update(reserved=[], skeleton_kind="list_strip")
        for i, slot in enumerate(geo["slots"]):
            slot.update(rect=[500, 100+130*i, 640, 80], baseline=155+130*i)
        (root / "试点/layouts/layout_15.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"><rect width="1280" height="720" fill="#FFFFFF"/></svg>', "utf8")
        a.atomic(path, calibrate(root, "试点", geo))
        assert probe()["kind"] == "list_strip"
        geo.update(skeleton_kind="vertical_columns")
        geo["title_slot"].update(rect=[140,230,130,260], padding=[4]*4, baseline=270)
        cal = calibrate(root, "试点", geo)
        a.atomic(path, cal)
        info = probe()
        assert info["kind"] == "vertical_columns" and info["title_capacity"] >= 12
        outline["visual_strategy"]["template_duties"][0].update(source=cal["source"], required_features=["竖排标题"])
        for data in (outline, spec):
            data["slides"][1]["action_title"] = TITLE
    deck = make_skeleton_toc(tmp_path, outline, spec, upstream, capsys, prepare=prepare)
    receipt = generate(deck, 2)
    assert (deck / receipt["svg"]).read_text("utf8").count('data-writing-mode="vertical-rl"') == 1
    plain_page(deck, 1)
    package = Path(build_pptx.build_deck(deck, pilot=True)["pptx_path"])
    title, = [s for s in Presentation(package).slides[1].shapes if s.name.startswith("toc-title")]
    assert title.text == TITLE
    assert title.element.find(".//"+qn("a:bodyPr")).get("vert") == "eaVert"


def test_override_respects_duties():
    from scripts.template_duties import _check_spec
    duty = dict(duty_id="chart", role="structure", target_slides=[1], required=True,
                reuse="adapted", reason="改为闭环", source=dict(layout_id="a", template_layout_ref="b"))
    o = dict(slides=[dict(slide_number=1, page_type="content", action_title=TITLE)],
             visual_strategy=dict(template_duties=[duty]))
    s = dict(slides=[dict(slide_number=1, action_title=TITLE, blocks=[], duty_refs=["chart"],
             template_layout_ref="b", layout_decision=dict(mode="manual", layout_id="a",
             semantic_override=dict(reason="循环修订", preserve_visual_genes=True)))])
    assert not list(_check_spec(None,o,s))
    from scripts.template_contribution import _override_style
    from lxml import etree
    root = etree.fromstring(b'<svg><text font-family="Arial" fill="#FFFFFF">Body</text></svg>')
    theme = dict(palette=dict(text_primary="#FFFFFF"), fonts=dict(body="Arial"))
    canvas = dict(width_px=1280, height_px=720)
    assert not list(_override_style(root, theme, canvas))
    root[0].set("fill", "#000000")
    root[0].set("font-family", "Consolas")
    assert len(list(_override_style(root, theme, canvas))) == 2
    duty["reuse"] = "exact"
    assert list(_check_spec(None,o,s))


def test_approved_body_override_validates_and_keeps_measurement(tmp_path, outline, spec, upstream, capsys):
    from scripts.validate import validate_spec
    from scripts.template_contribution import audit_contributions

    def prepare(deck, outline, spec):
        outline["slides"][1]["page_type"] = "content"
        outline["slides"][1]["speaker_notes_hint"] = "[NO_EXTERNAL_SOURCE]"
        strategy = outline["visual_strategy"]
        strategy["template_mode"] = "template_fusion"
        strategy["template_duties"][0].update(reuse="adapted", reason="四章构成循环",
                                               required_features=["四个节点"])
        spec["slides"][1].pop("template_elements")

    deck = make_skeleton_toc(tmp_path, outline, spec, upstream, capsys, prepare=prepare)
    path = deck / "03_spec.json"
    data = a.read(path)
    page = data["slides"][1]
    page["layout_decision"]["semantic_override"] = dict(reason="循环修订", preserve_visual_genes=True)
    a.atomic(path, data)
    assert not validate_spec(path, outline=deck / "02_outline.json", check_templates=True)
    svg = deck / "04_slides" / page["output_svg"]
    labels = "".join(f'<text x="{200+100*i}" y="200" data-block-id="b{i}">{p}</text>'
                     for i,p in enumerate(outline["slides"][1]["key_points"], 1))
    markup = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" '
              'data-duty-id="toc" data-template-layout="试点/layouts/layout_15.svg" '
              'font-family="Microsoft YaHei" fill="#132D46">'
              '<path d="M250 250 Q450 400 650 250 Z" fill="#19617D"/>' + labels + '</svg>')
    svg.write_text(markup, "utf8")
    assert not audit_contributions(deck, numbers=[2])["errors"]
    svg.write_text(markup.replace("#132D46", "#000123"), "utf8")
    assert audit_contributions(deck, numbers=[2])["errors"]
    data["theme"]["fonts"]["heading"] = "Arial"
    a.atomic(path, data)
    assert validate_spec(path, outline=deck / "02_outline.json", check_templates=True)
