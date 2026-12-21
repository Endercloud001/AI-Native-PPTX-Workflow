"""Exercise the public CLI, including process exits and both diagnostic formats."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from scripts import validate


@pytest.fixture
def outline():
    return dict(schema_version="1.0", project_slug="demo", topic="Topic", audience="Team",
                scenario="training", language="en-US", target_slide_count=4,
                narrative_arc="Test arc", slides=[
                    dict(slide_number=i, page_type=kind, section="A", action_title="Make a change",
                         density="low", key_points=["Point"], source_refs=["S01"] if i == 2 else [])
                    for i, kind in enumerate(["cover", "content", "section_divider", "ending"], 1)
                ])


@pytest.fixture
def spec():
    palette = dict.fromkeys(["bg_primary", "bg_surface", "text_primary", "text_secondary",
                             "accent_primary"], "#123abc")
    return dict(schema_version="1.0", project_slug="demo",
                canvas=dict(width_px=1280, height_px=720, aspect_ratio="16:9"),
                theme=dict(source_type="builtin_style", name="Test", palette=palette,
                           fonts=dict(heading="Arial", body="Arial", mono="Consolas")),
                pilot_slides=[1, 2], slides=[
                    dict(slide_number=i, output_svg=f"slide_{i:02}.svg", layout_pattern="grid",
                         action_title="Make a change",
                         blocks=[dict(block_id="first", kind="kpi", content={})])
                    for i in range(1, 5)
                ])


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
    check(capsys, 0, "spec", write(tmp_path / "03_spec.json", spec), "--outline", path)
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
                 "--outline", write(tmp_path / "outline.json", outline)) == [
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


def test_directory(tmp_path, capsys):
    write(tmp_path / "image.png", "local asset")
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
