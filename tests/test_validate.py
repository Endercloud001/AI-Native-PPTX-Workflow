"""Exercise the public CLI, including process exits and both diagnostic formats."""
import json
from pathlib import Path
import subprocess
import sys

from PIL import Image
import pytest

from scripts import validate


@pytest.fixture
def outline():
    return dict(schema_version="1.1", project_slug="demo", topic="Topic", audience="Team",
                scenario="training", language="en-US", target_slide_count=4,
                narrative_arc="Test arc", approved_by_user=True, slides=[
                    dict(slide_number=i, page_type=kind, section="A", action_title="Make a change",
                         density="low", key_points=["Point"], source_refs=["S01"] if i == 2 else [])
                    for i, kind in enumerate(["cover", "content", "section_divider", "ending"], 1)
                ])


@pytest.fixture
def spec():
    palette = dict.fromkeys(["bg_primary", "bg_surface", "text_primary", "text_secondary",
                             "accent_primary"], "#123abc")
    return dict(schema_version="1.1", project_slug="demo",
                canvas=dict(width_px=1280, height_px=720, aspect_ratio="16:9"),
                theme=dict(source_type="builtin_style", name="Test", palette=palette,
                           fonts=dict(heading="Arial", body="Arial", mono="Consolas")),
                pilot_slides=[1, 2], slides=[
                    dict(slide_number=i, output_svg=f"slide_{i:02}.svg", layout_pattern="grid",
                         action_title="Make a change",
                         blocks=[dict(block_id="first", kind="kpi", content={})])
                    for i in range(1, 5)
                ])



def write_raster(path, fmt="PNG"):
    Image.new("RGB", (4, 4), color=(20, 80, 160)).save(path, format=fmt)
    return path


def write(path, data):
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def check(capsys, status, *args):
    assert validate.main([*map(str, args), "--json"]) == status
    output = capsys.readouterr()
    assert not output.err
    result = json.loads(output.out)
    assert result["ok"] is (status == 0)
    assert bool(result["errors"]) == bool(status)
    return [(e["code"], e["path"], e["slide_number"]) for e in result["errors"]]


@pytest.mark.parametrize("mode", ["text", "json"])
def test_process_diagnostics(tmp_path, mode):
    path = write(tmp_path / "slide_007.svg", svg("<script/>"))
    cmd = [sys.executable, validate.__file__, "svg", str(path)]
    if mode == "json":
        cmd.append("--json")
    result = subprocess.run(cmd, capture_output=True, text=True)
    assert result.returncode == 1
    if mode == "json":
        assert json.loads(result.stdout)["errors"] == [
            dict(file=str(path), path="/svg/script", slide_number=7, code="SCRIPT",
                 message="Scripts are forbidden")]
    else:
        assert result.stderr.strip() == f"{path} slide 7 /svg/script [SCRIPT] Scripts are forbidden"


def test_valid_deck(tmp_path, capsys, outline, spec):
    path = write(tmp_path / "02_outline.json", outline)
    check(capsys, 0, "outline", path)
    spec["slides"][0]["output_svg"] = "slide_001.svg"
    check(capsys, 0, "spec", write(tmp_path / "03_spec.json", spec), "--outline", path, "--allow-unapproved")
    check(capsys, 0, "svg", Path(__file__).parent / "fixtures" / "smoke_slide.svg")


def test_outline_schema(tmp_path, capsys, outline):
    del outline["slides"][2]["key_points"]
    outline["slides"][0]["action_title"] = "x" * 61
    outline["slides"][1]["page_type"] = "unknown"
    assert check(capsys, 1, "outline", write(tmp_path / "deck.json", outline)) == [
        ("SCHEMA_maxLength", "$.slides[0].action_title", 1),
        ("SCHEMA_enum", "$.slides[1].page_type", 2),
        ("SCHEMA_required", "$.slides[2].key_points", 3)]


def test_outline_rules(tmp_path, capsys, outline):
    outline["slides"][0]["slide_number"] = 2
    outline["target_slide_count"] = 5
    for slide in outline["slides"]:
        slide["density"] = "high"
    assert check(capsys, 1, "outline", write(tmp_path / "deck.json", outline)) == [
        ("SEQUENCE", "$.slides[0].slide_number", 1),
        ("COUNT", "$.target_slide_count", None),
        ("DENSITY", "$.slides[3].density", 4)]


def test_source_exemptions(tmp_path, capsys, outline):
    page = outline["slides"][1]
    page["source_refs"] = []
    path = write(tmp_path / "deck.json", outline)
    assert check(capsys, 1, "outline", path) == [("SOURCE_REQUIRED", "$.slides[1].source_refs", 2)]
    check(capsys, 0, "outline", path, "--allow-no-sources")
    page["speaker_notes_hint"] = "Original analysis [NO_EXTERNAL_SOURCE]"
    check(capsys, 0, "outline", write(path, outline))


def test_manifest(tmp_path, capsys, outline):
    path = write(tmp_path / "deck.json", outline)
    sources = tmp_path / "01_sources"
    sources.mkdir()
    check(capsys, 2, "outline", path, "--sources-dir", sources)
    manifest = write(sources / "manifest.json", {"sources": [{"id": "S02"}]})
    assert check(capsys, 1, "outline", path, "--allow-no-sources") == [
        ("UNKNOWN_SOURCE", "$.slides[1].source_refs[0]", 2)]
    write(manifest, {"sources": [{"id": "S01"}]})
    check(capsys, 0, "outline", path, "--sources-dir", sources)


def test_spec_schema(tmp_path, capsys, spec):
    del spec["slides"][2]["blocks"][0]["kind"]
    assert check(capsys, 1, "spec", write(tmp_path / "spec.json", spec)) == [
        ("SCHEMA_required", "$.slides[2].blocks[0].kind", 3)]


def test_spec_rules(tmp_path, capsys, spec):
    spec["slides"][1]["output_svg"] = "slide_01.svg"
    spec["slides"][3]["slide_number"] = 6
    spec["canvas"]["height_px"] = 1080
    spec["pilot_slides"] = [1, 5]
    assert check(capsys, 1, "spec", write(tmp_path / "spec.json", spec)) == [
        ("SEQUENCE", "$.slides[3].slide_number", 4),
        ("DUPLICATE_SVG", "$.slides[1].output_svg", 2),
        ("SVG_NUMBER", "$.slides[1].output_svg", 2),
        ("SVG_NUMBER", "$.slides[3].output_svg", 4),
        ("PILOT", "$.pilot_slides[1]", 5),
        ("CANVAS", "$.canvas", None)]


def test_outline_link(tmp_path, capsys, outline, spec):
    spec["project_slug"] = "other"
    spec["slides"].pop()
    assert check(capsys, 1, "spec", write(tmp_path / "spec.json", spec),
                 "--outline", write(tmp_path / "outline.json", outline), "--allow-unapproved") == [
        ("SLUG", "$.project_slug", None), ("COUNT", "$.slides", None)]


def test_templates(tmp_path, capsys, spec):
    spec["theme"]["source_type"] = "user_template"
    path = write(tmp_path / "spec.json", spec)
    assert check(capsys, 1, "spec", path) == [("TEMPLATE_REQUIRED", "$.theme.template_dir", None)]
    spec["theme"]["template_dir"] = "brand"
    spec["slides"][1]["element_refs"] = ["layouts/logo.svg"]
    check(capsys, 0, "spec", write(path, spec))
    args = ["spec", path, "--check-templates", "--templates-root", tmp_path]
    assert check(capsys, 1, *args) == [("TEMPLATE_DIR", "$.theme.template_dir", None)]
    layouts = tmp_path / "brand" / "layouts"
    layouts.mkdir(parents=True)
    write(layouts.parent / "brand.json", {})
    write(layouts.parent / "catalog.md", "# Brand")
    assert check(capsys, 1, *args) == [("ELEMENT_REF", "$.slides[1].element_refs[0]", 2)]
    write(layouts / "logo.svg", svg(""))
    check(capsys, 0, *args)


def svg(body):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080">{body}</svg>'


@pytest.mark.parametrize("source,rule,field", [
    ("<svg>", "XML_PARSE", "/"),
    ("<html/>", "SVG_ROOT", "/"),
    ("<svg/>", "VIEWBOX", "/svg/@viewBox"),
    ('<svg viewBox="0 0 1280 1080"/>', "VIEWBOX", "/svg/@viewBox"),
    (svg("<g><script/></g>"), "SCRIPT", "/svg/g/script"),
    (svg('<a href="JavaScript:alert(1)"/>'), "JAVASCRIPT", "/svg/a/@href"),
    (svg("<link/>"), "STYLESHEET", "/svg/link"),
    (svg('<style>@import "base.css"</style>'), "STYLESHEET", "/svg/style"),
    (svg('<style>@font-face{src:url("https://example.org/font")}</style>'), "FONT", "/svg/style"),
    (svg('<image href="missing.png"/>'), "IMAGE", "/svg/image/@href"),
    (svg('<image href="https://example.org/a"/>'), "IMAGE", "/svg/image/@href"),
    (svg("<filter/>"), "FM-08", "/svg/filter"),
    (svg("<foreignObject/>"), "FM-08", "/svg/foreignObject"),
    (svg("<mask/>"), "FM-08", "/svg/mask"),
    (svg('<text fill="url(#grad)"/>'), "FM-08", "/svg/text/@fill"),
    (svg('<text style="fill: url(#grad)"/>'), "FM-08", "/svg/text/@style"),
    (svg('<style>.hot{fill:url(#grad)}</style><text class="hot"/>'), "FM-08", "/svg/style"),
    (svg('<g style="backdrop-filter: blur(1px)"/>'), "FM-08", "/svg/g/@style"),
    (svg("<style>.card { filter: blur(1px) }</style>"), "FM-08", "/svg/style"),
])
def test_svg_rules(tmp_path, capsys, source, rule, field):
    path = write(tmp_path / "slide_03.svg", source)
    assert check(capsys, 1, "svg", path) == [(rule, field, 3)]


