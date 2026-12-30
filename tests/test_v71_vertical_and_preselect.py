from pathlib import Path
from test_v6_build import candidate
from pptx import Presentation
from pptx.oxml.ns import qn
from test_v6_skeleton import a, build_pptx, make_skeleton_toc, plain_page, outline, spec, upstream, calibrate
from scripts.template_skeleton import generate
from scripts.template_preselect import preselect

TITLE = "如何学习一个全新的概念呢"


def test_vertical_build(tmp_path, outline, spec, upstream, capsys):
    def prepare(deck, outline, spec):
        root = deck / "01_sources/templates"
        path = deck / "01_sources/toc.json"
        geo = a.read(path)["layout"]
        def probe(title=TITLE):
            cal = a.read(path)
            req = dict(sources=[cal["source"]], canvas=cal["canvas"], estimated_blocks=4,
                       reading_task=geo["reading_task"], relation=geo["relation"], action_title=title)
            if title is None:
                del req["action_title"]
            return preselect(root, req, [path])["directory_compatibility"][0]
        assert probe()["kind"] == "cross_quadrant"
        spec["slides"][1].pop("template_elements")
        geo.update(reserved=[], skeleton_kind="list_strip")
        for i, slot in enumerate(geo["slots"]):
            slot.update(rect=[500, 100+130*i, 640, 80], baseline=155+130*i)
        (root / "试点/layouts/layout_15.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"><rect width="1280" height="720" fill="#FFFFFF"/></svg>', "utf8")
        a.atomic(path, calibrate(root, "试点", geo))
        assert probe()["kind"] == "list_strip"
        shallow = a.read(path)["layout"]
        shallow["title_slot"].update(rect=[140,230,300,10], padding=[1]*4, baseline=235)
        a.atomic(path, calibrate(root, "试点", shallow))
        assert not probe("本次学习目录")["compatible"]
        geo.update(skeleton_kind="vertical_columns")
        geo["title_slot"].update(rect=[140,230,130,260], padding=[4]*4, baseline=270)
        cal = calibrate(root, "试点", geo)
        a.atomic(path, cal)
        assert probe(None)["compatible"]
        narrow = a.read(path)["layout"]
        narrow["title_slot"]["rect"][2] = 40
        a.atomic(path, calibrate(root, "试点", narrow))
        assert not probe(None)["compatible"]
        a.atomic(path, cal)
        info = probe()
        assert info["kind"] == "vertical_columns" and info["title_capacity"] >= 12
        for mixed in ("第一章：证据", "AI 学习方法"):
            assert not probe(mixed)["compatible"]
        outline["visual_strategy"]["template_duties"][0].update(source=cal["source"], required_features=["竖排标题"])
        for data in (outline, spec):
            data["slides"][1]["action_title"] = TITLE
    deck = make_skeleton_toc(tmp_path, outline, spec, upstream, capsys, prepare=prepare)
    from scripts.template_duties import select_pilot
    from copy import deepcopy
    probe = deepcopy(outline)
    for n, page in enumerate(probe["slides"], 1):
        page.update(page_type="section_divider", density="low")
    probe["slides"].extend(dict(slide_number=n, page_type="section_divider") for n in (4, 5))
    probe["visual_strategy"]["template_duties"][0].update(
        required=False, target_slides=[5], required_features=["章节标题"])
    assert 5 in select_pilot(probe, deck=deck)["pilot_slides"]
    receipt = generate(deck, 2)
    assert (deck / receipt["svg"]).read_text("utf8").count('data-writing-mode="vertical-rl"') == 1
    plain_page(deck, 1)
    package = Path(build_pptx.build_deck(deck, pilot=True)["pptx_path"])
    title, = [s for s in Presentation(package).slides[1].shapes if s.name.startswith("toc-title")]
    assert title.text == TITLE
    assert title.element.find(".//"+qn("a:bodyPr")).get("vert") == "eaVert"


def test_override_respects_duties():
    from scripts.template_duties import _check_spec
    duty = dict(duty_id="chart", role="structure", target_slides=[1], required=True,
                reuse="adapted", reason="改为闭环", source=dict(layout_id="a", template_layout_ref="b"))
    o = dict(slides=[dict(slide_number=1, page_type="content", action_title=TITLE)],
             visual_strategy=dict(template_duties=[duty]))
    s = dict(slides=[dict(slide_number=1, action_title=TITLE, blocks=[], duty_refs=["chart"],
             template_layout_ref="b", layout_decision=dict(mode="manual", layout_id="a",
             semantic_override=dict(reason="循环修订", preserve_visual_genes=True)))])
    assert not list(_check_spec(None,o,s))
    from scripts.template_contribution import _override_style
    from lxml import etree
    root = etree.fromstring(b'<svg><text x="100" y="200" font-family="Arial" fill="#FFFFFF">Body</text></svg>')
    theme = dict(palette=dict(text_primary="#FFFFFF"), fonts=dict(body="Arial"))
    canvas = dict(width_px=1280, height_px=720)
    assert not list(_override_style(root, theme, canvas))
    root[0].set("fill", "#000000")
    root[0].set("font-family", "Consolas")
    assert len(list(_override_style(root, theme, canvas))) == 2
    duty["reuse"] = "exact"
    assert list(_check_spec(None,o,s))


def test_approved_body_override_validates_and_keeps_measurement(tmp_path, outline, spec, upstream, capsys):
    from scripts.validate import validate_spec
    from scripts.template_contribution import audit_contributions

    def prepare(deck, outline, spec):
        outline["slides"][1]["page_type"] = "content"
        outline["slides"][1]["speaker_notes_hint"] = "[NO_EXTERNAL_SOURCE]"
        strategy = outline["visual_strategy"]
        strategy["template_mode"] = "template_fusion"
        strategy["template_duties"][0].update(reuse="adapted", reason="四章构成循环",
                                               required_features=["四个节点"])
        spec["slides"][1].pop("template_elements")

    deck = make_skeleton_toc(tmp_path, outline, spec, upstream, capsys, prepare=prepare)
    path = deck / "03_spec.json"
    data = a.read(path)
    page = data["slides"][1]
    page["layout_decision"]["semantic_override"] = dict(reason="循环修订", preserve_visual_genes=True)
    a.atomic(path, data)
    assert not validate_spec(path, outline=deck / "02_outline.json", check_templates=True)
    svg = deck / "04_slides" / page["output_svg"]
    labels = "".join(f'<text x="{200+100*i}" y="200" data-block-id="b{i}">{p}</text>'
                     for i,p in enumerate(outline["slides"][1]["key_points"], 1))
    markup = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" '
              'data-duty-id="toc" data-template-layout="试点/layouts/layout_15.svg" '
              'font-family="Microsoft YaHei" fill="#132D46">'
              '<path d="M250 250 Q450 400 650 250 Z" fill="#19617D"/>' + labels + '</svg>')
    svg.write_text(markup, "utf8")
    assert not audit_contributions(deck, numbers=[2])["errors"]
    for change, reason in [
        (markup.replace("#132D46", "#000123"), "palette"),
        (markup.replace("#19617D", "#BADBAD"), "palette"),
        (markup.replace("</svg>", '<text x="100" y="200" font-size="20">'
                        '<a href="#slide-1" fill="#550011">详情</a></text></svg>'), "palette"),
        (markup.replace("<path ", '<path stroke="#BADBAD" '), "palette"),
        (markup.replace('x="300"', 'x="1200"'), "margin"),
        (markup.replace("</svg>", '<text x="1160" y="200" letter-spacing="8">ABCD</text></svg>'), "margin"),
        (markup.replace("</svg>", '<text x="1150" y="200">A<tspan dx="80">B</tspan></text></svg>'), "margin"),
        (markup.replace('x="300"', 'x="300" text-anchor="invalid"'), "anchor"),
        (markup.replace(labels, f'<g transform="translate(1000 0)">{labels}</g>'), "margin"),
        (markup.replace(labels, f'<g style="font-size:9px">{labels}</g>'), "size"),
        (markup.replace(labels, f'<g transform="scale(0.5)">{labels}</g>'), "size"),
        (markup.replace('x="300"', 'x="300" data-text-role="title" font-size="18"'), "size"),
    ]:
        svg.write_text(change, "utf8")
        errors = audit_contributions(deck, numbers=[2])["errors"]
        assert any(reason in e for e in errors), (reason, errors)
    svg.write_text(markup, "utf8")
    data["theme"]["fonts"]["heading"] = "Arial"
    a.atomic(path, data)
    assert validate_spec(path, outline=deck / "02_outline.json", check_templates=True)


