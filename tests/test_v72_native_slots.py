"""Slice 2 tests: unified native slots (charts, tables, local .mp4 videos) + timing merge + video ingest/transcode."""
from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import subprocess
import zipfile
from xml.etree import ElementTree as ET

from pptx import Presentation
import pytest

from scripts import build_pptx, choreography, ingest, media, opc_preserve

SVG_HEADER = '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">'
P_NS = "{http://schemas.openxmlformats.org/presentationml/2006/main}"


def _make_2s_mp4(path: Path, *, codec: str = "libx264") -> Path:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not available")
    cmd = [
        ffmpeg, "-y",
        "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=2",
        "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
        "-t", "2",
        "-c:v", codec,
    ]
    if codec == "libx264":
        cmd.extend(["-pix_fmt", "yuv420p", "-c:a", "aac"])
    else:
        cmd.extend(["-c:a", "aac"])
    cmd.extend(["-shortest", str(path)])
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    return path


def test_video_ingest_probe_poster_and_transcode(tmp_path: Path) -> None:
    deck = tmp_path / "vid_ingest"
    raw = deck / "00_raw"
    raw.mkdir(parents=True)
    mp4 = _make_2s_mp4(raw / "demo.mp4", codec="libx264")

    res = ingest.ingest_sources([raw], deck_dir=deck)
    assert res["ok"] is True
    vid_entry = next(s for s in res["sources"] if s["kind"] == "video")
    assert vid_entry["width"] == 640
    assert vid_entry["height"] == 360
    assert abs(vid_entry["aspect_ratio"] - (16 / 9)) < 0.02
    assert vid_entry["video_codec"] == "h264"
    assert vid_entry["poster"] is not None
    assert (deck / vid_entry["poster"]).is_file()

    # Create a non-h264 .mov and verify prepare_video --transcode produces H.264/AAC .mp4
    mov = _make_2s_mp4(tmp_path / "legacy_clip.mov", codec="mpeg4")
    prep = media.prepare_video(mov, tmp_path / "out_vid", transcode=True)
    assert prep["transcoded"] is True
    assert prep["video_codec"] == "h264"
    assert prep["audio_codec"] == "aac"
    assert Path(prep["video_path"]).suffix == ".mp4"
    assert Path(prep["poster_path"]).is_file()


