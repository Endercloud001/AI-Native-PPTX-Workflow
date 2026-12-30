from PIL import Image, ImageDraw
import pytest
from test_v6_build import candidate, upstream
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls
from scripts.contrast import _paint, _background, _safe_ratio, auto_verify_contrast, verify_auto_page


def paint(kind, fill):
    props = parse_xml(f'<p:spPr {nsdecls("a","p")}><a:prstGeom prst="{kind}"/>{fill}</p:spPr>')
    return _paint(props, (0, 0, 120, 60))


def test_round_interior():
    layer = paint("roundRect", '<a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill>')
    assert _background((12, 12, 90, 45), [layer], None) == [255]*3
    assert _background((2, 2, 90, 45), [layer], None) is None


@pytest.mark.parametrize("a,b,ink,safe", [
    ("FFFFFF", "DDEEFF", 0, True), ("FFFFFF", "222222", 0, False),
    ("FFFFFF", "000000", 117, False), ("FF0000", "00FF00", 0, False)])
def test_gradient_envelope(a, b, ink, safe):
    stops = "".join(f'<a:gs pos="{i*100000}"><a:srgbClr val="{c}"/></a:gs>' for i,c in enumerate((a,b)))
    layer = paint("rect", f'<a:gradFill><a:gsLst>{stops}</a:gsLst><a:lin/></a:gradFill>')
    bg = _background((12, 12, 90, 45), [layer], None)
    assert (_safe_ratio([ink]*3, bg, 4.5) is not None) == safe


@pytest.mark.parametrize("gray,status", [(255,"auto_verified"), (100,"auto_failed"), (120,"manual_review")])
def test_drift_and_replay(tmp_path, gray, status):
    path = tmp_path / "host.png"
    im = Image.new("RGB", (60, 40), (gray,)*3)
    ImageDraw.Draw(im).rectangle((17, 10, 19, 24), fill="black")
    im.save(path)
    target = dict(issue_id="a", foreground=[0]*3, minimum=4.5, glyph_boxes=[[10,8,16,26]])
    result, = auto_verify_contrast(path, [target])
    assert result["status"] == status
    if status != "manual_review":
        page = dict(auto_contrast_checks=[result], contrast_review=[])
        if gray == 100:
            with pytest.raises(ValueError, match="FM-04"):
                verify_auto_page(path, page, [target])
        else:
            verify_auto_page(path, page, [target])
            result["measured_min_ratio"] = 100
            with pytest.raises(ValueError):
                verify_auto_page(path, page, [target])
    target["glyph_boxes"].append([35,8,45,26])
    assert auto_verify_contrast(path, [target])[0]["status"] != "auto_verified"


@pytest.mark.parametrize("gray", [255, 70])
def test_staged_host_png_and_registered_replay(candidate, monkeypatch, gray):
    from scripts.build_pptx import build_deck
    from scripts.render_qa import render_qa
    from scripts.render_evidence import check_render

    svg = candidate / "04_slides/slide_01.svg"
    svg.write_text(svg.read_text("utf8").replace("</svg>",
        '<rect x="80" y="310" width="220" height="145" fill="#FFFFFF" opacity="0.8"/>'
        '<text x="100" y="400" font-size="40" fill="#000000">X</text></svg>'), "utf8")
    pilot = build_deck(candidate, pilot=True)
    def export(source, pages, width, height, timeout):
        for n in (1, 2):
            im = Image.new("RGB", (width,height), (gray,)*3)
            ImageDraw.Draw(im).rectangle((110,380,115,396), fill="black")
            im.save(pages / f"slide_{n:02}.png")
    monkeypatch.setattr("scripts.page_export.render_libreoffice", export)
    report = render_qa(pilot["pptx_path"], renderer="libreoffice", width=1280, height=720)
    result, = report["pages"][0]["auto_contrast_checks"]
    assert result["text"] == "X"
    if gray == 70:
        with pytest.raises(ValueError, match="FM-04"):
            check_render(candidate, report)
    else:
        check_render(candidate, report)


