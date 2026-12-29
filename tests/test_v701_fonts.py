"""Independent expectations from V6.9 §6.3 and docs/V70_ACCEPTANCE.md."""
import json
from pathlib import Path

from pptx import Presentation

from test_v6_template_measure import toc, outline, spec, upstream
from v7_replay import replay


def test_native_replay(tmp_path):
    from scripts.native_delivery import audit_font_pairing

    with replay(tmp_path) as rounds:
        for label, root in rounds.items():
            spec = json.loads((root / "03_spec.json").read_text("utf8"))
            doc = Presentation(root / "06_output/deck.pptx")
            issues = audit_font_pairing(doc, spec, range(1, len(doc.slides) + 1))
            faux = [i for i in issues if i.code == "FAUX_BOLD_ON_LIGHT_FONT_ERROR"
                    and i.family == "Ragnorth ExtLt"]
            assert len(faux) == {"T1": 0, "T2": 72, "CI": 1}[label]
            assert len({(i.page, i.location) for i in faux}) == len(faux)
            if label == "T2":
                from scripts.validate import validate_svg, collect_svg_static_warnings
                folder = root / "04_slides"
                svg_issues = validate_svg(folder, spec=spec)
                assert sum(i.code == "FAUX_BOLD_ON_LIGHT_FONT_ERROR" and "Ragnorth ExtLt" in i.message
                           for i in svg_issues) == 72
                assert any(i.code == "DISPLAY_FONT_IN_BODY_ERROR" and i.path.endswith(".mono")
                           for i in svg_issues)
                warnings = collect_svg_static_warnings(folder, spec=spec)
                assert {14, 16} <= {w["slide_number"] for w in warnings
                                    if w["code"] == "FONT_CONFLICT_SLIDE_WARNING"}
                assert any(i.location == "mono" and i.code == "DISPLAY_FONT_IN_BODY_ERROR"
                           for i in issues)
                assert {14, 16} <= {i.page for i in issues if i.code == "FONT_CONFLICT_SLIDE_WARNING"
                                    and all(f in i.family for f in ("Aa之云体", "思源黑体", "Ragnorth ExtLt"))}


def test_svg_policy(tmp_path):
    from scripts.validate import validate_svg, collect_svg_static_warnings
    path = tmp_path / "renamed.svg"
    path.write_text("""<svg viewBox="0 0 1280 720">
      <g id="card" font-family="Wagon Extra Light" style="font-weight:600">
        <text data-text-role="title" x="40" y="80">/run-workflow<tspan style="font-weight:400">OK</tspan></text>
        <text font-family="Aa之云体" data-text-role="title" x="40" y="150">甲</text>
        <text font-family="思源黑体" x="40" y="210">乙</text>
      </g></svg>""", encoding="utf8")
    codes = [i.code for i in validate_svg(path)]
    assert codes.count("FAUX_BOLD_ON_LIGHT_FONT_ERROR") == 1
    assert "DISPLAY_FONT_IN_BODY_ERROR" in codes
    assert any(w["code"] == "FONT_CONFLICT_SLIDE_WARNING" and "card" in w["message"]
               for w in collect_svg_static_warnings(path))
    path.write_text("""<svg viewBox="0 0 1280 720">
      <text data-text-role="title" font-family="Aa之云体" x="20" y="60">封面</text>
      <text font-family="思源黑体" x="20" y="120">正文</text>
      <text font-family="Cascadia Mono" x="20" y="180">/run-workflow</text>
    </svg>""", encoding="utf8")
    assert not validate_svg(path)


def test_theme_contract_and_binding(tmp_path):
    from scripts.ppt_master_runtime import build_theme_font_spec
    from scripts.validate import validate_spec, collect_spec_warnings

    spec = json.loads((Path(__file__).parent / "fixtures/v7/spec.json").read_text("utf8"))
    path = tmp_path / "03_spec.json"
    fonts = spec["theme"]["fonts"]
    fonts.update(display_cjk="Aa之云体", display_latin="Ragnorth ExtLt",
                 heading_cjk="Aa之云体", heading_latin="Georgia", body_cjk="思源黑体",
                 body_latin="Segoe UI", mono="Cascadia Mono")
    path.write_text(json.dumps(spec), "utf8")
    assert not validate_spec(path)
    theme = build_theme_font_spec(fonts, installed_fonts={"aa之云体", "思源黑体"})
    assert (theme.major.ea, theme.major.latin, theme.minor.ea) == ("Aa之云体", "Georgia", "思源黑体")
    fonts.update(mono="Ragnorth ExtLt", body_latin="AbsentFontXYZ99")
    path.write_text(json.dumps(spec), "utf8")
    assert any(i.code == "DISPLAY_FONT_IN_BODY_ERROR" and i.path.endswith(".mono")
               for i in validate_spec(path))
    assert any(w["code"] == "MISSING_FONT_FACE_WARNING" and "AbsentFontXYZ99" in w["message"]
               for w in collect_spec_warnings(path))