@pytest.mark.parametrize("attributes,stop_count,expected", [
    ('fx="200%" fy="200%"', 2, ["fx must", "fy must"]),
    ('fx="95%" fy="90%"', 2, ["effective focus"]),
    ('r="0"', 2, ["r must be greater than 0"]),
    ('r="-1"', 2, ["r must be a normalized"]),
    ('', 1, ["at least two direct <stop>"]),
    ('fx="100%" fy="50%"', 2, []),
])
def test_svg_native_radial_gradient_contract(tmp_path, capsys, attributes, stop_count, expected):
    stops = "".join(f'<stop offset="{i}" stop-color="#123456"/>' for i in range(stop_count))
    source = svg(f'<defs><radialGradient id="sun" {attributes}>{stops}</radialGradient></defs>'
                 '<rect width="100" height="50" fill="url(#sun)"/>')
    path = write(tmp_path / "slide_03.svg", source)
    assert validate.main(["svg", str(path), "--json"]) == int(bool(expected))
    errors = json.loads(capsys.readouterr().out)["errors"]
    assert len(errors) == len(expected)
    for error, fragment in zip(errors, expected):
        assert error["code"] == "GRADIENT" and error["slide_number"] == 3
        assert 'radialGradient id="sun"' in error["message"] and fragment in error["message"]
    assert path.read_text(encoding="utf-8") == source


def test_svg_rejects_gradient_stroke_on_zero_height_line(tmp_path):
    source = svg('<defs><linearGradient id="g"><stop offset="0" stop-color="#111111"/>'
                 '<stop offset="1" stop-color="#FFFFFF"/></linearGradient></defs>'
                 '<line x1="10" y1="20" x2="40" y2="20" stroke="url(#g)"/>')
    path = write(tmp_path / "slide_01.svg", source)
    errors = validate.validate_svg(path)
    assert len(errors) == 1 and "zero intrinsic height" in errors[0].message


def test_directory(tmp_path, capsys):
    write_raster(tmp_path / "image.png", "PNG")
    write(tmp_path / "slide_02.svg", svg('<image href="image.png"/><rect fill="url(#a)"/>'))
    check(capsys, 0, "svg", tmp_path)
    write(tmp_path / "slide_04.svg", "<svg/>")
    write(tmp_path / "slide_01.svg", svg("<script/>"))
    assert check(capsys, 1, "svg", tmp_path) == [
        ("SCRIPT", "/svg/script", 1), ("VIEWBOX", "/svg/@viewBox", 4)]


def test_input_errors(tmp_path, capsys):
    check(capsys, 2, "spec")
    check(capsys, 2, "svg", tmp_path)
    check(capsys, 2, "outline", tmp_path / "absent.json")
    assert check(capsys, 1, "outline", write(tmp_path / "bad.json", "{")) == [
        ("JSON_PARSE", "$", None)]


def test_spec_gate1_requires_approved_outline(tmp_path, capsys, outline, spec):
    spec_path = write(tmp_path / "03_spec.json", spec)
    del outline["approved_by_user"]
    outline_path = write(tmp_path / "02_outline.json", outline)
    assert check(capsys, 1, "spec", spec_path, "--outline", outline_path) == [
        ("OUTLINE_UNAPPROVED", "$.approved_by_user", None)]
    check(capsys, 0, "spec", spec_path, "--outline", outline_path, "--allow-unapproved")

    outline["approved_by_user"] = False
    write(outline_path, outline)
    assert check(capsys, 1, "spec", spec_path, "--outline", outline_path) == [
        ("OUTLINE_UNAPPROVED", "$.approved_by_user", None)]
    assert validate.validate_spec(spec_path, outline=outline_path, allow_unapproved=True) == []

    outline["approved_by_user"] = True
    write(outline_path, outline)
    assert check(capsys, 1, "spec", spec_path, "--outline", outline_path)[0][0] == "GATE1"


def test_outline_consecutive_high_density_beyond_fourth(tmp_path, capsys, outline):
    outline["target_slide_count"] = 6
    outline["slides"] = [
        dict(slide_number=i, page_type="content", section="A", action_title=f"Slide {i} title",
             density="high", key_points=["Point"], source_refs=["S01"])
        for i in range(1, 7)
    ]
    path = write(tmp_path / "02_outline.json", outline)
    issues = validate.validate_outline(path)
    assert [(e.code, e.path, e.slide_number) for e in issues] == [
        ("DENSITY", "$.slides[3].density", 4),
        ("DENSITY", "$.slides[4].density", 5),
        ("DENSITY", "$.slides[5].density", 6),
    ]
    assert "4" in issues[0].message
    assert "5" in issues[1].message
    assert "6" in issues[2].message

    # Streak resets after a non-high slide
    outline["target_slide_count"] = 9
    outline["slides"] = [
        dict(slide_number=i, page_type="content", section="A", action_title=f"Slide {i} title",
             density="low" if i == 5 else "high", key_points=["Point"], source_refs=["S01"])
        for i in range(1, 10)
    ]
    assert check(capsys, 1, "outline", write(path, outline)) == [
        ("DENSITY", "$.slides[3].density", 4),
        ("DENSITY", "$.slides[8].density", 9),
    ]


def test_svg_image_confinement_and_extensions(tmp_path, capsys):
    outside = write(tmp_path / "outside.png", "outside png")
    svg_dir = tmp_path / "04_slides"
    assets_dir = svg_dir / "assets"
    assets_dir.mkdir(parents=True)
    for name, fmt in (
        ("pic.PNG", "PNG"),
        ("photo.jpg", "JPEG"),
        ("alt.JPEG", "JPEG"),
        ("bitmap.bmp", "BMP"),
        ("anim.gif", "GIF"),
    ):
        write_raster(assets_dir / name, fmt)
    write(assets_dir / "icon.svg", '<svg xmlns="http://www.w3.org/2000/svg"/>')
    in_tree_txt = write(svg_dir / "secret.txt", "not an image")

    # Valid local assets (href and xlink:href) and data:image URIs pass
    valid_body = (
        '<image href="assets/pic.PNG"/>'
        '<image xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="assets/photo.jpg"/>'
        '<image href="assets/alt.JPEG"/>'
        '<image href="assets/anim.gif"/>'
        '<image href="assets/bitmap.bmp"/>'
        '<image href="assets/icon.svg"/>'
        '<image href="data:image/png;base64,iVBORw0KGgo="/>'
        '<image xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="data:image/svg+xml;utf8,%3Csvg/%3E"/>'
    )
    slide = write(svg_dir / "slide_01.svg", svg(valid_body))
    check(capsys, 0, "svg", slide)

    # Disallowed paths and extensions must be rejected
    escape_link = svg_dir / "escape.png"
    escape_link.symlink_to(outside)
    bad_target_link = svg_dir / "masked.png"
    bad_target_link.symlink_to(in_tree_txt)

    bad_hrefs = [
        '<image href="../outside.png"/>',
        '<image xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="../outside.png"/>',
        f'<image href="{outside}"/>',
        f'<image href="{outside.as_posix()}"/>',
        '<image href="/etc/passwd.png"/>',
        '<image href="escape.png"/>',
        '<image href="secret.txt"/>',
        '<image href="masked.png"/>',
        '<image href="data:text/html,hi"/>',
    ]
    for idx, fragment in enumerate(bad_hrefs, start=1):
        bad_slide = write(svg_dir / f"slide_{idx:02d}.svg", svg(fragment))
        assert check(capsys, 1, "svg", bad_slide) == [("IMAGE", "/svg/image/@href", idx)], fragment


def test_svg_spec_canvas_consistency(tmp_path, capsys, spec):
    spec["canvas"] = dict(width_px=1280, height_px=720, aspect_ratio="16:9")
    spec_path = write(tmp_path / "03_spec.json", spec)
    slides_dir = tmp_path / "04_slides"
    slides_dir.mkdir()
    svg_720 = write(
        slides_dir / "slide_01.svg",
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"><text font-size="16">ok</text></svg>',
    )
    svg_1080 = write(
        slides_dir / "slide_02.svg",
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080"><text font-size="16">ok</text></svg>',
    )

    # Without --spec, both 1280x720 and 1920x1080 are still accepted
    check(capsys, 0, "svg", slides_dir)

    # With --spec (1280x720), slide_01 passes and slide_02 fails VIEWBOX
    check(capsys, 0, "svg", svg_720, "--spec", spec_path)
    assert check(capsys, 1, "svg", slides_dir, "--spec", spec_path) == [
        ("VIEWBOX", "/svg/@viewBox", 2)]

    # Direct Python API canvas parameter supports tuple and dict
    assert validate.validate_svg(svg_720, canvas=(1280, 720)) == []
    assert [(e.code, e.path, e.slide_number) for e in validate.validate_svg(
        svg_1080, canvas={"width_px": 1280, "height_px": 720})] == [
        ("VIEWBOX", "/svg/@viewBox", 2)]


@pytest.mark.parametrize("body,expected_path", [
    ('<text font-size="6">tiny</text>', "/svg/text/@font-size"),
    ('<text font-size="6px">tiny</text>', "/svg/text/@font-size"),
    ('<text font-size="10pt">tiny</text>', "/svg/text/@font-size"),
    ('<text font-size="11.5px">tiny</text>', "/svg/text/@font-size"),
    ('<text style="fill:#000; font-size: 6px">tiny</text>', "/svg/text/@style"),
    ('<text style="font-size: 10pt !important">tiny</text>', "/svg/text/@style"),
    ('<text font-size="16"><tspan font-size="11">tiny</tspan></text>', "/svg/text/tspan/@font-size"),
    ('<text font-size="16"><tspan style="font-size: 11.5px">tiny</tspan></text>', "/svg/text/tspan/@style"),
])
def test_svg_min_font_size_fm01_blocked(tmp_path, capsys, body, expected_path):
    path = write(tmp_path / "slide_05.svg", svg(body))
    assert check(capsys, 1, "svg", path) == [("FM-01", expected_path, 5)]


def test_svg_min_font_size_fm01_allowed(tmp_path, capsys):
    body = (
        '<style>.ok { font-size: 12px; } text { font-size: 12pt; }</style>'
        '<g font-size="12" style="font-size: 13px">'
        '<text font-size="12">ok</text>'
        '<text font-size="12px">ok</text>'
        '<text font-size="12pt">ok</text>'
        '<text font-size="16" style="font-size: 14px"><tspan font-size="12px">ok</tspan></text>'
        '</g>'
    )
    source = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080" '
        f'font-size="14px" style="font-size: 12pt">{body}</svg>'
    )
    path = write(tmp_path / "slide_01.svg", source)
    check(capsys, 0, "svg", path)