def test_v70_directory_replays_only_complete_original_geometry(tmp_path, outline, spec, upstream, capsys):
    from lxml import etree
    from scripts.template_skeleton import check_svg

    deck = make_skeleton_toc(tmp_path, outline, spec, upstream, capsys)
    receipt = generate(deck, 2)
    path = deck / receipt["svg"]
    root = etree.parse(str(path)).getroot()
    root.find("./{*}text[@id='toc-title']").set("y", str(receipt["title_slot"]["baseline"]))
    for i, slot in enumerate(receipt["slots"], 1):
        root.find(f"./{{*}}text[@id='number-{i}']").set("y", str(slot["baseline"] - 68))
    old = etree.tostring(root, encoding="utf-8") + b"\n"
    path.write_bytes(old)
    assert not check_svg(deck, 2)
    generate(deck, 2)
    assert path.read_bytes() == old
    plain_page(deck, 1)
    assert build_pptx.build_deck(deck, pilot=True)["slides_built"] == [1, 2]
    root.find("./{*}text[@id='number-2']").set("y", "333")
    path.write_bytes(etree.tostring(root))
    assert check_svg(deck, 2)


def test_tall_left_slot_preserves_legacy_strip():
    from scripts.template_layout import directory_kind
    from lxml import etree

    root = etree.fromstring(b'<svg viewBox="0 0 1280 720"/>')
    layout = dict(title_slot=dict(rect=[100,100,200,400]), reserved=[],
                  slots=[dict(rect=[500, y, 600, 80]) for y in (100, 300)])
    cal = dict(layout=layout, canvas=dict(width_px=1280, height_px=720))
    assert directory_kind(root, cal) == "list_strip"
    layout["skeleton_kind"] = "list_strip"
    assert directory_kind(root, cal) == "list_strip"


