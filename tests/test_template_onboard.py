"""Behavior tests for the PowerPoint template library and native reuse loop."""
import json
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches, Pt
import pytest

from scripts.ppt_master_runtime import convert_svgs_to_native_pptx
from scripts.smoke_svg_to_pptx import inspect_native_pptx
from scripts.template_onboard import extract_svg_inner_group, onboard_template

ROOT = Path(__file__).resolve().parents[1]


def cli(script, *args, status=0):
    result = subprocess.run([sys.executable, "-X", "utf8", ROOT / "scripts" / script, *args],
                            capture_output=True, encoding="utf-8")
    assert result.returncode == status, result.stdout + result.stderr
    return result


def fill(shape, color):
    shape.fill.solid()
    shape.fill.fore_color.rgb = RGBColor.from_string(color)


@pytest.fixture
def source(tmp_path):
    prs = Presentation()
    prs.slide_width, prs.slide_height = 12192000, 6858000
    logo = tmp_path / "mark.png"
    Image.new("RGB", (48, 48), "orange").save(logo)
    for i, bg in enumerate(["101E32", "F2F6FC"]):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        assert not slide.placeholders
        fill(slide.background, bg)
        bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, Inches(.12))
        fill(bar, "00CEAA")
        group = slide.shapes.add_group_shape()
        for x, color in [(1, "283D54"), (6, "FA7030")]:
            box = group.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE,
                                         Inches(x), Inches(2), Inches(4), Inches(3))
            fill(box, color)
            box.text = "旧卡片 Card"
        title = slide.shapes.add_textbox(Inches(1), Inches(.5), Inches(9), Inches(1))
        title.text = f"季度增长 Growth {i}"
        run = title.text_frame.paragraphs[0].runs[0]
        run.font.name = "Issue04MissingFont"
        run.font.size = Pt(32)
        run.font.color.rgb = RGBColor.from_string("FFFFFF" if not i else "172033")
        slide.shapes.add_picture(str(logo), Inches(12), Inches(.4)).name = "Company Logo"
    path = tmp_path / "sample.pptx"
    prs.save(path)
    return path


@pytest.fixture
def template(source, tmp_path):
    cli("template_onboard.py", source, "--name", "brand", "--templates-root", tmp_path)
    return tmp_path / "brand"


def test_import(template):
    brand = json.loads((template / "brand.json").read_text(encoding="utf8"))
    assert brand["palette"]["bg_primary"] == "#101E32"
    assert {"#00CEAA", "#FA7030"} <= {c["color"] for c in brand["extracted_colors"]}
    assert "Issue04MissingFont" in brand["detected_fonts"]
    if sys.platform == "win32":
        assert any("Issue04MissingFont" in w for w in brand["missing_font_warnings"])
    assert brand["logos"] == brand["media"] and len(brand["media"]) == 1
    assert (template / brand["logos"][0]).is_file()
    catalog = (template / "catalog.md").read_text(encoding="utf8")
    assert len(list((template / "layouts").glob("*.svg"))) == 2
    for folder in ["layouts", "elements"]:
        cli("validate.py", "svg", template / folder)
        for path in (template / folder).glob("*.svg"):
            assert path.relative_to(template).as_posix() in catalog
            root = ET.parse(path).getroot()
            assert root.get("viewBox") == "0 0 1280 720"
            if folder == "layouts":
                assert "Growth" in "".join(root.itertext())
                assert root.find(".//{*}image") is not None
            else:
                assert root.find(".//{*}text") is None


def test_standard_master_and_force(tmp_path):
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    slide.shapes.title.text = "Master title"
    src = tmp_path / "standard.pptx"
    prs.save(src)
    target = onboard_template(src, "standard", tmp_path)
    layout = target / "layouts/layout_01.svg"
    assert "Master title" in "".join(ET.parse(layout).getroot().itertext())
    stale = target / "stale.svg"
    stale.touch()
    args = [src, "--name", "standard", "--templates-root", tmp_path]
    assert "--force" in cli("template_onboard.py", *args, status=1).stderr
    assert stale.exists()
    cli("template_onboard.py", *args, "--force")
    assert not stale.exists()
    cli("validate.py", "svg", layout)
    src.write_bytes(b"invalid")
    cli("template_onboard.py", *args, "--force", status=1)
    assert layout.exists()


