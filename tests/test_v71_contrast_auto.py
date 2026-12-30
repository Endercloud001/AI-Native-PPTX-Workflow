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


@pytest.mark.parametrize("drift", [0, 4])
@pytest.mark.parametrize("family,chars", [
    ("arial.ttf", "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"),
    ("msyh.ttc", "主投门强果中国你好人测试川小八心几儿江用田一的大小高课堂提问实验限制"),
])
def test_white_paper_never_blocks_antialiased_glyphs(tmp_path, family, chars, drift):
    from PIL import ImageFont
    from scripts.contrast import classify_page
    for size in (18, 24, 32):
        font = ImageFont.truetype(family, size)
        image = Image.new("RGB", (64 * len(chars), 64), "white")
        draw = ImageDraw.Draw(image)
        targets = []
        for i, ch in enumerate(chars):
            x = i*64 + 12
            l, t, r, b = draw.textbbox((x, 8), ch, font=font)
            draw.text((x+drift, 8), ch, font=font, fill="black")
            targets.append(dict(issue_id=str(i), text=ch, minimum=3, foreground=[0]*3,
                                glyph_boxes=[[l,t-2,r,b+2]]))
        path = tmp_path / "paper.png"
        image.save(path)
        page = classify_page(path, targets)
        checks = page["auto_contrast_checks"]
        assert not [c["text"] for c in checks if c["status"] == "auto_failed"], size
        assert any(c["status"] == "auto_verified" for c in checks)
        if family == "arial.ttf" and size == 24:
            assert {"d", "e"} <= {c["text"] for c in checks}
        verify_auto_page(path, page, targets)


@pytest.mark.parametrize("gray,minimum", [(80,3), (90,4.5), (255,3)])
def test_drifted_outer_stroke_and_release_recheck(tmp_path, gray, minimum):
    from PIL import ImageFont
    from scripts.contrast import classify_page
    im = Image.new("RGB", (60,56), "white")
    draw = ImageDraw.Draw(im)
    draw.rectangle((37,0,59,55), fill=(gray,)*3)
    draw.text((18,38), "川", font=ImageFont.truetype("msyh.ttc",24), fill="black", anchor="ls")
    path = tmp_path / "drift.png"
    im.save(path)
    target = dict(issue_id="drift", text="川", foreground=[0]*3, minimum=minimum,
                  glyph_boxes=[[14,11,38,48]])
    page = classify_page(path, [target])
    if gray == 255:
        # A long antialiased hairline can be indistinguishable from
        # ink touching a dark stripe. Verify the conservative result,
        # then repeat with the same glyph, position and crisp edges.
        assert page == dict(contrast_review=[target], auto_contrast_checks=[])
        verify_auto_page(path, page, [target])
        draw.rectangle((0,0,59,55), fill="white")
        draw.fontmode = "1"
        draw.text((18,38), "川", font=ImageFont.truetype("msyh.ttc",24), fill="black", anchor="ls")
        im.save(path)
        page = classify_page(path, [target])
        check, = page["auto_contrast_checks"]
        assert check["status"] == "auto_verified" and check["measured_min_ratio"] == 21
        verify_auto_page(path, page, [target])
    else:
        check, = page["auto_contrast_checks"]
        assert check["status"] == "auto_failed" and check["fg"][0] >= 38
        assert check["measured_min_ratio"] < minimum
        with pytest.raises(ValueError, match="FM-04"):
            verify_auto_page(path, page, [target])


def test_connected_strokes_keep_local_foreground_evidence(tmp_path):
    im = Image.new("RGB", (80,40), "white")
    draw = ImageDraw.Draw(im)
    draw.rectangle((0,0,26,39), fill=(90,)*3)
    draw.rectangle((18,10,21,27), fill=(5,)*3)
    draw.line((22,17,31,17), fill=(5,)*3)
    draw.rectangle((32,10,35,27), fill="black")
    path = tmp_path / "joined.png"
    im.save(path)
    target = dict(issue_id="joined", foreground=[0]*3, minimum=4.5, glyph_boxes=[[14,6,40,32]])
    result, = auto_verify_contrast(path, [target])
    assert result["status"] == "auto_failed" and result["fg"][0] <= 21
    with pytest.raises(ValueError, match="FM-04"):
        verify_auto_page(path, dict(auto_contrast_checks=[result], contrast_review=[]), [target])


