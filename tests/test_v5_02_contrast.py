"""T10. Read native text properties, then require glyph-local host-image evidence."""
import json
from pathlib import Path

from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.util import Emu
import pytest

from scripts.native_text import audit_native_text
from scripts.ppt_master_runtime import convert_svgs_to_native_pptx


def _svg(content):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">{content}</svg>'


def _package(tmp_path, markup):
    path = tmp_path / "slide_07.svg"
    path.write_text(_svg(markup), encoding="utf-8")
    output = convert_svgs_to_native_pptx([path], tmp_path / "pilot.pptx")
    return output, [(7, path)]


def _audit(package, pages):
    from scripts.contrast import audit_contrast
    return audit_contrast(package, pages, audit_native_text(package, pages))


def test_native_size_and_weight_control_the_large_text_cutoffs(tmp_path):
    # Use identical design sizes. Change the package to catch SVG-only implementations.
    styles = [(12, False), (12, False), (17.99, False), (18, False), (13.99, True), (14, True)]
    markup = '<rect width="1280" height="720" fill="#216BE1"/>'
    for i in range(len(styles)):
        color = "#FFFFFF" if i == 1 else "#E5F2F9"
        markup += (f'<text data-block-id="b{i}" x="80" y="{80 + i*65}" '
                   f'font-size="24" fill="{color}">Line {i}</text>')
    package, pages = _package(tmp_path, markup)
    pptx = Presentation(package)
    for shape, (points, bold) in zip(pptx.slides[0].shapes, styles, strict=True):
        font = shape.text_frame.paragraphs[0].runs[0].font
        font.size = Emu(round(points * 100) * 127)
        font.bold = bold
    pptx.save(package)
    result = _audit(package, pages)
    assert [c["minimum"] for c in result["checks"]] == [4.5, 4.5, 4.5, 3, 4.5, 3]
    assert [round(c["ratio"], 2) for c in result["checks"][:2]] == [4.32, 4.94]
    assert not result["manual_review"] and len(result["errors"]) == 3
    for error, expected in zip(result["errors"], ("b0", "b2", "b4")):
        assert expected in error and "FM-04" in error and "slide 7" in error


def test_svg_preflight_rejects_small_blue_text_and_accepts_white_or_large_text(tmp_path):
    from scripts.validate import validate_svg

    path = tmp_path / "slide_07.svg"
    for color, size, weight, fails in [
        ("#E5F2F9", 16, "normal", True), ("#FFFFFF", 16, "normal", False),
        ("#E5F2F9", 24, "normal", False), ("#E5F2F9", 19, "bold", False),
    ]:
        path.write_text(_svg(
            '<rect width="1280" height="720" fill="#216BE1"/>'
            f'<g font-weight="{weight}"><text x="100" y="90" font-size="{size}" '
            f'fill="{color}">50%</text></g>'), encoding="utf-8")
        errors = [e for e in validate_svg(path) if e.code == "FM-04"]
        assert bool(errors) == fails


def test_only_covered_text_requires_review_and_opaque_cards_hide_the_texture(tmp_path):
    Image.new("RGB", (800, 130), "#111111").save(tmp_path / "texture.png")
    package, pages = _package(tmp_path, """
      <rect width="1280" height="720" fill="#FFFFFF"/>
      <image href="texture.png" x="80" y="100" width="800" height="130"/>
      <text id="tick" data-block-id="axis" x="100" y="165" font-size="32"
            font-family="Arial" fill="#FFFFFF">50%</text>
      <rect x="450" y="120" width="180" height="80" fill="#000000"/>
      <text x="470" y="165" font-size="24" fill="#FFFFFF">safe</text>
      <rect x="80" y="300" width="300" height="90" fill="#FFFFFF" opacity="0.99"/>
      <text x="100" y="355" font-size="24" fill="#FFFFFF">overlay</text>
      <text x="100" y="500" font-size="24" fill="#000000">clear</text>
    """)
    report = _audit(package, pages)
    assert report["errors"] == []
    assert [i["text"] for i in report["manual_review"]] == ["50%", "overlay"]
    assert [i["text"] for i in report["checks"]] == ["safe", "clear"]
    assert report["manual_review"][0]["block_id"] == "axis"


