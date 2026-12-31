"""Slice 1 tests: existing PPTX partial revision and full transitive OPC closure preservation."""
from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import subprocess
import zipfile

from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.oxml import parse_xml
from pptx.util import Inches
import pytest

from scripts import build_pptx, opc_preserve
from scripts.project_io import file_digest

SVG_HEADER = '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">'


def _make_tiny_mp4(path: Path) -> Path:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not available")
    proc = subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", "color=c=0x0F766E:s=320x180:d=1",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
            "-t", "1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return path


def _make_5slide_source_pptx(tmp_path: Path) -> Path:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]

    # Slide 1 (will be revised)
    s1 = prs.slides.add_slide(blank)
    s1.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1)).text_frame.text = "OLD COVER SLIDE 1"

    # Slide 2 (PRESERVED): native chart + embedded xlsx + speaker notes
    s2 = prs.slides.add_slide(blank)
    s2.shapes.add_textbox(Inches(0.8), Inches(0.4), Inches(8), Inches(0.8)).text_frame.text = "PRESERVED CHART SLIDE 2"
    cdata = CategoryChartData()
    cdata.categories = ["Q1", "Q2", "Q3"]
    cdata.add_series("Revenue", (12.5, 18.0, 24.5))
    s2.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(1.5), Inches(8), Inches(4.5), cdata)
    s2.notes_slide.notes_text_frame.text = "保留页2原备注：季度营收原生图表。"

    # Slide 3 (will be revised)
    s3 = prs.slides.add_slide(blank)
    s3.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1)).text_frame.text = "OLD SLIDE 3"

    # Slide 4 (PRESERVED): embedded PNG image + <p:timing> animation
    s4 = prs.slides.add_slide(blank)
    s4.shapes.add_textbox(Inches(0.8), Inches(0.4), Inches(8), Inches(0.8)).text_frame.text = "PRESERVED IMAGE+ANIM SLIDE 4"
    img_buf = io.BytesIO()
    Image.new("RGB", (160, 90), "#1D4ED8").save(img_buf, format="PNG")
    pic = s4.shapes.add_picture(io.BytesIO(img_buf.getvalue()), Inches(1), Inches(1.8), Inches(4), Inches(2.25))
    spid = pic.shape_id
    s4.element.append(
        parse_xml(
            f'<p:timing xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            f'<p:tnLst><p:par><p:cTn id="1" dur="indefinite" restart="never" nodeType="tmRoot">'
            f'<p:childTnLst><p:seq concurrent="1" nextAc="seek"><p:cTn id="2" dur="indefinite" nodeType="mainSeq">'
            f'<p:childTnLst><p:par><p:cTn id="3" fill="hold"><p:stCondLst><p:cond delay="indefinite"/></p:stCondLst>'
            f'<p:childTnLst><p:par><p:cTn id="4" fill="hold"><p:stCondLst><p:cond delay="0"/></p:stCondLst>'
            f'<p:childTnLst><p:par><p:cTn id="5" presetID="10" presetClass="entr" presetSubtype="0" fill="hold" nodeType="clickEffect">'
            f'<p:stCondLst><p:cond delay="0"/></p:stCondLst><p:childTnLst><p:set><p:cBhvr>'
            f'<p:cTn id="6" dur="1" fill="hold"/><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
            f'<p:attrNameLst><p:attrName>style.visibility</p:attrName></p:attrNameLst></p:cBhvr>'
            f'<p:to><p:strVal val="visible"/></p:to></p:set></p:childTnLst></p:cTn></p:par>'
            f'</p:childTnLst></p:cTn></p:par></p:childTnLst></p:cTn></p:par></p:childTnLst></p:cTn></p:seq>'
            f'</p:childTnLst></p:cTn></p:par></p:tnLst></p:timing>'
        )
    )

    # Slide 5 (PRESERVED): embedded .mp4 video + poster image
    s5 = prs.slides.add_slide(blank)
    s5.shapes.add_textbox(Inches(0.8), Inches(0.4), Inches(8), Inches(0.8)).text_frame.text = "PRESERVED VIDEO SLIDE 5"
    mp4 = _make_tiny_mp4(tmp_path / "sample.mp4")
    poster = tmp_path / "poster.png"
    Image.new("RGB", (320, 180), "#0F766E").save(poster)
    s5.shapes.add_movie(
        str(mp4), Inches(1), Inches(1.8), Inches(6), Inches(3.375),
        poster_frame_image=str(poster), mime_type="video/mp4",
    )

    src_pptx = tmp_path / "source_5slides.pptx"
    prs.save(str(src_pptx))
    return src_pptx


def _tamper_zip(src: Path, dst: Path, *, modify: dict[str, bytes] | None = None, delete: set[str] | None = None) -> Path:
    modify = modify or {}
    delete = delete or set()
    with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            if item.filename in delete:
                continue
            data = modify.get(item.filename, zin.read(item.filename))
            zout.writestr(item, data)
    return dst