@pytest.mark.parametrize("source,expected_path", [
    (svg('<style>.t{font-size:6px}</style><text class="t">tiny</text>'), "/svg/style"),
    (svg('<style>.t{font-size:6px}</style>'), "/svg/style"),
    (svg('<style>text{font-size:10pt}</style><text>tiny</text>'), "/svg/style"),
    (svg('<style>.note{fill:#333; font-size: 11.5px !important;}</style>'), "/svg/style"),
    (svg('<g font-size="6"><text>x</text></g>'), "/svg/g/@font-size"),
    (svg('<g font-size="10pt"><text>x</text></g>'), "/svg/g/@font-size"),
    (svg('<g style="fill:#000; font-size: 8px"><text>x</text></g>'), "/svg/g/@style"),
    ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080" font-size="10pt"><text>x</text></svg>',
     "/svg/@font-size"),
    ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080" style="font-size: 9px"><text>x</text></svg>',
     "/svg/@style"),
])
def test_svg_min_font_size_fm01_style_and_inherited_blocked(tmp_path, capsys, source, expected_path):
    path = write(tmp_path / "slide_06.svg", source)
    assert check(capsys, 1, "svg", path) == [("FM-01", expected_path, 6)]


@pytest.fixture
def qa_deck(tmp_path):
    deck_dir = tmp_path / "demo-deck"
    qa_dir = deck_dir / "05_qa"
    pages_dir = qa_dir / "pages"
    pages_dir.mkdir(parents=True)
    (deck_dir / "06_output").mkdir()
    write(deck_dir / "06_output" / "deck.pptx", "pptx")
    png1 = write(pages_dir / "slide_01.png", "png1")
    png2 = write(pages_dir / "slide_02.png", "png2")
    sheet = write(qa_dir / "contact_sheet.png", "sheet")
    report = dict(
        schema_version="1.1",
        pptx_path=str(deck_dir / "06_output" / "deck.pptx"),
        renderer="powerpoint_com",
        fallback_warning=None,
        rendered_at="2026-12-21T12:00:00+00:00",
        slide_count=2,
        pages=[
            dict(slide_number=1, png_path=str(png1), width=1920, height=1080, non_blank=True, issues=[]),
            dict(slide_number=2, png_path=str(png2), width=1920, height=1080, non_blank=True, issues=[]),
        ],
        contact_sheet_path=str(sheet),
        p0_count=0,
        p1_count=0,
        status="passed", reviewed_at="2026-12-21T12:10:00+00:00",
        approval_basis={"gate1": "a"*64, "gate2": "b"*64},
        page_reviews=[{"slide_number": i, "finding": "Inspected slide"} for i in (1, 2)],
        checklist_ref="references/failure-modes-checklist.md",
    )
    report_path = write(qa_dir / "qa_report.json", report)
    return deck_dir, qa_dir, report_path, report


def test_qa_valid_paths_and_statuses(capsys, qa_deck):
    deck_dir, qa_dir, report_path, report = qa_deck
    # Accepts qa_report.json file, 05_qa dir, or deck root dir when status == "passed"
    check(capsys, 0, "qa", report_path, "--allow-pending")
    check(capsys, 0, "qa", qa_dir, "--allow-pending")
    check(capsys, 0, "qa", deck_dir, "--allow-pending")

    assert check(capsys, 1, "qa", deck_dir) == [("RELEASE_EVIDENCE", "$", None)]
    report["page_reviews"].pop()
    write(report_path, report)
    assert check(capsys, 1, "qa", deck_dir, "--allow-pending") == [("REVIEW_PAGES", "$.page_reviews", None)]
    report["page_reviews"].append({"slide_number": 2, "finding": "Correct"})
    # Passed with P1 advisory issue and optional review fields
    report["pages"][1]["issues"] = [
        dict(code="FM-05", severity="P1", description="Lower right quadrant feels slightly empty")]
    report["p1_count"] = 1
    report["status"] = "passed"
    report["visual_review_summary"] = "No P0 defects; minor P1 polish noted."
    report["reviewed_at"] = "2026-12-21T12:10:00+00:00"
    write(report_path, report)
    check(capsys, 0, "qa", deck_dir, "--allow-pending")


@pytest.mark.parametrize("absolute", [True, False])
def test_qa_rejects_existing_sibling_assets(tmp_path, capsys, qa_deck, absolute):
    deck_dir, _, report_path, report = qa_deck
    old = tmp_path / "demo-deck-old"
    old.mkdir()

    def sibling(name):
        path = write(old / name, "old copy")
        return str(path) if absolute else f"../../{old.name}/{name}"

    report["pptx_path"] = sibling("deck.pptx")
    report["contact_sheet_path"] = sibling("contact_sheet.png")
    report["pages"][0]["png_path"] = sibling("slide_01.png")
    write(report_path, report)
    assert check(capsys, 1, "qa", deck_dir, "--allow-pending") == [
        ("MISSING_FILE", "$.pptx_path", None),
        ("MISSING_FILE", "$.contact_sheet_path", None),
        ("MISSING_FILE", "$.pages[0].png_path", 1),
    ]


def test_qa_never_falls_back_to_cwd(tmp_path, monkeypatch, capsys, qa_deck):
    _, _, report_path, report = qa_deck
    monkeypatch.chdir(tmp_path)
    write(tmp_path / "old.png", "old copy")
    report["pages"][0]["png_path"] = "old.png"
    write(report_path, report)
    assert check(capsys, 1, "qa", report_path) == [("MISSING_FILE", "$.pages[0].png_path", 1)]


def test_qa_custom_report_root_is_its_own_directory(capsys, qa_deck):
    deck, qa_dir, _, report = qa_deck
    custom = deck / "custom"
    qa_dir.rename(custom)
    report["pptx_path"] = "../06_output/deck.pptx"
    report["contact_sheet_path"] = "contact_sheet.png"
    for n, page in enumerate(report["pages"], 1):
        page["png_path"] = f"pages/slide_{n:02d}.png"
    write(custom / "qa_report.json", report)
    assert check(capsys, 1, "qa", custom) == [("MISSING_FILE", "$.pptx_path", None)]


def test_qa_rejects_symlink_to_sibling_asset(tmp_path, capsys, qa_deck):
    _, qa_dir, report_path, report = qa_deck
    old = write(tmp_path / "old.png", "old copy")
    try:
        (qa_dir / "link.png").symlink_to(old)
    except OSError as exc:
        pytest.skip(f"Symlinks unavailable: {exc}")
    report["pages"][0]["png_path"] = "link.png"
    write(report_path, report)
    assert check(capsys, 1, "qa", report_path) == [("MISSING_FILE", "$.pages[0].png_path", 1)]


def test_qa_rejects_symlink_to_external_report(tmp_path, capsys, qa_deck):
    deck, _, report_path, _ = qa_deck
    old = report_path.rename(tmp_path / "old_report.json")
    try:
        report_path.symlink_to(old)
    except OSError as exc:
        pytest.skip(f"Symlinks unavailable: {exc}")
    assert check(capsys, 1, "qa", deck) == [("MISSING_FILE", "$", None)]


def test_qa_final_gate_blocks_non_passed_unless_allow_pending(capsys, qa_deck):
    deck_dir, _, report_path, report = qa_deck

    # pending_visual_review fails final gate by default, passes with --allow-pending
    report["status"] = "pending_visual_review"
    write(report_path, report)
    assert check(capsys, 1, "qa", report_path) == [("QA_STATUS", "$.status", None)]
    assert [(e.code, e.path) for e in validate.validate_qa(report_path)] == [("QA_STATUS", "$.status")]
    check(capsys, 0, "qa", report_path, "--allow-pending")
    check(capsys, 0, "qa", deck_dir, "--allow-pending")
    assert validate.validate_qa(report_path, allow_pending=True) == []

    # needs_fix with matching P0 fails final gate by default, passes with --allow-pending
    report["pages"][0]["issues"] = [
        dict(code="FM-01", severity="P0", description="Title overflows right border")]
    report["p0_count"] = 1
    report["status"] = "needs_fix"
    write(report_path, report)
    assert check(capsys, 1, "qa", report_path) == [("QA_STATUS", "$.status", None)]
    check(capsys, 0, "qa", report_path, "--allow-pending")
    assert validate.validate_qa(report_path, allow_pending=True) == []

    # --allow-pending still strictly forbids status == "passed" when P0 > 0
    report["status"] = "passed"
    write(report_path, report)
    assert check(capsys, 1, "qa", report_path, "--allow-pending") == [("QA_STATUS", "$.status", None)]
    assert [(e.code, e.path) for e in validate.validate_qa(report_path, allow_pending=True)] == [
        ("QA_STATUS", "$.status")]

    # --allow-pending still strictly forbids status == "passed" when a blank page exists
    report["pages"][0]["issues"] = []
    report["p0_count"] = 0
    report["pages"][1]["non_blank"] = False
    report["status"] = "passed"
    write(report_path, report)
    assert check(capsys, 1, "qa", report_path, "--allow-pending") == [
        ("BLANK_PAGE", "$.pages[1].non_blank", 2),
        ("QA_STATUS", "$.status", None),
    ]


def test_qa_schema_strictness(capsys, qa_deck):
    _, _, report_path, report = qa_deck
    report["unexpected_extra"] = True
    report["pages"][0]["extra_page_field"] = 1
    report["pages"][1]["issues"] = [
        dict(code="FM-99", severity="P0", description="", extra_issue_field=1)]
    write(report_path, report)
    codes = {code for code, _, _ in check(capsys, 1, "qa", report_path)}
    assert "SCHEMA_additionalProperties" in codes
    assert "SCHEMA_enum" in codes
    assert "SCHEMA_minLength" in codes