def test_unresolved_css_and_transparent_text_get_original_page_and_local_glyph_bounds(tmp_path):
    from scripts.contrast import render_targets

    source = """
      <rect width="1280" height="720" fill="#111111"/>
      <text font-family="Arial" x="100" y="165" font-size="32" fill="#FFFFFF">50%</text>
      <text x="100" y="440" font-size="28" fill="#FFFFFF" opacity=".9">faded</text>"""
    package, pages = _package(tmp_path, source)
    # A stylesheet that cannot be resolved reliably by the SVG checker must
    # stay visible in the native audit, even if the converter emitted a solid fill.
    pages[0][1].write_text(_svg('<style>text {fill:var(--ink)}</style>' + source), encoding="utf-8")
    audit = _audit(package, pages)
    assert [item["text"] for item in audit["manual_review"]] == ["50%", "faded"]
    rows = render_targets({"contrast_review": audit["manual_review"]},
                          {"slide_number": 7, "width": 1920, "height": 1080, "png_sha256": "a" * 64})
    tick, faded = rows
    assert tick["text"] == "50%" and tick["slide_number"] == 7 and tick["png_sha256"] == "a" * 64
    first, second, third = tick["glyph_boxes"]
    assert first[0] <= 155 < first[2] < 185 and first[1] < 230 < first[3]
    assert second[0] < third[0] and faded["glyph_boxes"][0][1] > 500


def test_native_table_cells_are_checked_on_their_own_backgrounds(tmp_path):
    from pptx.dml.color import RGBColor
    from pptx.util import Pt

    svg = tmp_path / "slide_07.svg"
    svg.write_text(_svg('<text data-block-id="label">50%</text><text data-block-id="key">60%</text>'),
                   encoding="utf-8")
    package = tmp_path / "table.pptx"
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    table = slide.shapes.add_table(1, 2, Pt(10), Pt(80), Pt(250), Pt(60)).table
    for i, color in enumerate(("EEEEEE", "112233")):
        cell = table.cell(0, i)
        cell.fill.solid()
        cell.fill.fore_color.rgb = RGBColor.from_string(color)
        cell.text = ["50%", "60%"][i]
        font = cell.text_frame.paragraphs[0].runs[0].font
        font.size = Pt(12)
        font.color.rgb = RGBColor.from_string("FFFFFF")
    prs.save(package)
    result = _audit(package, [(7, svg)])
    assert [c["text"] for c in result["checks"]] == ["50%", "60%"]
    error, = result["errors"]
    assert "FM-04" in error and "50%" in error


def test_wrong_glyph_remote_sample_and_stale_images_cannot_close_a_check(tmp_path):
    from scripts.contrast import validate_contrast_review
    from scripts.release_evidence import file_digest

    out = tmp_path / "05_qa"
    out.mkdir()
    image = Image.new("RGB", (80, 30), "#152F45")
    ImageDraw.Draw(image).rectangle((10, 1, 16, 29), fill="#FFFFFF")
    image.save(out / "page.png")
    sha = file_digest(out / "page.png")
    target = {"issue_id": "contrast-7-tick-1", "slide_number": 7, "text": "5",
              "glyph_boxes": [[8, 0, 26, 30]], "foreground": [255, 255, 255],
              "minimum": 4.5, "png_sha256": sha}
    page = {"slide_number": 7, "contrast_review": [target], "png_path": "page.png",
            "png_sha256": sha}
    report = {"render_id": "round-two", "pages": [page]}
    finding = {"issue_id": target["issue_id"], "text": "5", "png_sha256": sha,
               "risk": "left edge of the tick", "recheck": "verified local background",
               "result": "pass", "samples": [{"fg": [10, 12], "bg": [9, 12]}]}
    review = {"render_id": "round-two", "pages": [{"slide_number": 7, "contrast": [finding]}]}
    validate_contrast_review(tmp_path, report, review)
    for patch in ({"png_sha256": "0" * 64}, {"text": "0"}, {"samples": []},
                  {"samples": [{"fg": [10, 12], "bg": [62, 14]}]}, {"result": "fail"}):
        review["pages"][0]["contrast"] = [{**finding, **patch}]
        with pytest.raises(ValueError, match="contrast"):
            validate_contrast_review(tmp_path, report, review)
    review["pages"][0]["contrast"] = [finding]
    image.putpixel((9, 12), (202, 202, 202))
    image.save(out / "page.png")
    with pytest.raises(ValueError, match="contrast"):
        validate_contrast_review(tmp_path, report, review)


