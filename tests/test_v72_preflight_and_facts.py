"""Slice 3 tests: zero-false-positive preflight, pause-punctuation-safe facts check, and label-value swap detection."""
from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import subprocess
import zipfile
from xml.etree import ElementTree as ET

import pytest

from scripts import build_pptx, facts_check, preflight

SVG_HEADER = '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">'


def _write_svg(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{SVG_HEADER}\n{body}\n</svg>\n", encoding="utf-8")
    return path


def test_solid_low_contrast_blocked_and_complex_bg_zero_false_positives(tmp_path: Path) -> None:
    # 1. Pure solid background with contrast < 3.0 MUST be blocked
    bad_svg = _write_svg(
        tmp_path / "bad_solid.svg",
        '<rect width="1280" height="720" fill="#F1F5F9"/>'
        '<rect x="100" y="100" width="500" height="160" fill="#E2E8F0"/>'
        '<text x="140" y="190" font-size="28" fill="#CBD5E1">极低对比度文字</text>',
    )
    res_bad = preflight.preflight_svg(bad_svg, expected_canvas=(1280, 720))
    assert res_bad["ok"] is False
    assert any(e["code"] == "LOW_CONTRAST_SOLID_ERROR" for e in res_bad["errors"])

    # 2. Pure solid background with high contrast passes
    good_svg = _write_svg(
        tmp_path / "good_solid.svg",
        '<rect width="1280" height="720" fill="#F8FAFC"/>'
        '<rect x="100" y="100" width="500" height="160" fill="#0F172A"/>'
        '<text x="140" y="190" font-size="28" fill="#FFFFFF">高对比度清晰标题</text>',
    )
    res_good = preflight.preflight_svg(good_svg, expected_canvas=(1280, 720))
    assert res_good["ok"] is True

    # 3. Gradient + diagonal ribbon + rotated overlay: ZERO false positive blocking!
    complex_svg = _write_svg(
        tmp_path / "complex_bg.svg",
        '<defs><linearGradient id="g1" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0%" stop-color="#0F172A"/><stop offset="100%" stop-color="#0F766E"/></linearGradient></defs>'
        '<rect width="1280" height="720" fill="url(#g1)"/>'
        '<polygon points="0,0 500,0 380,720 0,720" fill="#1E293B" opacity="0.85"/>'
        '<text x="120" y="200" font-size="36" fill="#E2E8F0">渐变斜切底纹上的标题</text>',
    )
    res_complex = preflight.preflight_svg(complex_svg, expected_canvas=(1280, 720))
    assert res_complex["ok"] is True
    assert not any(e["code"] == "LOW_CONTRAST_SOLID_ERROR" for e in res_complex["errors"])


def test_noise_free_warnings_axis_ticks_and_video_aspect_ratio(tmp_path: Path) -> None:
    # Axis tick numbers must NOT trigger FRAGMENTED_TEXTBOX_WARNING, and video slot must NOT trigger ZERO_MEDIA_WARNING
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not available")
    deck = tmp_path / "warn_deck"
    (deck / "00_raw").mkdir(parents=True)
    mp4 = deck / "00_raw" / "clip.mp4"
    subprocess.run(
        [ffmpeg, "-y", "-f", "lavfi", "-i", "color=c=blue:s=640x360:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(mp4)],
        capture_output=True,
        check=True,
    )

    ticks = "\n".join(
        f'<text x="{80 + i * 60}" y="620" font-size="14" fill="#475569">{i * 10}%</text>'
        for i in range(15)
    )
    # Intentionally distorted video slot: 640x500 (aspect 1.28 vs 16:9 = 1.778 -> >5% distortion!)
    svg = _write_svg(
        deck / "slides" / "slide_01.svg",
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="80" y="80" font-size="32" fill="#0F172A">视频与刻度页</text>'
        f"{ticks}"
        '<rect data-video-slot="vid1" x="80" y="120" width="640" height="500" fill="#0F172A"/>',
    )
    slide_spec = {
        "slide_number": 1,
        "output_svg": "slide_01.svg",
        "native_slots": {"videos": {"vid1": {"source": "00_raw/clip.mp4"}}},
    }
    res = preflight.preflight_svg(svg, expected_canvas=(1280, 720), slide_spec=slide_spec, deck_dir=deck)
    assert res["ok"] is True
    codes = {w["code"] for w in res["warnings"]}
    assert "FRAGMENTED_TEXTBOX_WARNING" not in codes
    assert "ZERO_MEDIA_WARNING" not in codes
    assert "VIDEO_ASPECT_RATIO_WARNING" in codes


def test_facts_check_pause_punctuation_no_concat_and_swap_detection(tmp_path: Path) -> None:
    # 1. Pause punctuation becomes single space -> "12、34、56" MUST NOT match "123456"
    assert facts_check.normalize_fact_text("12、34、56") == "12 34 56"
    svg_list = _write_svg(
        tmp_path / "list.svg",
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="80" y="120" font-size="24" fill="#0F172A">三地节点数分别为 12、34、56，增速 24.5%。</text>',
    )
    ok_res = facts_check.check_slide_facts(
        [{"value": "12"}, {"value": "34"}, {"value": "56"}, {"value": "24.5", "unit": "%"}],
        svg_path=svg_list,
    )
    assert ok_res["ok"] is True

    concat_res = facts_check.check_slide_facts([{"value": "123456"}], svg_path=svg_list)
    assert concat_res["ok"] is False
    assert concat_res["errors"][0]["code"] == "FACT_VALUE_MISSING"

    # 2. Structured label-value pairing on native chart/table: passes without prose duplication,
    #    AND catches swapped A/B values!
    deck = tmp_path / "swap_deck"
    _write_svg(
        deck / "slides" / "slide_01.svg",
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="80" y="80" font-size="32" fill="#0F172A">行业占比分析</text>'
        '<rect data-chart-slot="c1" x="80" y="140" width="900" height="480" fill="#E2E8F0"/>',
    )
    spec = {
        "schema_version": "2.0",
        "project_slug": "facts-swap",
        "canvas": {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
        "theme": {
            "palette": {"bg_primary": "#FFFFFF", "bg_surface": "#F8FAFC", "text_primary": "#0F172A", "accent_primary": "#0F766E"},
            "fonts": {"heading": "Microsoft YaHei", "body": "Microsoft YaHei"},
        },
        "slides": [
            {
                "slide_number": 1,
                "output_svg": "slide_01.svg",
                "action_title": "行业占比分析",
                "native_slots": {
                    "charts": {
                        "c1": {
                            "kind": "column",
                            "categories": ["金融", "制造"],
                            "series": [{"name": "营收占比", "values": [42, 28], "unit": "%"}],
                        }
                    }
                },
                "facts": [
                    {"label": "金融", "value": 42, "unit": "%"},
                    {"label": "制造", "value": 28, "unit": "%"},
                ],
            }
        ],
    }
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    built = build_pptx.build_deck(deck)

    # Matching pairs pass WITHOUT needing prose text duplicating 42%/28% in SVG!
    good_check = facts_check.check_deck_facts(deck, pptx_path=built["pptx_path"])
    assert good_check["ok"] is True
    assert good_check["checked_count"] == 2

    # Now SWAP the values for 金融 and 制造 in facts -> MUST FAIL!
    spec["slides"][0]["facts"] = [
        {"label": "金融", "value": 28, "unit": "%"},
        {"label": "制造", "value": 42, "unit": "%"},
    ]
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    swapped_check = facts_check.check_deck_facts(deck, pptx_path=built["pptx_path"])
    assert swapped_check["ok"] is False
    assert len(swapped_check["errors"]) == 2
    assert all(e["code"] == "FACT_PAIR_MISMATCH" for e in swapped_check["errors"])


def test_lightweight_state_and_revision_loop(tmp_path: Path) -> None:
    deck = tmp_path / "state_deck"
    deck.mkdir()
    st = preflight.update_state(deck, gate1_approved=True, gate2_approved=False)
    assert st["gate1_approved"] is True
    assert (deck / "state.json").is_file()
    rev = preflight.append_revision_directive(deck, "将第 3 页图表配色调整为深青与暖橙")
    assert "将第 3 页图表配色调整为深青与暖橙" in rev.read_text(encoding="utf-8")


def _rewrite_zip_part(src_pptx: Path, dst_pptx: Path, updates: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(src_pptx, "r") as zin, zipfile.ZipFile(dst_pptx, "w") as zout:
        for info in zin.infolist():
            data = updates.get(info.filename)
            if data is None:
                data = zin.read(info.filename)
            zout.writestr(info, data, compress_type=info.compress_type)
    return dst_pptx


def test_facts_check_pptx_strict_artifact_tampering_and_units(tmp_path: Path) -> None:
    deck = tmp_path / "strict_facts_deck"
    _write_svg(
        deck / "slides" / "slide_01.svg",
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="80" y="80" font-size="30" fill="#0F172A">1937年12月19日 关键记录</text>'
        '<rect data-table-slot="roles" x="80" y="140" width="1080" height="320" fill="#E2E8F0"/>',
    )
    _write_svg(
        deck / "slides" / "slide_02.svg",
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="80" y="80" font-size="30" fill="#0F172A">安全区人数统计</text>'
        '<rect data-chart-slot="shelter" x="80" y="140" width="1040" height="440" fill="#E2E8F0"/>',
    )
    spec = {
        "schema_version": "2.0",
        "project_slug": "strict-facts",
        "canvas": {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
        "theme": {
            "palette": {"bg_primary": "#FFFFFF", "bg_surface": "#F8FAFC", "text_primary": "#0F172A", "accent_primary": "#0F766E"},
            "fonts": {"heading": "Microsoft YaHei", "body": "Microsoft YaHei"},
        },
        "pilot_slides": [1],
        "slides": [
            {
                "slide_number": 1,
                "output_svg": "slide_01.svg",
                "action_title": "1937年12月19日 关键记录",
                "native_slots": {
                    "tables": {
                        "roles": {
                            "headers": ["人物", "职务"],
                            "rows": [
                                ["杭立武", "金陵大学董事长"],
                                ["约翰·拉贝", "安全区国际委员会主席"],
                            ],
                        }
                    }
                },
                "facts": [
                    {"value": "1937年12月19日"},
                    {"label": "杭立武", "value": "金陵大学董事长"},
                    {"label": "约翰·拉贝", "value": "安全区国际委员会主席"},
                ],
            },
            {
                "slide_number": 2,
                "output_svg": "slide_02.svg",
                "action_title": "安全区人数统计",
                "native_slots": {
                    "charts": {
                        "shelter": {
                            "kind": "bar",
                            "categories": ["25个收容所（约）", "整个安全区（估计）"],
                            "series": [{"name": "难民人数", "values": [7, 25], "unit": "万人"}],
                            "legend": False,
                        }
                    }
                },
                "facts": [
                    {"label": "25个收容所（约）", "value": 7, "unit": "万人"},
                    {"label": "整个安全区（估计）", "value": 25, "unit": "万人"},
                ],
            },
        ],
    }
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

    built = build_pptx.build_deck(deck)
    good_pptx = Path(built["pptx_path"])
    pilot_built = build_pptx.build_deck(deck, pilot=True)
    pilot_pptx = Path(pilot_built["pptx_path"])

    # Baseline: both PPTX artifact mode and input-only mode (no --pptx) pass
    ok_pptx = facts_check.check_deck_facts(deck, pptx_path=good_pptx)
    assert ok_pptx["ok"] is True
    assert ok_pptx["mode"] == "pptx"
    assert ok_pptx["checked_count"] == 5

    ok_input = facts_check.check_deck_facts(deck)
    assert ok_input["ok"] is True
    assert ok_input["mode"] == "input"
    assert ok_input["checked_count"] == 5

    # Keep spec.json and SVGs fixed; tamper only built PPTX copies!
    # 1. Missing PPTX file fails immediately
    missing_res = facts_check.check_deck_facts(deck, pptx_path=deck / "output" / "does-not-exist.pptx")
    assert missing_res["ok"] is False
    assert missing_res["errors"][0]["code"] == "PPTX_MISSING"

    # 2. Slide count mismatch (1-slide pilot checked against 2-slide spec) fails immediately
    pilot_res = facts_check.check_deck_facts(deck, pptx_path=pilot_pptx)
    assert pilot_res["ok"] is False
    assert any(e["code"] == "PPTX_SLIDE_COUNT_MISMATCH" for e in pilot_res["errors"])

    with zipfile.ZipFile(good_pptx) as zf:
        s1_bytes = zf.read("ppt/slides/slide1.xml")
        chart_part = next(n for n in zf.namelist() if n.startswith("ppt/charts/chart") and n.endswith(".xml"))
        xlsx_part = next(n for n in zf.namelist() if n.startswith("ppt/embeddings/") and n.endswith(".xlsx"))
        chart_bytes = zf.read(chart_part)
        xlsx_bytes = zf.read(xlsx_part)

    # 3. Deleted/altered regular textbox on slide 1 fails
    bad_text_pptx = _rewrite_zip_part(
        good_pptx,
        tmp_path / "bad_text.pptx",
        {"ppt/slides/slide1.xml": s1_bytes.replace("1937年12月19日".encode("utf-8"), "已删除日期".encode("utf-8"))},
    )
    res_text = facts_check.check_deck_facts(deck, pptx_path=bad_text_pptx)
    assert res_text["ok"] is False
    assert any(e["code"] == "FACT_VALUE_MISSING" and e["value"] == "1937年12月19日" for e in res_text["errors"])

    # 4. Swapped table cells on slide 1 fails
    swapped_tbl = (
        s1_bytes.decode("utf-8")
        .replace("金陵大学董事长", "__TMP_ROLE__")
        .replace("安全区国际委员会主席", "金陵大学董事长")
        .replace("__TMP_ROLE__", "安全区国际委员会主席")
        .encode("utf-8")
    )
    bad_tbl_pptx = _rewrite_zip_part(good_pptx, tmp_path / "bad_tbl.pptx", {"ppt/slides/slide1.xml": swapped_tbl})
    res_tbl = facts_check.check_deck_facts(deck, pptx_path=bad_tbl_pptx)
    assert res_tbl["ok"] is False
    assert sum(1 for e in res_tbl["errors"] if e["code"] == "FACT_PAIR_MISMATCH") == 2

    # 5. Swapped chart cache values on slide 2 fails
    swapped_chart = (
        chart_bytes.decode("utf-8")
        .replace("<c:v>7.0</c:v>", "<c:v>__TMP__</c:v>")
        .replace("<c:v>25.0</c:v>", "<c:v>7.0</c:v>")
        .replace("<c:v>__TMP__</c:v>", "<c:v>25.0</c:v>")
        .encode("utf-8")
    )
    bad_chart_pptx = _rewrite_zip_part(good_pptx, tmp_path / "bad_chart.pptx", {chart_part: swapped_chart})
    res_chart = facts_check.check_deck_facts(deck, pptx_path=bad_chart_pptx)
    assert res_chart["ok"] is False
    assert any(e["code"] == "FACT_PAIR_MISMATCH" for e in res_chart["errors"])

    # 6. Tampered embedded .xlsx cell ONLY (chart XML cache intact) fails with CHART_WORKBOOK_MISMATCH
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as xin, zipfile.ZipFile(buf, "w") as xout:
        for info in xin.infolist():
            data = xin.read(info.filename)
            if info.filename == "xl/worksheets/sheet1.xml":
                data = data.decode("utf-8").replace("<v>7</v>", "<v>99</v>").encode("utf-8")
            xout.writestr(info, data, compress_type=info.compress_type)
    bad_xlsx_pptx = _rewrite_zip_part(good_pptx, tmp_path / "bad_xlsx.pptx", {xlsx_part: buf.getvalue()})
    res_xlsx = facts_check.check_deck_facts(deck, pptx_path=bad_xlsx_pptx)
    assert res_xlsx["ok"] is False
    assert any(e["code"] == "CHART_WORKBOOK_MISMATCH" for e in res_xlsx["errors"])

    # 7. Chart + .xlsx BOTH tampered to -7 (and 7E-2) with fixed facts expecting 7 / +7 MUST FAIL (with & without unit)
    def _tamper_chart_and_xlsx(old_c: str, new_c: str, old_x: str, new_x: str, out_name: str) -> Path:
        c_mod = chart_bytes.decode("utf-8").replace(old_c, new_c, 1).encode("utf-8")
        x_buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as xin, zipfile.ZipFile(x_buf, "w") as xout:
            for info in xin.infolist():
                data = xin.read(info.filename)
                if info.filename == "xl/worksheets/sheet1.xml":
                    data = data.decode("utf-8").replace(old_x, new_x, 1).encode("utf-8")
                xout.writestr(info, data, compress_type=info.compress_type)
        return _rewrite_zip_part(good_pptx, tmp_path / out_name, {chart_part: c_mod, xlsx_part: x_buf.getvalue()})

    neg7_pptx = _tamper_chart_and_xlsx("<c:v>7.0</c:v>", "<c:v>-7.0</c:v>", "<v>7</v>", "<v>-7</v>", "neg7_both.pptx")
    res_neg7_deck = facts_check.check_deck_facts(deck, pptx_path=neg7_pptx)
    assert res_neg7_deck["ok"] is False
    assert any(e["code"] == "FACT_PAIR_MISMATCH" for e in res_neg7_deck["errors"])
    assert facts_check.check_slide_facts([{"label": "25个收容所（约）", "value": "+7"}], pptx_path=neg7_pptx, slide_index=2)["ok"] is False
    assert facts_check.check_slide_facts([{"label": "25个收容所（约）", "value": 7}], pptx_path=neg7_pptx, slide_index=2)["ok"] is False
    assert facts_check.check_slide_facts([{"label": "25个收容所（约）", "value": -7, "unit": "万人"}], pptx_path=neg7_pptx, slide_index=2)["ok"] is True

    sci_pptx = _tamper_chart_and_xlsx("<c:v>7.0</c:v>", "<c:v>7E-2</c:v>", "<v>7</v>", "<v>0.07</v>", "sci_both.pptx")
    assert facts_check.check_deck_facts(deck, pptx_path=sci_pptx)["ok"] is False
    assert facts_check.check_slide_facts([{"label": "25个收容所（约）", "value": "+7"}], pptx_path=sci_pptx, slide_index=2)["ok"] is False
    assert facts_check.check_slide_facts([{"label": "25个收容所（约）", "value": 7}], pptx_path=sci_pptx, slide_index=2)["ok"] is False

    # 8. Label containing digits ('25个收容所（约）') MUST NOT match wrong value 25,
    #    and declared wrong unit ('人' instead of '万人') MUST NOT pass!
    res_label_digit = facts_check.check_slide_facts(
        [{"label": "25个收容所（约）", "value": 25}],
        pptx_path=good_pptx,
        slide_index=2,
    )
    assert res_label_digit["ok"] is False
    assert res_label_digit["errors"][0]["code"] == "FACT_PAIR_MISMATCH"

    res_wrong_unit = facts_check.check_slide_facts(
        [{"label": "25个收容所（约）", "value": 7, "unit": "人"}],
        pptx_path=good_pptx,
        slide_index=2,
    )
    assert res_wrong_unit["ok"] is False
    assert res_wrong_unit["errors"][0]["code"] == "FACT_PAIR_MISMATCH"


def test_preflight_pilot_slides_selection_and_contrast_coverage(tmp_path: Path) -> None:
    deck = tmp_path / "pilot_pf_deck"
    _write_svg(
        deck / "slides" / "slide_01.svg",
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<rect x="60" y="60" width="400" height="80" fill="#0F172A"/>'
        '<text x="80" y="110" font-size="24" fill="#FFFFFF">纯色高对比标题</text>',
    )
    # Intentionally omit slide_02.svg to simulate Stage 3 pilot before remaining slides exist
    _write_svg(
        deck / "slides" / "slide_03.svg",
        '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0%" stop-color="#0F172A"/><stop offset="100%" stop-color="#0F766E"/></linearGradient></defs>'
        '<rect width="1280" height="720" fill="url(#g)"/>'
        '<text x="80" y="120" font-size="28" fill="#FFFFFF">渐变底未覆盖纯色对比</text>',
    )
    spec = {
        "schema_version": "2.0",
        "project_slug": "pilot-pf",
        "canvas": {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
        "theme": {
            "palette": {"bg_primary": "#FFFFFF", "bg_surface": "#F8FAFC", "text_primary": "#0F172A", "accent_primary": "#0F766E"},
            "fonts": {"heading": "Microsoft YaHei", "body": "Microsoft YaHei"},
        },
        "pilot_slides": [1, 3],
        "slides": [
            {"slide_number": 1, "output_svg": "slide_01.svg", "layout_pattern": "cover"},
            {"slide_number": 2, "output_svg": "slide_02.svg", "layout_pattern": "body"},
            {"slide_number": 3, "output_svg": "slide_03.svg", "layout_pattern": "closing"},
        ],
    }
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

    full_res = preflight.preflight_deck(deck)
    assert full_res["ok"] is False
    assert any(e["code"] == "MISSING_SVG" and e["slide_number"] == 2 for e in full_res["errors"])

    pilot_res = preflight.preflight_deck(deck, pilot=True)
    assert pilot_res["ok"] is True
    assert pilot_res["slides_checked"] == [1, 3]
    assert pilot_res["solid_contrast_coverage"] == {"checked": 1, "total": 2, "uncovered_slides": [3]}

    sel_res = preflight.preflight_deck(deck, slides="1")
    assert sel_res["ok"] is True
    assert sel_res["slides_checked"] == [1]
    assert sel_res["solid_contrast_coverage"] == {"checked": 1, "total": 1, "uncovered_slides": []}


def test_facts_check_opc_isolation_workbook_integrity_and_unit_boundaries(tmp_path: Path) -> None:
    # 1. Unit boundaries: 7人参加 / 7人入住 MUST pass unit='人', 7人次 MUST fail; km/h MUST NOT match km in prose or charts
    svg_unit = _write_svg(
        tmp_path / "unit_text.svg",
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="80" y="120" font-size="24" fill="#0F172A">1937年12月19日共接待7人次，最高时速100km/h，另收容约1000名妇女。</text>',
    )
    assert facts_check.check_slide_facts([{"value": 7, "unit": "人"}], svg_path=svg_unit)["ok"] is False
    assert facts_check.check_slide_facts([{"value": 7, "unit": "人次"}], svg_path=svg_unit)["ok"] is True
    assert facts_check.check_slide_facts([{"value": 100, "unit": "km"}], svg_path=svg_unit)["ok"] is False
    assert facts_check.check_slide_facts([{"value": 100, "unit": "km/h"}], svg_path=svg_unit)["ok"] is True
    assert facts_check.check_slide_facts([{"value": "1937年"}, {"value": "约1000名"}], svg_path=svg_unit)["ok"] is True

    # Independent isolated SVGs so one valid '7人' can never mask another case
    for idx_s, phrase in enumerate(
        (
            "7人参加讨论。",
            "7人入住安全区。",
            "7人每天轮班。",
            "7人每周轮班。",
            "7人每小时轮班。",
            "有7人每小时更新一次数据。",
            "7人每分钟更新。",
        )
    ):
        svg_ok = _write_svg(
            tmp_path / f"unit_people_ok_{idx_s}.svg",
            f'<rect width="1280" height="720" fill="#FFFFFF"/><text x="80" y="120" font-size="24" fill="#0F172A">{phrase}</text>',
        )
        assert facts_check.check_slide_facts([{"value": 7, "unit": "人"}], svg_path=svg_ok)["ok"] is True
        assert facts_check.check_slide_facts([{"value": "+7", "unit": "人"}], svg_path=svg_ok)["ok"] is True

    svg_meter_ok = _write_svg(
        tmp_path / "unit_meter_ok.svg",
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="80" y="120" font-size="24" fill="#0F172A">绳索7米长，速度10 m / s，日期2026-01-07，年代1882-1997。</text>',
    )
    assert facts_check.check_slide_facts(
        [
            {"value": 7, "unit": "米"},
            {"value": 10, "unit": "m/s"},
            {"value": 10, "unit": "m / s"},
            {"value": "2026-01-07"},
            {"value": "07"},
            {"value": "1997"},
        ],
        svg_path=svg_meter_ok,
    )["ok"] is True
    assert facts_check.check_slide_facts([{"value": 10, "unit": "m"}], svg_path=svg_meter_ok)["ok"] is False

    svg_signed = _write_svg(
        tmp_path / "signed_only.svg",
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="80" y="120" font-size="24" fill="#0F172A">净变动 -7人 与 −7人，误差7E-2。</text>',
    )
    assert facts_check.check_slide_facts([{"value": 7, "unit": "人"}], svg_path=svg_signed)["ok"] is False
    assert facts_check.check_slide_facts([{"value": "+7", "unit": "人"}], svg_path=svg_signed)["ok"] is False
    assert facts_check.check_slide_facts([{"value": 7}], svg_path=svg_signed)["ok"] is False
    assert facts_check.check_slide_facts([{"value": -7, "unit": "人"}], svg_path=svg_signed)["ok"] is True

    svg_rate = _write_svg(
        tmp_path / "cn_rate.svg",
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="80" y="120" font-size="24" fill="#0F172A">风速7米每秒。</text>',
    )
    assert facts_check.check_slide_facts([{"value": 7, "unit": "米"}], svg_path=svg_rate)["ok"] is False
    assert facts_check.check_slide_facts([{"value": 7, "unit": "米每秒"}], svg_path=svg_rate)["ok"] is True

    svg_oil = _write_svg(
        tmp_path / "cn_oil_rate.svg",
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="80" y="120" font-size="24" fill="#0F172A">油价7元每升。</text>',
    )
    assert facts_check.check_slide_facts([{"value": 7, "unit": "元"}], svg_path=svg_oil)["ok"] is False
    assert facts_check.check_slide_facts([{"value": 7, "unit": "元每升"}], svg_path=svg_oil)["ok"] is True

    # Signed value inside native table cell must also reject unsigned positive 7
    tbl_neg_spec = {
        "native_slots": {"tables": {"t": {"headers": ["项", "变动"], "rows": [["人数", "−7人"]]}}}
    }
    assert facts_check.check_slide_facts([{"label": "人数", "value": 7, "unit": "人"}], slide_spec=tbl_neg_spec)["ok"] is False
    assert facts_check.check_slide_facts([{"label": "人数", "value": -7, "unit": "人"}], slide_spec=tbl_neg_spec)["ok"] is True

    assert facts_check._extract_unit_tokens("时速（km/h）") == {"km/h"}
    assert facts_check._extract_unit_tokens("速度（m / s）") == {"m/s"}
    chart_spec_kmh = {
        "native_slots": {
            "charts": {
                "spd": {"kind": "bar", "categories": ["高铁"], "series": [{"name": "速度（m / s）", "values": [80]}]}
            }
        }
    }
    assert facts_check.check_slide_facts([{"label": "高铁", "value": 80, "unit": "m/s"}], slide_spec=chart_spec_kmh)["ok"] is True
    assert facts_check.check_slide_facts([{"label": "高铁", "value": 80, "unit": "m / s"}], slide_spec=chart_spec_kmh)["ok"] is True
    assert facts_check.check_slide_facts([{"label": "高铁", "value": 80, "unit": "m"}], slide_spec=chart_spec_kmh)["ok"] is False
    assert facts_check.check_slide_facts([{"label": "高铁", "value": 80, "unit": "s"}], slide_spec=chart_spec_kmh)["ok"] is False

    # 2. Multi-series chart: series units MUST NOT leak across series, AND strict OPC / workbook checks
    deck = tmp_path / "opc_chart_deck"
    _write_svg(
        deck / "slides" / "slide_01.svg",
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="80" y="80" font-size="30" fill="#0F172A">双系列图表</text>'
        '<rect data-chart-slot="mix" x="80" y="140" width="1040" height="440" fill="#E2E8F0"/>',
    )
    spec = {
        "schema_version": "2.0",
        "project_slug": "opc-chart",
        "canvas": {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
        "theme": {
            "palette": {"bg_primary": "#FFFFFF", "bg_surface": "#F8FAFC", "text_primary": "#0F172A", "accent_primary": "#0F766E"},
            "fonts": {"heading": "Microsoft YaHei", "body": "Microsoft YaHei"},
        },
        "slides": [
            {
                "slide_number": 1,
                "output_svg": "slide_01.svg",
                "native_slots": {
                    "charts": {
                        "mix": {
                            "kind": "column",
                            "categories": ["华东", "华南"],
                            "series": [
                                {"name": "营收", "values": [120, 90], "unit": "万元"},
                                {"name": "人数", "values": [50, 40], "unit": "人"},
                            ],
                            "legend": False,
                        }
                    }
                },
                "facts": [
                    {"label": "华东 营收", "value": 120, "unit": "万元"},
                    {"label": "华东 人数", "value": 50, "unit": "人"},
                ],
            }
        ],
    }
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    good_pptx = Path(build_pptx.build_deck(deck)["pptx_path"])
    assert facts_check.check_deck_facts(deck, pptx_path=good_pptx)["ok"] is True

    # Cross-series unit leak check: '华东 营收' MUST NOT accept '人' from the second series or valAx title
    leak_res = facts_check.check_slide_facts(
        [{"label": "华东 营收", "value": 120, "unit": "人"}],
        pptx_path=good_pptx,
        slide_index=1,
    )
    assert leak_res["ok"] is False
    assert leak_res["errors"][0]["code"] == "FACT_PAIR_MISMATCH"

    with zipfile.ZipFile(good_pptx) as zf:
        pres_xml = zf.read("ppt/presentation.xml").decode("utf-8")
        pres_rels_xml = zf.read("ppt/_rels/presentation.xml.rels").decode("utf-8")
        s1_xml = zf.read("ppt/slides/slide1.xml").decode("utf-8")
        chart_part = next(n for n in zf.namelist() if n.startswith("ppt/charts/chart") and n.endswith(".xml"))
        xlsx_part = next(n for n in zf.namelist() if n.startswith("ppt/embeddings/") and n.endswith(".xlsx"))
        chart_xml = zf.read(chart_part).decode("utf-8")
        xlsx_bytes = zf.read(xlsx_part)

    # (a) Orphaned slide rel (remove <p:graphicFrame> containing <c:chart>, keep slide1.xml.rels intact) -> MUST FAIL
    s1_root = ET.fromstring(s1_xml.encode("utf-8"))
    p_ns = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
    sp_tree = s1_root.find(f".//{p_ns}spTree")
    assert sp_tree is not None
    for gf in list(sp_tree.findall(f"{p_ns}graphicFrame")):
        sp_tree.remove(gf)
    orphan_pptx = _rewrite_zip_part(good_pptx, tmp_path / "orphan_rel.pptx", {"ppt/slides/slide1.xml": ET.tostring(s1_root, encoding="utf-8")})
    assert facts_check.check_deck_facts(deck, pptx_path=orphan_pptx)["ok"] is False

    # (b) Missing c:externalData (keep .xlsx + chart rels intact) -> MUST FAIL CHART_WORKBOOK_MISSING
    c_root_no_ext = ET.fromstring(chart_xml.encode("utf-8"))
    c_ns = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
    for ext in list(c_root_no_ext.findall(f".//{c_ns}externalData")):
        c_root_no_ext.remove(ext)
    no_ext_pptx = _rewrite_zip_part(good_pptx, tmp_path / "no_ext.pptx", {chart_part: ET.tostring(c_root_no_ext, encoding="utf-8")})
    no_ext_res = facts_check.check_deck_facts(deck, pptx_path=no_ext_pptx)
    assert no_ext_res["ok"] is False
    assert any(e["code"] == "CHART_WORKBOOK_MISSING" for e in no_ext_res["errors"])

    # (c) Cleared referenced B1 header in .xlsx -> MUST FAIL CHART_WORKBOOK_MISMATCH
    buf_b1 = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as xin, zipfile.ZipFile(buf_b1, "w") as xout:
        for info in xin.infolist():
            data = xin.read(info.filename)
            if info.filename == "xl/worksheets/sheet1.xml":
                ws = ET.fromstring(data)
                s_ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                for row in ws.findall(f".//{s_ns}row"):
                    for c in list(row.findall(f"{s_ns}c")):
                        if c.get("r") == "B1":
                            row.remove(c)
                data = ET.tostring(ws, encoding="utf-8")
            xout.writestr(info, data, compress_type=info.compress_type)
    cleared_b1_pptx = _rewrite_zip_part(good_pptx, tmp_path / "cleared_b1.pptx", {xlsx_part: buf_b1.getvalue()})
    cleared_b1_res = facts_check.check_deck_facts(deck, pptx_path=cleared_b1_pptx)
    assert cleared_b1_res["ok"] is False
    assert any(e["code"] == "CHART_WORKBOOK_MISMATCH" for e in cleared_b1_res["errors"])

    # (d) Truncated category range in chart1.xml (Sheet1!$A$2:$A$3 -> Sheet1!$A$2:$A$2) -> MUST FAIL
    trunc_cat_xml = chart_xml.replace("Sheet1!$A$2:$A$3", "Sheet1!$A$2:$A$2").encode("utf-8")
    trunc_cat_pptx = _rewrite_zip_part(good_pptx, tmp_path / "trunc_cat.pptx", {chart_part: trunc_cat_xml})
    trunc_res = facts_check.check_deck_facts(deck, pptx_path=trunc_cat_pptx)
    assert trunc_res["ok"] is False
    assert any(e["code"] == "CHART_WORKBOOK_MISMATCH" for e in trunc_res["errors"])

    # (e) Category count != value count in chart1.xml -> MUST FAIL CHART_SERIES_LENGTH_MISMATCH
    c_root_len = ET.fromstring(chart_xml.encode("utf-8"))
    first_cat = c_root_len.find(f".//{c_ns}ser/{c_ns}cat//{c_ns}strCache")
    assert first_cat is not None
    pts = first_cat.findall(f"{c_ns}pt")
    first_cat.remove(pts[-1])
    len_pptx = _rewrite_zip_part(good_pptx, tmp_path / "cat_val_mismatch.pptx", {chart_part: ET.tostring(c_root_len, encoding="utf-8")})
    len_res = facts_check.check_deck_facts(deck, pptx_path=len_pptx)
    assert len_res["ok"] is False
    assert any(e["code"] == "CHART_SERIES_LENGTH_MISMATCH" for e in len_res["errors"])

    # (f) Empty sldIdLst in presentation.xml MUST read 0 slides (never fall back to unreferenced slide1.xml)
    pres_root_empty = ET.fromstring(pres_xml.encode("utf-8"))
    sld_lst = pres_root_empty.find(f"{p_ns}sldIdLst")
    assert sld_lst is not None
    for child in list(sld_lst):
        sld_lst.remove(child)
    empty_pres_pptx = _rewrite_zip_part(good_pptx, tmp_path / "empty_pres.pptx", {"ppt/presentation.xml": ET.tostring(pres_root_empty, encoding="utf-8")})
    empty_pres_res = facts_check.check_deck_facts(deck, pptx_path=empty_pres_pptx)
    assert empty_pres_res["ok"] is False
    assert any(e["code"] == "PPTX_SLIDE_COUNT_MISMATCH" and "0 slide" in e["message"] for e in empty_pres_res["errors"])

    # (g) Missing slide rel in ppt/_rels/presentation.xml.rels MUST fail explicitly (PPTX_SLIDE_REL_MISSING)
    prels_root = ET.fromstring(pres_rels_xml.encode("utf-8"))
    for rel in list(prels_root):
        if "slides/slide1.xml" in (rel.get("Target") or ""):
            prels_root.remove(rel)
    broken_srel_pptx = _rewrite_zip_part(good_pptx, tmp_path / "broken_srel.pptx", {"ppt/_rels/presentation.xml.rels": ET.tostring(prels_root, encoding="utf-8")})
    broken_srel_res = facts_check.check_deck_facts(deck, pptx_path=broken_srel_pptx)
    assert broken_srel_res["ok"] is False
    assert any(e["code"] == "PPTX_SLIDE_REL_MISSING" for e in broken_srel_res["errors"])

    # (h) Chart formula referencing Missing! instead of Sheet1! MUST fail (never fall back to first sheet)
    missing_sheet_pptx = _rewrite_zip_part(good_pptx, tmp_path / "missing_sheet.pptx", {chart_part: chart_xml.replace("Sheet1!", "Missing!").encode("utf-8")})
    missing_sheet_res = facts_check.check_deck_facts(deck, pptx_path=missing_sheet_pptx)
    assert missing_sheet_res["ok"] is False
    assert any(e["code"] == "CHART_WORKBOOK_MISMATCH" and "Missing" in e["message"] for e in missing_sheet_res["errors"])

    # (i) Broken xl/_rels/workbook.xml.rels MUST fail (never fall back to orphaned xl/worksheets/sheet1.xml)
    buf_wbrel = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as xin, zipfile.ZipFile(buf_wbrel, "w") as xout:
        for info in xin.infolist():
            data = xin.read(info.filename)
            if info.filename == "xl/_rels/workbook.xml.rels":
                rroot = ET.fromstring(data)
                for rel in list(rroot):
                    if "worksheets/" in (rel.get("Target") or ""):
                        rroot.remove(rel)
                data = ET.tostring(rroot, encoding="utf-8")
            xout.writestr(info, data, compress_type=info.compress_type)
    broken_wb_pptx = _rewrite_zip_part(good_pptx, tmp_path / "broken_wbrel.pptx", {xlsx_part: buf_wbrel.getvalue()})
    broken_wb_res = facts_check.check_deck_facts(deck, pptx_path=broken_wb_pptx)
    assert broken_wb_res["ok"] is False
    assert any(e["code"] == "CHART_WORKBOOK_INVALID" for e in broken_wb_res["errors"])

    # (j) Out-of-order <c:pt idx> aligns by real idx and PASSES; duplicate or gap idx FAILS
    c_root_reorder = ET.fromstring(chart_xml.encode("utf-8"))
    for sc in c_root_reorder.findall(f".//{c_ns}cat//{c_ns}strCache"):
        cpts = list(sc.findall(f"{c_ns}pt"))
        if len(cpts) == 2:
            sc.remove(cpts[0])
            sc.append(cpts[0])  # XML order is now idx=1 then idx=0
    reordered_pptx = _rewrite_zip_part(good_pptx, tmp_path / "reordered_idx.pptx", {chart_part: ET.tostring(c_root_reorder, encoding="utf-8")})
    assert facts_check.check_deck_facts(deck, pptx_path=reordered_pptx)["ok"] is True

    c_root_dup = ET.fromstring(chart_xml.encode("utf-8"))
    first_val_cache = c_root_dup.find(f".//{c_ns}ser/{c_ns}val//{c_ns}numCache")
    assert first_val_cache is not None
    vpts = first_val_cache.findall(f"{c_ns}pt")
    vpts[1].set("idx", "0")  # duplicate idx=0
    dup_idx_pptx = _rewrite_zip_part(good_pptx, tmp_path / "dup_idx.pptx", {chart_part: ET.tostring(c_root_dup, encoding="utf-8")})
    dup_res = facts_check.check_deck_facts(deck, pptx_path=dup_idx_pptx)
    assert dup_res["ok"] is False
    assert any(e["code"] == "CHART_CACHE_INDEX_ERROR" for e in dup_res["errors"])

    c_root_gap = ET.fromstring(chart_xml.encode("utf-8"))
    first_val_cache_g = c_root_gap.find(f".//{c_ns}ser/{c_ns}val//{c_ns}numCache")
    assert first_val_cache_g is not None
    first_val_cache_g.findall(f"{c_ns}pt")[1].set("idx", "2")  # gap: idx=0 and idx=2
    gap_idx_pptx = _rewrite_zip_part(good_pptx, tmp_path / "gap_idx.pptx", {chart_part: ET.tostring(c_root_gap, encoding="utf-8")})
    gap_res = facts_check.check_deck_facts(deck, pptx_path=gap_idx_pptx)
    assert gap_res["ok"] is False
    assert any(e["code"] == "CHART_CACHE_INDEX_ERROR" for e in gap_res["errors"])

    # (k) Slide rel pointing to a non-slide XML part (wrong RT_SLIDE type OR non-p:sld root)
    #     MUST fail EVEN when the slide has no facts declared!
    no_facts_deck = tmp_path / "no_facts_deck"
    no_facts_deck.mkdir()
    spec_no_facts = json.loads(json.dumps(spec))
    spec_no_facts["slides"][0]["facts"] = []
    (no_facts_deck / "spec.json").write_text(json.dumps(spec_no_facts, ensure_ascii=False, indent=2), encoding="utf-8")

    # Case k1: RT_SLIDE target redirected to theme1.xml (root != p:sld)
    prels_wrong_part = ET.fromstring(pres_rels_xml.encode("utf-8"))
    for rel in prels_wrong_part:
        if "slides/slide1.xml" in (rel.get("Target") or ""):
            rel.set("Target", "theme/theme1.xml")
    wrong_part_pptx = _rewrite_zip_part(
        good_pptx, tmp_path / "slide_rel_to_theme.pptx", {"ppt/_rels/presentation.xml.rels": ET.tostring(prels_wrong_part, encoding="utf-8")}
    )
    res_wrong_part = facts_check.check_deck_facts(no_facts_deck, pptx_path=wrong_part_pptx)
    assert res_wrong_part["ok"] is False
    assert any(e["code"] == "PPTX_SLIDE_PART_INVALID" for e in res_wrong_part["errors"])

    # Case k2: slide rel Type changed away from RT_SLIDE
    prels_wrong_type = ET.fromstring(pres_rels_xml.encode("utf-8"))
    for rel in prels_wrong_type:
        if "slides/slide1.xml" in (rel.get("Target") or ""):
            rel.set("Type", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme")
    wrong_type_pptx = _rewrite_zip_part(
        good_pptx, tmp_path / "slide_rel_bad_type.pptx", {"ppt/_rels/presentation.xml.rels": ET.tostring(prels_wrong_type, encoding="utf-8")}
    )
    res_wrong_type = facts_check.check_deck_facts(no_facts_deck, pptx_path=wrong_type_pptx)
    assert res_wrong_type["ok"] is False
    assert any(e["code"] == "PPTX_SLIDE_REL_INVALID" for e in res_wrong_type["errors"])


def test_preflight_tspan_uncertain_skipped_but_counted_regular_still_checked(tmp_path: Path) -> None:
    # 1. Regular same-style same-x multi-line <tspan> on low-contrast solid bg MUST still be blocked
    regular_bad = _write_svg(
        tmp_path / "regular_tspan_bad.svg",
        '<rect width="1280" height="720" fill="#E2E8F0"/>'
        '<text x="100" y="160" font-size="24" fill="#CBD5E1">'
        '<tspan x="100">第一行低对比</tspan><tspan x="100" dy="32">第二行低对比</tspan></text>',
    )
    res_reg = preflight.preflight_svg(regular_bad, expected_canvas=(1280, 720))
    assert res_reg["ok"] is False
    assert any(e["code"] == "LOW_CONTRAST_SOLID_ERROR" for e in res_reg["errors"])
    assert res_reg["solid_contrast_coverage"] == {"checked": 1, "total": 1}

    # 2. Uncertain <tspan> (style override, shifted x, x=100% vs x=100, coordinate list, em dy)
    #    MUST NOT hard-block, but MUST all count in coverage denominator!
    uncertain = _write_svg(
        tmp_path / "uncertain_tspan.svg",
        '<rect width="1280" height="720" fill="#E2E8F0"/>'
        '<text x="100" y="120" font-size="24" fill="#CBD5E1">'
        '<tspan x="100" fill="#0F172A">高对比子段</tspan><tspan x="100" dy="32">续行</tspan></text>'
        '<text x="100" y="200" font-size="24" fill="#CBD5E1">'
        '<tspan x="100">左段</tspan><tspan x="600" dy="32">错位右段</tspan></text>'
        '<text x="100" y="280" font-size="24" fill="#CBD5E1">'
        '<tspan x="100%">百分比位置</tspan></text>'
        '<text x="100" y="340" font-size="24" fill="#CBD5E1">'
        '<tspan x="100 200">坐标列表</tspan></text>'
        '<text x="100" y="400" font-size="24" fill="#CBD5E1">'
        '<tspan x="100">首行</tspan><tspan x="100" dy="1.5em">非像素行距</tspan></text>',
    )
    res_unc = preflight.preflight_svg(uncertain, expected_canvas=(1280, 720))
    assert res_unc["ok"] is True
    assert not any(e["code"] == "LOW_CONTRAST_SOLID_ERROR" for e in res_unc["errors"])
    assert res_unc["solid_contrast_coverage"] == {"checked": 0, "total": 5}
