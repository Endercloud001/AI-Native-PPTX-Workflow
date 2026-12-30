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


def test_redirected_slides_are_never_read_for_advice(tmp_path):
    import os
    from scripts.layout_diversity import layout_warnings
    folder, redirect = tmp_path / "scratch", tmp_path / "04_slides"
    folder.mkdir()
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(folder), str(redirect))
    else:
        redirect.symlink_to(folder, target_is_directory=True)
    pages = []
    for i in (1,2):
        path = folder / f"slide_{i:02}.svg"
        path.write_text('<svg viewBox="0 0 1280 720"><g>' + '<path d="M1 2L3 4"/>'*6 +
                        '<line x1="640" x2="640" y2="600"/><line x2="920" y1="390" y2="390"/></g></svg>', "utf8")
        pages.append(dict(slide_number=i, output_svg=path.name, layout_pattern="grid"))
    assert deck_homogeneity_warnings(dict(slides=pages), folder)
    assert not deck_homogeneity_warnings(dict(slides=pages), redirect)
    assert not list(layout_warnings(tmp_path / "03_spec.json", pages, {}))


def test_layout_streak_uses_visible_grid_independently_of_block_kind(tmp_path):
    pages = [dict(slide_number=n, output_svg=f"slide_{n:02}.svg", layout_pattern="compare",
                  layout_decision=dict(mode="manual", layout_id="compare"),
                  blocks=[dict(kind="quote"),dict(kind="text_card")]) for n in (1,2,3)]

    def draw(n, vertical):
        x, y = (100,360) if vertical else (700,120)
        (tmp_path / pages[n-1]["output_svg"]).write_text(
            '<svg viewBox="0 0 1280 720"><rect data-block-id="a" x="100" y="120" width="400" height="160"/>'
            f'<g transform="translate({x} {y})"><rect data-block-id="b" width="400" height="160"/></g></svg>',
            "utf8")

    for n in (1,2,3):
        draw(n,n==2)
    spec = dict(slides=pages)
    assert not deck_homogeneity_warnings(spec,tmp_path)
    draw(2,False)
    pages[1]["blocks"][0]["kind"] = "text_card"
    warning, = deck_homogeneity_warnings(spec,tmp_path)
    assert warning["code"] == "CONSECUTIVE_LAYOUT_WARNING" and warning["pages"] == [1,2,3]