def test_spec_and_native_reuse(template, tmp_path):
    brand = json.loads((template / "brand.json").read_text(encoding="utf8"))
    palette, fonts = brand["palette"], brand["fonts"]
    refs = ["elements/background_01_01.svg", "elements/decor_01_02.svg", "elements/decor_01_03.svg"]
    spec = dict(schema_version="1.0", project_slug="demo", canvas=brand["canvas"],
                theme=dict(name="Demo", source_type="user_template", template_dir=template.name,
                           palette=palette, fonts=fonts), pilot_slides=[1, 2],
                slides=[dict(slide_number=i, output_svg=f"slide_{i:02}.svg",
                             layout_pattern="cards", action_title="New growth",
                             template_layout_ref="layouts/layout_01.svg", element_refs=refs.copy(),
                             blocks=[dict(block_id="body", kind="text_card", content={})])
                        for i in range(1, 4)])
    path = tmp_path / "03_spec.json"

    def check(status):
        path.write_text(json.dumps(spec), encoding="utf8")
        result = cli("validate.py", "spec", path, "--check-templates",
                     "--templates-root", tmp_path, "--json", status=status)
        return [e["path"] for e in json.loads(result.stdout)["errors"]]

    assert check(0) == []
    files = []
    for slide in spec["slides"][:2]:
        page = tmp_path / slide["output_svg"]
        chrome = "".join(extract_svg_inner_group(template / ref) for ref in slide["element_refs"])
        assert "旧卡片" not in chrome and "#FA7030" in chrome and "#00CEAA" in chrome
        page.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                        f'{chrome}<text x="80" y="98" font-family="{fonts["heading"]}" '
                        f'font-size="38" fill="{palette["text_primary"]}">'
                        f'新增长 Growth {slide["slide_number"]}</text></svg>', encoding="utf8")
        cli("validate.py", "svg", page)
        files.append(page)
    deck = convert_svgs_to_native_pptx(files, tmp_path / "new.pptx")
    report = inspect_native_pptx(deck)
    assert report["slide_count"] == 2
    with ZipFile(deck) as archive:
        for i, item in enumerate(report["slides"], 1):
            assert item["picture_shapes"] == 0
            assert item["non_picture_shapes"] > item["text_count"] >= 1
            assert f"新增长 Growth {i}" in item["sample_texts"]
            xml = archive.read(f"ppt/slides/slide{i}.xml")
            assert b"FA7030" in xml and b"00CEAA" in xml

    spec["slides"][0]["template_layout_ref"] = "layouts/absent.svg"
    spec["slides"][1]["element_refs"][2] = "../03_spec.json"
    assert check(1) == ["$.slides[0].template_layout_ref", "$.slides[1].element_refs[2]"]
    spec["slides"][1]["element_refs"][2] = "elements/missing.svg"
    spec["slides"][0]["template_layout_ref"] = ""
    assert check(1) == ["$.slides[1].element_refs[2]"]
    spec["theme"]["template_dir"] = "missing"
    assert check(1) == ["$.theme.template_dir"]
    spec["theme"]["template_dir"] = template.name
    spec["slides"][1]["element_refs"] = []
    (template / "catalog.md").unlink()
    assert check(1) == ["$.theme.template_dir"]


def test_painted_background(tmp_path):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    rect = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, deck.slide_width, deck.slide_height)
    fill(rect, "162B48")
    path = tmp_path / "painted.pptx"
    deck.save(path)
    library = onboard_template(path, "painted", tmp_path)
    brand = json.loads((library / "brand.json").read_text(encoding="utf8"))
    assert brand["palette"]["bg_primary"] == "#162B48"
    assert "#162B48" in extract_svg_inner_group(library / "elements/background_01_01.svg")


def test_extract_element_cli_outputs_prefixed_group_and_supports_output_and_json(
    template, tmp_path
):
    # Test against a real onboarded template element SVG.
    decor_svg = template / "elements" / "decor_01_02.svg"
    res = cli("template_onboard.py", "extract-element", decor_svg, "--prefix", "s02")
    parsed_decor = ET.fromstring(res.stdout)
    assert parsed_decor.tag.endswith("}g") or parsed_decor.tag == "g"
    assert "#00CEAA" in res.stdout

    # Test an element SVG containing <defs>, linearGradient, url(#...), and href="#..." references.
    rich_svg = tmp_path / "rich_element.svg"
    rich_svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        'width="1280" height="720" viewBox="0 0 1280 720">'
        '<defs><linearGradient id="bgGrad" x1="0" y1="0" x2="1" y2="0">'
        '<stop offset="0%" stop-color="#1D4ED8"/><stop offset="100%" stop-color="#0F766E"/>'
        '</linearGradient><rect id="pill" x="40" y="40" width="120" height="32" rx="8"/></defs>'
        '<g id="chrome"><rect x="0" y="0" width="1280" height="16" fill="url(#bgGrad)"/>'
        '<use xlink:href="#pill" fill="#00CEAA"/></g>'
        '</svg>',
        encoding="utf-8",
    )

    stdout_res = cli("template_onboard.py", "extract-element", rich_svg, "--prefix", "slide03")
    fragment = stdout_res.stdout.strip()
    root = ET.fromstring(fragment)
    assert root.tag.endswith("}g") or root.tag == "g"
    assert 'id="slide03-bgGrad"' in fragment
    assert 'url(#slide03-bgGrad)' in fragment
    assert 'id="slide03-pill"' in fragment
    assert 'href="#slide03-pill"' in fragment
    assert 'id="slide03-chrome"' in fragment
    assert 'id="bgGrad"' not in fragment
    assert 'url(#bgGrad)' not in fragment

    # Embedding the extracted <g> into a target 1280x720 SVG passes validate.py svg and native build.
    slide_svg = tmp_path / "slide_01.svg"
    slide_svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" width="1280" height="720">'
        f'{fragment}<text x="80" y="140" font-family="Segoe UI" font-size="28" fill="#0F172A">Embedded OK</text>'
        "</svg>",
        encoding="utf-8",
    )
    cli("validate.py", "svg", slide_svg)
    built = convert_svgs_to_native_pptx([slide_svg], tmp_path / "embedded.pptx")
    assert inspect_native_pptx(built)["slide_count"] == 1

    # --output + --json mode writes exact fragment to disk and returns structured JSON.
    out_file = tmp_path / "snippets" / "slide03_chrome.svg"
    json_res = cli(
        "template_onboard.py",
        "extract-element",
        rich_svg,
        "--prefix",
        "slide03",
        "--output",
        out_file,
        "--json",
    )
    payload = json.loads(json_res.stdout)
    assert payload["ok"] is True
    assert payload["prefix"] == "slide03"
    assert payload["output_path"] == str(out_file.resolve())
    assert payload["markup"].strip() == fragment
    assert out_file.read_text(encoding="utf-8").strip() == fragment

    # Invalid input / empty prefix fails cleanly with non-zero exit code.
    cli("template_onboard.py", "extract-element", tmp_path / "missing.svg", "--prefix", "p1", status=1)
    cli("template_onboard.py", "extract-element", rich_svg, "--prefix", "   ", status=1)
