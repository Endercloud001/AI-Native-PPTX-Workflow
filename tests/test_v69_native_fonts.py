"""Role-specific DrawingML proof independent of desktop font availability."""
import pytest
from test_v6_build import candidate, upstream
from pptx import Presentation
from pptx.oxml.ns import qn
from lxml import etree
from scripts import native_delivery as delivery


def test_wrong_body_or_title_not_saved_by_footer():
    doc = Presentation()
    slide = doc.slides.add_slide(doc.slide_layouts[6])
    runs = []
    for name, text, font in [("title", "主题", "Heading"), ("body", "正文", "Body"), ("footer", "题", "Body")]:
        box = slide.shapes.add_textbox(0, 0, 100, 100)
        box.text = text
        run = box.text_frame.paragraphs[0].runs[0]
        run.font.name = "Latin"
        etree.SubElement(run._r.find(qn("a:rPr")), qn("a:ea"), typeface=font)
        runs.append(dict(shape_id=box.shape_id, role=name, text=text, block_id=name, run_index=1, slide_number=12))
    row = dict(title_slot=dict(text="主题", block_id="title"), slots=[dict(text="正文", block_id="body")],
               typography=dict(title=dict(family="Heading"), body=dict(family="Body")))
    delivery.check_fonts(slide, 12, row, runs)
    for i in [0, 1]:
        ea = slide.shapes[i].element.find(".//" + qn("a:ea"))
        previous = ea.get("typeface")
        ea.set("typeface", ["Body", "Heading"][i])
        with pytest.raises(ValueError, match="slide 12.*font mismatch"):
            delivery.check_fonts(slide, 12, row, runs)
        ea.set("typeface", previous)


@pytest.mark.parametrize("token,script,lang,name", [
    ("+mj-ea", "ea", "zh-CN", "Hans"), ("+mn-ea", "ea", "ja-JP", "Jpan"),
    ("+mj-lt", "latin", "en-US", "latin"), ("+mn-lt", "latin", "en-US", "latin")])
def test_theme_and_paragraph_inheritance(token, script, lang, name):
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT

    doc = Presentation()
    slide = doc.slides.add_slide(doc.slide_layouts[6])
    shape = slide.shapes.add_textbox(0, 0, 100, 100)
    shape.text = "文本"
    paragraph = shape.text_frame.paragraphs[0]
    paragraph.font.name = "Latin"
    default = shape.element.find(".//" + qn("a:defRPr"))
    default.set("lang", lang)
    if script == "ea":
        etree.SubElement(default, qn("a:ea"), typeface=token)
    else:
        default.find(qn("a:latin")).set("typeface", token)
    group = "majorFont" if token.startswith("+mj") else "minorFont"
    part = slide.slide_layout.slide_master.part.part_related_by(RT.THEME)
    family = etree.fromstring(part.blob).find(".//" + qn("a:" + group))
    expected = family.find(qn("a:latin") if script == "latin" else f"{qn('a:font')}[@script='{name}']")
    _, nodes = next(delivery._run_properties(slide))
    assert delivery._resolve_font(slide, nodes, script)[0] == expected.get("typeface")


def test_audit_policy_removal_and_diagnostic_rejected(candidate):
    from scripts.build_pptx import build_deck
    from scripts.project_io import read, atomic
    from scripts.render_evidence import current_build
    from pathlib import Path

    result = build_deck(candidate, pilot=True)
    package = Path(result["pptx_path"])
    path = candidate / "06_output/review/builds" / (result["build_id"] + ".json")
    record = read(path)
    assert record.pop("native_audit") == "roles-v1"
    atomic(path, record)
    with pytest.raises(ValueError, match="inputs changed"):
        current_build(candidate, package)
    result = build_deck(candidate, pilot=True, motion=False)
    with pytest.raises(ValueError, match="diagnostic"):
        current_build(candidate, Path(result["pptx_path"]))



def test_mixed_run_script_split_and_unknown_theme():
    doc = Presentation()
    slide = doc.slides.add_slide(doc.slide_layouts[6])
    shape = slide.shapes.add_textbox(0, 0, 1000, 1000)
    paragraph = shape.text_frame.paragraphs[0]
    runs = []
    for i, (text, family) in enumerate([("AI", "Latin"), ("演示", "中文标题")], 1):
        run = paragraph.add_run()
        run.text = text
        run.font.name = "Latin"
        ea = etree.SubElement(run._r.find(qn("a:rPr")), qn("a:ea"), typeface=family)
        runs.append(dict(shape_id=shape.shape_id, role="title", text=text, block_id="title",
                         run_index=i, slide_number=3))
    row = dict(title_slot=dict(text="AI 演示", block_id="title"), slots=[],
               typography=dict(title=dict(family="中文标题")))
    checks = delivery.check_fonts(slide, 3, row, runs)
    assert [c["run_index"] for c in checks] == [2]
    ea.set("typeface", "+unknown")
    with pytest.raises(ValueError, match="slide 3.*run 2.*font unresolved"):
        delivery.check_fonts(slide, 3, row, runs)