def test_qa_semantic_rules(tmp_path, capsys, qa_deck):
    _, _, report_path, report = qa_deck

    # Slide count & numbering mismatch
    report["slide_count"] = 3
    report["pages"][1]["slide_number"] = 3
    write(report_path, report)
    assert check(capsys, 1, "qa", report_path) == [
        ("COUNT", "$.slide_count", None),
        ("SEQUENCE", "$.pages[1].slide_number", 2),
    ]

    # Missing PNG and contact sheet on disk
    report["slide_count"] = 2
    report["pages"][1]["slide_number"] = 2
    report["pages"][0]["png_path"] = str(tmp_path / "missing_01.png")
    report["contact_sheet_path"] = str(tmp_path / "missing_sheet.png")
    write(report_path, report)
    assert check(capsys, 1, "qa", report_path) == [
        ("MISSING_FILE", "$.contact_sheet_path", None),
        ("MISSING_FILE", "$.pages[0].png_path", 1),
    ]

    # Restore valid paths, test P0/P1 mismatch and forbidden passed status
    report["pages"][0]["png_path"] = str(report_path.parent / "pages" / "slide_01.png")
    report["contact_sheet_path"] = str(report_path.parent / "contact_sheet.png")
    report["pages"][0]["issues"] = [
        dict(code="FM-02", severity="P0", description="Chart label overlaps bar")]
    report["pages"][1]["issues"] = [
        dict(code="FM-07", severity="P1", description="Border radius drift")]
    report["p0_count"] = 0
    report["p1_count"] = 0
    report["status"] = "passed"
    write(report_path, report)
    assert check(capsys, 1, "qa", report_path) == [
        ("P0_COUNT", "$.p0_count", None),
        ("P1_COUNT", "$.p1_count", None),
        ("QA_STATUS", "$.status", None),
    ]

    # Matching p0_count > 0 still forbidden when status == passed
    report["p0_count"] = 1
    report["p1_count"] = 1
    write(report_path, report)
    assert check(capsys, 1, "qa", report_path) == [("QA_STATUS", "$.status", None)]

    # Blank page forbidden, especially with status == passed
    report["pages"][0]["issues"] = []
    report["pages"][1]["issues"] = []
    report["p0_count"] = 0
    report["p1_count"] = 0
    report["pages"][1]["non_blank"] = False
    report["status"] = "passed"
    write(report_path, report)
    assert check(capsys, 1, "qa", report_path) == [
        ("BLANK_PAGE", "$.pages[1].non_blank", 2),
        ("QA_STATUS", "$.status", None),
    ]

    # Missing report in empty dir returns IO error (exit 2)
    empty_dir = tmp_path / "empty_deck"
    empty_dir.mkdir()
    check(capsys, 2, "qa", empty_dir)


def test_svg_asset_root_allows_sibling_assets_and_blocks_escapes(tmp_path, capsys):
    write(tmp_path / "README.md", "outside readme")
    outside_png = write(tmp_path / "outside.png", "outside png")

    tpl = tmp_path / "brand_tpl"
    assets_dir = tpl / "assets"
    elements_dir = tpl / "elements"
    layouts_dir = tpl / "layouts"
    for folder in (assets_dir, elements_dir, layouts_dir):
        folder.mkdir(parents=True)

    write_raster(assets_dir / "img_1234567890ab.png", "PNG")
    notes_txt = write(assets_dir / "notes.txt", "not an image")

    el_svg = write(elements_dir / "el_01.svg", svg('<image href="../assets/img_1234567890ab.png"/>'))
    layout_svg = write(
        layouts_dir / "layout_01.svg",
        svg('<image xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="../assets/img_1234567890ab.png"/>'),
    )

    # Without asset_root, sibling ../assets traversal stays blocked
    assert [(e.code, e.path) for e in validate.validate_svg(el_svg)] == [("IMAGE", "/svg/image/@href")]
    assert check(capsys, 1, "svg", el_svg) == [("IMAGE", "/svg/image/@href", None)]

    # With asset_root=tpl, elements and layouts may reference ../assets/img_*.png
    assert validate.validate_svg(el_svg, asset_root=tpl) == []
    assert validate.validate_svg(elements_dir, asset_root=tpl) == []
    assert validate.validate_svg(layout_svg, asset_root=tpl) == []
    check(capsys, 0, "svg", el_svg, "--asset-root", tpl)
    check(capsys, 0, "svg", layouts_dir, "--asset-root", tpl)

    # Escapes outside asset_root, symlinks, and non-image suffixes must be rejected
    escape_link = assets_dir / "escape.png"
    escape_link.symlink_to(outside_png)
    masked_link = assets_dir / "masked.png"
    masked_link.symlink_to(notes_txt)

    bad_hrefs = [
        '<image href="../../README.md"/>',
        '<image href="../../outside.png"/>',
        '<image href="../assets/notes.txt"/>',
        '<image href="../assets/escape.png"/>',
        '<image href="../assets/masked.png"/>',
        f'<image href="{outside_png.as_posix()}"/>',
    ]
    for idx, fragment in enumerate(bad_hrefs, start=1):
        bad_svg = write(elements_dir / f"bad_{idx:02d}.svg", svg(fragment))
        assert [(e.code, e.path) for e in validate.validate_svg(bad_svg, asset_root=tpl)] == [
            ("IMAGE", "/svg/image/@href")], fragment
        assert check(capsys, 1, "svg", bad_svg, "--asset-root", tpl) == [
            ("IMAGE", "/svg/image/@href", None)], fragment


def test_svg_allow_small_fonts_and_collect_small_font_warnings(tmp_path, capsys):
    rich_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080" '
        'font-size="9px" style="font-size: 11px">'
        '<style>'
        '.tiny { font-size: 8px; } '
        '.sub { color: #333; font-size: 10pt !important; } '
        '.ok { font-size: 12px; }'
        '</style>'
        '<g font-size="10pt" style="font-size: 9.5px">'
        '<text font-size="7" style="fill:#000; font-size: 11.5px">'
        '<tspan font-size="10px">a</tspan>'
        '<textPath font-size="11pt">b</textPath>'
        '</text>'
        '<text font-size="14">ok</text>'
        '</g>'
        '</svg>'
    )
    svg_dir = tmp_path / "tpl_layouts"
    svg_dir.mkdir()
    small_path = write(svg_dir / "layout_01.svg", rich_svg)
    clean_path = write(svg_dir / "layout_02.svg", svg('<text font-size="16">ok</text>'))

    # Default mode still strictly blocks FM-01; CLI does not expose --allow-small-fonts
    default_issues = validate.validate_svg(small_path)
    assert default_issues
    assert all(e.code == "FM-01" for e in default_issues)
    assert check(capsys, 1, "svg", small_path)
    check(capsys, 2, "svg", small_path, "--allow-small-fonts")

    # Python API allow_small_fonts=True bypasses FM-01 while keeping other guards active
    assert validate.validate_svg(small_path, allow_small_fonts=True) == []
    assert validate.validate_svg(svg_dir, allow_small_fonts=True) == []

    unsafe_small = write(
        tmp_path / "unsafe.svg",
        svg('<style>.a{font-size:8px; filter:blur(1px)}</style><text font-size="8">x</text>'),
    )
    assert [(e.code, e.path) for e in validate.validate_svg(unsafe_small, allow_small_fonts=True)] == [
        ("FM-08", "/svg/style")]

    # collect_small_font_warnings collects every small font declaration (single file & directory)
    expected = [
        {
            "file": str(small_path),
            "path": "/svg/@font-size",
            "font_size": "9px",
            "size_px": 9.0,
            "unit": "px",
            "message": "Font size '9px' is below minimum 12px/12pt",
        },
        {
            "file": str(small_path),
            "path": "/svg/@style",
            "font_size": "11px",
            "size_px": 11.0,
            "unit": "px",
            "message": "Font size '11px' is below minimum 12px/12pt",
        },
        {
            "file": str(small_path),
            "path": "/svg/style",
            "font_size": "8px",
            "size_px": 8.0,
            "unit": "px",
            "message": "Font size '8px' is below minimum 12px/12pt",
        },
        {
            "file": str(small_path),
            "path": "/svg/style",
            "font_size": "10pt !important",
            "size_px": 10.0,
            "unit": "pt",
            "message": "Font size '10pt !important' is below minimum 12px/12pt",
        },
        {
            "file": str(small_path),
            "path": "/svg/g/@font-size",
            "font_size": "10pt",
            "size_px": 10.0,
            "unit": "pt",
            "message": "Font size '10pt' is below minimum 12px/12pt",
        },
        {
            "file": str(small_path),
            "path": "/svg/g/@style",
            "font_size": "9.5px",
            "size_px": 9.5,
            "unit": "px",
            "message": "Font size '9.5px' is below minimum 12px/12pt",
        },
        {
            "file": str(small_path),
            "path": "/svg/g/text[1]/@font-size",
            "font_size": "7",
            "size_px": 7.0,
            "unit": "px",
            "message": "Font size '7' is below minimum 12px/12pt",
        },
        {
            "file": str(small_path),
            "path": "/svg/g/text[1]/@style",
            "font_size": "11.5px",
            "size_px": 11.5,
            "unit": "px",
            "message": "Font size '11.5px' is below minimum 12px/12pt",
        },
        {
            "file": str(small_path),
            "path": "/svg/g/text[1]/tspan/@font-size",
            "font_size": "10px",
            "size_px": 10.0,
            "unit": "px",
            "message": "Font size '10px' is below minimum 12px/12pt",
        },
        {
            "file": str(small_path),
            "path": "/svg/g/text[1]/textPath/@font-size",
            "font_size": "11pt",
            "size_px": 11.0,
            "unit": "pt",
            "message": "Font size '11pt' is below minimum 12px/12pt",
        },
    ]
    assert validate.collect_small_font_warnings(small_path) == expected
    assert validate.collect_small_font_warnings(clean_path) == []
    assert validate.collect_small_font_warnings(svg_dir) == expected

    empty_svg_dir = tmp_path / "empty_svgs"
    empty_svg_dir.mkdir()
    assert validate.collect_small_font_warnings(empty_svg_dir) == []
    with pytest.raises(FileNotFoundError):
        validate.collect_small_font_warnings(tmp_path / "missing.svg")