def test_pilot_prioritizes_vertical_divider_by_approved_duty():
    from scripts.template_duties import select_pilot
    slides = [dict(slide_number=n, page_type="section_divider", visual_intent="none") for n in range(1, 6)]
    duty = dict(duty_id="section", required=False, role="structure", target_slides=[5],
                required_features=["原生竖排标题"])
    plan = dict(slides=slides, visual_strategy=dict(template_duties=[duty]))
    assert 5 in select_pilot(plan)["pilot_slides"]


def test_override_measures_positioned_lines_and_checks_their_actual_paint():
    from lxml import etree
    from scripts.template_contribution import _override_style
    theme = dict(palette=dict(text_primary="#FFFFFF"), fonts=dict(body="Arial"))
    canvas = dict(width_px=1280, height_px=720)
    root = etree.fromstring(b'<svg><text font-family="Arial" fill="#FFF">'
                            b'<tspan x="100" y="200">One</tspan>'
                            b'<tspan x="100" y="250">Two</tspan></text></svg>')
    assert not list(_override_style(root, theme, canvas))
    root[0][1].set("x", "1215")
    assert any("margin" in e for e in _override_style(root, theme, canvas))
    root[0][1].set("x", "100")
    root[0][1].set("style", "fill:#BADBAD")
    assert any("palette" in e for e in _override_style(root, theme, canvas))
    root[0][1].set("style", "fill:inherit")
    assert not list(_override_style(root, theme, canvas))
    etree.SubElement(root, "style").text = "tspan {fill: #BADBAD !important}"
    assert list(_override_style(root, theme, canvas))