def test_partial_revision_preserves_full_transitive_closure(tmp_path: Path) -> None:
    src_pptx = _make_5slide_source_pptx(tmp_path)
    deck = tmp_path / "deck_rev"
    (deck / "00_raw").mkdir(parents=True)
    shutil.copy2(src_pptx, deck / "00_raw" / "orig.pptx")
    src_sha = file_digest(deck / "00_raw" / "orig.pptx")

    slides_dir = deck / "slides"
    slides_dir.mkdir(parents=True)
    (slides_dir / "slide_01.svg").write_text(
        f'{SVG_HEADER}<rect width="1280" height="720" fill="#0F172A"/>'
        '<text x="80" y="160" font-size="44" fill="#FFFFFF">NEW REVISED COVER 1</text></svg>',
        encoding="utf-8",
    )
    (slides_dir / "slide_03.svg").write_text(
        f'{SVG_HEADER}<rect width="1280" height="720" fill="#F8FAFC"/>'
        '<text x="80" y="140" font-size="36" fill="#0F172A">NEW REVISED SLIDE 3</text></svg>',
        encoding="utf-8",
    )

    spec = {
        "schema_version": "2.0",
        "project_slug": "partial-rev",
        "source_pptx": {"path": "00_raw/orig.pptx", "sha256": src_sha},
        "canvas": {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
        "theme": {
            "source_type": "builtin_style",
            "name": "slate",
            "palette": {
                "bg_primary": "#F8FAFC",
                "bg_surface": "#FFFFFF",
                "text_primary": "#0F172A",
                "accent_primary": "#0F766E",
            },
            "fonts": {"heading": "Microsoft YaHei", "body": "Microsoft YaHei", "mono": "Consolas"},
        },
        "pilot_slides": [1, 2, 3],
        "slides": [
            {"slide_number": 1, "output_svg": "slide_01.svg", "action_title": "新封面", "speaker_notes": "新版开场"},
            {"slide_number": 2, "preserve_original": True, "original_slide_index": 2},
            {"slide_number": 3, "output_svg": "slide_03.svg", "action_title": "新第三页"},
            {"slide_number": 4, "preserve_original": True, "original_slide_index": 4},
            {"slide_number": 5, "preserve_original": True, "original_slide_index": 5},
        ],
    }
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

    # Pilot build must automatically skip preserved slide 2
    pilot_report = build_pptx.build_deck(deck, pilot=True)
    assert pilot_report["slides_built"] == [1, 3]
    assert pilot_report["preserved_slides"] == []

    # Full build merges revised P1/P3 with preserved P2/P4/P5
    report = build_pptx.build_deck(deck)
    out_pptx = Path(report["pptx_path"])
    assert report["slide_count"] == 5
    assert report["preserved_slides"] == [2, 4, 5]
    assert report["opc_preserve"]["static_integrity_verified"] is True
    assert "slideshow_animation_playback" in report["opc_preserve"]["unverified_runtime_aspects"]

    # Check transitive closure actually covered charts, embeddings, media (image + mp4), notes, layouts, masters, themes
    checked = set(report["opc_preserve"]["verified_parts"])
    assert any(p.startswith("ppt/charts/") for p in checked)
    assert any(p.startswith("ppt/embeddings/") and p.endswith(".xlsx") for p in checked)
    assert any(p.startswith("ppt/media/") and p.endswith(".mp4") for p in checked)
    assert any(p.startswith("ppt/media/") and p.endswith(".png") for p in checked)
    assert any(p.startswith("ppt/notesSlides/") for p in checked)
    assert any(p.startswith("ppt/slideLayouts/") for p in checked)
    assert any(p.startswith("ppt/slideMasters/") for p in checked)
    assert any(p.startswith("ppt/theme/") for p in checked)

    # Open with python-pptx and verify slide content order
    prs = Presentation(str(out_pptx))
    assert len(prs.slides) == 5
    assert any("NEW REVISED COVER 1" in s.text_frame.text for s in prs.slides[0].shapes if s.has_text_frame)
    assert any(getattr(s, "has_chart", False) for s in prs.slides[1].shapes)
    assert prs.slides[1].notes_slide.notes_text_frame.text == "保留页2原备注：季度营收原生图表。"
    assert any("NEW REVISED SLIDE 3" in s.text_frame.text for s in prs.slides[2].shapes if s.has_text_frame)
    assert prs.slides[3].element.find(".//{http://schemas.openxmlformats.org/presentationml/2006/main}timing") is not None
    assert any("PRESERVED VIDEO SLIDE 5" in s.text_frame.text for s in prs.slides[4].shapes if s.has_text_frame)


def test_tampering_any_transitive_dependency_is_blocked(tmp_path: Path) -> None:
    src_pptx = _make_5slide_source_pptx(tmp_path)
    deck = tmp_path / "deck_tamper"
    (deck / "00_raw").mkdir(parents=True)
    shutil.copy2(src_pptx, deck / "00_raw" / "orig.pptx")
    (deck / "slides").mkdir(parents=True)
    (deck / "slides" / "slide_01.svg").write_text(
        f'{SVG_HEADER}<rect width="1280" height="720" fill="#FFFFFF"/>'
        '<text x="80" y="140" font-size="36" fill="#0F172A">NEW P1</text></svg>',
        encoding="utf-8",
    )
    spec = {
        "schema_version": "2.0",
        "project_slug": "tamper-test",
        "source_pptx": {"path": "00_raw/orig.pptx"},
        "canvas": {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
        "theme": {
            "palette": {"bg_primary": "#FFFFFF", "bg_surface": "#F8FAFC", "text_primary": "#0F172A", "accent_primary": "#0F766E"},
            "fonts": {"heading": "Microsoft YaHei", "body": "Microsoft YaHei"},
        },
        "slides": [
            {"slide_number": 1, "output_svg": "slide_01.svg", "action_title": "新封面"},
            {"slide_number": 2, "preserve_original": True, "original_slide_index": 2},
            {"slide_number": 4, "preserve_original": True, "original_slide_index": 4},
            {"slide_number": 5, "preserve_original": True, "original_slide_index": 5},
        ],
    }
    (deck / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    built = build_pptx.build_deck(deck)
    good = Path(built["pptx_path"])
    preserved_map = {2: 2, 3: 4, 4: 5}  # output 1-based pos -> original 1-based slide index

    # Baseline passes
    opc_preserve.verify_preserved_closure(deck / "00_raw" / "orig.pptx", good, preserved_map)

    with zipfile.ZipFile(good) as zf:
        names = zf.namelist()
        chart_part = next(n for n in names if n.startswith("ppt/charts/chart") and n.endswith(".xml"))
        xlsx_part = next(n for n in names if n.startswith("ppt/embeddings/") and n.endswith(".xlsx"))
        layout_part = next(n for n in names if n.startswith("ppt/slideLayouts/slideLayout") and n.endswith(".xml"))
        mp4_part = next(n for n in names if n.startswith("ppt/media/") and n.endswith(".mp4"))
        slide2_rels = "ppt/slides/_rels/slide2.xml.rels"

    # 1. Corrupt chart XML
    bad_chart = _tamper_zip(good, tmp_path / "bad_chart.pptx", modify={chart_part: b"<corrupt/>"})
    with pytest.raises(opc_preserve.OpcPreserveError, match="SHA-256 mismatch"):
        opc_preserve.verify_preserved_closure(deck / "00_raw" / "orig.pptx", bad_chart, preserved_map)

    # 2. Corrupt embedded xlsx
    bad_xlsx = _tamper_zip(good, tmp_path / "bad_xlsx.pptx", modify={xlsx_part: b"tampered-xlsx"})
    with pytest.raises(opc_preserve.OpcPreserveError, match="SHA-256 mismatch"):
        opc_preserve.verify_preserved_closure(deck / "00_raw" / "orig.pptx", bad_xlsx, preserved_map)

    # 3. Corrupt slideLayout
    bad_layout = _tamper_zip(good, tmp_path / "bad_layout.pptx", modify={layout_part: b"<p:sldLayout/>"})
    with pytest.raises(opc_preserve.OpcPreserveError, match="SHA-256 mismatch"):
        opc_preserve.verify_preserved_closure(deck / "00_raw" / "orig.pptx", bad_layout, preserved_map)

    # 4. Delete preserved mp4 media
    bad_media = _tamper_zip(good, tmp_path / "bad_media.pptx", delete={mp4_part})
    with pytest.raises(opc_preserve.OpcPreserveError, match="Dangling|missing"):
        opc_preserve.verify_preserved_closure(deck / "00_raw" / "orig.pptx", bad_media, preserved_map)

    # 5. Corrupt slide2 .rels with dangling target
    bad_rels = _tamper_zip(
        good,
        tmp_path / "bad_rels.pptx",
        modify={
            slide2_rels: b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            b'<Relationship Id="rId99" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/does_not_exist.png"/>'
            b"</Relationships>"
        },
    )
    with pytest.raises(opc_preserve.OpcPreserveError):
        opc_preserve.verify_preserved_closure(deck / "00_raw" / "orig.pptx", bad_rels, preserved_map)

    # 6. Mismatched source_pptx sha256 must fail before merging
    with pytest.raises(opc_preserve.OpcPreserveError, match="SHA-256 mismatch"):
        opc_preserve.merge_preserved_deck(
            source_pptx=deck / "00_raw" / "orig.pptx",
            rebuilt_pptx=None,
            plans=[],
            output_pptx=tmp_path / "never.pptx",
            expected_source_sha256="0" * 64,
        )