def test_svg_image_magic_bytes_and_webp_rejection(tmp_path, capsys):
    assert ".webp" not in validate.ALLOWED_IMAGE_SUFFIXES
    assert ".bmp" in validate.ALLOWED_IMAGE_SUFFIXES

    svg_dir = tmp_path / "04_slides"
    assets_dir = svg_dir / "assets"
    assets_dir.mkdir(parents=True)

    # Valid WebP file with .webp suffix must be rejected
    write_raster(assets_dir / "real.webp", "WEBP")
    # WebP bytes disguised as .jpg and .png must be rejected
    write_raster(assets_dir / "disguised.jpg", "WEBP")
    write_raster(assets_dir / "disguised.png", "WEBP")
    # Corrupted / plain-text payloads disguised as .png and .jpg must be rejected
    write(assets_dir / "corrupt.png", "not-a-real-png-payload")
    write(assets_dir / "corrupt.jpg", "<html>not jpeg</html>")

    bad_files = [
        "assets/real.webp",
        "assets/disguised.jpg",
        "assets/disguised.png",
        "assets/corrupt.png",
        "assets/corrupt.jpg",
    ]
    for idx, href in enumerate(bad_files, start=1):
        bad_slide = write(svg_dir / f"slide_{idx:02d}.svg", svg(f'<image href="{href}"/>'))
        assert check(capsys, 1, "svg", bad_slide) == [("IMAGE", "/svg/image/@href", idx)], href