def test_one_sided_panel_edge_is_not_glyph_evidence(tmp_path):
    path = tmp_path / "edge.png"
    im = Image.new("RGB", (80,60), "white")
    ImageDraw.Draw(im).rectangle((0,0,30,60), fill="black")
    im.save(path)
    target = dict(foreground=[0]*3, minimum=4.5, glyph_boxes=[[22,8,45,26]])
    assert auto_verify_contrast(path, [target])[0]["status"] == "manual_review"


@pytest.mark.parametrize("height", [1, 15])
def test_cross_cell_decoration_is_not_text(tmp_path, height):
    path = tmp_path / "line.png"
    im = Image.new("RGB", (80, 40), "white")
    ImageDraw.Draw(im).rectangle((0, 12, 79, 11 + height), fill="black")
    im.save(path)
    boxes = [[x, 8, x+15, 30] for x in (10, 25, 40, 55)]
    target = dict(foreground=[0]*3, minimum=4.5, glyph_boxes=boxes)
    assert auto_verify_contrast(path, [target])[0]["status"] == "manual_review"


def test_both_sides_of_ink_include_near_black_background(tmp_path):
    path = tmp_path / "near.png"
    im = Image.new("RGB", (60, 40), "white")
    draw = ImageDraw.Draw(im)
    draw.rectangle((0, 0, 24, 39), fill=(10,)*3)
    draw.rectangle((25, 8, 29, 30), fill="black")
    im.save(path)
    target = dict(issue_id="near", foreground=[0]*3, minimum=4.5, glyph_boxes=[[18,5,36,34]])
    result, = auto_verify_contrast(path, [target])
    assert result["status"] == "auto_failed"
    assert result["measured_min_ratio"] == pytest.approx(1.06, abs=.01)
    with pytest.raises(ValueError, match="FM-04"):
        verify_auto_page(path, dict(auto_contrast_checks=[result], contrast_review=[]), [target])


@pytest.mark.parametrize("panel", [True, False])
def test_unrelated_edges_cannot_fail_contrast(tmp_path, panel):
    path = tmp_path / "decor.png"
    im = Image.new("RGB", (80, 60), (100,)*3 if panel else "white")
    draw = ImageDraw.Draw(im)
    if panel:
        draw.rectangle((0, 0, 30, 59), fill="black")
        box = [22,8,45,26]
    else:
        draw.rectangle((20,8,25,28), fill="black")
        draw.rectangle((7,2,13,34), fill=(90,)*3)
        draw.rectangle((8,10,9,26), fill="black")
        box = [14,5,34,32]
    im.save(path)
    target = dict(foreground=[0]*3, minimum=4.5, glyph_boxes=[box])
    assert auto_verify_contrast(path, [target])[0]["status"] == ("manual_review" if panel else "auto_verified")


def test_nearest_colour_in_one_stroke_cannot_hide_a_weaker_stroke(tmp_path):
    path = tmp_path / "strokes.png"
    im = Image.new("RGB", (80, 40), "white")
    draw = ImageDraw.Draw(im)
    draw.rectangle((0, 0, 26, 39), fill=(90,)*3)
    draw.rectangle((18, 10, 21, 27), fill=(5,)*3)
    draw.rectangle((32, 10, 35, 27), fill="black")
    im.save(path)
    target = dict(foreground=[0]*3, minimum=4.5, glyph_boxes=[[14,6,40,32]])
    result, = auto_verify_contrast(path, [target])
    assert result["status"] == "auto_failed" and result["fg"][0] <= 21


@pytest.mark.parametrize("gray", [100, 255])
def test_isolated_noise_cannot_substitute_for_strokes(tmp_path, gray):
    path = tmp_path / "noise.png"
    im = Image.new("RGB", (80, 60), (gray,)*3)
    ImageDraw.Draw(im).point([(24, 10), (34, 15), (28, 20)], fill="black")
    im.save(path)
    target = dict(foreground=[0]*3, minimum=4.5, glyph_boxes=[[22,8,45,26]])
    assert auto_verify_contrast(path, [target])[0]["status"] == "manual_review"
