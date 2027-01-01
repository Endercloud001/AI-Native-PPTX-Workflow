"""Slice 4 tests: slide_kit optical centering (<= 1.5px), CJK wrap, hanging quotes, 5 presets, and E2E build."""
from __future__ import annotations

import json
import os
from pathlib import Path
import zipfile
from xml.etree import ElementTree as ET

from PIL import Image, ImageDraw
import pytest

from scripts import build_pptx, ppt_master_runtime, preflight, slide_kit


@pytest.mark.skipif(os.name != "nt", reason="Requires Windows TrueType font registry")
def test_optical_center_y_accuracy_within_1_5px() -> None:
    box_top, box_h = 100.0, 80.0
    text = "2026 Q4 核心增长 24.5%"
    family, size_px = "Microsoft YaHei", 28
    baseline = slide_kit.optical_center_y(text, box_top, box_h, family=family, size_px=size_px, weight=700)
    font = slide_kit.load_pil_font(family, size_px, weight=700)
    assert font is not None

    img = Image.new("L", (600, 300), 255)
    draw = ImageDraw.Draw(img)
    draw.text((40, baseline), text, font=font, fill=0, anchor="ls")
    # Measure actual rendered ink pixels vertically
    ink_ys = [y for y in range(img.height) if any(img.getpixel((x, y)) < 200 for x in range(img.width))]
    assert ink_ys
    ink_mid = (min(ink_ys) + max(ink_ys)) / 2.0
    box_mid = box_top + box_h / 2.0
    assert abs(ink_mid - box_mid) <= 1.5, f"Optical center error {abs(ink_mid - box_mid):.2f}px > 1.5px"


def test_cjk_wrapping_and_hanging_quote() -> None:
    text = "在多文档整合与局部改版场景中，我们通过原生可编辑图表、表格与视频槽位显著提升交付效率。"
    lines = slide_kit.wrap_cjk_text(text, max_width_px=260, size_px=18)
    assert len(lines) >= 2
    for line in lines:
        assert line[0] not in "，。！？、；：）】」”’"
    assert len(lines[-1].strip()) > 1  # No 1-char widow

    q_svg = slide_kit.format_hanging_quote("“让每一页幻灯片都像专业设计师手制，打开即可直接修改。”", x=120, y=300, max_width_px=420)
    root = ET.fromstring(q_svg)
    texts = list(root.findall("text"))
    assert texts[0].text == "“"
    assert float(texts[0].get("x")) < 120.0
    assert float(texts[1].get("x")) == 120.0


def test_all_5_presets_and_font_resolution() -> None:
    assert len(slide_kit.PRESETS) == 5
    for name in slide_kit.PRESETS:
        resolved = slide_kit.resolve_preset(name, installed_fonts={"Microsoft YaHei", "Segoe UI", "Consolas"})
        assert resolved["palette"]["bg_primary"].startswith("#")
        assert resolved["fonts"]["heading"]
        assert resolved["fonts"]["body"]
        assert resolved["fonts"]["mono"]


