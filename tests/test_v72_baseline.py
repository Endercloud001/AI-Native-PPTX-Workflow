"""V7.2 core end-to-end behavior baseline tests (10 behaviors)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from xml.etree import ElementTree as ET

import jsonschema
from PIL import Image
from pptx import Presentation
import pytest

from scripts import build_pptx, choreography, clean, ingest, media, qa_render, templates
from scripts.ppt_master_runtime import REPO_ROOT, validate_animation_package

SVG_HEADER = '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">'


def _write_svg(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{SVG_HEADER}\n{body}\n</svg>\n", encoding="utf-8")
    return path


def _minimal_spec(slides: list[dict], **extra) -> dict:
    return {
        "schema_version": "2.0",
        "project_slug": "baseline-demo",
        "canvas": {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
        "theme": {
            "source_type": "builtin_style",
            "name": "slate-teal",
            "palette": {
                "bg_primary": "#F8FAFC",
                "bg_surface": "#FFFFFF",
                "text_primary": "#0F172A",
                "text_secondary": "#475569",
                "accent_primary": "#0F766E",
                "accent_secondary": "#1D4ED8",
            },
            "fonts": {"heading": "Microsoft YaHei", "body": "Microsoft YaHei", "mono": "Consolas"},
        },
        "pilot_slides": [1],
        "slides": slides,
        **extra,
    }


def test_01_ingest_local_documents_and_manifest(tmp_path: Path) -> None:
    deck = tmp_path / "demo"
    raw = deck / "00_raw"
    raw.mkdir(parents=True)
    (raw / "brief.md").write_text("# 季度复盘\n\n营收增长 24.5%，净留存率 118%。\n", encoding="utf-8")
    (raw / "notes.txt").write_text("重点客户：32 家企业完成上线。\n", encoding="utf-8")

    # Also include a real .pptx source to verify PPTX text extraction
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    tb = slide.shapes.add_textbox(100000, 100000, 4000000, 800000)
    tb.text_frame.text = "既有演示文稿要点：区域交付周期缩短 30%"
    prs.save(str(raw / "legacy.pptx"))

    result = ingest.ingest_sources([raw], deck_dir=deck)
    assert result["ok"] is True
    assert len(result["sources"]) == 3
    manifest = json.loads((deck / "01_sources" / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["sources"]) == 3
    types = {s["source_type"] for s in manifest["sources"]}
    assert types == {"markdown", "text", "pptx"}
    assert (deck / "01_sources" / "facts.md").is_file()


def test_02_template_search_and_extract_element(tmp_path: Path) -> None:
    res = templates.search_templates(REPO_ROOT / "templates", template="demo-corp")
    assert res["ok"] is True
    assert res["total_matched"] >= 1
    first = res["results"][0]
    svg_path = REPO_ROOT / "templates" / first["sample_element_path"]
    frag = templates.extract_element(svg_path, prefix="p1bg")
    assert "<g" in frag
    assert "data-template-ref=" in frag


def test_03_media_icon_search_and_embed() -> None:
    hits = media.search_icons("chart", limit=5)
    assert len(hits) >= 1
    group_xml = media.embed_icon(REPO_ROOT / hits[0]["path"], size=36, color="#0F766E")
    assert "<g " in group_xml
    assert "#0F766E" in group_xml


def test_04_svg_to_native_pptx_build_and_notes(tmp_path: Path) -> None:
    deck = tmp_path / "deck_native"
    _write_svg(
        deck / "slides" / "slide_01.svg",
        '<rect width="1280" height="720" fill="#F8FAFC"/>'
        '<rect x="64" y="64" width="1152" height="120" rx="8" fill="#0F766E"/>'
        '<text x="96" y="136" font-family="Microsoft YaHei" font-size="36" fill="#FFFFFF">产品年度总结</text>'
        '<text x="96" y="280" font-family="Microsoft YaHei" font-size="24" fill="#0F172A">核心指标全面达标</text>',
    )
    _write_svg(
        deck / "slides" / "slide_02.svg",
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="80" y="120" font-family="Microsoft YaHei" font-size="32" fill="#0F172A">第二页重点分析</text>'
        '<text x="80" y="220" font-family="Microsoft YaHei" font-size="20" fill="#475569">面向决策层的精简结论</text>',
    )
    spec = _minimal_spec(
        [
            {"slide_number": 1, "output_svg": "slide_01.svg", "action_title": "产品年度总结", "speaker_notes": "开场白：欢迎各位。"},
            {"slide_number": 2, "output_svg": "slide_02.svg", "action_title": "第二页重点分析", "speaker_notes": "第二页讲稿。"},
        ]
    )
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

    report = build_pptx.build_deck(deck, backup=False)
    out = Path(report["pptx_path"])
    assert out.is_file()
    assert report["slide_count"] == 2
    assert report["is_native_editable"] is True
    assert report["notes_written"] == 2

    prs = Presentation(str(out))
    assert len(prs.slides) == 2
    assert prs.slides[0].notes_slide.notes_text_frame.text == "开场白：欢迎各位。"


def test_05_vertical_eavert_directory_title(tmp_path: Path) -> None:
    deck = tmp_path / "deck_vert"
    _write_svg(
        deck / "slides" / "slide_01.svg",
        '<rect width="1280" height="720" fill="#F8FAFC"/>'
        '<text id="toc-title" data-writing-mode="vertical-rl" '
        'data-slot-rect="[80,100,120,420]" data-padding="[8,8,8,8]" '
        'x="140" y="300" font-family="Microsoft YaHei" font-size="40" fill="#0F172A">目录</text>'
        '<text x="300" y="200" font-family="Microsoft YaHei" font-size="24" fill="#0F172A">01 背景与目标</text>',
    )
    spec = _minimal_spec(
        [{"slide_number": 1, "output_svg": "slide_01.svg", "action_title": "目录"}]
    )
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

    report = build_pptx.build_deck(deck, backup=False)
    prs = Presentation(report["pptx_path"])
    body_prs = prs.slides[0].element.findall(".//{http://schemas.openxmlformats.org/drawingml/2006/main}bodyPr")
    assert any(bp.get("vert") == "eaVert" for bp in body_prs)


def test_06_choreography_compile_and_validate_timing(tmp_path: Path) -> None:
    deck = tmp_path / "deck_motion"
    _write_svg(
        deck / "slides" / "slide_01.svg",
        '<rect width="1280" height="720" fill="#F8FAFC"/>'
        '<g id="title"><text x="80" y="100" font-family="Microsoft YaHei" font-size="36" fill="#0F172A">分步揭示</text></g>'
        '<g id="step1"><rect x="80" y="180" width="400" height="120" fill="#0F766E"/><text x="100" y="250" font-size="24" fill="#FFFFFF">第一步</text></g>'
        '<g id="step2"><rect x="520" y="180" width="400" height="120" fill="#1D4ED8"/><text x="540" y="250" font-size="24" fill="#FFFFFF">第二步</text></g>',
    )
    chor = {
        "stage_0_visible": ["title"],
        "beats": [
            {"beat": 1, "groups": ["step1"], "effect": "entrance_fade"},
            {"beat": 2, "swap_in_place": {"out": "step1", "in": "step2"}, "effect": "entrance_wipe"},
        ],
    }
    compiled = choreography.compile_groups(chor, ["title", "step1", "step2"])
    assert "step1" in compiled and "step2" in compiled
    spec = _minimal_spec(
        [{"slide_number": 1, "output_svg": "slide_01.svg", "action_title": "分步揭示", "choreography": chor}],
        motion={"default_transition": "fade"},
    )
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

    report = build_pptx.build_deck(deck, backup=False)
    assert report["animated_slides"] == 1
    validate_animation_package(report["pptx_path"])


def test_07_qa_render_mock_export_and_contact_sheet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    deck = tmp_path / "deck_qa"
    _write_svg(
        deck / "slides" / "slide_01.svg",
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="80" y="120" font-size="36" fill="#0F172A">QA 渲染测试</text>'
        '<text x="80" y="200" font-size="22" fill="#475569">检查导出与联系表</text>',
    )
    spec = _minimal_spec([{"slide_number": 1, "output_svg": "slide_01.svg", "action_title": "QA 渲染测试"}])
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    built = build_pptx.build_deck(deck, backup=False)

    def fake_com(engine, source, pages, width, height, timeout, *, steps=None):
        img = Image.new("RGB", (width, height), "#F8FAFC")
        img.putpixel((10, 10), (15, 118, 110))
        img.save(pages / "slide_01.png")

    monkeypatch.setattr(qa_render, "render_com", fake_com)
    report = qa_render.render_qa(built["pptx_path"], out_dir=deck / "qa" / "final", renderer="wps")
    assert report["slide_count"] == 1
    assert (deck / "qa" / "final" / "contact_sheet.png").is_file()
    assert (deck / "qa" / "final" / "slide_01.png").is_file()
    assert (deck / "qa" / "final" / "review.md").is_file()


def test_08_parse_slide_selection() -> None:
    assert build_pptx.parse_slide_selection("1,3-5,2") == [1, 2, 3, 4, 5]
    with pytest.raises(ValueError):
        build_pptx.parse_slide_selection("5-2")


def test_09_clean_dry_run_and_apply_protection(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    deck = root / "decks" / "alpha"
    (deck / "00_raw").mkdir(parents=True)
    (deck / "00_raw" / "input.md").write_text("keep", encoding="utf-8")
    (deck / "qa" / "pilot").mkdir(parents=True)
    (deck / "qa" / "pilot" / "slide_01.png").write_bytes(b"png")
    (deck / "output").mkdir(parents=True)
    (deck / "output" / "pilot.pptx").write_bytes(b"pilot")
    (deck / "output" / "deck.pptx").write_bytes(b"final")

    dry = clean.run_clean(root=root, deck="alpha", apply=False)
    assert dry["mode"] == "dry_run"
    assert dry["total_count"] == 2
    assert (deck / "qa" / "pilot" / "slide_01.png").is_file()

    applied = clean.run_clean(root=root, deck="alpha", apply=True)
    assert applied["mode"] == "apply"
    assert not (deck / "qa").exists()
    assert not (deck / "output" / "pilot.pptx").exists()
    assert (deck / "output" / "deck.pptx").is_file()
    assert (deck / "00_raw" / "input.md").is_file()


def test_10_spec_schema_single_source_of_truth() -> None:
    schema_files = list((REPO_ROOT / "contracts").rglob("*"))
    schema_files = [p for p in schema_files if p.is_file()]
    assert [p.name for p in schema_files] == ["spec.schema.json"]

    schema = json.loads((REPO_ROOT / "contracts" / "spec.schema.json").read_text(encoding="utf-8"))
    sample = _minimal_spec(
        [
            {"slide_number": 1, "output_svg": "slide_01.svg", "action_title": "封面"},
            {"slide_number": 2, "preserve_original": True, "original_slide_index": 2},
        ],
        source_pptx={"path": "00_raw/orig.pptx"},
    )
    jsonschema.validate(instance=sample, schema=schema)


def test_11_build_retries_transient_windows_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    deck = tmp_path / "deck_retry"
    _write_svg(
        deck / "slides" / "slide_01.svg",
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="80" y="120" font-size="36" fill="#0F172A">瞬态文件锁重试测试</text>'
        '<text x="80" y="200" font-size="22" fill="#475569">验证 Windows Access Denied 短退避重试</text>',
    )
    spec = _minimal_spec([{"slide_number": 1, "output_svg": "slide_01.svg", "action_title": "瞬态重试"}])
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

    real_convert = build_pptx.convert_svgs_to_native_pptx
    calls = {"n": 0}

    def flaky_convert(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise PermissionError(13, "Access is denied", "slideMaster1.xml.rels")
        return real_convert(*args, **kwargs)

    monkeypatch.setattr(build_pptx, "convert_svgs_to_native_pptx", flaky_convert)
    monkeypatch.setattr(build_pptx.time, "sleep", lambda _d: None)

    report = build_pptx.build_deck(deck, backup=False)
    assert calls["n"] == 3
    assert report["ok"] is True
    assert Path(report["pptx_path"]).is_file()

    # Non-transient errors must not be retried
    non_lock_calls = {"n": 0}

    def fail_value_error():
        non_lock_calls["n"] += 1
        raise ValueError("bad input")

    with pytest.raises(ValueError, match="bad input"):
        build_pptx._retry_transient_lock(fail_value_error)
    assert non_lock_calls["n"] == 1


def test_12_inspect_pptx_per_slide_raster_before_and_after_table(tmp_path: Path) -> None:
    img_path = tmp_path / "full.png"
    Image.new("RGB", (1280, 720), "#334155").save(img_path)

    def build_pair(raster_first: bool, out_path: Path) -> Path:
        prs = Presentation()
        prs.slide_width = 1280 * build_pptx.EMU_PER_PX
        prs.slide_height = 720 * build_pptx.EMU_PER_PX
        blank = prs.slide_layouts[6]
        order = ("raster", "table") if raster_first else ("table", "raster")
        for kind in order:
            slide = prs.slides.add_slide(blank)
            if kind == "raster":
                slide.shapes.add_picture(str(img_path), 0, 0, width=prs.slide_width, height=prs.slide_height)
            else:
                tbl = slide.shapes.add_table(2, 2, 100000, 100000, 4000000, 1000000).table
                tbl.cell(0, 0).text = "指标"
                tbl.cell(0, 1).text = "数值"
                tbl.cell(1, 0).text = "营收"
                tbl.cell(1, 1).text = "100"
        prs.save(str(out_path))
        return out_path

    before_metrics = build_pptx.inspect_pptx(build_pair(True, tmp_path / "raster_before_table.pptx"))
    after_metrics = build_pptx.inspect_pptx(build_pair(False, tmp_path / "raster_after_table.pptx"))

    for metrics in (before_metrics, after_metrics):
        assert metrics["slide_count"] == 2
        assert metrics["total_tables"] == 1
        assert metrics["full_page_raster_images"] == 1
        assert metrics["is_native_editable"] is False


def test_13_build_leftovers_and_qa_render_labels_and_review_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deck = tmp_path / "deck_qa_p1"
    for n in (1, 2):
        _write_svg(
            deck / "slides" / f"slide_0{n}.svg",
            f'<rect width="1280" height="720" fill="#FFFFFF"/>'
            f'<text x="80" y="120" font-size="36" fill="#0F172A">第 {n} 页测试标题</text>'
            f'<text x="80" y="200" font-size="22" fill="#475569">正文内容 {n}</text>',
        )
    spec = _minimal_spec(
        [
            {"slide_number": 1, "output_svg": "slide_01.svg", "action_title": "第 1 页"},
            {"slide_number": 2, "output_svg": "slide_02.svg", "action_title": "第 2 页"},
        ]
    )
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

    # Simulate both foreign-PID and own-PID leftover .pptx-build-* dirs in output/ — must ONLY report, NEVER delete
    stale_dir = deck / "output" / ".pptx-build-99999-stale"
    own_dir = deck / "output" / f".pptx-build-{os.getpid()}-own"
    for d in (stale_dir, own_dir):
        d.mkdir(parents=True)
        (d / "leftover.xml").write_text("<x/>", encoding="utf-8")

    built = build_pptx.build_deck(deck, backup=False)
    assert ".pptx-build-99999-stale" in built["leftover_build_dirs"]
    assert own_dir.name in built["leftover_build_dirs"]
    assert (stale_dir / "leftover.xml").is_file()
    assert (own_dir / "leftover.xml").is_file()

    # Mock COM export and capture labels passed to make_contact_sheet
    captured_labels: list = []
    real_sheet = qa_render.make_contact_sheet

    def spy_sheet(paths, output, title, renderer, labels=None):
        captured_labels.append(labels)
        return real_sheet(paths, output, title, renderer, labels=labels)

    def fake_com(engine, source, pages, width, height, timeout, *, steps=None):
        for i in (1, 2):
            img = Image.new("RGB", (width, height), "#F8FAFC")
            img.putpixel((10, 10), (15, 118, 110))
            img.save(pages / f"slide_0{i}.png")

    monkeypatch.setattr(qa_render, "render_com", fake_com)
    monkeypatch.setattr(qa_render, "make_contact_sheet", spy_sheet)

    qa_out = deck / "qa" / "pilot"
    rep1 = qa_render.render_qa(built["pptx_path"], out_dir=qa_out, renderer="wps", labels="1,4")
    assert captured_labels[-1] == ["1", "4"]
    assert rep1["labels"] == ["1", "4"]

    review_path = qa_out / "review.md"
    review_text_1 = review_path.read_text(encoding="utf-8")
    assert rep1["pptx_sha256"] in review_text_1

    # Add human review comments and re-render identical PPTX -> must NOT add stale banner
    custom_note = "\n- 人工审阅意见：第 04 页表格对齐良好。\n"
    review_path.write_text(review_text_1 + custom_note, encoding="utf-8")
    qa_render.render_qa(built["pptx_path"], out_dir=qa_out, renderer="wps", labels="1,4")
    same_text = review_path.read_text(encoding="utf-8")
    assert not same_text.startswith("> [待复核]")
    assert "人工审阅意见：第 04 页表格对齐良好。" in same_text

    # Modify slide 1 and rebuild -> new SHA-256 -> re-render inserts top [待复核] banner and preserves notes
    _write_svg(
        deck / "slides" / "slide_01.svg",
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="80" y="120" font-size="36" fill="#0F172A">第 1 页更新后标题</text>'
        '<text x="80" y="200" font-size="22" fill="#475569">更新后正文</text>',
    )
    built2 = build_pptx.build_deck(deck, backup=False)
    rep2 = qa_render.render_qa(built2["pptx_path"], out_dir=qa_out, renderer="wps", labels="1,4")
    assert rep2["pptx_sha256"] != rep1["pptx_sha256"]

    stale_text = review_path.read_text(encoding="utf-8")
    first_line = stale_text.splitlines()[0]
    assert first_line.startswith("> [待复核]")
    assert rep2["pptx_sha256"] in first_line
    assert "人工审阅意见：第 04 页表格对齐良好。" in stale_text
