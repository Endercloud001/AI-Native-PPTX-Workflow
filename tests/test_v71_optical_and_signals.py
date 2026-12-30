from pptx import Presentation
from pptx.util import Pt
from scripts.density import native_density, deck_homogeneity_warnings
from scripts.typeset import optical_center_y, _face


def test_optical():
    style = dict(family="Microsoft YaHei", weight=400, size_px=40)
    for text in ("报告指令", "01", "02"):
        _, t, _, b = _face(style).getbbox(text, anchor="ls")
        assert abs(optical_center_y(text, 50, 100, style)+(t+b)/2-100) <= 1.5
    assert optical_center_y("01", 50, 100, dict(style, family="Absent-Family")) == 114


def test_fragments_and_small_share():
    doc = Presentation()
    slide = doc.slides.add_slide(doc.slide_layouts[6])
    def add(text):
        box = slide.shapes.add_textbox(Pt(50),Pt(120),Pt(200),Pt(40))
        box.text = text
        box.text_frame.paragraphs[0].runs[0].font.size = Pt(16)
    add("竖排目录标题")
    assert not any("FRAGMENTED" in w for w in native_density(slide.element)["warnings"])
    for i in range(12):
        add(str(i))
    for scenario in ("live_talk", "read_only_doc"):
        warnings = " ".join(native_density(slide.element, scenario)["warnings"])
        assert "FRAGMENTED_TEXTBOX_WARNING" in warnings
        assert ("SMALL_BODY_SHARE_WARNING" in warnings) == (scenario == "live_talk")


def test_reuse(tmp_path):
    spec = dict(slides=[])
    for i in range(1,4):
        path = tmp_path / f"slide_{i:02}.svg"
        path.write_text("<svg><g>" + '<path d="M1 2L3 4"/>'*6 + "</g></svg>", "utf8")
        spec["slides"].append(dict(slide_number=i, output_svg=path.name, layout_pattern="grid"))
    assert {w["code"] for w in deck_homogeneity_warnings(spec,tmp_path)} == {
        "CONSECUTIVE_LAYOUT_WARNING", "DUPLICATE_VECTOR_GROUP_WARNING"}
    spec["slides"][1]["layout_pattern"] = "toc"
    path.write_text(path.read_text().replace("<g>", '<g data-template-ref="kit">'), "utf8")
    assert not deck_homogeneity_warnings(spec,tmp_path)