def test_svg_canvas_bounds_fm01_blocking(tmp_path, capsys, spec):
    cases = [
        ('<text x="-25" y="100" font-size="20" fill="#111111">Left out</text>', "x="),
        ('<text x="1940" y="100" font-size="20" fill="#111111">Right out</text>', "x="),
        ('<text x="100" y="-5" font-size="20" fill="#111111">Top out</text>', "y="),
        ('<text x="100" y="1100" font-size="20" fill="#111111">Bottom out</text>', "y="),
        ('<g transform="translate(1850, 0)"><text x="100" y="100" font-size="20" fill="#111111">Shifted</text></g>', "x="),
        ('<text x="1800" y="100" font-size="28" fill="#111111">Very long overflowing heading text</text>', "overflows"),
        ('<text x="-30" y="100">No explicit font size</text>', "x="),
    ]
    for idx, (body, snippet) in enumerate(cases, 1):
        path = write(tmp_path / f"slide_{idx:02d}.svg", svg(body))
        issues = validate.validate_svg(path)
        assert any(i.code == "FM-01" and snippet in i.message for i in issues), (body, issues)

    # Conservative no-false-positive cases: near margin, complex transform, and multi-slide spec match
    safe_svg = svg(
        '<rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>'
        '<text x="1820" y="1040" font-size="16" fill="#111111">Page 01</text>'
        '<g transform="rotate(90 100 100)"><text x="-50" y="100" font-size="16" fill="#111111">Rotated</text></g>'
        '<g transform="matrix(1 0 0 1 2000 0)"><text x="10" y="100" font-size="16" fill="#111111">Matrix</text></g>'
    )
    safe_path = write(tmp_path / "slide_99.svg", safe_svg)
    assert check(capsys, 0, "svg", safe_path) == []

    clean_slides = tmp_path / "clean_deck" / "04_slides"
    clean_slides.mkdir(parents=True)
    write(
        clean_slides / "slide_01.svg",
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" width="1280" height="720">'
        '<rect x="0" y="0" width="1280" height="720" fill="#F8FAFC"/>'
        '<text x="72" y="96" font-size="32" fill="#0F172A">Quarterly Review</text>'
        '</svg>',
    )
    spec["canvas"] = {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"}
    clean_spec = write(tmp_path / "clean_deck" / "03_spec.json", spec)
    assert validate.validate_svg(clean_slides, spec=clean_spec) == []


def test_svg_low_contrast_fm04_blocking(tmp_path, capsys):
    bad_cases = [
        # Dark blue / crimson on near-black canvas
        '<rect x="0" y="0" width="1920" height="1080" fill="#0B0C10"/>'
        '<text x="100" y="120" font-size="24" fill="#0027FF">Low contrast blue</text>',
        '<rect x="0" y="0" width="1920" height="1080" fill="#0B0C10"/>'
        '<text x="100" y="120" font-size="24" fill="#A80C29">Low contrast red</text>',
        # Light text on white enclosing card
        '<rect x="0" y="0" width="1920" height="1080" fill="#0B0C10"/>'
        '<rect x="80" y="80" width="600" height="300" fill="#FFFFFF"/>'
        '<text x="120" y="150" font-size="22" fill="#EEEEEE">Invisible on white card</text>',
        # Distant decorative circle does not mask low-contrast text elsewhere
        '<rect x="0" y="0" width="1920" height="1080" fill="#0B0C10"/>'
        '<circle cx="1700" cy="900" r="40" fill="#FFFFFF"/>'
        '<text x="100" y="120" font-size="24" fill="#0027FF">Still low contrast</text>',
    ]
    for idx, body in enumerate(bad_cases, 1):
        path = write(tmp_path / f"bad_{idx:02d}.svg", svg(body))
        issues = validate.validate_svg(path)
        assert any(i.code == "FM-04" for i in issues), (body, issues)

    # Zero-false-positive cases: high contrast, translucent bg, gradient bg, image bg
    write_raster(tmp_path / "bg.png", "PNG")
    ok_svg = svg(
        '<defs><linearGradient id="g"><stop offset="0%" stop-color="#0B0C10"/>'
        '<stop offset="100%" stop-color="#FFFFFF"/></linearGradient></defs>'
        '<rect x="0" y="0" width="1920" height="1080" fill="#F8FAFC"/>'
        '<rect x="80" y="80" width="400" height="80" rx="10" fill="#1E3A8A"/>'
        '<text x="110" y="130" font-size="22" fill="#FFFFFF">White on dark badge</text>'
        '<rect x="80" y="200" width="400" height="80" fill="#0B0C10" opacity="0.5"/>'
        '<text x="110" y="250" font-size="22" fill="#0027FF">Translucent bg skipped</text>'
        '<rect x="80" y="320" width="400" height="80" fill="url(#g)"/>'
        '<text x="110" y="370" font-size="22" fill="#0027FF">Gradient bg skipped</text>'
        '<image x="80" y="440" width="400" height="80" href="bg.png"/>'
        '<text x="110" y="490" font-size="22" fill="#0027FF">Image bg skipped</text>'
    )
    ok_path = write(tmp_path / "ok_contrast.svg", ok_svg)
    assert check(capsys, 0, "svg", ok_path) == []


def test_collect_svg_static_warnings(tmp_path):
    # FM-02 occlusion (non-blocking)
    occluded = write(tmp_path / "slide_01.svg", svg(
        '<rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>'
        '<text x="100" y="200" font-size="24" fill="#0F172A">Occluded heading</text>'
        '<rect x="90" y="170" width="260" height="50" fill="#1E3A8A"/>'
        '<text x="100" y="320" font-size="24" fill="#0F172A">Line crossed</text>'
        '<line x1="80" y1="312" x2="350" y2="312" stroke="#DC2626" stroke-width="4"/>'
        # Non-occluding: fill="none" border and low-opacity wash
        '<text x="100" y="450" font-size="24" fill="#0F172A">Safe framed text</text>'
        '<rect x="80" y="410" width="400" height="80" fill="none" stroke="#CBD5E1" stroke-width="2"/>'
        '<rect x="80" y="410" width="400" height="80" fill="#1E3A8A" opacity="0.2"/>'
    ))
    assert validate.validate_svg(occluded) == []
    w1 = validate.collect_svg_static_warnings(occluded)
    fm02 = [w for w in w1 if w["code"] == "FM-02"]
    assert len(fm02) == 2
    assert all(w["slide_number"] == 1 and w["file"] == str(occluded) for w in fm02)

    # FM-01 card overflow (non-blocking)
    card_overflow = write(tmp_path / "slide_02.svg", svg(
        '<rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>'
        '<rect x="100" y="100" width="200" height="120" fill="#F1F5F9"/>'
        '<text x="120" y="160" font-size="20" fill="#0F172A">This text is way too wide for a 200px card</text>'
        '<rect x="500" y="100" width="300" height="120" fill="#F1F5F9"/>'
        '<text x="520" y="160" font-size="18" fill="#0F172A">Fits neatly</text>'
    ))
    assert validate.validate_svg(card_overflow) == []
    w2 = validate.collect_svg_static_warnings(card_overflow)
    fm01 = [w for w in w2 if w["code"] == "FM-01"]
    assert len(fm01) == 1 and fm01[0]["slide_number"] == 2

    # FM-06 density (>28 texts) and vector overload (>60 paths)
    many_texts = "".join(
        f'<text x="100" y="{60 + i * 25}" font-size="14" fill="#0F172A">Item {i}</text>'
        for i in range(30)
    )
    many_paths = "".join(
        f'<path d="M {1000 + i} 100 L {1005 + i} 105" stroke="#94A3B8" fill="none"/>'
        for i in range(65)
    )
    dense = write(tmp_path / "slide_03.svg", svg(
        '<rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>' + many_texts + many_paths
    ))
    assert validate.validate_svg(dense) == []
    w3 = validate.collect_svg_static_warnings(dense)
    fm06 = [w for w in w3 if w["code"] == "FM-06"]
    assert len(fm06) == 2 and all(w["slide_number"] == 3 for w in fm06)

    # Clean well-framed slide: 0 FM-01 and 0 FM-02 warnings
    clean_slide = write(
        tmp_path / "slide_04.svg",
        svg(
            '<rect x="0" y="0" width="1920" height="1080" fill="#F8FAFC"/>'
            '<rect x="80" y="180" width="800" height="260" rx="12" fill="#FFFFFF" stroke="#CBD5E1"/>'
            '<text x="112" y="250" font-size="28" fill="#0F172A">Clean card heading</text>'
            '<text x="112" y="310" font-size="20" fill="#334155">Readable body copy fitting comfortably inside its card.</text>'
        ),
    )
    clean_warnings = validate.collect_svg_static_warnings(clean_slide)
    assert not any(w["code"] in {"FM-01", "FM-02"} for w in clean_warnings)


def test_outline_single_source_warning(tmp_path, capsys, outline):
    deck_dir = tmp_path / "single_src_deck"
    sources = deck_dir / "01_sources"
    sources.mkdir(parents=True)
    write(sources / "manifest.json", {"sources": [{"id": "S01"}]})
    outline_path = write(deck_dir / "02_outline.json", outline)

    # validate_outline() still returns [] (non-blocking)
    assert validate.validate_outline(outline_path) == []
    warnings = validate.collect_outline_warnings(outline_path)
    assert len(warnings) == 1 and warnings[0]["code"] == "SINGLE_SOURCE_WARNING"

    # CLI --json: ok=True, exit 0, warnings populated
    assert validate.main(["outline", str(outline_path), "--json"]) == 0
    out = capsys.readouterr()
    assert not out.err
    payload = json.loads(out.out)
    assert payload["ok"] is True and payload["errors"] == []
    assert [w["code"] for w in payload["warnings"]] == ["SINGLE_SOURCE_WARNING"]

    # CLI human mode: exit 0, WARNING on stderr, OK on stdout
    assert validate.main(["outline", str(outline_path)]) == 0
    out = capsys.readouterr()
    assert "OK " in out.out
    assert "WARNING:" in out.err and "SINGLE_SOURCE_WARNING" in out.err

    # Empty 00_raw with only .gitkeep still triggers warning
    raw_dir = deck_dir / "00_raw"
    raw_dir.mkdir()
    (raw_dir / ".gitkeep").write_text("", encoding="utf-8")
    assert len(validate.collect_outline_warnings(outline_path)) == 1

    # Adding a real file to 00_raw suppresses the warning
    (raw_dir / "notes.md").write_text("# raw", encoding="utf-8")
    assert validate.collect_outline_warnings(outline_path) == []
    assert validate.main(["outline", str(outline_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["warnings"] == []

    # Removing 00_raw file and having 2 sources also suppresses the warning
    (raw_dir / "notes.md").unlink()
    write(sources / "manifest.json", {"sources": [{"id": "S01"}, {"id": "S02"}]})
    assert validate.collect_outline_warnings(outline_path) == []


def test_qa_schema_accepts_with_and_without_static_warnings(capsys, qa_deck):
    deck_dir, _, report_path, data = qa_deck
    # Without static_warnings -> valid
    assert "static_warnings" not in data
    assert check(capsys, 0, "qa", deck_dir, "--allow-pending") == []

    # With valid static_warnings -> valid
    data["static_warnings"] = [
        {"slide_number": 1, "file": "04_slides/slide_01.svg", "code": "FM-02",
         "message": "Possible occlusion", "path": "/svg/rect[2]"},
        {"slide_number": None, "code": "FM-06", "message": "Dense slide"},
    ]
    write(report_path, data)
    assert check(capsys, 0, "qa", deck_dir, "--allow-pending") == []

    # Invalid static_warnings code -> rejected by schema
    data["static_warnings"] = [{"slide_number": 1, "code": "FM-99", "message": "bad"}]
    write(report_path, data)
    issues = check(capsys, 1, "qa", deck_dir)
    assert any(code == "SCHEMA_enum" for code, _, _ in issues)


# --- Issue #4: dual-track media acquisition contract ---------------------------


@pytest.mark.parametrize("pattern", ["hero_photo", "split_media", "editorial_feature"])
def test_media_layout_pattern_requires_image_slot(tmp_path, capsys, spec, pattern):
    spec["slides"][1]["layout_pattern"] = pattern
    path = write(tmp_path / "03_spec.json", spec)
    assert check(capsys, 1, "spec", path) == [("IMAGE_SLOT_REQUIRED", "$.slides[1].image_slot", 2)]
    spec["slides"][1]["image_slot"] = dict(prompt="A photo", aspect_ratio="16:9",
                                           fallback_mode="vector_only")
    check(capsys, 0, "spec", write(tmp_path / "03_spec.json", spec))


def test_non_media_layout_pattern_does_not_require_image_slot(tmp_path, capsys, spec):
    spec["slides"][1]["layout_pattern"] = "grid_cards"
    check(capsys, 0, "spec", write(tmp_path / "03_spec.json", spec))


def test_spec_image_slot_accepts_acquisition_fields_and_stays_backward_compatible(
    tmp_path, capsys, spec
):
    # Legacy slot (only the three required fields) still validates.
    spec["slides"][0]["image_slot"] = dict(prompt="p", aspect_ratio="4:3", fallback_mode="vector_only")
    check(capsys, 0, "spec", write(tmp_path / "03_spec.json", spec))
    spec["slides"][0]["image_slot"].update(
        acquisition_mode="web_photo", source_url="https://example.com/a.jpg",
        credit="Jane / CC BY", watermark_checked=True, resolved_asset_path="04_slides/assets/x.png")
    check(capsys, 0, "spec", write(tmp_path / "03_spec.json", spec))
    spec["slides"][0]["image_slot"]["acquisition_mode"] = "stock_magic"
    assert check(capsys, 1, "spec", write(tmp_path / "03_spec.json", spec))[0][0] == "SCHEMA_enum"
    spec["slides"][0]["image_slot"]["acquisition_mode"] = "template_asset"
    spec["slides"][0]["image_slot"]["watermark_checked"] = "yes"
    assert check(capsys, 1, "spec", write(tmp_path / "03_spec.json", spec))[0][0] == "SCHEMA_type"


@pytest.mark.parametrize("strategy", [
    dict(web_photo_count=3, ai_generate_count=0, vector_diagram_count=5,
         principles="Prefer real photos for people and places"),
    dict(principles=["Real photos first", "No watermarked stock"]),
    dict(),
])
def test_outline_visual_strategy_optional_and_valid(tmp_path, capsys, outline, strategy):
    check(capsys, 0, "outline", write(tmp_path / "02_outline.json", outline))  # legacy: absent
    outline["visual_strategy"] = strategy
    check(capsys, 0, "outline", write(tmp_path / "02_outline.json", outline))


@pytest.mark.parametrize("strategy", [
    dict(web_photo_count=-1), dict(ai_generate_count=1.5), dict(unknown_field=1),
    dict(principles=5), dict(principles=[1, 2]),
])
def test_outline_visual_strategy_rejects_invalid(tmp_path, capsys, outline, strategy):
    outline["visual_strategy"] = strategy
    assert check(capsys, 1, "outline", write(tmp_path / "02_outline.json", outline))


# --- V3-1: MONOTONOUS_MOTION_WARNING ---


def _motion_spec(spec, *, slide_count=6, **motion):
    spec["slides"] = [
        dict(slide_number=i, output_svg=f"slide_{i:02}.svg", layout_pattern="grid",
             speaker_notes="Explain why the change matters to the team.",
             action_title="Make a change", blocks=[dict(block_id="first", kind="kpi", content={})])
        for i in range(1, slide_count + 1)
    ]
    spec["motion"] = dict(default_transition="fade", default_animation="entrance_fade", **motion)
    return spec


def test_monotonous_motion_warning_is_non_blocking(tmp_path, capsys, spec):
    path = write(tmp_path / "03_spec.json", _motion_spec(spec))
    assert validate.validate_spec(path) == []
    warnings = validate.collect_spec_warnings(path)
    assert [w["code"] for w in warnings] == ["MONOTONOUS_MOTION_WARNING"]
    assert warnings[0]["path"] == "$.motion" and warnings[0]["file"] == str(path)

    assert validate.main(["spec", str(path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True and payload["errors"] == []
    assert [w["code"] for w in payload["warnings"]] == ["MONOTONOUS_MOTION_WARNING"]

    assert validate.main(["spec", str(path)]) == 0
    out = capsys.readouterr()
    assert "OK " in out.out and "MONOTONOUS_MOTION_WARNING" in out.err


def test_monotonous_motion_warning_suppressed_by_variety_or_small_decks(tmp_path, spec):
    base = _motion_spec(spec)
    path = write(tmp_path / "03_spec.json", base)
    assert len(validate.collect_spec_warnings(path)) == 1

    varied = json.loads(json.dumps(base))
    varied["slides"][0]["transition"] = "push"
    assert validate.collect_spec_warnings(write(tmp_path / "a.json", varied)) == []

    varied = json.loads(json.dumps(base))
    varied["slides"][2]["animation"] = "entrance_fly"
    assert validate.collect_spec_warnings(write(tmp_path / "b.json", varied)) == []

    varied = json.loads(json.dumps(base))
    varied["slides"][1]["group_animations"] = {"card-1": {"effect": "entrance_zoom"}}
    assert validate.collect_spec_warnings(write(tmp_path / "c.json", varied)) == []

    small = _motion_spec(json.loads(json.dumps(base)), slide_count=5)
    assert validate.collect_spec_warnings(write(tmp_path / "d.json", small)) == []

    inactive = json.loads(json.dumps(base))
    inactive["motion"] = dict(default_transition="none", default_animation="none")
    assert validate.collect_spec_warnings(write(tmp_path / "e.json", inactive)) == []

    legacy = json.loads(json.dumps(base))
    del legacy["motion"]
    assert validate.collect_spec_warnings(write(tmp_path / "f.json", legacy)) == []
    assert validate.collect_spec_warnings(write(tmp_path / "g.json", "not json")) == []


def test_short_notes_warning_without_motion_and_at_character_boundary(tmp_path, capsys, spec):
    slides = spec["slides"]
    slides[1]["speaker_notes"] = "  " + "字" * 24 + "\n"
    slides[2]["speaker_notes"] = "字" * 25
    slides[3]["speaker_notes"] = "A" + " " * 30 + "B"
    path = write(tmp_path / "03_spec.json", spec)
    assert validate.main(["spec", str(path), "--json"]) == 0
    warnings = json.loads(capsys.readouterr().out)["warnings"]
    assert [(w["code"], w["slide_number"], w["path"]) for w in warnings] == [
        ("SHORT_SPEAKER_NOTES_WARNING", i + 1, f"$.slides[{i}].speaker_notes") for i in (0, 1, 3)
    ]


def test_notes_exempt_structural_layouts_and_coexist_with_motion(tmp_path, spec):
    data = _motion_spec(spec)
    for slide, layout in zip(data["slides"], ["Cover", "hero_cover", "toc", "section_divider", "ending", "grid"]):
        slide["layout_pattern"] = layout
        del slide["speaker_notes"]
    warnings = validate.collect_spec_warnings(write(tmp_path / "03_spec.json", data))
    assert [w["code"] for w in warnings] == ["MONOTONOUS_MOTION_WARNING", "SHORT_SPEAKER_NOTES_WARNING"]
    assert warnings[1]["slide_number"] == 6


def test_notes_exempt_structural_pages_from_outline(tmp_path, capsys, spec, outline):
    path = write(tmp_path / "03_spec.json", spec)
    outline_path = write(tmp_path / "02_outline.json", outline)
    assert validate.main(["spec", str(path), "--outline", str(outline_path), "--allow-unapproved", "--json"]) == 0
    warnings = json.loads(capsys.readouterr().out)["warnings"]
    assert [(w["code"], w["slide_number"]) for w in warnings] == [("SHORT_SPEAKER_NOTES_WARNING", 2)]


# --- V3-2: TEMPLATE_GROUNDING ---------------------------------------------------


def _grounding_spec(template_dir="brand", with_refs=True):
    slides = [dict(slide_number=1, output_svg="slide_01.svg")]
    if with_refs:
        slides[0]["element_refs"] = ["elements/el_abc.svg"]
    return dict(theme=dict(source_type="user_template", template_dir=template_dir), slides=slides)


def _plain_svg(extra=""):
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">'
            f'<rect x="0" y="0" width="1280" height="720" fill="#FFFFFF"/>{extra}</svg>')


def test_template_name_leak_cli_and_qa_report(qa_deck, capsys, spec):
    from scripts import render_qa

    deck, _, report_path, report = qa_deck
    slides = deck / "04_slides"
    slides.mkdir()
    spec["theme"].update(source_type="user_template", template_dir="内部模板")
    spec["slides"][0]["layout_pattern"] = "hero_cover"
    spec_path = write(deck / "03_spec.json", spec)
    path = write(slides / "slide_01.svg", _plain_svg(
        '<defs><text>内部模板</text></defs><g data-template-ref="内部模板/el_abc">'
        '<text x="80" y="50">来自内部<tspan>模板</tspan>的标题</text></g>'))
    assert validate.main(["svg", str(slides), "--spec", str(spec_path), "--json"]) == 0
    warnings = json.loads(capsys.readouterr().out)["warnings"]
    assert [(w["code"], w["slide_number"], w["path"]) for w in warnings] == [
        ("TEMPLATE_NAME_LEAK_WARNING", 1, "/svg/g/text")]
    assert "内部模板" in warnings[0]["message"]
    assert validate.main(["svg", str(path), "--spec", str(spec_path)]) == 0
    assert "TEMPLATE_NAME_LEAK_WARNING" in capsys.readouterr().err
    report["static_warnings"] = render_qa._collect_static_warnings(deck, True)
    assert report["static_warnings"] == warnings
    write(report_path, report)
    assert check(capsys, 0, "qa", deck, "--allow-pending") == []


def test_template_name_leak_only_checks_user_template_body_text(tmp_path):
    spec = _grounding_spec(with_refs=False)
    path = write(tmp_path / "slide_01.svg", _plain_svg(
        '<defs><text>brand</text></defs><g data-template-ref="brand/el_1"><text>Public</text></g>'))
    assert validate.collect_svg_static_warnings(path, spec=spec) == []
    write(path, _plain_svg('<text>brand</text>'))
    assert validate.collect_svg_static_warnings(path) == []
    for nested in ("assets/brand/", "assets\\brand"):
        warnings = validate.collect_svg_static_warnings(path, spec=_grounding_spec(nested, with_refs=False))
        assert [w["code"] for w in warnings] == ["TEMPLATE_NAME_LEAK_WARNING"]
    spec["theme"]["source_type"] = "builtin_style"
    assert validate.collect_svg_static_warnings(path, spec=spec) == []


def test_grounding_warns_when_template_refs_unused(tmp_path):
    slides = tmp_path / "04_slides"
    slides.mkdir()
    write(slides / "slide_01.svg", _plain_svg())
    spec_path = write(tmp_path / "03_spec.json", _grounding_spec())
    for spec in (spec_path, str(spec_path), _grounding_spec()):
        found = validate.collect_svg_static_warnings(slides, spec=spec, templates_root=tmp_path)
        assert [w["code"] for w in found] == ["UNUSED_TEMPLATE_REF_WARNING"]
        assert found[0]["slide_number"] == 1 and found[0]["path"] == "$.slides[0].element_refs[0]"
    # backward compatible without spec
    assert validate.collect_svg_static_warnings(slides) == []


def test_grounding_requires_same_page_marker_even_when_asset_matches(tmp_path):
    slides = tmp_path / "04_slides"
    slides.mkdir()
    svg_path = write(slides / "slide_01.svg", _plain_svg())
    spec = _grounding_spec()
    assert validate.collect_svg_static_warnings(
        slides, spec=_grounding_spec(with_refs=False), templates_root=tmp_path) == []
    other = _grounding_spec()
    other["theme"]["source_type"] = "builtin_style"
    assert validate.collect_svg_static_warnings(slides, spec=other, templates_root=tmp_path) == []
    # Unreferenced matching bytes cannot prove use of this element.
    (tmp_path / "brand" / "assets").mkdir(parents=True)
    write_raster(tmp_path / "brand" / "assets" / "img_1.png")
    (slides / "assets").mkdir()
    write_raster(slides / "assets" / "copied.png")
    assert len(validate.collect_svg_static_warnings(slides, spec=spec, templates_root=tmp_path)) == 1
    (slides / "assets" / "copied.png").unlink()
    assert len(validate.collect_svg_static_warnings(slides, spec=spec, templates_root=tmp_path)) == 1
    # data-template-ref on any element
    write(svg_path, _plain_svg('<g><g data-template-ref="brand/el_abc"/></g>'))
    assert validate.collect_svg_static_warnings(slides, spec=spec, templates_root=tmp_path) == []


def test_grounding_warning_is_accepted_by_qa_schema(capsys, qa_deck):
    deck_dir, _, report_path, data = qa_deck
    data["static_warnings"] = [
        {"slide_number": None, "file": "03_spec.json", "code": "UNUSED_TEMPLATE_REF_WARNING",
         "message": "x", "path": "$.slides"},
        {"slide_number": 1, "code": "FM-05", "message": "sparse"},
    ]
    write(report_path, data)
    assert check(capsys, 0, "qa", deck_dir, "--allow-pending") == []


@pytest.mark.parametrize("value", ["templates/brand", "Templates\\brand"])
def test_check_template_refs_rejects_templates_prefix(tmp_path, spec, value):
    spec["theme"].update(source_type="user_template", template_dir=value)
    (tmp_path / "brand").mkdir()
    issues = validate.check_template_refs(Path("spec.json"), spec, tmp_path)
    assert [i.code for i in issues] == ["TEMPLATE_DIR"]
    assert "relative to templates/" in issues[0].message


# --- Issue #8 (V3-3): tspan font-size width, FM-05, FM-06, outline warnings ---


def test_tspan_font_size_override_width_no_false_positive_fm01(tmp_path):
    # Single-line <text> with large parent font-size and small <tspan> near right canvas edge
    single_ok = write(tmp_path / "slide_01.svg", svg(
        '<rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>'
        '<text x="1500" y="120" font-size="64" fill="#0F172A">'
        '98% <tspan font-size="14">uptime across all regions</tspan></text>'
        # Enclosing card (width 320): small inline-style tspan fits neatly
        '<rect x="100" y="200" width="320" height="120" fill="#F1F5F9"/>'
        '<text x="120" y="270" font-size="48" fill="#0F172A">'
        '42% <tspan style="font-size: 14px">year-over-year growth</tspan></text>'
    ))
    assert validate.validate_svg(single_ok) == []
    assert [w for w in validate.collect_svg_static_warnings(single_ok) if w["code"] == "FM-01"] == []

    # Multiline <text> with small-font second <tspan> near canvas edge and inside a card
    multi_ok = write(tmp_path / "slide_02.svg", svg(
        '<rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>'
        '<text x="1600" y="120" font-size="56" fill="#0F172A">'
        '<tspan x="1600">KPI</tspan>'
        '<tspan x="1600" dy="36" font-size="14">Quarterly reliability metric</tspan></text>'
        '<rect x="100" y="200" width="280" height="140" fill="#F1F5F9"/>'
        '<text x="120" y="260" font-size="48" fill="#0F172A">'
        '<tspan x="120">99%</tspan>'
        '<tspan x="120" dy="32" style="font-size: 14px">uptime SLA target met</tspan></text>'
    ))
    assert validate.validate_svg(multi_ok) == []
    assert [w for w in validate.collect_svg_static_warnings(multi_ok) if w["code"] == "FM-01"] == []

    # Genuine overflow with large <tspan> is still caught
    single_overflow = write(tmp_path / "slide_03.svg", svg(
        '<rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>'
        '<text x="1750" y="120" font-size="64" fill="#0F172A">'
        '98% <tspan font-size="48">still overflows canvas edge</tspan></text>'
    ))
    assert any(i.code == "FM-01" for i in validate.validate_svg(single_overflow))

    multi_card_overflow = write(tmp_path / "slide_04.svg", svg(
        '<rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>'
        '<rect x="100" y="200" width="200" height="140" fill="#F1F5F9"/>'
        '<text x="120" y="260" font-size="48" fill="#0F172A">'
        '<tspan x="120">99%</tspan>'
        '<tspan x="120" dy="32" font-size="24">this second line is still way too wide</tspan></text>'
    ))
    assert validate.validate_svg(multi_card_overflow) == []
    fm01 = [w for w in validate.collect_svg_static_warnings(multi_card_overflow) if w["code"] == "FM-01"]
    assert len(fm01) == 1 and fm01[0]["slide_number"] == 4


def test_collect_svg_static_warnings_fm05_underfill_and_exemptions(tmp_path):
    slides_dir = tmp_path / "04_slides"
    slides_dir.mkdir()
    write_raster(slides_dir / "photo.png", "PNG")

    sparse_svg = svg(
        '<rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>'
        '<text x="100" y="140" font-size="28" fill="#0F172A">Short heading only</text>'
    )
    rich_svg = svg(
        '<rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>'
        '<text x="100" y="140" font-size="24" fill="#0F172A">'
        'This slide carries enough substantive text to exceed forty visible characters.</text>'
    )
    image_svg = svg(
        '<rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>'
        '<image x="100" y="100" width="600" height="400" href="photo.png"/>'
        '<text x="100" y="560" font-size="24" fill="#0F172A">Caption</text>'
    )

    # 1: sparse content (triggers FM-05)
    # 2: rich content (>= 40 chars, ok)
    # 3: sparse text + <image> (ok)
    # 4..7: exempt via layout_pattern / page_type (cover, TOC, section_divider, ending)
    # 8..10: exempt via block kind (quote, svg_chart, svg_diagram)
    slide_specs = [
        dict(slide_number=1, output_svg="slide_01.svg", layout_pattern="grid",
             blocks=[dict(block_id="b1", kind="bullets", content={})]),
        dict(slide_number=2, output_svg="slide_02.svg", layout_pattern="grid",
             blocks=[dict(block_id="b1", kind="bullets", content={})]),
        dict(slide_number=3, output_svg="slide_03.svg", layout_pattern="split_media",
             blocks=[dict(block_id="b1", kind="bullets", content={})]),
        dict(slide_number=4, output_svg="slide_04.svg", layout_pattern="Cover", blocks=[]),
        dict(slide_number=5, output_svg="slide_05.svg", layout_pattern="grid", page_type="toc", blocks=[]),
        dict(slide_number=6, output_svg="slide_06.svg", layout_pattern="section_divider", blocks=[]),
        dict(slide_number=7, output_svg="slide_07.svg", layout_pattern="ending", blocks=[]),
        dict(slide_number=8, output_svg="slide_08.svg", layout_pattern="editorial",
             blocks=[dict(block_id="q1", kind="quote", content={})]),
        dict(slide_number=9, output_svg="slide_09.svg", layout_pattern="data",
             blocks=[dict(block_id="c1", kind="svg_chart", content={})]),
        dict(slide_number=10, output_svg="slide_10.svg", layout_pattern="diagram",
             blocks=[dict(block_id="d1", kind="svg_diagram", content={})]),
    ]
    for s in slide_specs:
        body = rich_svg if s["slide_number"] == 2 else (image_svg if s["slide_number"] == 3 else sparse_svg)
        write(slides_dir / s["output_svg"], body)

    spec_dict = dict(theme=dict(source_type="builtin_style"), slides=slide_specs)
    spec_path = write(tmp_path / "03_spec.json", spec_dict)

    assert validate.validate_svg(slides_dir) == []
    for spec_arg in (spec_dict, spec_path):
        warnings = validate.collect_svg_static_warnings(slides_dir, spec=spec_arg)
        fm05 = [w for w in warnings if w["code"] == "FM-05"]
        assert len(fm05) == 1
        assert fm05[0]["slide_number"] == 1
        assert fm05[0]["path"] == "/svg"


def test_collect_svg_static_warnings_fm06_vector_overload(tmp_path):
    # > 40 <line> elements triggers 1 FM-06
    lines_only = write(tmp_path / "slide_01.svg", svg(
        '<rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>'
        + "".join(f'<line x1="100" y1="{40 + i * 20}" x2="1800" y2="{40 + i * 20}" stroke="#CBD5E1"/>'
                  for i in range(41))
    ))
    fm06_lines = [w for w in validate.collect_svg_static_warnings(lines_only) if w["code"] == "FM-06"]
    assert len(fm06_lines) == 1 and fm06_lines[0]["slide_number"] == 1

    # > 75 basic shapes (individually below line/path limits) triggers 1 FM-06
    shapes_only = write(tmp_path / "slide_02.svg", svg(
        "".join(f'<rect x="{10 + i * 20}" y="100" width="10" height="10" fill="#94A3B8"/>' for i in range(26))
        + "".join(f'<circle cx="{10 + i * 20}" cy="200" r="4" fill="#94A3B8"/>' for i in range(25))
        + "".join(f'<polygon points="{10 + i * 20},300 {15 + i * 20},310 {5 + i * 20},310" fill="#94A3B8"/>'
                  for i in range(25))
    ))
    fm06_shapes = [w for w in validate.collect_svg_static_warnings(shapes_only) if w["code"] == "FM-06"]
    assert len(fm06_shapes) == 1 and fm06_shapes[0]["slide_number"] == 2

    # Combined overload (> 40 lines AND > 60 paths AND > 75 basic shapes) emits AT MOST 1 vector FM-06
    combined = write(tmp_path / "slide_03.svg", svg(
        "".join(f'<line x1="100" y1="{10 + i * 10}" x2="500" y2="{10 + i * 10}" stroke="#CBD5E1"/>'
                for i in range(45))
        + "".join(f'<path d="M {1000 + i} 100 L {1005 + i} 105" stroke="#94A3B8" fill="none"/>'
                  for i in range(65))
    ))
    fm06_combined = [w for w in validate.collect_svg_static_warnings(combined) if w["code"] == "FM-06"]
    assert len(fm06_combined) == 1 and fm06_combined[0]["slide_number"] == 3

    # Safe chart below all thresholds emits 0 FM-06
    safe_chart = write(tmp_path / "slide_04.svg", svg(
        '<rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>'
        + "".join(f'<line x1="100" y1="{100 + i * 30}" x2="1000" y2="{100 + i * 30}" stroke="#E2E8F0"/>'
                  for i in range(15))
        + "".join(f'<rect x="{120 + i * 50}" y="400" width="30" height="100" fill="#2563EB"/>'
                  for i in range(15))
        + "".join(f'<circle cx="{135 + i * 50}" cy="380" r="5" fill="#0F172A"/>' for i in range(15))
        + "".join(f'<path d="M {120 + i * 50} 380 L {140 + i * 50} 360" stroke="#0F172A" fill="none"/>'
                  for i in range(10))
    ))
    assert [w for w in validate.collect_svg_static_warnings(safe_chart) if w["code"] == "FM-06"] == []


def test_outline_warnings_six_plus_slides_single_source_and_zero_media(tmp_path, capsys, outline):
    def make_outline(count, visual_strategy=None):
        data = json.loads(json.dumps(outline))
        data["target_slide_count"] = count
        data["slides"] = [
            dict(slide_number=i, page_type="cover" if i == 1 else "content", section="A",
                 action_title=f"Slide {i} title", density="low", key_points=["Point"],
                 source_refs=[] if i == 1 else ["S01"])
            for i in range(1, count + 1)
        ]
        if visual_strategy is not None:
            data["visual_strategy"] = visual_strategy
        return data

    deck_dir = tmp_path / "six_slide_deck"
    sources = deck_dir / "01_sources"
    raw_dir = deck_dir / "00_raw"
    sources.mkdir(parents=True)
    raw_dir.mkdir(parents=True)
    write(sources / "manifest.json", {"sources": [{"id": "S01"}]})
    write(raw_dir / "brief.md", "# Single raw source")

    # >= 6 slides with 00_raw present and 1 source -> BOTH SINGLE_SOURCE_WARNING and ZERO_MEDIA_WARNING
    outline_path = write(deck_dir / "02_outline.json", make_outline(6))
    assert validate.validate_outline(outline_path) == []
    codes = [w["code"] for w in validate.collect_outline_warnings(outline_path)]
    assert codes == ["SINGLE_SOURCE_WARNING", "ZERO_MEDIA_WARNING"]

    # CLI --json stays non-blocking (exit 0, ok=True) with both warnings
    assert validate.main(["outline", str(outline_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True and payload["errors"] == []
    assert [w["code"] for w in payload["warnings"]] == ["SINGLE_SOURCE_WARNING", "ZERO_MEDIA_WARNING"]
    zero_warn = [w for w in payload["warnings"] if w["code"] == "ZERO_MEDIA_WARNING"][0]
    assert zero_warn["path"] == "$.visual_strategy" and zero_warn["file"] == str(outline_path)

    # Explicit 0/0 visual_strategy also triggers ZERO_MEDIA_WARNING
    write(outline_path, make_outline(6, dict(web_photo_count=0, ai_generate_count=0, vector_diagram_count=4)))
    assert "ZERO_MEDIA_WARNING" in [w["code"] for w in validate.collect_outline_warnings(outline_path)]

    # Adding web_photo_count > 0 or ai_generate_count > 0 clears ZERO_MEDIA_WARNING
    write(outline_path, make_outline(6, dict(web_photo_count=2, ai_generate_count=0)))
    assert [w["code"] for w in validate.collect_outline_warnings(outline_path)] == ["SINGLE_SOURCE_WARNING"]
    write(outline_path, make_outline(6, dict(web_photo_count=0, ai_generate_count=1)))
    assert [w["code"] for w in validate.collect_outline_warnings(outline_path)] == ["SINGLE_SOURCE_WARNING"]

    # Adding a 2nd source clears SINGLE_SOURCE_WARNING
    write(sources / "manifest.json", {"sources": [{"id": "S01"}, {"id": "S02"}]})
    assert validate.collect_outline_warnings(outline_path) == []

    # ZERO_MEDIA_WARNING still fires even when 01_sources/manifest.json is absent
    (sources / "manifest.json").unlink()
    write(outline_path, make_outline(6))
    assert [w["code"] for w in validate.collect_outline_warnings(outline_path)] == ["ZERO_MEDIA_WARNING"]

    # < 6 slides (5 slides) with 00_raw present and no visual_strategy -> 0 warnings
    write(sources / "manifest.json", {"sources": [{"id": "S01"}]})
    write(outline_path, make_outline(5))
    assert validate.collect_outline_warnings(outline_path) == []


def test_v5_01_version_boundary(tmp_path, capsys, outline, spec, qa_deck):
    deck, _, report_path, report = qa_deck
    outline["schema_version"] = spec["schema_version"] = report["schema_version"] = "1.1"
    op = write(deck / "02_outline.json", outline)
    sp = write(deck / "03_spec.json", spec)
    report["status"] = "pending_visual_review"
    write(report_path, report)
    check(capsys, 0, "outline", op)
    check(capsys, 0, "spec", sp, "--outline", op, "--allow-unapproved")
    check(capsys, 0, "qa", deck, "--allow-pending")
    report["status"] = "passed"
    for key in ("approval_basis", "page_reviews"):
        report.pop(key, None)
    write(report_path, report)
    errors = check(capsys, 1, "qa", deck, "--allow-pending")
    assert {"$.approval_basis", "$.page_reviews"} <= {e[1] for e in errors}
    report["status"] = "pending_visual_review"
    write(report_path, report)
    spec["schema_version"] = "1.0"
    write(sp, spec)
    write(deck / "qa_report.json", report)
    assert "VERSION_MISMATCH" in {e[0] for e in check(capsys, 1, "qa", deck, "--allow-pending")}
    for path, data in [(op, outline), (report_path, report)]:
        data["schema_version"] = "1.0"
        write(path, data)
    before = {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()}
    for kind, path in [("outline", op), ("spec", sp), ("qa", report_path)]:
        assert "LEGACY_READ_ONLY" in {e[0] for e in check(capsys, 1, kind, path)}
    assert before == {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()}