@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize("overhang", [0, 2])
def test_detached_ink_at_search_limit_needs_background_attribution(tmp_path, side, overhang):
    im = Image.new("RGB", (80,60), "white")
    draw = ImageDraw.Draw(im)
    draw.rectangle((20,8,25,28), fill="black")
    if side == "left":
        draw.rectangle((0,0,16,59), fill=(80,)*3)
        draw.rectangle((8-overhang,10,9,26), fill="black")
    else:
        draw.rectangle((31,0,79,59), fill=(80,)*3)
        draw.rectangle((38,10,39+overhang,26), fill="black")
    path = tmp_path / "edge.png"
    im.save(path)
    target = dict(foreground=[0]*3, minimum=3, glyph_boxes=[[14,5,34,32]])
    result, = auto_verify_contrast(path, [target])
    assert result["status"] == ("manual_review" if overhang else "auto_failed")


@pytest.mark.parametrize("panel", [5, 10, 13, 15, 80])
def test_enclosed_near_ink_panel_is_not_part_of_the_glyph(tmp_path, panel):
    im = Image.new("RGB", (60,40), "white")
    draw = ImageDraw.Draw(im)
    draw.rectangle((14,9,35,30), fill=(panel,)*3)
    draw.rectangle((20,14,24,25), fill="black")
    path = tmp_path / "panel.png"
    im.save(path)
    target = dict(issue_id="panel", foreground=[0]*3, minimum=3, glyph_boxes=[[10,5,40,35]])
    result, = auto_verify_contrast(path, [target])
    assert result["status"] == "auto_failed" and result["measured_min_ratio"] < 3
    with pytest.raises(ValueError, match="FM-04"):
        verify_auto_page(path, dict(auto_contrast_checks=[result], contrast_review=[]), [target])