def test_override_measures_visual_lines_with_relative_and_absolute_baselines():
    from lxml import etree
    from scripts.template_contribution import _override_style
    theme = dict(palette=dict(text_primary="#FFFFFF"), fonts=dict(body="Arial"))
    canvas = dict(width_px=1280, height_px=720)

    def issues(content, x=100, y=640):
        root = etree.fromstring(f'<svg><text x="{x}" y="{y}" font-size="16" font-family="Arial" '
                                f'fill="#FFF">{content}</text></svg>')
        return list(_override_style(root, theme, canvas))

    first = '<tspan x="100" dy="32">One</tspan>'
    assert any("margin" in e for e in issues(first + '<tspan x="100" dy="32">Two</tspan>'))
    assert not issues(first + '<tspan x="100" y="620" dy="32">Two</tspan>')
    assert not issues('First row<tspan x="1130" dy="32">Second row</tspan>', 1130, 200)
    assert any("margin" in e for e in issues('First row<tspan>Second row</tspan>', 1130, 200))
    assert any("margin" in e for e in issues('<tspan x="1130">First row</tspan>Second row'))
    assert any("size" in e for e in issues(first + '<tspan y="200" font-size="8">Small</tspan>'))
    assert not issues('A<tspan dx="12">B</tspan>', 1150, 200)
    assert any("margin" in e for e in issues('A<tspan dx="80">B</tspan>', 1150, 200))
    assert any("margin" in e for e in issues('A<tspan dx="-80">B</tspan>', 100, 200))
    assert not issues('<tspan x="1120" dx="40" y="200">ABCD</tspan>')
    assert not issues('<tspan letter-spacing="2">ABCD</tspan>', 1160, 200)
    assert any("margin" in e for e in issues('<tspan letter-spacing="8">ABCD</tspan>', 1160, 200))
    assert any("margin" in e for e in issues('A<tspan dx="3em"><tspan>B</tspan></tspan>', 1150, 200))
    assert any("margin" in e for e in issues('A<tspan baseline-shift="super">B</tspan>', 100, 61))
    assert not issues('A<tspan baseline-shift="super">B</tspan>', 100, 80)
    assert not issues('A<tspan dx="10">B</tspan>C', 1170, 200)
    assert any("margin" in e for e in issues('A<tspan dx="20">B</tspan>C', 1170, 200))


def test_body_cannot_reposition_text_through_vertical_directory_metadata(candidate):
    import pytest
    path = candidate / "04_slides/slide_01.svg"
    path.write_text(path.read_text("utf8").replace('data-text-role="title"',
        'data-text-role="title" id="toc-title" data-slot-rect="[0,0,30,90]" '
        'data-padding="[1,1,1,1]" data-writing-mode="vertical-rl"'), "utf8")
    with pytest.raises(build_pptx.BuildError, match="measured directory"):
        build_pptx.build_deck(candidate, pilot=True)


def test_override_respects_explicit_font_roles():
    from lxml import etree
    from scripts.template_contribution import _override_style
    theme = dict(palette=dict(text_primary="#FFFFFF"),
                 fonts=dict(body="Arial", mono="Consolas", heading="Georgia", display_latin="Georgia"))
    canvas = dict(width_px=1280, height_px=720)
    for role, family in [("code","Consolas"), ("mono","Consolas"), ("command","Consolas"),
                         ("display_latin","Georgia"), ("heading","Georgia")]:
        root = etree.fromstring(f'<svg><text x="100" y="200" font-size="24" font-family="{family}" '
                                f'data-text-role="{role}" fill="#FFF">Example</text></svg>')
        assert not list(_override_style(root, theme, canvas)), role
        root[0].set("font-family", "Arial")
        assert list(_override_style(root, theme, canvas)), role