def test_slide_kit_e2e_preflight_and_native_build(tmp_path: Path) -> None:
    deck = tmp_path / "kit_deck"
    slides_dir = deck / "slides"
    slides_dir.mkdir(parents=True)

    # Slide 1: Asymmetric cover
    c1 = slide_kit.SlideCanvas("obsidian-teal", fill_bg=False)
    c1.add(slide_kit.asymmetric_cover("AI 原生制稿引擎 V7.2", "极简架构、原生图表表格与视频嵌入实证报告", kicker="ANNUAL BRIEFING", meta="2026 Q4 · 内部评审版", preset=c1.preset))
    (slides_dir / "slide_01.svg").write_text(c1.render(), encoding="utf-8")

    # Slide 2: Diagonal header + KPI spotlight + native chart slot + takeaway bar
    c2 = slide_kit.SlideCanvas("obsidian-teal")
    c2.add(slide_kit.diagonal_header("01 · 核心指标", "瘦身 70% 后构建速度与可编辑性双提升", preset=c2.preset))
    c2.add(slide_kit.kpi_spotlight("-72%", "脚本代码行数精简", delta="14 模块", box=(72, 168, 340, 170), preset=c2.preset, dark=True))
    c2.add(slide_kit.kpi_spotlight("100%", "图表表格原生可编辑", delta="xlsx 内嵌", box=(72, 362, 340, 170), preset=c2.preset))
    c2.add(slide_kit.native_slot_rect("chart", "perf", 448, 168, 760, 440))
    c2.add(slide_kit.bottom_takeaway_bar("结论：算力全面回归版式设计与内容表达，彻底告别手工填坐标。", page_label="02", preset=c2.preset))
    (slides_dir / "slide_02.svg").write_text(c2.render(), encoding="utf-8")

    # Slide 3: Dual compare + timeline
    c3 = slide_kit.SlideCanvas("ivory-editorial")
    c3.add(slide_kit.diagonal_header("02 · 演进路径", "从“防 AI 法庭”回归极简专业制稿引擎", preset=c3.preset))
    c3.add(slide_kit.dual_compare("V7.1 痛点", ["92 个脚本与 41 份规则分散", "像素对比度误杀迫使手工填表"], "V7.2 方案", ["14 个深模块 + 单一 spec.json", "纯色低对比拦截，复杂底零误杀"], y=166, height=220, preset=c3.preset))
    c3.add(slide_kit.stage_timeline([("导入", "文档与视频探测"), ("构图", "组件库与槽位"), ("交付", "WPS 实机验收")], y=406, preset=c3.preset))
    (slides_dir / "slide_03.svg").write_text(c3.render(), encoding="utf-8")

    spec = {
        "schema_version": "2.0",
        "project_slug": "kit-e2e",
        "canvas": {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
        "theme": {
            "palette": c1.preset["palette"],
            "fonts": {
                "heading": c1.preset["fonts"]["heading"],
                "body": c1.preset["fonts"]["body"],
                "mono": c1.preset["fonts"]["mono"],
            },
        },
        "slides": [
            {"slide_number": 1, "output_svg": "slide_01.svg", "layout_pattern": "cover", "action_title": "封面"},
            {
                "slide_number": 2,
                "output_svg": "slide_02.svg",
                "action_title": "核心指标",
                "native_slots": {
                    "charts": {
                        "perf": {
                            "kind": "column",
                            "categories": ["脚本数", "文档数", "Schema数"],
                            "series": [
                                {"name": "V7.1", "values": [92, 41, 20]},
                                {"name": "V7.2", "values": [14, 5, 1]},
                            ],
                        }
                    }
                },
            },
            {"slide_number": 3, "output_svg": "slide_03.svg", "layout_pattern": "closing", "action_title": "演进路径"},
        ],
    }
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

    pf = preflight.preflight_deck(deck)
    assert pf["ok"] is True, pf["errors"]
    built = build_pptx.build_deck(deck)
    assert built["slide_count"] == 3
    assert built["is_native_editable"] is True
    assert built["native_slots"]["charts"] == 1


def test_multiline_components_reflow_to_single_wrappable_textbox(tmp_path: Path) -> None:
    deck = tmp_path / "reflow_deck"
    slides_dir = deck / "slides"
    slides_dir.mkdir(parents=True)

    c1 = slide_kit.SlideCanvas("obsidian-teal")
    long_bullet = "通过单文本框自动换行与段落重排，普通用户在 WPS 中加长任意一句话都不必手工挪动下方多个独立文本框。"
    long_quote = "“让每一页幻灯片既保持平面设计师的版式秩序，又能在 PowerPoint 和 WPS 中像原生段落一样顺畅修改。”"
    c1.add(slide_kit.dual_compare("旧痛点", [long_bullet], "新方案", ["正文改用 tspan 配合 text_flow=reflow 输出可换行文本框。"], y=80, height=260, preset=c1.preset))
    c1.add(slide_kit.format_hanging_quote(long_quote, x=120, y=420, max_width_px=420))
    svg_content = c1.render()
    assert "<tspan " in svg_content
    (slides_dir / "slide_01.svg").write_text(svg_content, encoding="utf-8")

    spec = {
        "schema_version": "2.0",
        "project_slug": "reflow-test",
        "canvas": {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
        "theme": {
            "palette": c1.preset["palette"],
            "fonts": {"heading": "Microsoft YaHei", "body": "Microsoft YaHei"},
        },
        "slides": [{"slide_number": 1, "output_svg": "slide_01.svg", "layout_pattern": "closing"}],
    }
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

    built = build_pptx.build_deck(deck)
    A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
    P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"

    with zipfile.ZipFile(built["pptx_path"]) as zf:
        root = ET.fromstring(zf.read("ppt/slides/slide1.xml"))
        wrappable_texts: list[str] = []
        for sp in root.iter(f"{{{P_NS}}}sp"):
            bp = sp.find(f".//{{{A_NS}}}bodyPr")
            txt = "".join(t.text or "" for t in sp.iter(f"{{{A_NS}}}t")).strip()
            if bp is not None and bp.get("wrap") == "square" and txt:
                wrappable_texts.append(txt)

    assert any(long_bullet in t for t in wrappable_texts), f"Expected reflowable bullet in one square-wrap box, got {wrappable_texts}"
    assert any("普通用户" in t and "独立文本框" in t for t in wrappable_texts)
    assert any("平面设计师" in t and "顺畅修改" in t for t in wrappable_texts)


@pytest.mark.skipif(os.name != "nt", reason="Requires Windows font registry")
def test_load_pil_font_localized_cjk_registry_and_missing_notice(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # 1. Direct _find_font_entries lookup rejects unrelated substrings (e.g. 'YaHei' != 'Microsoft YaHei')
    arial_entries = slide_kit._find_font_entries("Arial")
    assert arial_entries, "Expected Arial in Windows font registry"
    assert slide_kit._find_font_entries("rial") == []
    assert slide_kit._find_font_entries("YaHei") == []

    # 2. Localized Chinese registry name pointing to a single-face TTF whose getname() is English
    arial = arial_entries[0][0]
    monkeypatch.setattr(
        slide_kit,
        "_find_font_entries",
        lambda fam: [(arial, ["虚构中文注册名"])] if fam == "虚构中文注册名" else [],
    )
    resolved = slide_kit.load_pil_font("虚构中文注册名", 24)
    assert resolved is not None

    # 3. Missing font returns None and emits a brief stderr notice once
    slide_kit._WARNED_MISSING_FONTS.discard("__DefinitelyMissingFont__")
    assert slide_kit.load_pil_font("__DefinitelyMissingFont__", 24) is None
    err = capsys.readouterr().err
    assert "__DefinitelyMissingFont__" in err

    # 4. Live host verification for installed CJK Source Han faces when present
    monkeypatch.undo()
    installed = ppt_master_runtime.get_installed_windows_fonts()
    for fam in ("思源宋体 CN Heavy", "思源黑体 CN", "思源黑体 CN Bold"):
        if ppt_master_runtime.font_is_installed(fam, installed):
            assert slide_kit.load_pil_font(fam, 24) is not None, f"Installed CJK font {fam!r} failed load_pil_font()"