def test_native_charts_tables_videos_and_timing_merge(tmp_path: Path) -> None:
    deck = tmp_path / "native_slots_deck"
    (deck / "00_raw").mkdir(parents=True)
    (deck / "slides").mkdir(parents=True)
    _make_2s_mp4(deck / "00_raw" / "product_demo.mp4")

    # Slide 1: column chart
    (deck / "slides" / "slide_01.svg").write_text(
        f'{SVG_HEADER}<rect width="1280" height="720" fill="#F8FAFC"/>'
        '<text x="72" y="88" font-size="34" fill="#0F172A">季度营收增长柱状图</text>'
        '<rect id="slot_col" data-chart-slot="chart_rev" x="72" y="140" width="1136" height="500" fill="#E2E8F0"/></svg>',
        encoding="utf-8",
    )
    # Slide 2: doughnut chart
    (deck / "slides" / "slide_02.svg").write_text(
        f'{SVG_HEADER}<rect width="1280" height="720" fill="#F8FAFC"/>'
        '<text x="72" y="88" font-size="34" fill="#0F172A">客户行业占比环形图</text>'
        '<rect id="slot_donut" data-chart-slot="chart_share" x="140" y="140" width="600" height="500" fill="#E2E8F0"/></svg>',
        encoding="utf-8",
    )
    # Slide 3: native table
    (deck / "slides" / "slide_03.svg").write_text(
        f'{SVG_HEADER}<rect width="1280" height="720" fill="#F8FAFC"/>'
        '<text x="72" y="88" font-size="34" fill="#0F172A">核心指标对比表</text>'
        '<rect id="slot_tbl" data-table-slot="tbl_kpi" x="72" y="150" width="1136" height="440" fill="#E2E8F0"/></svg>',
        encoding="utf-8",
    )
    # Slide 4: local .mp4 video (auto poster!) + coexisting choreography beats
    (deck / "slides" / "slide_04.svg").write_text(
        f'{SVG_HEADER}<rect width="1280" height="720" fill="#0F172A"/>'
        '<g id="hdr"><text x="72" y="88" font-size="34" fill="#FFFFFF">实机演示视频与分步要点</text></g>'
        '<g id="note_card"><rect x="760" y="160" width="448" height="360" rx="12" fill="#1E293B"/>'
        '<text x="792" y="230" font-size="22" fill="#F8FAFC">支持原生点击/自动播放</text></g>'
        '<rect id="slot_vid" data-video-slot="vid_demo" x="72" y="160" width="640" height="360" fill="#334155"/></svg>',
        encoding="utf-8",
    )

    spec = {
        "schema_version": "2.0",
        "project_slug": "native-slots-e2e",
        "canvas": {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
        "theme": {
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
        "motion": {"default_transition": "fade"},
        "slides": [
            {
                "slide_number": 1,
                "output_svg": "slide_01.svg",
                "action_title": "季度营收增长柱状图",
                "native_slots": {
                    "charts": {
                        "chart_rev": {
                            "kind": "column",
                            "categories": ["Q1", "Q2", "Q3", "Q4"],
                            "series": [
                                {"name": "营收(百万元)", "values": [18.5, 22.0, 27.4, 34.8]},
                                {"name": "毛利(百万元)", "values": [11.2, 13.8, 17.5, 22.9]},
                            ],
                            "colors": ["#0F766E", "#1D4ED8"],
                            "data_labels": True,
                        }
                    }
                },
            },
            {
                "slide_number": 2,
                "output_svg": "slide_02.svg",
                "action_title": "客户行业占比环形图",
                "native_slots": {
                    "charts": {
                        "chart_share": {
                            "kind": "doughnut",
                            "categories": ["金融", "制造", "零售", "其他"],
                            "series": [{"name": "占比", "values": [42, 28, 19, 11]}],
                            "data_labels": True,
                        }
                    }
                },
            },
            {
                "slide_number": 3,
                "output_svg": "slide_03.svg",
                "action_title": "核心指标对比表",
                "native_slots": {
                    "tables": {
                        "tbl_kpi": {
                            "headers": ["指标", "2025", "2026", "变化"],
                            "rows": [
                                ["年度营收", "82.4M", "102.7M", "+24.6%"],
                                ["净留存率", "112%", "118%", "+6pp"],
                                ["交付周期", "14 天", "9 天", "-35.7%"],
                            ],
                            "col_widths": [3, 2, 2, 2],
                            "align": ["left", "right", "right", "right"],
                        }
                    }
                },
            },
            {
                "slide_number": 4,
                "output_svg": "slide_04.svg",
                "action_title": "实机演示视频与分步要点",
                "choreography": {
                    "stage_0_visible": ["hdr"],
                    "beats": [{"beat": 1, "groups": ["note_card"], "effect": "entrance_fade"}],
                },
                "native_slots": {
                    "videos": {
                        "vid_demo": {
                            "source": "00_raw/product_demo.mp4",
                            "play_mode": "auto",
                            "loop": True,
                            "mute": True,
                        }
                    }
                },
            },
        ],
    }
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

    report = build_pptx.build_deck(deck)
    assert report["native_slots"] == {"charts": 2, "tables": 1, "videos": 1}
    assert report["metrics"]["total_charts"] == 2
    assert report["metrics"]["total_tables"] == 1
    assert report["metrics"]["total_videos"] == 1

    out_pptx = Path(report["pptx_path"])
    # Verify placeholder shapes were removed and native objects exist
    prs = Presentation(str(out_pptx))
    assert all(s.name != "slot_col" for s in prs.slides[0].shapes)
    assert all(s.name != "slot_tbl" for s in prs.slides[2].shapes)
    assert all(s.name != "slot_vid" for s in prs.slides[3].shapes)
    tbl_shape = next(s for s in prs.slides[2].shapes if getattr(s, "has_table", False))
    assert tbl_shape.table.cell(0, 0).text == "指标"
    assert tbl_shape.table.cell(1, 3).text == "+24.6%"

    # Unpack OOXML and inspect charts, embeddings, media, p14:media, a:videoFile, Content_Types, and timing
    with zipfile.ZipFile(out_pptx) as zf:
        names = set(zf.namelist())
        charts = [n for n in names if n.startswith("ppt/charts/chart") and n.endswith(".xml")]
        xlsx_parts = [n for n in names if n.startswith("ppt/embeddings/") and n.endswith(".xlsx")]
        mp4_parts = [n for n in names if n.startswith("ppt/media/") and n.endswith(".mp4")]
        png_parts = [n for n in names if n.startswith("ppt/media/") and n.endswith(".png")]
        assert len(charts) == 2
        assert len(xlsx_parts) == 2
        assert len(mp4_parts) == 1
        assert len(png_parts) >= 1  # auto-extracted poster frame PNG embedded (no default speaker icon)

        ct_xml = zf.read("[Content_Types].xml").decode("utf-8")
        assert "video/mp4" in ct_xml

        s4_xml = zf.read("ppt/slides/slide4.xml").decode("utf-8")
        assert "videoFile" in s4_xml
        assert "media" in s4_xml  # p14:media
        s4_root = ET.fromstring(s4_xml.encode("utf-8"))
        timings = s4_root.findall(f"{P_NS}timing")
        assert len(timings) == 1
        # Must preserve both the choreography clickEffect AND the video cMediaNode
        assert any(c.get("nodeType") == "clickEffect" for c in timings[0].iter(f"{P_NS}cTn"))
        cmedia = timings[0].find(f".//{P_NS}cMediaNode")
        assert cmedia is not None
        assert cmedia.get("mute") == "1"
        assert cmedia.get("vol") == "0"
        vctn = cmedia.find(f"{P_NS}cTn")
        assert vctn is not None and vctn.get("repeatCount") == "indefinite"
        # Auto play has delay="0" without evt="onClick"
        cond = vctn.find(f"{P_NS}stCondLst/{P_NS}cond")
        assert cond is not None and cond.get("delay") == "0" and cond.get("evt") is None

    assert choreography.validate_unique_timing_ids(out_pptx) == []


def test_chart_unit_visible_without_legend_and_in_workbook(tmp_path: Path) -> None:
    deck = tmp_path / "chart_unit_deck"
    (deck / "slides").mkdir(parents=True)
    (deck / "slides" / "slide_01.svg").write_text(
        f'{SVG_HEADER}<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="72" y="80" font-size="32" fill="#0F172A">隐藏图例横条图单位</text>'
        '<rect id="slot_bar" data-chart-slot="shelter" x="72" y="140" width="960" height="440" fill="#E2E8F0"/></svg>',
        encoding="utf-8",
    )
    (deck / "slides" / "slide_02.svg").write_text(
        f'{SVG_HEADER}<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="72" y="80" font-size="32" fill="#0F172A">默认图例环形图单位与原题保留</text>'
        '<rect id="slot_pie" data-chart-slot="share" x="140" y="140" width="600" height="440" fill="#E2E8F0"/></svg>',
        encoding="utf-8",
    )
    spec = {
        "schema_version": "2.0",
        "project_slug": "chart-unit-test",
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
                        "shelter": {
                            "kind": "bar",
                            "categories": ["25个收容所（约）", "整个安全区（估计）"],
                            "series": [{"name": "难民人数", "values": [7, 25], "unit": "万人"}],
                            "legend": False,
                        }
                    }
                },
            },
            {
                "slide_number": 2,
                "output_svg": "slide_02.svg",
                "native_slots": {
                    "charts": {
                        "share": {
                            "kind": "doughnut",
                            "title": "人数分布",
                            "categories": ["甲", "乙"],
                            "series": [{"name": "人数", "values": [60, 40], "unit": "人"}],
                        }
                    }
                },
            },
        ],
    }
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

    built = build_pptx.build_deck(deck)
    out_pptx = Path(built["pptx_path"])

    C_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
    A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
    R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    S_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"

    def _slide_chart_and_b1(zf: zipfile.ZipFile, slide_part: str) -> tuple[ET.Element, str]:
        sroot = ET.fromstring(zf.read(slide_part))
        chart_ref = sroot.find(f".//{{{C_NS}}}chart")
        assert chart_ref is not None
        srels = {r["id"]: opc_preserve._resolve_target(slide_part, r["target"]) for r in opc_preserve._parse_rels(zf, slide_part)}
        chart_part = srels[chart_ref.get(f"{{{R_NS}}}id", "")]
        croot = ET.fromstring(zf.read(chart_part))
        ext = croot.find(f".//{{{C_NS}}}externalData")
        assert ext is not None
        crels = {r["id"]: opc_preserve._resolve_target(chart_part, r["target"]) for r in opc_preserve._parse_rels(zf, chart_part)}
        xlsx_part = crels[ext.get(f"{{{R_NS}}}id", "")]
        with zipfile.ZipFile(io.BytesIO(zf.read(xlsx_part))) as xzf:
            shared = []
            if "xl/sharedStrings.xml" in xzf.namelist():
                s_root = ET.fromstring(xzf.read("xl/sharedStrings.xml"))
                shared = ["".join(t.text or "" for t in si.iter(f"{{{S_NS}}}t")) for si in s_root.findall(f"{{{S_NS}}}si")]
            wb = ET.fromstring(xzf.read("xl/workbook.xml"))
            sh = wb.find(f".//{{{S_NS}}}sheet")
            assert sh is not None
            wrels = {r["id"]: opc_preserve._resolve_target("xl/workbook.xml", r["target"]) for r in opc_preserve._parse_rels(xzf, "xl/workbook.xml")}
            ws = ET.fromstring(xzf.read(wrels[sh.get(f"{{{R_NS}}}id", "")]))
            b1 = next(c for c in ws.findall(f".//{{{S_NS}}}c") if c.get("r") == "B1")
            v = b1.find(f"{{{S_NS}}}v")
            hdr = shared[int(v.text)] if (b1.get("t") == "s" and v is not None and v.text) else "".join(b1.itertext())
        return croot, hdr

    with zipfile.ZipFile(out_pptx) as zf:
        c1, b1_slide1 = _slide_chart_and_b1(zf, "ppt/slides/slide1.xml")
        assert c1.find(f".//{{{C_NS}}}legend") is None
        val_ax_title = "".join(t.text or "" for t in c1.findall(f".//{{{C_NS}}}valAx/{{{C_NS}}}title//{{{A_NS}}}t"))
        assert "万人" in val_ax_title
        ser1_tx = "".join(v.text or "" for v in c1.findall(f".//{{{C_NS}}}ser/{{{C_NS}}}tx//{{{C_NS}}}v"))
        assert ser1_tx == "难民人数（万人）"
        assert b1_slide1 == "难民人数（万人）"

        c2, b1_slide2 = _slide_chart_and_b1(zf, "ppt/slides/slide2.xml")
        assert c2.find(f".//{{{C_NS}}}legend") is not None
        chart2_title = "".join(t.text or "" for t in c2.findall(f".//{{{C_NS}}}chart/{{{C_NS}}}title//{{{A_NS}}}t"))
        assert chart2_title == "人数分布（单位：人）"
        assert b1_slide2 == "人数（人）"