def test_damaged_template_keeps_outline_cli_diagnostics(tmp_path, outline, spec, upstream, capsys):
    import json
    from scripts import validate
    deck = make_skeleton_toc(tmp_path, outline, spec, upstream, capsys)
    (deck / "01_sources/templates/试点/layouts/layout_15.svg").write_text("<svg>", "utf8")
    capsys.readouterr()
    assert validate.main(["outline",str(deck / "02_outline.json"),"--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert not report["ok"] and report["errors"]


def test_pilot_uses_high_density_visual_intent_after_duty_coverage():
    from scripts.template_duties import select_pilot
    slides = [dict(slide_number=n, page_type="content", density="high", visual_intent="none")
              for n in range(1,6)]
    slides[3]["density"] = "low"
    outline = dict(slides=slides, visual_strategy=dict(template_duties=[]))
    assert select_pilot(outline)["pilot_slides"] == [1,2,3]
    slides[-1]["visual_intent"] = "diagram"
    assert select_pilot(outline)["pilot_slides"] == [1,2,5]
    outline["visual_strategy"]["template_duties"] = [
        dict(duty_id=str(n), required=True, target_slides=[n]) for n in (1,2,3)]
    assert select_pilot(outline)["pilot_slides"] == [1,2,3]


def test_override_resolves_inherited_tracking_where_declared_and_audits_link_paint():
    from lxml import etree
    from scripts.template_contribution import _override_style
    theme = dict(palette=dict(text_primary="#000000"), fonts=dict(body="Arial"))
    canvas = dict(width_px=1280, height_px=720)

    def issues(markup):
        root = etree.fromstring(f'<svg font-family="Arial" fill="#000000">{markup}</svg>')
        before = etree.tostring(root)
        errors = list(_override_style(root,theme,canvas))
        assert etree.tostring(root) == before
        return errors

    assert any("margin" in e for e in issues(
        '<text x="1110" y="200" font-size="32" letter-spacing="1em">'
        '<tspan font-size="16">ABCD</tspan></text>'))
    assert not issues('<g style="font-size:16px; letter-spacing:1em"><!--note-->'
                      '<text x="1070" y="200"><tspan font-size="32">ABCD</tspan></text></g>')
    assert not issues('<text x="1110" y="200" font-size="32" letter-spacing="1em">'
                      '<tspan font-size="16" letter-spacing="0">ABCD</tspan></text>')
    for paint in ('fill="#550011"', 'style="fill:#550011"', 'stroke="#550011"'):
        assert any("palette" in e for e in issues(
            f'<text x="100" y="200" font-size="20"><a href="#slide-1" {paint}>Details</a></text>'))
    assert not issues('<text x="100" y="200" font-size="20"><a href="#slide-1">Details</a></text>')


def test_nested_link_metrics_and_paint_match_native_run_ownership(tmp_path):
    from lxml import etree
    from scripts.ppt_master_runtime import convert_svgs_to_native_pptx
    from scripts.template_contribution import _override_style
    from scripts.svg_validation import validate_svg

    source = tmp_path / "slide_01.svg"
    source.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
        '<g style="font-family:Arial;font-size:32px;letter-spacing:0.5em;fill:#132D46">'
        '<text x="160" y="220"><tspan font-size="16" fill="#19617D">Lead'
        '<a href="#slide-1" fill="#550011">link'
        '<tspan style="fill:#774400;letter-spacing:0.25em;font-size:20px;font-weight:bold">'
        'bold</tspan>tail</a>after</tspan>End</text></g></svg>', "utf8")
    assert not validate_svg(source)
    package = convert_svgs_to_native_pptx([source], tmp_path / "nested.pptx", resource_root=tmp_path)
    doc = Presentation(package)
    expected = [
        ("Lead","19617D",1200,1200,False), ("link","550011",1200,1200,True),
        ("bold","774400",1500,375,True), ("tail","550011",1200,1200,True),
        ("after","19617D",1200,1200,False), ("End","132D46",2400,1200,False),
    ]
    actual = []
    for run in doc.slides[0].element.iter(qn("a:r")):
        props = run.find(qn("a:rPr"))
        paint = props.find(".//" + qn("a:srgbClr")).get("val")
        actual.append((run.findtext(qn("a:t")), paint, int(props.get("sz")), int(props.get("spc")),
                       props.find(qn("a:hlinkClick")) is not None))
    assert actual == expected
    root = etree.parse(str(source)).getroot()
    colors = {color: "#"+color for _,color,*_ in expected}
    canvas = dict(width_px=1280, height_px=720)
    theme = dict(palette=colors, fonts=dict(body="Arial"))
    assert not list(_override_style(root,theme,canvas))
    for missing in colors:
        reduced = dict(theme, palette={k:v for k,v in colors.items() if k != missing})
        assert any("palette" in e for e in _override_style(root,reduced,canvas)), missing
    anchor = root.find(".//{*}a")
    anchor.set("font-family", "Consolas")
    assert any("font" in e for e in _override_style(root,theme,canvas))


def test_override_checks_painted_outline_independently_of_text_fill():
    from lxml import etree
    from scripts.template_contribution import _override_style
    theme = dict(palette=dict(text_primary="#000000"), fonts=dict(body="Arial"))
    canvas = dict(width_px=1280, height_px=720)
    for content in ("ABC", '<tspan>ABC</tspan>', '<a href="#slide-1">ABC</a>',
                    '<tspan><a href="#slide-1"><tspan>ABC</tspan></a></tspan>'):
        for paint, invalid in [
            ('fill="none" stroke="#550011" stroke-width="2"', True),
            ('style="fill:none;stroke:#550011;stroke-width:2px"', True),
            ('fill="#550011" fill-opacity="0" stroke="#000000"', False),
            ('fill="#000000" stroke="#550011" stroke-opacity="0"', False),
            ('fill="none" stroke="#000000"', False),
        ]:
            root = etree.fromstring(f'<svg><g {paint}><text x="100" y="200" font-family="Arial" '
                                    f'font-size="32">{content}</text></g></svg>')
            errors = list(_override_style(root,theme,canvas))
            assert any("palette" in e for e in errors) == invalid, (content,paint,errors)


def test_same_native_run_has_same_tracking_regardless_of_inline_splits(tmp_path):
    from lxml import etree
    from scripts.template_contribution import _override_style
    from scripts.ppt_master_runtime import convert_svgs_to_native_pptx
    from scripts.svg_validation import validate_svg
    theme = dict(palette=dict(text_primary="#000000"), fonts=dict(body="Arial"))
    canvas = dict(width_px=1280, height_px=720)
    variants = ["ABCD", "".join(f"<tspan>{c}</tspan>" for c in "ABCD"),
                'A<tspan style="fill:#000000">B<tspan>C</tspan></tspan>D',
                '<a href="#slide-1">A<tspan>BC</tspan>D</a>']
    paths = []
    for n, content in enumerate(variants,1):
        path = tmp_path / f"slide_{n:02}.svg"
        path.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                        '<text x="1140" y="200" font-size="16" font-family="Arial" fill="#000000" '
                        f'letter-spacing="1em">{content}</text></svg>', "utf8")
        assert not validate_svg(path)
        paths.append(path)
    package = convert_svgs_to_native_pptx(paths, tmp_path / "tracking.pptx", resource_root=tmp_path)
    for page, path in zip(Presentation(package).slides,paths,strict=True):
        run, = page.element.iter(qn("a:r"))
        assert run.findtext(qn("a:t")) == "ABCD" and run.find(qn("a:rPr")).get("spc") == "1200"
        root = etree.parse(str(path)).getroot()
        assert any("margin" in e for e in _override_style(root,theme,canvas)), path.name
        root[0].set("x", "1100")
        assert not list(_override_style(root,theme,canvas))
    # Link boundaries and cursor advances keep the two runs separate.
    for segments in ('AB<a href="#slide-1">CD</a>', 'AB<tspan dx="1">CD</tspan>'):
        root = etree.fromstring('<svg><text x="1130" y="200" font-family="Arial" font-size="16" '
                                f'letter-spacing="1em" fill="#000000">{segments}</text></svg>')
        assert not list(_override_style(root,theme,canvas)), segments