@pytest.mark.parametrize("surface", ["flat", "gradient", "grain"])
def test_low_contrast_inside_near_foreground_fields(tmp_path, surface):
    from PIL import ImageFont
    from scripts.contrast import classify_page
    font = ImageFont.truetype("msyh.ttc", 24)
    path = tmp_path / "texture.png"
    for gray in (5,10,13,15,80):
        for ch in "川投门果":
            im = Image.new("RGB", (80,80), "white")
            pixels = im.load()
            for x in range(16,50):
                for y in range(16,50):
                    delta = {"flat": 0, "gradient": (x-16)//9, "grain": (x+y)%2}[surface]
                    pixels[x,y] = (gray+delta,)*3
            ImageDraw.Draw(im).text((21,41), ch, font=font, fill="black", anchor="ls")
            im.save(path)
            target = dict(issue_id=ch, text=ch, foreground=[0]*3, minimum=3, glyph_boxes=[[14,12,52,54]])
            page = classify_page(path, [target])
            if page["contrast_review"]:
                assert page["contrast_review"] == [target]
            else:
                check, = page["auto_contrast_checks"]
                assert check["status"] == "auto_failed", (ch, gray, check)
                with pytest.raises(ValueError, match="FM-04"):
                    verify_auto_page(path, page, [target])


@pytest.mark.parametrize("grain", [False, True])
def test_near_solid_field_without_distinguishable_strokes_needs_review(tmp_path, grain):
    im = Image.new("RGB", (80,80), "white")
    pixels = im.load()
    for x in range(16,50):
        for y in range(16,50):
            pixels[x,y] = ((x+y)%2 if grain else 0,)*3
    path = tmp_path / "flat.png"
    im.save(path)
    target = dict(text="川",foreground=[0]*3, minimum=3, glyph_boxes=[[14,12,52,54]])
    assert auto_verify_contrast(path, [target])[0]["status"] == "manual_review"


@pytest.mark.parametrize("width", range(2,10))
def test_narrow_near_ink_field_must_not_be_measured_against_its_exterior(tmp_path, width):
    im = Image.new("RGB", (60,40), "white")
    draw = ImageDraw.Draw(im)
    draw.rectangle((14,9,13+width,30), fill=(10,)*3)
    center = 14 + width//2
    draw.rectangle((center-1,14,center+1,25), fill="black")
    path = tmp_path / "narrow.png"
    im.save(path)
    target = dict(foreground=[0]*3, minimum=3, glyph_boxes=[[10,5,40,35]])
    assert auto_verify_contrast(path, [target])[0]["status"] != "auto_verified"


@pytest.mark.parametrize("gray", [80,255])
@pytest.mark.parametrize("side", [2,3,4,5])
def test_small_connected_speck_is_not_a_glyph(tmp_path, gray, side):
    im = Image.new("RGB", (80,60), (gray,)*3)
    draw = ImageDraw.Draw(im)
    draw.rectangle((24,10,23+side,9+side),fill="black")
    im.putpixel((23+side,9+side),(gray,)*3)
    path = tmp_path / "speck.png"
    im.save(path)
    target = dict(text="川", foreground=[0]*3, minimum=3, glyph_boxes=[[22,8,45,26]])
    assert auto_verify_contrast(path, [target])[0]["status"] == "manual_review"


@pytest.mark.parametrize("mode", ["strip", "checker", "light_checker"])
def test_unsettled_background_on_one_side_cannot_be_outvoted(tmp_path, mode):
    im = Image.new("RGB", (60,40), "white")
    draw = ImageDraw.Draw(im)
    if mode == "strip":
        draw.rectangle((18,8,24,20),fill=(80,)*3)
        draw.rectangle((20,10,22,29),fill="black")
        box = [14,5,32,34]
    else:
        colors = (60,80) if mode == "checker" else (210,230)
        for x in range(24):
            for y in range(40):
                im.putpixel((x,y), (colors[(x+y)%2],)*3)
        draw.rectangle((20,10,27,29),fill="black")
        box = [14,6,36,34]
    path = tmp_path / "two_sides.png"
    im.save(path)
    target = dict(issue_id="stroke", minimum=3, foreground=[0]*3, glyph_boxes=[box])
    result, = auto_verify_contrast(path, [target])
    if mode == "light_checker":
        assert result["status"] == "auto_verified"
    else:
        assert result["status"] != "auto_verified"
        forged = dict(result, status="auto_verified", measured_min_ratio=21)
        with pytest.raises(ValueError):
            verify_auto_page(path, dict(auto_contrast_checks=[forged],contrast_review=[]), [target])


@pytest.mark.parametrize("angle", [0,45,90,135,180,225,270,315])
@pytest.mark.parametrize("shade", [10, 80, 210])
def test_local_background_matrix_across_edges(tmp_path, angle, shade):
    from itertools import product
    path = tmp_path / "local.png"
    target = dict(minimum=3, foreground=[0]*3, glyph_boxes=[[12,12,48,48]])
    for width, (y, length), variation in product((1,2,4,9), ((15,8),(26,2),(37,8)), (0,20)):
        im = Image.new("RGB", (60,60), "white")
        for u in range(29-width,29):
            for v in range(y,y+length):
                im.putpixel((u,v), (shade + (u+v)%2*variation,)*3)
        ImageDraw.Draw(im).rectangle((29,15,31,44), fill="black")
        im.rotate(angle).save(path)
        result, = auto_verify_contrast(path, [target])
        assert (result["status"] == "auto_verified") == (shade == 210), (width,y,variation)


@pytest.mark.parametrize("panel", [0,5,10])
def test_unattributed_panel_on_gray_is_not_proof_of_failure(tmp_path, panel):
    im = Image.new("RGB", (80,80), (70,)*3)
    ImageDraw.Draw(im).rectangle((16,16,49,49),fill=(panel,)*3)
    path = tmp_path / "empty-panel.png"
    im.save(path)
    target = dict(text="川", foreground=[0]*3, minimum=3, glyph_boxes=[[14,12,52,54]])
    assert auto_verify_contrast(path, [target])[0]["status"] == "manual_review"


@pytest.mark.parametrize("angle", [0,90,180,270])
@pytest.mark.parametrize("stripe", [80,200])
@pytest.mark.parametrize("thickness", [2,3,6])
def test_background_stripe_continues_beyond_ink(tmp_path, angle, stripe, thickness):
    im = Image.new("RGB", (60,60), "white")
    draw = ImageDraw.Draw(im)
    draw.line((28,0,28,59),fill=(stripe,)*3)
    draw.line((29+thickness,0,29+thickness,59),fill=(200,)*3)
    draw.rectangle((29,15,28+thickness,44),fill="black")
    path = tmp_path / "stripe.png"
    im.rotate(angle).save(path)
    target = dict(minimum=3, foreground=[0]*3, glyph_boxes=[[12,12,48,48]])
    result, = auto_verify_contrast(path, [target])
    assert (result["status"] == "auto_verified") == (stripe == 200)


@pytest.mark.parametrize("length", [8,15,23,30,32,48])
@pytest.mark.parametrize("angle", [0,45])
def test_change_on_opposite_flank_does_not_hide_a_weak_band(tmp_path, length, angle):
    path = tmp_path / "flanks.png"
    for opposite in (200,255):
        im = Image.new("RGB", (60,60), "white")
        draw = ImageDraw.Draw(im)
        y = 30-length//2
        for v in range(y, y+length):
            im.putpixel((28,v), ((80,90)[v%2] if angle else 80,)*3)
        draw.line((32,0,32,59),fill=(opposite,)*3)
        draw.rectangle((29,15,31,44),fill="black")
        im.rotate(angle, fillcolor="white").save(path)
        target = dict(minimum=3, foreground=[0]*3, glyph_boxes=[[12,12,48,48]])
        assert auto_verify_contrast(path, [target])[0]["status"] != "auto_verified"


@pytest.mark.parametrize("side", ["left","right"])
@pytest.mark.parametrize("edge", [0,7])
def test_displaced_ink_requires_a_bounded_decorative_strip(tmp_path, side, edge):
    path = tmp_path / "offset.png"
    for x in range(8,13):
        im = Image.new("RGB", (48,40), "white")
        draw = ImageDraw.Draw(im)
        draw.rectangle((edge,2,13,34),fill=(80,)*3)
        draw.rectangle((x,10,x+1,26),fill="black")
        draw.rectangle((20,8,25,28),fill="black")
        if side == "right":
            im = im.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        im.save(path)
        target = dict(minimum=3, foreground=[0]*3, glyph_boxes=[[14,5,34,32]])
        result, = auto_verify_contrast(path, [target])
        assert (result["status"] == "auto_verified") == (edge == 7), (x,result)


@pytest.mark.parametrize("angle", [0,90,180,270])
@pytest.mark.parametrize("opposite", [200,255])
def test_hairline_with_long_weak_band_is_not_certified(tmp_path, angle, opposite):
    path = tmp_path / "hairline.png"
    im = Image.new("RGB", (60,60), "white")
    draw = ImageDraw.Draw(im)
    draw.line((28,15,28,44),fill=(80,)*3)
    draw.line((30,15,30,43),fill=(opposite,)*3)
    draw.line((29,15,29,44),fill="black")
    draw.line((29,44,35,44),fill="black")
    im.rotate(angle).save(path)
    target = dict(minimum=3, foreground=[0]*3, glyph_boxes=[[12,12,48,48]])
    result, = auto_verify_contrast(path, [target])
    assert result["status"] != "auto_verified"
