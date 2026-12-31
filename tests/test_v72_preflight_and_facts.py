"""Slice 3 tests: zero-false-positive preflight, pause-punctuation-safe facts check, and label-value swap detection."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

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