def test_equal_native_format_does_not_erase_role_floors():
    from lxml import etree
    from scripts.template_contribution import _override_style
    root = etree.fromstring('<svg><text x="200" y="200" font-family="Arial" font-size="14" '
                            'fill="#000000"><tspan data-text-role="source">Ref</tspan>'
                            '<tspan data-text-role="body">Body</tspan></text></svg>')
    theme = dict(palette=dict(text_primary="#000000"),fonts=dict(body="Arial"))
    canvas = dict(width_px=1280,height_px=720)
    assert any("body font size" in error for error in _override_style(root,theme,canvas))
    root[0][1].set("data-text-role","source")
    assert not list(_override_style(root,theme,canvas))


def test_whitespace_keeps_advance_but_has_no_visible_size_floor():
    from lxml import etree
    from scripts.template_contribution import _override_style
    theme = dict(palette=dict(text_primary="#000000"), fonts=dict(body="Arial"))
    canvas = dict(width_px=1280, height_px=720)

    def issues(separator, x=200):
        root = etree.fromstring(f'<svg><text x="{x}" y="200" font-family="Arial" font-size="14" '
                                f'fill="#000000"><tspan font-size="20">Alpha</tspan>{separator}'
                                '<tspan font-size="20">Beta</tspan></text></svg>')
        return list(_override_style(root, theme, canvas))

    assert not issues(" ")
    assert any("font size" in e for e in issues("x"))
    # Arial 20px Alpha + Beta fit here. The 14px space pushes Beta over 1216.
    assert not issues("", 1123)
    assert any("margin" in e for e in issues(" ", 1123))
