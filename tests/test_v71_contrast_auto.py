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