def test_template_does_not_promote_decoration():
    from scripts.template_onboard import Styles
    from lxml import etree
    root = etree.fromstring("""<svg><text font-family="Aa之云体" font-size="60">封面</text>
       <text font-family="Ragnorth" font-size="22">ABC</text>
       <text font-family="Ragnorth" font-size="20">XYZ</text>
       <text font-family="思源黑体" font-size="18">段落</text></svg>""".encode())
    styles = Styles()
    styles.observe(list(root), root)
    brand = styles.tokens({"colors": {}, "fonts": {}})
    assert brand["fonts"]["body"] == "思源黑体"
    assert any("Ragnorth" in w and "display" in w for w in brand["font_classification_warnings"])


def test_gate1_risk_requires_explicit_confirmation(tmp_path):
    from test_v6_defaults import start, cli, respond
    deck = tmp_path / "garden"
    start(deck)
    args = ("approvals", "show-1", deck, "--font-request", "全部英文使用 Ragnorth ExtLt")
    shown = cli(*args)
    risk = shown["font_risk"]
    sample = (deck / risk["sample"]).read_text("utf8")
    for token in ("UTC", "ANTIGRAVITY", "Teamwork", "/run-workflow", "Cascadia Mono", "Ragnorth ExtLt"):
        assert token in sample
    respond(deck, shown, "同意大纲", ok=False)
    shown = cli(*args)
    assert respond(deck, shown, "明知风险仍强制使用，同意大纲")["decision"] == "approve"


def test_missing_face_and_conflict_are_visible_in_svg_cli(tmp_path):
    from test_v6_defaults import cli
    path = tmp_path / "sample.svg"
    path.write_text("""<svg viewBox="0 0 1280 720">
       <g id="offer"><text x="30" y="70" font-family="AbsentFontXYZ99">甲</text>
       <text x="30" y="140" font-family="思源黑体">乙</text></g></svg>""", "utf8")
    report = cli("validate", "svg", path, "--json")
    assert {"MISSING_FONT_FACE_WARNING", "FONT_CONFLICT_SLIDE_WARNING"} <= {
        w["code"] for w in report["warnings"]}


def test_delivery_stops_on_native_faux_bold(tmp_path):
    import pytest
    from scripts.native_delivery import inspect_package
    doc = Presentation()
    slide = doc.slides.add_slide(doc.slide_layouts[6])
    run = slide.shapes.add_textbox(0, 0, 100, 100).text_frame.paragraphs[0].add_run()
    run.font.name = "Example Thin"
    run.font.bold = True
    run.text = "ABC"
    doc.save(tmp_path / "copy.pptx")
    (tmp_path / "02_outline.json").write_text("{}", "utf8")
    (tmp_path / "03_spec.json").write_text('{"theme":{"fonts":{"mono":"Consolas"}}}', "utf8")
    with pytest.raises(ValueError, match="FAUX_BOLD_ON_LIGHT_FONT_ERROR"):
        inspect_package(tmp_path, tmp_path / "copy.pptx", [9])


def test_mixed_run_is_not_two_cjk_families():
    from pptx.oxml.ns import qn
    from pptx.oxml.xmlchemy import OxmlElement
    from scripts.native_delivery import audit_font_pairing
    doc = Presentation()
    group = doc.slides.add_slide(doc.slide_layouts[6]).shapes.add_group_shape()
    run = group.shapes.add_textbox(0, 0, 100, 100).text_frame.paragraphs[0].add_run()
    run.text = "文案 ABC"
    run.font.name = "Segoe UI"
    ea = OxmlElement("a:ea")
    ea.set("typeface", "思源黑体")
    run._r.find(qn("a:rPr")).append(ea)
    findings = audit_font_pairing(doc, {"theme": {"fonts": {}}}, [27])
    assert not any(i.code == "FONT_CONFLICT_SLIDE_WARNING" for i in findings)


def test_measure_uses_cjk_slots(toc, capsys):
    from test_v6_template_measure import fit
    path = toc / "03_spec.json"
    spec = json.loads(path.read_text("utf8"))
    spec["theme"]["fonts"].update(heading="Georgia", body="Segoe UI",
                                  heading_cjk="Microsoft YaHei", body_cjk="Microsoft YaHei")
    path.write_text(json.dumps(spec), "utf8")
    report = fit(toc, capsys)
    assert report["status"] == "candidates"
    assert report["request"]["body"]["family"] == "Microsoft YaHei"


