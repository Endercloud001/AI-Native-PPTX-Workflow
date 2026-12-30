from PIL import Image, ImageDraw
import pytest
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
