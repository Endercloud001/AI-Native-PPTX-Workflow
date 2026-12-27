"""Behavior tests for the PowerPoint template library and native reuse loop."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from lxml import etree as LET
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches, Pt
import pytest

from scripts.ppt_master_runtime import convert_svgs_to_native_pptx
from scripts.smoke_svg_to_pptx import inspect_native_pptx
from scripts.template_onboard import (
    _prune_and_normalize_element_svg,
    extract_svg_inner_group,
    onboard_template,
)

ROOT = Path(__file__).resolve().parents[1]


def cli(script, *args, status=0):
    result = subprocess.run([sys.executable, "-X", "utf8", ROOT / "scripts" / script, *args],
                            capture_output=True, encoding="utf-8")
    assert result.returncode == status, result.stdout + result.stderr
    return result


def fill(shape, color):
    shape.fill.solid()
    shape.fill.fore_color.rgb = RGBColor.from_string(color)


def _find_element_by_legacy_name(template_dir: Path, legacy_name: str) -> str:
    index = json.loads((template_dir / "elements_index.json").read_text(encoding="utf-8"))
    for entry in index["elements"]:
        for occ in entry["occurrences"]:
            if occ["legacy_name"] == legacy_name:
                return entry["element_path"]
    raise AssertionError(f"Element with legacy_name={legacy_name!r} not found in {template_dir}")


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
    assert brand["small_font_warnings"] == []
    assert brand["logos"] == brand["media"] and len(brand["media"]) == 1
    assert re.fullmatch(r"assets/img_[0-9a-f]{12}\.png", brand["media"][0])
    assert (template / brand["logos"][0]).is_file()

    index = json.loads((template / "elements_index.json").read_text(encoding="utf8"))
    assert index["schema_version"] == "1.0"
    assert index["template_name"] == "brand"
    assert index["unique_elements"] == len(index["elements"])
    assert index["unique_elements"] < index["total_occurrences"]
    assert index["total_occurrences"] == sum(e["usage_count"] for e in index["elements"])

    catalog = (template / "catalog.md").read_text(encoding="utf8")
    assert len(list((template / "layouts").glob("*.svg"))) == 2
    for folder in ["layouts", "elements"]:
        cli("validate.py", "svg", template / folder, "--asset-root", template)
        for path in (template / folder).glob("*.svg"):
            raw = path.read_text(encoding="utf8")
            assert "data:image/" not in raw
            assert path.relative_to(template).as_posix() in catalog
            root = ET.parse(path).getroot()
            assert root.get("viewBox") == "0 0 1280 720"
            if folder == "layouts":
                assert "Growth" in "".join(root.itertext())
                img = root.find(".//{*}image")
                assert img is not None
                href = img.get("href") or img.get("{http://www.w3.org/1999/xlink}href")
                assert href == f"../{brand['media'][0]}"
            else:
                assert re.fullmatch(r"el_[0-9a-f]{12}\.svg", path.name)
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
    cli("validate.py", "svg", layout, "--asset-root", target)
    src.write_bytes(b"invalid")
    cli("template_onboard.py", *args, "--force", status=1)
    assert layout.exists()


def test_spec_and_native_reuse(template, tmp_path):
    brand = json.loads((template / "brand.json").read_text(encoding="utf8"))
    palette, fonts = brand["palette"], brand["fonts"]
    refs = [
        _find_element_by_legacy_name(template, "background_01_01.svg"),
        _find_element_by_legacy_name(template, "decor_01_02.svg"),
        _find_element_by_legacy_name(template, "decor_01_03.svg"),
    ]
    spec = dict(schema_version="1.1", project_slug="demo", canvas=brand["canvas"],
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
    bg_ref = _find_element_by_legacy_name(library, "background_01_01.svg")
    assert bg_ref.startswith("elements/el_")
    assert "#162B48" in extract_svg_inner_group(library / bg_ref)


def test_extract_element_cli_outputs_prefixed_group_and_supports_output_and_json(
    template, tmp_path
):
    # Test against a real onboarded template element SVG.
    decor_ref = _find_element_by_legacy_name(template, "decor_01_02.svg")
    decor_svg = template / decor_ref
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
    assert payload["copied_assets"] == []
    assert "markup" not in payload
    assert payload["markup_bytes"] == out_file.stat().st_size
    assert out_file.read_text(encoding="utf-8").strip() == fragment

    # Invalid input / empty prefix fails cleanly with non-zero exit code.
    cli("template_onboard.py", "extract-element", tmp_path / "missing.svg", "--prefix", "p1", status=1)
    cli("template_onboard.py", "extract-element", rich_svg, "--prefix", "   ", status=1)


def test_extract_legacy_inline_images_and_compact_json(tmp_path):
    png = tmp_path / "mark.png"
    Image.new("RGB", (100, 80), "orange").save(png, compress_level=0)
    raw = png.read_bytes()
    data = base64.encodebytes(raw).decode("ascii")
    assert len(data) > 4096
    element = tmp_path / "legacy.svg"
    element.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
        f'<g><image href="data:image/png;base64,{data}"/>'
        f'<image xlink:href="data:image/png;base64,{data}"/><text>旧版</text></g></svg>',
        encoding="utf-8",
    )
    dest = tmp_path / "custom" / "images"
    output = tmp_path / "snippet.svg"
    result = cli("template_onboard.py", "extract-element", element, "--copy-assets-to", dest,
                 "--asset-href-prefix", r"media\logo", "--output", output, "--json")
    assert len(result.stdout.encode("utf-8")) < 4096
    payload = json.loads(result.stdout)
    assert "markup" not in payload
    assert payload["output_path"] == str(output.resolve())
    assert payload["markup_bytes"] == output.stat().st_size
    filename = f"img_{hashlib.sha256(raw).hexdigest()[:12]}.png"
    assert list(dest.iterdir()) == [dest / filename]
    assert (dest / filename).read_bytes() == raw
    copied, = payload["copied_assets"]
    assert Path(copied["dest"]) == dest / filename
    assert copied["href"] == f"media/logo/{filename}"
    markup = output.read_text(encoding="utf-8")
    assert "data:image" not in markup
    assert markup.count(f'href="{copied["href"]}"') == 2

    # Without a copy destination inline data remains usable, even in a large fragment.
    result = cli("template_onboard.py", "extract-element", element, "--output", output, "--json")
    assert len(result.stdout.encode("utf-8")) < 4096
    assert "data:image/png;base64," in output.read_text(encoding="utf-8")
    assert json.loads(result.stdout)["markup_bytes"] == output.stat().st_size


def test_extract_invalid_inline_base64_fails_without_writing_asset(tmp_path):
    element = tmp_path / "broken.svg"
    element.write_text('<svg><image href="data:image/png;base64,!!!!"/></svg>', encoding="utf-8")
    dest = tmp_path / "images"
    result = cli("template_onboard.py", "extract-element", element, "--copy-assets-to", dest,
                 "--json", status=1)
    assert json.loads(result.stdout)["ok"] is False
    assert not list(dest.glob("img_*"))
    assert "data:image" not in result.stdout + result.stderr


def test_p1_dedup_externalize_and_huge_image(tmp_path):
    """Multi-slide PPTX with repeated backgrounds/decor and an >8MB image (>10MB Base64)
    imports cleanly without Huge input lookup, deduplicates assets & elements, and writes
    elements_index.json with zero inline Base64 left in SVGs."""
    prs = Presentation()
    prs.slide_width, prs.slide_height = 12192000, 6858000

    # Uncompressed 1650x1650 RGB PNG is ~8.17 MB -> >10.8 MB Base64 (exceeds libxml2 10 MB limit).
    huge_img = tmp_path / "huge_hero.png"
    raw_pixels = os.urandom(1650 * 1650 * 3)
    Image.frombytes("RGB", (1650, 1650), raw_pixels).save(huge_img, format="PNG", compress_level=0)
    huge_bytes = huge_img.read_bytes()
    assert len(huge_bytes) > 7_600_000
    huge_sha256 = hashlib.sha256(huge_bytes).hexdigest()

    small_img = tmp_path / "badge.png"
    Image.new("RGB", (64, 64), "teal").save(small_img)
    small_sha256 = hashlib.sha256(small_img.read_bytes()).hexdigest()

    for idx in range(3):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        fill(slide.background, "0F172A")
        bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, Inches(0.15))
        fill(bar, "38BDF8")
        # Same huge image on slides 1 and 2; different small image on slide 3.
        if idx < 2:
            slide.shapes.add_picture(str(huge_img), Inches(1), Inches(1), width=Inches(4))
        else:
            slide.shapes.add_picture(str(small_img), Inches(1), Inches(1), width=Inches(2))
        title = slide.shapes.add_textbox(Inches(1), Inches(5.5), Inches(8), Inches(1))
        title.text = f"Slide {idx + 1}"
        title.text_frame.paragraphs[0].runs[0].font.size = Pt(28)

    src_pptx = tmp_path / "huge_dedup.pptx"
    prs.save(src_pptx)

    cli("template_onboard.py", src_pptx, "--name", "huge-tpl", "--templates-root", tmp_path)
    tpl_dir = tmp_path / "huge-tpl"

    assets = sorted(p.name for p in (tpl_dir / "assets").iterdir())
    assert assets == sorted([f"img_{huge_sha256[:12]}.png", f"img_{small_sha256[:12]}.png"])

    brand = json.loads((tpl_dir / "brand.json").read_text(encoding="utf-8"))
    assert brand["media"] == sorted([
        f"assets/img_{huge_sha256[:12]}.png",
        f"assets/img_{small_sha256[:12]}.png",
    ])

    index = json.loads((tpl_dir / "elements_index.json").read_text(encoding="utf-8"))
    assert index["schema_version"] == "1.0"
    assert index["template_name"] == "huge-tpl"
    # 3 slides x (background + bar + picture) = 9 occurrences, deduplicated to 4 unique elements:
    # 1 shared background (3x), 1 shared bar (3x), 1 shared huge image (2x), 1 small image (1x).
    assert index["total_occurrences"] == 9
    assert index["unique_elements"] == 4
    assert len(list((tpl_dir / "elements").glob("*.svg"))) == 4

    by_kind_and_usage = sorted((e["kind"], e["usage_count"]) for e in index["elements"])
    assert by_kind_and_usage == [("background", 3), ("decor", 1), ("decor", 2), ("decor", 3)]

    huge_entries = [e for e in index["elements"] if huge_sha256 in e["image_hashes"]]
    assert len(huge_entries) == 1
    assert huge_entries[0]["usage_count"] == 2
    assert [occ["slide_number"] for occ in huge_entries[0]["occurrences"]] == [1, 2]

    # Verify every on-disk SVG matches its sha256, has no Base64 payloads, and passes validate.py.
    for entry in index["elements"]:
        el_file = tpl_dir / entry["element_path"]
        assert el_file.is_file()
        raw_bytes = el_file.read_bytes()
        assert hashlib.sha256(raw_bytes).hexdigest() == entry["sha256"]
        assert b"data:image/" not in raw_bytes

    for folder in ("layouts", "elements"):
        cli("validate.py", "svg", tpl_dir / folder, "--asset-root", tpl_dir)
        for svg_file in (tpl_dir / folder).glob("*.svg"):
            assert "data:image/" not in svg_file.read_text(encoding="utf-8")

    catalog = (tpl_dir / "catalog.md").read_text(encoding="utf-8")
    assert "image" in catalog
    assert huge_entries[0]["element_path"] in catalog


def test_p1_defs_pruning_cycles_and_dangling_fallback():
    """Deterministic <defs> pruning drops unused defs, follows chained/inline-style refs,
    avoids cycle loops, stably renames IDs for identical bytes, and falls back on dangling refs."""
    svg_a = LET.fromstring(
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        b'width="1280" height="720">'
        b'<defs>'
        b'<linearGradient id="unused-99"><stop offset="0%" stop-color="#000000"/></linearGradient>'
        b'<linearGradient id="base-10"><stop offset="0%" stop-color="#1D4ED8"/></linearGradient>'
        b'<linearGradient id="grad-11" xlink:href="#base-10"/>'
        b'</defs>'
        b'<g id="shape-2"><rect x="0" y="0" width="100" height="20" style="fill:url(#grad-11)"/></g>'
        b'</svg>'
    )
    svg_b = LET.fromstring(
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        b'width="1280" height="720">'
        b'<defs>'
        b'<linearGradient id="grad-42" xlink:href="#base-7"/>'
        b'<clipPath id="unused-clip"><rect width="10" height="10"/></clipPath>'
        b'<linearGradient id="base-7"><stop offset="0%" stop-color="#1D4ED8"/></linearGradient>'
        b'</defs>'
        b'<g id="shape-8"><rect x="0" y="0" width="100" height="20" style="fill:url(#grad-42)"/></g>'
        b'</svg>'
    )
    bytes_a, warn_a = _prune_and_normalize_element_svg(svg_a, svg_a[1])
    bytes_b, warn_b = _prune_and_normalize_element_svg(svg_b, svg_b[1])
    assert warn_a == [] and warn_b == []
    assert bytes_a == bytes_b
    assert b"unused-99" not in bytes_a and b"unused-clip" not in bytes_a
    assert b"base-10" not in bytes_a and b"grad-42" not in bytes_a

    # Unused defs completely removed (no empty <defs>).
    svg_no_ref = LET.fromstring(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720">'
        b'<defs><linearGradient id="unused"><stop offset="0%" stop-color="#111111"/></linearGradient></defs>'
        b'<rect id="shape-1" x="0" y="0" width="50" height="50" fill="#123456"/>'
        b'</svg>'
    )
    bytes_no_ref, warn_no_ref = _prune_and_normalize_element_svg(svg_no_ref, svg_no_ref[1])
    assert warn_no_ref == []
    assert b"<defs" not in bytes_no_ref

    # Cyclic defs do not cause infinite recursion.
    svg_cycle = LET.fromstring(
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        b'width="1280" height="720">'
        b'<defs>'
        b'<linearGradient id="a" xlink:href="#b"/>'
        b'<linearGradient id="b" xlink:href="#a"/>'
        b'</defs>'
        b'<rect x="0" y="0" width="20" height="20" fill="url(#a)"/>'
        b'</svg>'
    )
    bytes_cycle, warn_cycle = _prune_and_normalize_element_svg(svg_cycle, svg_cycle[1])
    assert warn_cycle == []
    assert b"<defs" in bytes_cycle

    # Dangling reference conservatively preserves original <defs> and emits a warning.
    svg_dangling = LET.fromstring(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720">'
        b'<defs><linearGradient id="keep-me"><stop offset="0%" stop-color="#111111"/></linearGradient></defs>'
        b'<rect x="0" y="0" width="20" height="20" fill="url(#does-not-exist)"/>'
        b'</svg>'
    )
    bytes_dangling, warn_dangling = _prune_and_normalize_element_svg(svg_dangling, svg_dangling[1])
    assert len(warn_dangling) == 1
    assert "does-not-exist" in warn_dangling[0]
    assert b"keep-me" in bytes_dangling


def test_p1_small_font_warnings_do_not_block_import(tmp_path):
    """Reference PPTX containing 10px (<12px) footnote text imports cleanly, records
    small_font_warnings in brand.json & catalog.md, while strict validate.py svg still blocks it."""
    prs = Presentation()
    prs.slide_width, prs.slide_height = 12192000, 6858000
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    fill(slide.background, "FFFFFF")
    title = slide.shapes.add_textbox(Inches(1), Inches(0.8), Inches(9), Inches(1))
    title.text = "Executive Summary"
    title.text_frame.paragraphs[0].runs[0].font.size = Pt(28)

    footnote = slide.shapes.add_textbox(Inches(1), Inches(6.6), Inches(8), Inches(0.4))
    footnote.text = "Source: Internal Benchmark 2026"
    footnote.text_frame.paragraphs[0].runs[0].font.size = Pt(7.5)  # 10px

    src_pptx = tmp_path / "small_font_tpl.pptx"
    prs.save(src_pptx)

    cli("template_onboard.py", src_pptx, "--name", "small-font-tpl", "--templates-root", tmp_path)
    tpl_dir = tmp_path / "small-font-tpl"

    brand = json.loads((tpl_dir / "brand.json").read_text(encoding="utf-8"))
    warnings = brand["small_font_warnings"]
    assert len(warnings) >= 1
    assert warnings[0]["file"] == "layouts/layout_01.svg"
    assert warnings[0]["slide_number"] == 1
    assert warnings[0]["font_size"]
    assert "12px" in warnings[0]["message"]

    catalog = (tpl_dir / "catalog.md").read_text(encoding="utf-8")
    assert "small_font_warnings" in catalog
    assert "layouts/layout_01.svg" in catalog

    # Default CLI validate.py svg (without allow_small_fonts) must still reject FM-01!
    res = cli("validate.py", "svg", tpl_dir / "layouts/layout_01.svg",
              "--asset-root", tpl_dir, "--json", status=1)
    codes = {err["code"] for err in json.loads(res.stdout)["errors"]}
    assert "FM-01" in codes


def test_p2_extract_element_copy_assets_offline_build_and_embed_images(source, tmp_path):
    """extract-element --copy-assets-to copies image dependencies into deck assets, rewrites
    POSIX hrefs, survives deleting the entire source template directory, and passes validate.py
    and build_pptx.py with preserved picture shapes. --embed-images also produces offline SVGs."""
    tpl_root = tmp_path / "templates"
    cli("template_onboard.py", source, "--name", "disposable", "--templates-root", tpl_root)
    tpl_dir = tpl_root / "disposable"
    index = json.loads((tpl_dir / "elements_index.json").read_text(encoding="utf-8"))
    image_entries = [e for e in index["elements"] if e["image_hashes"]]
    assert len(image_entries) == 1
    logo_ref = image_entries[0]["element_path"]
    logo_svg = tpl_dir / logo_ref

    # Mutual exclusion between --copy-assets-to and --embed-images.
    cli(
        "template_onboard.py",
        "extract-element",
        logo_svg,
        "--prefix",
        "bad",
        "--copy-assets-to",
        tmp_path / "never",
        "--embed-images",
        status=2,
    )

    # Case A: --copy-assets-to into a real deck directory, then delete source template.
    deck_dir = tmp_path / "offline_deck"
    slides_dir = deck_dir / "04_slides"
    assets_dir = slides_dir / "assets"
    slides_dir.mkdir(parents=True)

    extract_res = cli(
        "template_onboard.py",
        "extract-element",
        logo_svg,
        "--prefix",
        "s01",
        "--copy-assets-to",
        assets_dir,
        "--json",
    )
    payload = json.loads(extract_res.stdout)
    assert payload["ok"] is True
    assert len(payload["copied_assets"]) == 1
    copied = payload["copied_assets"][0]
    assert copied["href"].startswith("assets/img_")
    assert "\\" not in copied["href"]
    assert Path(copied["dest"]).is_file()
    assert copied["href"] in payload["markup"]
    assert "../assets/" not in payload["markup"]

    # Also check custom --asset-href-prefix with backslash normalized to POSIX.
    custom_dir = tmp_path / "custom_out" / "img_sub"
    custom_markup = extract_svg_inner_group(
        logo_svg,
        "s01c",
        copy_assets_to=custom_dir,
        asset_href_prefix=r"media\brand",
    )
    assert "media/brand/img_" in custom_markup
    assert len(list(custom_dir.glob("img_*.png"))) == 1

    # Case B: --embed-images before deleting the source template.
    embed_res = cli(
        "template_onboard.py",
        "extract-element",
        logo_svg,
        "--prefix",
        "s02",
        "--embed-images",
        "--json",
    )
    embed_payload = json.loads(embed_res.stdout)
    assert embed_payload["ok"] is True
    assert embed_payload["copied_assets"] == []
    assert "data:image/png;base64," in embed_payload["markup"]
    assert "../assets/" not in embed_payload["markup"]

    # Delete the entire source template directory to prove offline portability!
    shutil.rmtree(tpl_dir)
    assert not tpl_dir.exists()

    # Build a deck with the copied-asset slide using build_pptx.py.
    for idx in range(1, 4):
        slide_svg = slides_dir / f"slide_{idx:02}.svg"
        slide_svg.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            'width="1280" height="720" viewBox="0 0 1280 720">'
            '<rect x="0" y="0" width="1280" height="720" fill="#101E32"/>'
            f'{payload["markup"]}'
            f'<text x="80" y="100" font-family="Segoe UI" font-size="32" fill="#FFFFFF">Offline Portable {idx}</text>'
            "</svg>",
            encoding="utf-8",
        )
    cli("validate.py", "svg", slides_dir)

    spec = {
        "schema_version": "1.1",
        "project_slug": "offline-deck",
        "canvas": {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
        "theme": {
            "name": "Portable",
            "source_type": "builtin_style",
            "palette": {
                "bg_primary": "#101E32",
                "bg_surface": "#283D54",
                "text_primary": "#FFFFFF",
                "text_secondary": "#CBD5E1",
                "accent_primary": "#00CEAA",
                "accent_secondary": "#FA7030",
            },
            "fonts": {"heading": "Segoe UI", "body": "Segoe UI", "mono": "Consolas"},
        },
        "pilot_slides": [1, 2],
        "pilot_approved_by_user": True,
        "slides": [
            {
                "slide_number": idx,
                "output_svg": f"slide_{idx:02}.svg",
                "layout_pattern": "hero",
                "action_title": f"Offline Portable {idx}",
                "blocks": [{"block_id": "b1", "kind": "text_card", "content": {}}],
            }
            for idx in range(1, 4)
        ],
    }
    (deck_dir / "03_spec.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")

    build_res = cli("build_pptx.py", deck_dir, "--allow-unapproved", "--json")
    build_report = json.loads(build_res.stdout)
    assert build_report["slide_count"] == 3
    out_pptx = Path(build_report["pptx_path"])
    assert out_pptx.is_file()
    pptx_info = inspect_native_pptx(out_pptx)
    assert pptx_info["slide_count"] == 3
    assert pptx_info["slides"][0]["picture_shapes"] >= 1
    assert pptx_info["slides"][0]["text_count"] >= 1

    # Also verify the --embed-images slide builds cleanly offline after template deletion.
    embed_slide = tmp_path / "embed_slide_01.svg"
    embed_slide.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        'width="1280" height="720" viewBox="0 0 1280 720">'
        '<rect x="0" y="0" width="1280" height="720" fill="#101E32"/>'
        f'{embed_payload["markup"]}'
        '<text x="80" y="100" font-family="Segoe UI" font-size="32" fill="#FFFFFF">Embedded Offline</text>'
        "</svg>",
        encoding="utf-8",
    )
    cli("validate.py", "svg", embed_slide)
    embed_pptx = convert_svgs_to_native_pptx([embed_slide], tmp_path / "embed.pptx")
    embed_info = inspect_native_pptx(embed_pptx)
    assert embed_info["slides"][0]["picture_shapes"] >= 1


def test_p2_search_cross_template_aggregation_filters_and_demo_corp(tmp_path):
    """search scans valid templates, skips _inbox/_index/icons/hidden/files, aggregates by
    unique sha256 across templates, supports all filters, and works read-only on demo-corp."""
    tpl_root = tmp_path / "templates"
    tpl_root.mkdir()

    # Create non-template directories/files that must be skipped.
    (tpl_root / "_inbox").mkdir()
    (tpl_root / "_inbox" / "dummy.pptx").write_bytes(b"fake")
    (tpl_root / "_index").mkdir()
    (tpl_root / "_index" / "elements.json").write_text("{}", encoding="utf-8")
    (tpl_root / "icons").mkdir()
    (tpl_root / "icons" / "star.svg").write_text("<svg/>", encoding="utf-8")
    (tpl_root / ".hidden").mkdir()
    (tpl_root / ".hidden" / "brand.json").write_text("{}", encoding="utf-8")
    (tpl_root / "notes.txt").write_text("ignore", encoding="utf-8")

    # Shared image + shared bar across two templates, plus template-specific accents.
    shared_img = tmp_path / "shared_logo.png"
    Image.new("RGB", (40, 40), "navy").save(shared_img)
    shared_img_sha = hashlib.sha256(shared_img.read_bytes()).hexdigest()

    def make_pptx(filename: str, unique_color: str) -> Path:
        prs = Presentation()
        prs.slide_width, prs.slide_height = 12192000, 6858000
        for _ in range(2):
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            fill(slide.background, "101E32")
            bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, Inches(0.12))
            fill(bar, "00CEAA")
            accent = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(1), Inches(2), Inches(2), Inches(1))
            fill(accent, unique_color)
            slide.shapes.add_picture(str(shared_img), Inches(11), Inches(0.4))
        out = tmp_path / filename
        prs.save(out)
        return out

    pptx_a = make_pptx("a.pptx", "FA7030")
    pptx_b = make_pptx("b.pptx", "A855F7")
    cli("template_onboard.py", pptx_a, "--name", "tpl-a", "--templates-root", tpl_root)
    cli("template_onboard.py", pptx_b, "--name", "tpl-b", "--templates-root", tpl_root)

    # Full search across tpl_root.
    res = cli("template_onboard.py", "search", "--templates-root", tpl_root, "--json")
    data = json.loads(res.stdout)
    assert data["ok"] is True
    assert data["scanned_templates"] == ["tpl-a", "tpl-b"]
    # Shared bg (4x), shared bar (4x), shared img (4x), unique accent A (2x), unique accent B (2x) = 5 unique.
    assert data["total_matched"] == 5
    shared_bg = [r for r in data["results"] if r["kind"] == "background"]
    assert len(shared_bg) == 1
    assert shared_bg[0]["total_usage_count"] == 4
    assert shared_bg[0]["template_names"] == ["tpl-a", "tpl-b"]
    assert shared_bg[0]["slides"] == [1, 2]
    assert "extract-element" in shared_bg[0]["suggested_extract"]

    # Filter by --template.
    res_tpl = cli("template_onboard.py", "search", "--templates-root", tpl_root,
                  "--template", "tpl-a", "--json")
    data_tpl = json.loads(res_tpl.stdout)
    assert data_tpl["scanned_templates"] == ["tpl-a"]
    assert all(r["template_names"] == ["tpl-a"] for r in data_tpl["results"])
    assert data_tpl["total_matched"] == 4

    # Filter by --kind.
    res_kind = cli("template_onboard.py", "search", "--templates-root", tpl_root,
                   "--kind", "decor", "--json")
    data_kind = json.loads(res_kind.stdout)
    assert data_kind["total_matched"] == 4
    assert all(r["kind"] == "decor" for r in data_kind["results"])

    # Filter by --color (with and without leading #, case-insensitive).
    res_color = cli("template_onboard.py", "search", "--templates-root", tpl_root,
                    "--color", "a855f7", "--json")
    data_color = json.loads(res_color.stdout)
    assert data_color["total_matched"] == 1
    assert data_color["results"][0]["template_names"] == ["tpl-b"]

    # Filter by --image-hash (both 12-char prefix and full 64-char sha256).
    for h_query in (shared_img_sha[:12], shared_img_sha):
        res_img = cli("template_onboard.py", "search", "--templates-root", tpl_root,
                      "--image-hash", h_query, "--json")
        data_img = json.loads(res_img.stdout)
        assert data_img["total_matched"] == 1
        assert shared_img_sha in data_img["results"][0]["image_hashes"]
        assert "--copy-assets-to" in data_img["results"][0]["suggested_extract"]

    # Filter with --limit.
    res_limit = cli("template_onboard.py", "search", "--templates-root", tpl_root,
                    "--limit", "2", "--json")
    data_limit = json.loads(res_limit.stdout)
    assert data_limit["total_matched"] == 5
    assert data_limit["returned_count"] == 2
    assert len(data_limit["results"]) == 2

    # Human-readable text output mode.
    res_text = cli("template_onboard.py", "search", "--templates-root", tpl_root, "--limit", "2")
    assert "extract-element" in res_text.stdout

    # Legacy template compatibility on repo's real templates/demo-corp (strictly read-only!).
    demo_before = sorted(p.relative_to(ROOT / "templates" / "demo-corp").as_posix()
                         for p in (ROOT / "templates" / "demo-corp").rglob("*"))
    res_demo = cli(
        "template_onboard.py",
        "search",
        "--templates-root",
        ROOT / "templates",
        "--template",
        "demo-corp",
        "--json",
    )
    data_demo = json.loads(res_demo.stdout)
    assert data_demo["ok"] is True
    assert data_demo["scanned_templates"] == ["demo-corp"]
    assert data_demo["total_matched"] == 4
    demo_colors = {c for r in data_demo["results"] for c in r["colors"]}
    assert {"#F8FAFC", "#1E3A8A"} <= demo_colors
    demo_after = sorted(p.relative_to(ROOT / "templates" / "demo-corp").as_posix()
                        for p in (ROOT / "templates" / "demo-corp").rglob("*"))
    assert demo_before == demo_after


def test_font_warnings_family_prefix_and_word_boundary():
    from scripts.template_onboard import _font_warnings

    installed = {
        "InfraRed Bold",
        "InfraRed-Regular",
        "Noto Serif SC Medium",
        "Arialic",
        "Calibri",
    }
    warnings = _font_warnings(
        ["Calibri", "InfraRed", "Noto Serif SC", "Arial", "MissingCustomFont"],
        installed=installed,
    )
    assert warnings == ["Missing font: Arial", "Missing font: MissingCustomFont"]


# --- V3-2: TEMPLATE_GROUNDING ---------------------------------------------------


def test_extract_element_attaches_template_ref_and_keeps_external_assets(template, tmp_path):
    elements = sorted((template / "elements").glob("el_*.svg"))
    assert elements
    for element in elements:
        markup = extract_svg_inner_group(element, prefix="p")
        root = LET.fromstring(markup.encode("utf-8"))
        assert root.get("data-template-ref") == f"{template.name}/{element.stem}"
        assert "data:image" not in markup
    loose = tmp_path / "loose" / "thing.svg"
    loose.parent.mkdir()
    loose.write_text('<svg xmlns="http://www.w3.org/2000/svg"><g><rect width="1" height="1"/></g></svg>',
                     encoding="utf-8")
    payload = json.loads(cli("template_onboard.py", "extract-element", loose, "--json").stdout)
    assert 'data-template-ref="loose/thing"' in payload["markup"]
    wrapped = tmp_path / "loose" / "two.svg"
    wrapped.write_text('<svg xmlns="http://www.w3.org/2000/svg"><rect/><rect/></svg>', encoding="utf-8")
    assert 'data-template-ref="loose/two"' in extract_svg_inner_group(wrapped)


def _tree_snapshot(directory):
    return {
        p.relative_to(directory).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(directory.rglob("*")) if p.is_file() and p.name != "brand.json"
    }


def test_refresh_brand_recomputes_font_warnings_only(template, tmp_path):
    from scripts.template_onboard import refresh_template_brand

    brand_path = template / "brand.json"
    brand = json.loads(brand_path.read_text(encoding="utf-8"))
    brand["missing_font_warnings"] = ["Missing font: Stale"]
    names = list(dict.fromkeys([*brand["detected_fonts"], *brand["fonts"].values()]))
    brand_path.write_text(json.dumps(brand, ensure_ascii=False), encoding="utf-8")
    before = _tree_snapshot(template)

    result = refresh_template_brand("brand", tmp_path, installed_fonts=[n for n in names if n != "Consolas"])
    assert result["ok"] is True and result["template_name"] == brand["template_name"]
    assert result["brand_path"] == str(brand_path.resolve())
    assert result["previous_warnings"] == ["Missing font: Stale"]
    assert result["missing_font_warnings"] == (["Missing font: Consolas"] if "Consolas" in names else [])
    assert result["removed_warnings"] == ["Missing font: Stale"]
    assert json.loads(brand_path.read_text(encoding="utf-8"))["missing_font_warnings"] == \
        result["missing_font_warnings"]
    assert _tree_snapshot(template) == before

    everything = refresh_template_brand("brand", tmp_path, installed_fonts=names)
    assert everything["missing_font_warnings"] == []
    with pytest.raises(ValueError):
        refresh_template_brand("../brand", tmp_path, installed_fonts=names)
    with pytest.raises(ValueError):
        refresh_template_brand("nope", tmp_path, installed_fonts=names)


def test_refresh_brand_cli_json(template, tmp_path):
    payload = json.loads(cli("template_onboard.py", "refresh-brand", "brand", "--templates-root",
                             tmp_path, "--json").stdout)
    assert payload["ok"] is True
    assert set(payload) >= {"template_name", "brand_path", "previous_warnings",
                            "missing_font_warnings", "removed_warnings"}
    cli("template_onboard.py", "refresh-brand", "missing", "--templates-root", tmp_path, "--json", status=1)