def test_gate1_reads_design_direction_and_binds_comparison(tmp_path):
    from test_v6_defaults import start, cli, respond
    deck = tmp_path / "garden"
    start(deck)
    path = deck / "02_outline.json"
    outline = json.loads(path.read_text("utf8"))
    outline["visual_strategy"]["principles"] = ["正文用 Ragnorth ExtLt"]
    path.write_text(json.dumps(outline), "utf8")
    shown = cli("approvals", "show-1", deck)
    sample = deck / shown["font_risk"]["sample"]
    sample.write_text("<svg/>", "utf8")
    respond(deck, shown, "明知风险仍强制使用，同意大纲", ok=False)
    assert not json.loads(path.read_text("utf8"))["approved_by_user"]


def test_blocking_svg_still_reports_card_warning(tmp_path, capsys):
    from scripts.validate import main
    path = tmp_path / "mixed.svg"
    path.write_text("""<svg viewBox="0 0 1280 720"><g id="a">
      <text x="20" y="60" font-family="Aa之云体" data-text-role="body">甲</text>
      <text x="20" y="110" font-family="思源黑体">乙</text></g></svg>""", "utf8")
    assert main(["svg", str(path), "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert any(w["code"] == "FONT_CONFLICT_SLIDE_WARNING" for w in report["warnings"])


def test_nested_card_boundaries_survive_conversion(tmp_path):
    from scripts.native_delivery import audit_font_pairing
    from scripts.native_text import audit_native_text
    from scripts.ppt_master_runtime import convert_svgs_to_native_pptx
    from scripts.validate import collect_svg_static_warnings

    path = tmp_path / "slide_01.svg"
    path.write_text("""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">
      <g id="row" font-size="26">
        <g id="tile1" data-card-id="offer">
          <g id="title1"><rect x="10" y="70" width="10" height="10"/><text x="30" y="80" font-family="SimSun">标题</text></g>
          <g id="body1"><rect x="10" y="140" width="10" height="10"/><text x="30" y="150" font-family="Microsoft YaHei">正文</text></g>
        </g>
        <g id="tile2" data-card-id="neighbor">
          <g id="title2"><rect x="680" y="70" width="10" height="10"/><text x="700" y="80" font-family="KaiTi">邻卡</text></g>
        </g>
      </g></svg>""", "utf8")
    package = convert_svgs_to_native_pptx([path], tmp_path / "cards.pptx")
    audit = audit_native_text(package, [(1, path)])
    issues = audit_font_pairing(Presentation(package), {"theme": {"fonts": {}}}, [1], audit)
    native = [(i.location, i.family) for i in issues if i.code == "FONT_CONFLICT_SLIDE_WARNING"
              and i.location != "slide"]
    svg = [w["message"] for w in collect_svg_static_warnings(path)
           if w["code"] == "FONT_CONFLICT_SLIDE_WARNING" and "offer" in w["message"]]
    assert native == [("offer", "Microsoft YaHei, SimSun")]
    assert len(svg) == 1 and "KaiTi" not in svg[0]


def test_duplicate_card_titles_keep_only_unambiguous_roles(tmp_path):
    from scripts.native_delivery import audit_font_pairing
    from scripts.native_text import audit_native_text
    from scripts.ppt_master_runtime import convert_svgs_to_native_pptx

    path = tmp_path / "slide_01.svg"
    for other_role in ("title", "body"):
        path.write_text(f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">
          <g data-block-id="headings" font-size="36" font-family="Ragnorth ExtLt">
            <g data-card-id="west"><text x="40" y="80" data-text-role="title">OFFER</text></g>
            <g data-card-id="east"><text x="740" y="80" data-text-role="{other_role}">OFFER</text></g>
          </g></svg>""", "utf8")
        package = convert_svgs_to_native_pptx([path], tmp_path / f"{other_role}.pptx")
        audit = audit_native_text(package, [(1, path)])
        assert [r["role"] for r in audit["runs"]] == [other_role, other_role]
        assert all(not r.get("card_id") for r in audit["runs"])
        assert {r.get("card_id") for r in audit["manual_review"] if r.get("card_id")} == {"west", "east"}
        findings = audit_font_pairing(Presentation(package), {"theme": {"fonts": {}}}, [1], audit)
        errors = [i for i in findings if i.code == "DISPLAY_FONT_IN_BODY_ERROR"]
        assert len(errors) == (0 if other_role == "title" else 2)