def _pick_pair(image, bounds, bright):
    """Find a white ink pixel next to the fixture's ridge or dark sky."""
    left, top, right, bottom = bounds
    for y in range(top + 1, bottom - 1):
        for x in range(left + 2, right - 2):
            if min(image.getpixel((x, y))) < 251:
                continue
            for offset in (-2, 2):
                bg = image.getpixel((x + offset, y))
                if (bright and 183 < min(bg) <= max(bg) < 230) or (not bright and max(bg) < 100):
                    return {"fg": [x, y], "bg": [x + offset, y]}
    pytest.fail(f"No ink/background pair in host glyph {bounds}")


def test_live_ridge_on_first_digit_requires_current_image_and_preserves_fm04(tmp_path):
    from scripts.render_qa import record_visual_review
    from test_e2e_workflow import _run_cli
    from test_v5_01_build import build, project
    from test_v5_01_review import packet_for, review_data

    deck, _ = project(tmp_path, 7, [7])
    (deck / "01_sources").mkdir()
    (deck / "01_sources/KEY_FACTS_ANCHOR.md").write_text("Synthetic axis", encoding="utf-8")
    svg = deck / "04_slides/slide_07.svg"
    tick = ('<image x="80" y="320" width="300" height="120" href="ridge.png"/>'
            '<text x="100" y="400" font-size="40" font-family="Arial" fill="#FFFFFF" '
            'data-block-id="axis" data-text-role="axis_label">50%</text>')
    svg.write_text(svg.read_text(encoding="utf-8").replace("</svg>", tick + "</svg>"), encoding="utf-8")
    submission = deck / "review.json"
    old = None
    for bright in (True, False):
        ridge = Image.new("RGB", (300, 120), "#16324B")
        if bright:
            ImageDraw.Draw(ridge).polygon([(0, 120), (29, 5), (36, 120)], fill="#D6D6D6")
        ridge.save(svg.parent / "ridge.png")
        package = build(deck, "--pilot")
        exported = _run_cli("render_qa.py", package["pptx_path"], "--width", "1280",
                            "--height", "720", "--json")
        assert exported.returncode == 0, exported.stdout + exported.stderr
        report = json.loads(exported.stdout)
        page, = report["pages"]
        target, = page["contrast_review"]
        assert page["slide_number"] == 7 and target["text"] == "50%"
        review = review_data(packet_for(deck))
        row, = review["pages"]
        if old:
            row["contrast"] = [old]
        submission.write_text(json.dumps(review), encoding="utf-8")
        with pytest.raises(ValueError, match="contrast"):
            record_visual_review(deck, render_id=report["render_id"], review_file=submission)
        with Image.open(deck / "05_qa" / page["png_path"]) as png:
            image = png.convert("RGB")
            samples = [_pick_pair(image, area, i == 0 and bright)
                       for i, area in enumerate(target["glyph_boxes"])]
        key = target["issue_id"]
        if bright:
            row["contrast"] = [dict(issue_id=key, text="50%", png_sha256=page["png_sha256"],
                risk="首位 5 可能与山脊重叠", recheck="仅取右半边会漏掉浅色山脊", result="pass",
                samples=[_pick_pair(image, area, False) for area in target["glyph_boxes"]])]
            submission.write_text(json.dumps(review), encoding="utf-8")
            with pytest.raises(ValueError, match="contrast"):
                record_visual_review(deck, render_id=report["render_id"], review_file=submission)
        row["issues"] = [key] if bright else []
        old = dict(issue_id=key, text="50%", png_sha256=page["png_sha256"],
                   risk="首位 5 压在山脊上", recheck="已对照刻度各字符的邻近像素",
                   result="fail" if bright else "pass", samples=samples)
        row["contrast"] = [old]
        review["dispositions"] = [dict(issue_id=key, code="FM-04", severity="P0",
            description="亮色山脊影响首位数字", slide_number=7, action="open" if bright else "resolve",
            reason="逐字符对照", recheck="复看首位数字及相邻背景")]
        submission.write_text(json.dumps(review), encoding="utf-8")
        result = record_visual_review(deck, render_id=report["render_id"], review_file=submission)
        assert result["p0_count"] == int(bright)
    ledger = json.loads((deck / "06_output/review/issue_history.json").read_bytes())
    assert [(e["issue_id"], e["action"]) for e in ledger["events"]] == [(key, "open"), (key, "resolve")]
