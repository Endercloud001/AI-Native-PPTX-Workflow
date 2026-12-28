"""Behavior tests for Issue 05: per-slide SVG assembly into native editable PPTX."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

REPO_ROOT = Path(__file__).resolve().parent.parent
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build_pptx.py"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import build_pptx


PALETTE = {
    "bg_primary": "#F8FAFC",
    "bg_surface": "#FFFFFF",
    "text_primary": "#0F172A",
    "text_secondary": "#475569",
    "accent_primary": "#1D4ED8",
    "accent_secondary": "#0F766E",
}
FONTS = {
    "heading": "Microsoft YaHei",
    "body": "Segoe UI",
    "mono": "Consolas",
}


def default_notes(n: int) -> str:
    if n == 2:
        return (
            "**重点**：第二页包含表格与图表矢量元素。\n"
            "- 指标 A：72%\n"
            "- 指标 B：54%\n\n"
            "Conclusion: 中文与 English mixed & editable."
        )
    return (
        f"第 {n} 页演讲者备注：开场引入并强调核心观点。\n"
        f"Speaker notes {n}: exact text with 中文/English & punctuation."
    )


def make_spec(
    slide_count: int = 3,
    *,
    pilot_slides: list[int] | None = None,
    pilot_approved_by_user: bool | None = True,
    canvas: dict | None = None,
    theme_source: str = "builtin_style",
    template_dir: str | None = None,
    notes=default_notes,
) -> dict:
    slides = []
    for number in range(1, slide_count + 1):
        slides.append(
            {
                "slide_number": number,
                "output_svg": f"slide_{number:02d}.svg",
                "layout_pattern": "hero_cover" if number == 1 else "grid_cards",
                "action_title": f"第 {number} 页行动式标题 Action {number}",
                "blocks": [
                    {
                        "block_id": "main-card",
                        "kind": "text_card",
                        "content": {"heading": f"Block {number}"},
                    }
                ],
                "speaker_notes": notes(number) if callable(notes) else notes,
            }
        )
    theme = {
        "source_type": theme_source,
        "name": "Issue05 Test Theme",
        "palette": dict(PALETTE),
        "fonts": dict(FONTS),
    }
    if template_dir is not None:
        theme["template_dir"] = template_dir
    spec = {
        "schema_version": "1.1",
        "project_slug": "issue05-demo",
        "canvas": canvas
        if canvas is not None
        else {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
        "theme": theme,
        "pilot_slides": pilot_slides if pilot_slides is not None else [1, 2],
        "slides": slides,
    }
    if pilot_approved_by_user is not None:
        spec["pilot_approved_by_user"] = pilot_approved_by_user
    return spec


def make_svg(
    number: int,
    *,
    table_chart: bool = False,
    width: int = 1280,
    height: int = 720,
) -> str:
    marker = f"SLIDE-MARKER-{number:02d}"
    if table_chart:
        extra = """
  <rect x="72" y="190" width="560" height="320" rx="16" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="2" />
  <rect x="100" y="222" width="504" height="52" rx="6" fill="#1D4ED8" />
  <text x="120" y="256" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="20" font-weight="700" fill="#FFFFFF">季度 Quarter</text>
  <text x="270" y="256" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="20" font-weight="700" fill="#FFFFFF">营收 Revenue</text>
  <rect x="100" y="290" width="504" height="1" fill="#CBD5E1" />
  <text x="120" y="330" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="18" fill="#0F172A">Q1</text>
  <text x="270" y="330" font-family="Segoe UI, Arial" font-size="18" fill="#0F172A">¥1.2M</text>
  <text x="120" y="378" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="18" fill="#0F172A">Q2</text>
  <text x="270" y="378" font-family="Segoe UI, Arial" font-size="18" fill="#0F172A">¥1.8M</text>
  <text x="120" y="426" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="18" fill="#0F172A">Q3</text>
  <text x="270" y="426" font-family="Segoe UI, Arial" font-size="18" fill="#0F172A">¥2.4M</text>

  <rect x="680" y="190" width="528" height="320" rx="16" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="2" />
  <text x="710" y="238" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="24" font-weight="700" fill="#0F172A">增长趋势 Growth</text>
  <rect x="720" y="330" width="96" height="140" rx="6" fill="#1D4ED8" />
  <rect x="860" y="370" width="96" height="100" rx="6" fill="#0F766E" />
  <rect x="1000" y="292" width="96" height="178" rx="6" fill="#0284C7" />
  <text x="736" y="500" font-family="Segoe UI, Arial" font-size="18" fill="#334155">72%</text>
  <text x="880" y="500" font-family="Segoe UI, Arial" font-size="18" fill="#334155">54%</text>
  <text x="1022" y="500" font-family="Segoe UI, Arial" font-size="18" fill="#334155">91%</text>
  <text x="720" y="548" font-family="Segoe UI, Arial" font-size="16" fill="#475569">Q1 · Q2 · Q3 vector chart</text>
"""
    else:
        extra = f"""
  <rect x="72" y="190" width="540" height="390" rx="16" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="2" />
  <rect x="668" y="190" width="540" height="390" rx="16" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="2" />
  <text x="104" y="252" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="26" font-weight="700" fill="#1E293B">Card {number:02d} 卡片</text>
  <text x="700" y="252" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="26" font-weight="700" fill="#1E293B">English &amp; 中文</text>
  <text x="104" y="312" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="18" fill="#334155">原生可编辑文本框与矢量形状</text>
  <text x="700" y="312" font-family="Segoe UI, Arial" font-size="18" fill="#334155">Native editable textbox and shapes</text>
"""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">
  <rect x="0" y="0" width="{width}" height="{height}" fill="#F8FAFC" />
  <rect x="0" y="0" width="{width}" height="12" fill="#1D4ED8" />
  <text x="72" y="96" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="38" font-weight="700" fill="#0F172A">第 {number} 页 · {marker}</text>
  <text x="72" y="138" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="20" fill="#475569">中文副标题与 English subtitle · Issue 05 fixture</text>
{extra}
  <text x="72" y="676" font-family="Segoe UI, Arial" font-size="16" fill="#64748B">AI Native PPTX Workflow · {marker}</text>
</svg>
"""


def write_spec(deck: Path, spec: dict) -> None:
    (deck / "03_spec.json").write_text(
        json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def write_svg(deck: Path, number: int, markup: str | None = None) -> Path:
    path = deck / "04_slides" / f"slide_{number:02d}.svg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        markup if markup is not None else make_svg(number, table_chart=(number == 2)),
        encoding="utf-8",
    )
    return path


def make_deck(
    tmp_path: Path,
    *,
    slide_count: int = 3,
    create_slides: list[int] | None = None,
    **spec_kwargs,
) -> tuple[Path, dict]:
    deck = tmp_path / "demo-deck"
    (deck / "04_slides").mkdir(parents=True)
    spec = make_spec(slide_count, **spec_kwargs)
    write_spec(deck, spec)
    numbers = create_slides if create_slides is not None else list(range(1, slide_count + 1))
    for number in numbers:
        write_svg(deck, number)
    return deck, spec


def build_cli(*args, check: bool = True):
    command = [
        sys.executable,
        "-X",
        "utf8",
        str(BUILD_SCRIPT),
        *[str(arg) for arg in args],
    ]
    result = subprocess.run(
        command, capture_output=True, encoding="utf-8", cwd=REPO_ROOT, check=False
    )
    if check and result.returncode != 0:
        raise AssertionError(
            f"build_pptx.py failed with {result.returncode}\n"
            f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )
    return result


def build_fixture_cli(*args, check: bool = True):
    """Opt conversion-only tests into fixture mode. Gate tests use build_cli directly."""
    return build_cli(*args, "--allow-unapproved", check=check)


def slide_text(slide) -> str:
    parts: list[str] = []

    def walk(shapes) -> None:
        for shape in shapes:
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                walk(shape.shapes)
                continue
            if getattr(shape, "has_text_frame", False):
                text = shape.text_frame.text.strip()
                if text:
                    parts.append(text)

    walk(slide.shapes)
    return "\n".join(parts)


def assert_notes_and_order(
    pptx_path: Path,
    spec: dict,
    selected_numbers: list[int],
) -> list[str]:
    prs = Presentation(str(pptx_path))
    assert len(prs.slides) == len(selected_numbers)
    by_number = {entry["slide_number"]: entry for entry in spec["slides"]}
    texts: list[str] = []
    for slide, number in zip(prs.slides, selected_numbers):
        text = slide_text(slide)
        texts.append(text)
        assert f"SLIDE-MARKER-{number:02d}" in text, (
            f"slide {number} marker missing from position; got text: {text!r}"
        )
        expected_notes = by_number[number]["speaker_notes"]
        assert slide.has_notes_slide
        assert slide.notes_slide.notes_text_frame.text == expected_notes
    return texts


def assert_svg_backup(
    backup_path: Path,
    deck: Path,
    spec: dict,
    selected_numbers: list[int],
) -> None:
    prs = Presentation(str(backup_path))
    assert len(prs.slides) == len(selected_numbers)
    for slide, number in zip(prs.slides, selected_numbers):
        assert any(
            shape.shape_type == MSO_SHAPE_TYPE.PICTURE for shape in slide.shapes
        )
        expected_notes = next(
            entry["speaker_notes"]
            for entry in spec["slides"]
            if entry["slide_number"] == number
        )
        assert slide.notes_slide.notes_text_frame.text == expected_notes
    with zipfile.ZipFile(backup_path) as archive:
        svg_parts = [name for name in archive.namelist() if name.lower().endswith(".svg")]
        assert len(svg_parts) == len(selected_numbers)
        expected_hashes = {
            hashlib.sha256(
                (deck / "04_slides" / f"slide_{number:02d}.svg").read_bytes()
            ).hexdigest()
            for number in selected_numbers
        }
        actual_hashes = {hashlib.sha256(archive.read(name)).hexdigest() for name in svg_parts}
        assert actual_hashes == expected_hashes


def assert_native_editable(pptx_path: Path) -> dict:
    info = build_pptx.inspect_pptx(pptx_path)
    assert info["is_native_editable"] is True
    assert info["total_text_shapes"] > 0
    assert info["total_non_picture_shapes"] > 0
    assert info["total_picture_shapes"] == 0
    assert info["full_page_raster_images"] == 0
    return info


def test_parse_slide_selection_supports_numbers_ranges_and_order() -> None:
    from scripts.slide_selection import parse_slide_selection

    assert build_pptx.parse_slide_selection is parse_slide_selection
    assert build_pptx.parse_slide_selection("1,2") == [1, 2]
    assert build_pptx.parse_slide_selection("1-3") == [1, 2, 3]
    assert build_pptx.parse_slide_selection(" 3, 1-2 ") == [1, 2, 3]
    assert build_pptx.parse_slide_selection("2,2,4-5") == [2, 4, 5]
    assert build_pptx.parse_slide_selection([3, 1]) == [1, 3]
    for bad in ("", " ", "0", "3-1", "1,,2", "abc", "1-", "-2"):
        with pytest.raises(ValueError):
            build_pptx.parse_slide_selection(bad)


def test_partial_slides_and_pilot_build_when_later_svg_missing(tmp_path: Path) -> None:
    deck, spec = make_deck(
        tmp_path,
        slide_count=3,
        create_slides=[1, 2],
        pilot_approved_by_user=False,
    )
    assert not (deck / "04_slides" / "slide_03.svg").exists()

    result = build_fixture_cli(deck, "--slides", "1,2", "--json")
    payload = json.loads(result.stdout)
    assert set(payload) == {
        "purpose",
        "build_id",
        "pptx_path",
        "backup_path",
        "slide_count",
        "slides_built",
        "density",
        "native_text",
        "contrast",
        "claim_evidence",
        "notes_written",
        "is_native_editable",
        "transitions_applied",
        "animated_slides",
    }
    assert payload["purpose"] == "fixture" and payload["build_id"]
    assert payload["transitions_applied"] == 0
    assert payload["animated_slides"] == 0
    preview = deck / "06_output" / "preview.pptx"
    preview_backup = deck / "06_output" / "preview_svg_backup.pptx"
    assert payload["pptx_path"] == str(preview.resolve())
    assert payload["backup_path"] == str(preview_backup.resolve())
    assert payload["slide_count"] == 2
    assert payload["slides_built"] == [1, 2]
    assert payload["notes_written"] == 2
    assert payload["is_native_editable"] is True
    assert preview.is_file() and preview_backup.is_file()
    assert not (deck / "06_output" / "deck.pptx").exists()
    assert_notes_and_order(preview, spec, [1, 2])
    assert_native_editable(preview)
    assert_svg_backup(preview_backup, deck, spec, [1, 2])

    custom = tmp_path / "gate2" / "nested" / "quality.pptx"
    result = build_fixture_cli(deck, "--pilot", "--output", custom, "--json")
    payload = json.loads(result.stdout)
    assert payload["pptx_path"] == str(custom.resolve())
    assert payload["backup_path"] == str(
        custom.with_name("quality_svg_backup.pptx").resolve()
    )
    assert payload["slides_built"] == [1, 2]
    assert payload["slide_count"] == 2
    assert custom.is_file()
    assert custom.with_name("quality_svg_backup.pptx").is_file()
    assert_notes_and_order(custom, spec, [1, 2])
    assert_native_editable(custom)


def test_full_build_outputs_native_deck_notes_and_svg_backup(tmp_path: Path) -> None:
    deck, spec = make_deck(tmp_path, slide_count=3)
    result = build_fixture_cli(deck, "--json")
    payload = json.loads(result.stdout)
    deck_path = deck / "06_output" / "deck.pptx"
    backup_path = deck / "06_output" / "deck_svg_backup.pptx"
    assert payload["pptx_path"] == str(deck_path.resolve())
    assert payload["backup_path"] == str(backup_path.resolve())
    assert payload["slide_count"] == 3
    assert payload["slides_built"] == [1, 2, 3]
    assert payload["notes_written"] == 3
    assert payload["is_native_editable"] is True
    assert deck_path.is_file() and backup_path.is_file()

    texts = assert_notes_and_order(deck_path, spec, [1, 2, 3])
    assert "季度 Quarter" in texts[1]
    assert "营收 Revenue" in texts[1]
    assert "72%" in texts[1]
    assert "增长趋势 Growth" in texts[1]
    assert "中文副标题与 English subtitle" in texts[0]
    assert_native_editable(deck_path)
    assert_svg_backup(backup_path, deck, spec, [1, 2, 3])

    alt = tmp_path / "alternate" / "custom.pptx"
    result = build_fixture_cli(deck, "--no-backup", "--output", alt, "--json")
    payload = json.loads(result.stdout)
    assert payload["pptx_path"] == str(alt.resolve())
    assert payload["backup_path"] is None
    assert payload["slide_count"] == 3
    assert alt.is_file()
    assert not alt.with_name("custom_svg_backup.pptx").exists()


def test_natural_numeric_slide_order_for_ten_slides(tmp_path: Path) -> None:
    deck, spec = make_deck(tmp_path, slide_count=10, pilot_slides=[1, 2, 3])
    result = build_fixture_cli(deck, "--json")
    payload = json.loads(result.stdout)
    assert payload["slides_built"] == list(range(1, 11))
    assert payload["slide_count"] == 10
    assert payload["notes_written"] == 10
    deck_path = deck / "06_output" / "deck.pptx"
    texts = assert_notes_and_order(deck_path, spec, list(range(1, 11)))
    markers = [
        re.search(r"SLIDE-MARKER-(\d+)", text).group(1)
        for text in texts
    ]
    assert markers == [f"{number:02d}" for number in range(1, 11)]
    assert_native_editable(deck_path)

    # Partial selection supplied out of order still builds in natural numeric order.
    partial = tmp_path / "partial" / "two.pptx"
    result = build_fixture_cli(deck, "--slides", "10,2", "--output", partial, "--json")
    payload = json.loads(result.stdout)
    assert payload["slides_built"] == [2, 10]
    assert [s["slide_number"] for s in payload["density"]] == [2, 10]
    assert all(s["text_objects"] > 0 for s in payload["density"])
    assert payload["slide_count"] == 2
    partial_texts = assert_notes_and_order(partial, spec, [2, 10])
    assert "SLIDE-MARKER-02" in partial_texts[0]
    assert "SLIDE-MARKER-10" in partial_texts[1]


def test_repeated_builds_are_idempotent_without_temp_files(tmp_path: Path) -> None:
    deck, spec = make_deck(tmp_path, slide_count=3)
    build_fixture_cli(deck, "--json")
    output_dir = deck / "06_output"
    expected_files = {"deck.pptx", "deck_svg_backup.pptx"}
    assert {path.name for path in output_dir.iterdir()} == expected_files

    deck_path = output_dir / "deck.pptx"
    backup_path = output_dir / "deck_svg_backup.pptx"
    first_notes = [
        slide.notes_slide.notes_text_frame.text
        for slide in Presentation(str(deck_path)).slides
    ]
    first_order = [
        re.search(r"SLIDE-MARKER-(\d+)", slide_text(slide)).group(1)
        for slide in Presentation(str(deck_path)).slides
    ]

    build_fixture_cli(deck, "--json")
    assert {path.name for path in output_dir.iterdir()} == expected_files
    assert not list(output_dir.rglob("*tmp*"))

    prs = Presentation(str(deck_path))
    assert len(prs.slides) == 3
    second_notes = [
        slide.notes_slide.notes_text_frame.text for slide in prs.slides
    ]
    second_order = [
        re.search(r"SLIDE-MARKER-(\d+)", slide_text(slide)).group(1)
        for slide in prs.slides
    ]
    assert second_notes == first_notes == [
        entry["speaker_notes"] for entry in spec["slides"]
    ]
    assert second_order == first_order == ["01", "02", "03"]
    assert len(Presentation(str(backup_path)).slides) == 3
    assert_native_editable(deck_path)


def test_atomic_failure_protection_preserves_previous_output(tmp_path: Path, monkeypatch) -> None:
    deck, spec = make_deck(tmp_path, slide_count=3)
    build_fixture_cli(deck, "--json")
    output_dir = deck / "06_output"
    deck_path = output_dir / "deck.pptx"
    backup_path = output_dir / "deck_svg_backup.pptx"
    expected_files = {"deck.pptx", "deck_svg_backup.pptx"}
    original_deck = deck_path.read_bytes()
    original_backup = backup_path.read_bytes()

    # Corrupted SVG fails validate.py svg before any build output is touched.
    slide_two = deck / "04_slides" / "slide_02.svg"
    good_two = slide_two.read_text(encoding="utf-8")
    slide_two.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" '
        'width="1280" height="720"><script>alert(1)</script></svg>',
        encoding="utf-8",
    )
    result = build_fixture_cli(deck, "--json", check=False)
    assert result.returncode != 0
    assert "SCRIPT" in result.stderr
    error_payload = json.loads(result.stdout)
    assert error_payload["ok"] is False
    assert deck_path.read_bytes() == original_deck
    assert backup_path.read_bytes() == original_backup
    assert {path.name for path in output_dir.iterdir()} == expected_files

    # Missing selected SVG also fails before touching the existing output.
    slide_two.write_text(good_two, encoding="utf-8")
    slide_three = deck / "04_slides" / "slide_03.svg"
    good_three = slide_three.read_text(encoding="utf-8")
    slide_three.unlink()
    result = build_fixture_cli(deck, "--json", check=False)
    assert result.returncode != 0
    assert "MISSING_SVG" in result.stderr
    assert deck_path.read_bytes() == original_deck
    assert backup_path.read_bytes() == original_backup
    assert {path.name for path in output_dir.iterdir()} == expected_files
    slide_three.write_text(good_three, encoding="utf-8")

    # A crash mid-conversion leaves no half-written deck or temporary files.
    def crashing_converter(svg_files, output_path, **kwargs):
        Path(output_path).write_bytes(b"half-written corrupt pptx")
        raise RuntimeError("simulated converter crash")

    monkeypatch.setattr(build_pptx, "convert_svgs_to_native_pptx", crashing_converter)
    with pytest.raises(build_pptx.BuildError) as excinfo:
        build_pptx.build_deck(deck, allow_unapproved=True)
    assert "simulated converter crash" in str(excinfo.value)
    assert deck_path.read_bytes() == original_deck
    assert backup_path.read_bytes() == original_backup
    assert {path.name for path in output_dir.iterdir()} == expected_files
    assert not list(output_dir.rglob("*tmp*"))


def test_validation_errors_are_clear_for_bad_spec_and_selection(tmp_path: Path) -> None:
    deck, spec = make_deck(tmp_path, slide_count=3, create_slides=[1, 2])
    result = build_fixture_cli(deck, "--slides", "9", check=False)
    assert result.returncode != 0
    assert "not present in 03_spec.json" in result.stderr
    assert not (deck / "06_output" / "preview.pptx").exists()

    result = build_fixture_cli(deck, "--slides", "1,2", "--pilot", check=False)
    assert result.returncode != 0
    assert not (deck / "06_output").exists()

    result = build_fixture_cli(deck, "--slides", "3-1", check=False)
    assert result.returncode != 0
    assert "Invalid slide range" in result.stderr

    write_spec(deck, {"schema_version": "1.1", "project_slug": "broken"})
    result = build_fixture_cli(deck, check=False)
    assert result.returncode != 0
    assert "Deck spec validation failed" in result.stderr
    assert "SCHEMA_required" in result.stderr
    assert not (deck / "06_output").exists()

    (deck / "03_spec.json").write_text("{ not valid json", encoding="utf-8")
    result = build_fixture_cli(deck, check=False)
    assert result.returncode != 0
    assert "JSON_PARSE" in result.stderr


def test_user_template_spec_auto_validates_templates_with_configurable_root(tmp_path: Path) -> None:
    deck, spec = make_deck(
        tmp_path,
        slide_count=3,
        create_slides=[1, 2],
        theme_source="user_template",
        template_dir="brand-x",
    )
    templates_root = tmp_path / "templates"
    result = build_fixture_cli(
        deck,
        "--slides",
        "1,2",
        "--templates-root",
        templates_root,
        check=False,
    )
    assert result.returncode != 0
    assert "TEMPLATE_DIR" in result.stderr

    template_dir = templates_root / "brand-x"
    template_dir.mkdir(parents=True)
    (template_dir / "brand.json").write_text("{}", encoding="utf-8")
    (template_dir / "catalog.md").write_text("# brand-x\n", encoding="utf-8")
    custom = tmp_path / "template-output" / "pilot.pptx"
    result = build_fixture_cli(
        deck,
        "--slides",
        "1,2",
        "--templates-root",
        templates_root,
        "--output",
        custom,
        "--json",
    )
    payload = json.loads(result.stdout)
    assert payload["slide_count"] == 2
    assert payload["slides_built"] == [1, 2]
    assert payload["backup_path"] == str(
        custom.with_name("pilot_svg_backup.pptx").resolve()
    )
    assert custom.is_file()
    assert_notes_and_order(custom, spec, [1, 2])


def test_full_build_requires_pilot_approval_while_pilot_slides_and_override_succeed(
    tmp_path: Path,
) -> None:
    # Production pilot and preview are available only after a real Gate 1 round trip.
    from test_v5_01_build import project

    deck, spec = project(tmp_path)

    blocked = build_cli(deck, "--json", check=False)
    assert blocked.returncode != 0
    assert re.search("Gate 2|pilot_approved_by_user", blocked.stderr)
    blocked_payload = json.loads(blocked.stdout)
    assert blocked_payload["ok"] is False
    assert any(re.search("Gate 2|pilot_approved_by_user", err) for err in blocked_payload["errors"])
    assert not (deck / "06_output" / "deck.pptx").exists()

    with pytest.raises(build_pptx.BuildError, match="Gate 2|pilot_approved_by_user"):
        build_pptx.build_deck(deck)

    write_spec(deck, dict(spec, pilot_approved_by_user=True))
    unsigned = build_cli(deck, "--json", check=False)
    assert unsigned.returncode and re.search("Gate 2|pilot_approved_by_user", unsigned.stderr)
    assert not (deck / "06_output" / "deck.pptx").exists()
    write_spec(deck, spec)

    pilot_res = build_cli(deck, "--pilot", "--no-backup", "--json")
    pilot_payload = json.loads(pilot_res.stdout)
    assert pilot_payload["purpose"] == "pilot"
    assert pilot_payload["slides_built"] == [1, 2]

    slides_res = build_cli(deck, "--slides", "1,3", "--no-backup", "--json")
    slides_payload = json.loads(slides_res.stdout)
    assert slides_payload["purpose"] == "preview"
    assert slides_payload["slides_built"] == [1, 3]

    fixture = deck / "06_output/fixture.pptx"
    override_res = build_cli(deck, "--allow-unapproved", "--output", fixture, "--no-backup", "--json")
    override_payload = json.loads(override_res.stdout)
    assert override_payload["purpose"] == "fixture"
    assert override_payload["slides_built"] == [1, 2, 3]
    assert fixture.is_file() and not (deck / "06_output/deck.pptx").exists()

    # Omitted pilot_approved_by_user also blocks full build until allow_unapproved=True.
    deck_omitted, spec_omitted = project(tmp_path / "omitted-approval")
    spec_omitted.pop("pilot_approved_by_user")
    write_spec(deck_omitted, spec_omitted)

    blocked_omitted = build_cli(deck_omitted, "--json", check=False)
    assert blocked_omitted.returncode != 0
    assert re.search("Gate 2|pilot_approved_by_user", blocked_omitted.stderr)

    allowed = build_pptx.build_deck(deck_omitted, backup=False, allow_unapproved=True,
                                    output=deck_omitted / "06_output/fixture.pptx")
    assert allowed["purpose"] == "fixture"
    assert allowed["slides_built"] == [1, 2, 3]


def test_build_rejects_svg_viewbox_mismatch_with_spec_canvas(tmp_path: Path) -> None:
    deck, spec = make_deck(tmp_path, slide_count=3, pilot_approved_by_user=True)
    # Build once cleanly so we can also verify atomic preservation on mismatch.
    build_fixture_cli(deck, "--no-backup", "--json")
    deck_path = deck / "06_output" / "deck.pptx"
    original_bytes = deck_path.read_bytes()

    # Replace ALL slides with 1920x1080 SVGs while 03_spec.json canvas is 1280x720
    # (even uniform SVGs must be rejected against 03_spec.json before conversion).
    for number in range(1, 4):
        write_svg(deck, number, make_svg(number, width=1920, height=1080))

    full_res = build_fixture_cli(deck, "--no-backup", "--json", check=False)
    assert full_res.returncode != 0
    assert "[VIEWBOX]" in full_res.stderr
    assert "0 0 1280 720" in full_res.stderr
    assert "0 0 1920 1080" in full_res.stderr
    err_payload = json.loads(full_res.stdout)
    assert err_payload["ok"] is False
    assert deck_path.read_bytes() == original_bytes

    # Single mismatched slide in pilot selection is also caught at SVG validation boundary.
    write_svg(deck, 1, make_svg(1, width=1280, height=720))
    pilot_res = build_fixture_cli(deck, "--pilot", "--no-backup", "--json", check=False)
    assert pilot_res.returncode != 0
    assert "[VIEWBOX]" in pilot_res.stderr
    assert "0 0 1280 720" in pilot_res.stderr

    # Reverse direction: 1920x1080 spec rejects 1280x720 SVG, then succeeds when aligned.
    hd_deck = tmp_path / "hd-deck"
    (hd_deck / "04_slides").mkdir(parents=True)
    hd_spec = make_spec(
        3,
        canvas={"width_px": 1920, "height_px": 1080, "aspect_ratio": "16:9"},
        pilot_approved_by_user=True,
    )
    write_spec(hd_deck, hd_spec)
    write_svg(hd_deck, 1, make_svg(1, width=1280, height=720))
    write_svg(hd_deck, 2, make_svg(2, width=1920, height=1080))
    write_svg(hd_deck, 3, make_svg(3, width=1920, height=1080))

    hd_fail = build_fixture_cli(hd_deck, "--no-backup", "--json", check=False)
    assert hd_fail.returncode != 0
    assert "[VIEWBOX]" in hd_fail.stderr
    assert "0 0 1920 1080" in hd_fail.stderr

    write_svg(hd_deck, 1, make_svg(1, width=1920, height=1080))
    hd_ok = build_fixture_cli(hd_deck, "--no-backup", "--json")
    assert json.loads(hd_ok.stdout)["slide_count"] == 3


def test_validate_selected_svgs_reuses_validate_svg_without_lxml_duplication(
    tmp_path: Path, monkeypatch
) -> None:
    assert not hasattr(build_pptx, "_check_svg_canvas_viewbox")
    assert not hasattr(build_pptx, "etree")

    deck, _ = make_deck(tmp_path, slide_count=3, pilot_approved_by_user=True)
    calls: list[tuple[Path, object]] = []
    real_validate_svg = build_pptx.svg_validation.validate_svg

    def spy_validate_svg(path, *, spec=None, canvas=None):
        calls.append((Path(path), canvas))
        return real_validate_svg(path, spec=spec, canvas=canvas)

    monkeypatch.setattr(build_pptx.svg_validation, "validate_svg", spy_validate_svg)
    report = build_pptx.build_deck(deck, backup=False, allow_unapproved=True)
    assert report["slide_count"] == 3
    assert calls == [
        (deck / "04_slides" / "slide_01.svg", (1280, 720)),
        (deck / "04_slides" / "slide_02.svg", (1280, 720)),
        (deck / "04_slides" / "slide_03.svg", (1280, 720)),
    ]

    # Gate failure (e.g., FM-01 tiny font in <style>) blocks assembly and preserves prior deck.pptx
    deck_path = deck / "06_output" / "deck.pptx"
    original_bytes = deck_path.read_bytes()
    write_svg(
        deck,
        2,
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" width="1280" height="720">'
        '<style>.tiny{font-size:6px}</style><text class="tiny">x</text></svg>',
    )
    with pytest.raises(build_pptx.BuildError) as excinfo:
        build_pptx.build_deck(deck, backup=False, allow_unapproved=True)
    assert "[FM-01]" in str(excinfo.value)
    assert deck_path.read_bytes() == original_bytes


def test_build_deck_passes_spec_fonts_to_converter(tmp_path: Path, monkeypatch) -> None:
    deck, spec = make_deck(tmp_path, slide_count=3)
    real = build_pptx.convert_svgs_to_native_pptx
    seen: dict = {}

    def spy(*args, **kwargs):
        seen.update(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(build_pptx, "convert_svgs_to_native_pptx", spy)
    build_pptx.build_deck(deck, backup=False, allow_unapproved=True)
    assert seen["spec_fonts"] == spec["theme"]["fonts"]


def make_grouped_svg(number: int, *, width: int = 1280, height: int = 720) -> str:
    """Create a slide SVG with semantic chrome and content <g id=...> groups."""
    marker = f"SLIDE-MARKER-{number:02d}"
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">
  <g id="bg">
    <rect x="0" y="0" width="{width}" height="{height}" fill="#F8FAFC" />
    <rect x="0" y="0" width="{width}" height="12" fill="#1D4ED8" />
  </g>
  <g id="header">
    <text x="72" y="92" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="34" font-weight="700" fill="#0F172A">第 {number} 页 · {marker}</text>
  </g>
  <g id="content-1">
    <rect x="72" y="180" width="540" height="360" rx="16" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="2" />
    <text x="104" y="248" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="24" font-weight="700" fill="#0F172A">核心要点 {number}</text>
    <text x="104" y="304" font-family="Segoe UI, Arial" font-size="18" fill="#334155">Semantic content group 1</text>
  </g>
  <g id="card-1">
    <rect x="668" y="180" width="540" height="360" rx="16" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="2" />
    <text x="700" y="248" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="24" font-weight="700" fill="#0F172A">数据卡片 {number}</text>
    <text x="700" y="304" font-family="Segoe UI, Arial" font-size="18" fill="#334155">Semantic content group 2</text>
  </g>
  <g id="footer">
    <text x="72" y="676" font-family="Segoe UI, Arial" font-size="16" fill="#64748B">AI Native PPTX Workflow · {marker}</text>
  </g>
</svg>
"""


def _read_slide_xmls(pptx_path: Path) -> dict[int, str]:
    slides: dict[int, str] = {}
    with zipfile.ZipFile(pptx_path) as archive:
        for name in archive.namelist():
            match = re.fullmatch(r"ppt/slides/slide(\d+)\.xml", name)
            if match:
                slides[int(match.group(1))] = archive.read(name).decode("utf-8")
    return slides


def _make_motion_deck(tmp_path: Path, name: str = "motion-deck") -> tuple[Path, dict]:
    deck = tmp_path / name
    (deck / "04_slides").mkdir(parents=True)
    spec = make_spec(3, pilot_approved_by_user=True)
    spec["motion"] = {
        "default_transition": "fade",
        "transition_duration": 0.4,
        "default_animation": "entrance_fade",
        "animation_trigger": "after-previous",
    }
    spec["slides"][0]["transition"] = "push"
    spec["slides"][0]["animation"] = "none"
    write_spec(deck, spec)
    for number in range(1, 4):
        write_svg(deck, number, make_grouped_svg(number))
    return deck, spec


def test_motion_spec_and_per_slide_overrides_emit_valid_transitions_and_timing(
    tmp_path: Path,
) -> None:
    from scripts.ppt_master_runtime import validate_animation_package

    deck, spec = _make_motion_deck(tmp_path)
    result = build_fixture_cli(deck, "--no-backup", "--json")
    payload = json.loads(result.stdout)
    deck_path = deck / "06_output" / "deck.pptx"

    assert payload["slide_count"] == 3
    assert payload["transitions_applied"] == 3
    assert payload["animated_slides"] == 2
    assert payload["is_native_editable"] is True

    # Upstream package validator accepts the assembled PPTX with zero errors.
    validate_animation_package(deck_path)

    slide_xmls = _read_slide_xmls(deck_path)
    assert sorted(slide_xmls) == [1, 2, 3]

    # Slide 1 overrides transition="push" and animation="none".
    assert "<p:transition" in slide_xmls[1]
    assert "<p:push" in slide_xmls[1]
    assert "<p:timing" not in slide_xmls[1]

    # Slides 2 and 3 inherit default_transition="fade" and default_animation="entrance_fade".
    for slide_num in (2, 3):
        assert "<p:transition" in slide_xmls[slide_num]
        assert "<p:fade" in slide_xmls[slide_num]
        assert "<p:timing" in slide_xmls[slide_num]
        assert 'presetClass="entr"' in slide_xmls[slide_num]

    assert_notes_and_order(deck_path, spec, [1, 2, 3])


def test_no_motion_flag_and_kwarg_disable_transitions_and_animations(
    tmp_path: Path,
) -> None:
    deck, _ = _make_motion_deck(tmp_path, "no-motion-deck")

    cli_out = tmp_path / "cli-static.pptx"
    result = build_fixture_cli(deck, "--no-motion", "--no-backup", "--output", cli_out, "--json")
    payload = json.loads(result.stdout)
    assert payload["transitions_applied"] == 0
    assert payload["animated_slides"] == 0

    for xml in _read_slide_xmls(cli_out).values():
        assert "<p:transition" not in xml
        assert "<p:timing" not in xml

    api_out = tmp_path / "api-static.pptx"
    api_report = build_pptx.build_deck(
        deck, output=api_out, backup=False, motion=False, allow_unapproved=True
    )
    assert api_report["transitions_applied"] == 0
    assert api_report["animated_slides"] == 0
    for xml in _read_slide_xmls(api_out).values():
        assert "<p:transition" not in xml
        assert "<p:timing" not in xml


def test_legacy_spec_without_motion_builds_static_deck(tmp_path: Path) -> None:
    deck, spec = make_deck(tmp_path, slide_count=3, pilot_approved_by_user=True)
    assert "motion" not in spec
    report = build_pptx.build_deck(deck, backup=False, allow_unapproved=True)
    assert report["transitions_applied"] == 0
    assert report["animated_slides"] == 0
    deck_path = deck / "06_output" / "deck.pptx"
    for xml in _read_slide_xmls(deck_path).values():
        assert "<p:transition" not in xml
        assert "<p:timing" not in xml


def test_motion_schema_rejects_invalid_values(tmp_path: Path) -> None:
    deck, spec = _make_motion_deck(tmp_path, "invalid-motion-deck")
    spec["motion"]["default_transition"] = "spiral_unknown"
    write_spec(deck, spec)
    result = build_fixture_cli(deck, "--no-backup", "--json", check=False)
    assert result.returncode != 0
    assert "SCHEMA_enum" in result.stderr

    spec["motion"]["default_transition"] = "fade"
    spec["motion"]["transition_duration"] = 9.5
    write_spec(deck, spec)
    result = build_fixture_cli(deck, "--no-backup", "--json", check=False)
    assert result.returncode != 0
    assert "SCHEMA_maximum" in result.stderr


def test_animated_deck_optional_com_render_qa(tmp_path: Path) -> None:
    from scripts import render_qa

    deck, _ = _make_motion_deck(tmp_path, "com-motion-deck")
    report = build_pptx.build_deck(deck, backup=False, allow_unapproved=True)
    assert report["transitions_applied"] == 3
    assert report["animated_slides"] == 2

    try:
        qa_report = render_qa.render_qa(deck, renderer="auto", width=1280, height=720)
    except render_qa.RendererUnavailable as exc:
        pytest.skip(f"Host renderer unavailable: {exc}")

    assert qa_report["slide_count"] == 3
    assert (deck / "05_qa" / qa_report["contact_sheet_path"]).is_file()
    assert len(qa_report["pages"]) == 3
    assert all((deck / "05_qa" / page["png_path"]).is_file() for page in qa_report["pages"])


# --- V3-1: background texture vs full-page raster; differentiated native motion ---


def _picture_deck(tmp_path: Path, text_count: int) -> Path:
    from pptx import Presentation
    from pptx.util import Emu, Inches
    from PIL import Image

    image_path = tmp_path / f"bg_{text_count}.png"
    Image.new("RGB", (64, 36), color=(30, 60, 120)).save(image_path)
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.shapes.add_picture(str(image_path), Emu(0), Emu(0), prs.slide_width, prs.slide_height)
    slide.shapes.add_shape(1, Inches(1), Inches(1), Inches(2), Inches(1))
    for i in range(text_count):
        box = slide.shapes.add_textbox(Inches(1), Inches(2 + i), Inches(4), Inches(0.5))
        box.text_frame.text = f"Native text {i}"
    out = tmp_path / f"pictures_{text_count}.pptx"
    prs.save(out)
    return out


def test_inspect_pptx_background_texture_is_not_full_page_raster(tmp_path: Path) -> None:
    info = build_pptx.inspect_pptx(_picture_deck(tmp_path, text_count=2))
    assert info["full_page_raster_images"] == 0
    assert info["background_images"] == 1
    assert info["slides"][0]["full_page_raster_images"] == 0
    assert info["slides"][0]["background_images"] == 1
    assert info["is_native_editable"] is True


@pytest.mark.parametrize("text_count", [0, 1])
def test_inspect_pptx_text_less_full_canvas_picture_is_rasterization(
    tmp_path: Path, text_count: int
) -> None:
    info = build_pptx.inspect_pptx(_picture_deck(tmp_path, text_count=text_count))
    assert info["full_page_raster_images"] == 1
    assert info["background_images"] == 0
    assert info["slides"][0]["full_page_raster_images"] == 1
    assert info["slides"][0]["background_images"] == 0
    assert info["is_native_editable"] is False


def _make_differentiated_motion_deck(tmp_path: Path, name: str = "diff-motion") -> Path:
    deck = tmp_path / name
    (deck / "04_slides").mkdir(parents=True)
    spec = make_spec(6, pilot_approved_by_user=True)
    spec["motion"] = {
        "default_transition": "fade",
        "transition_duration": 0.4,
        "default_animation": "entrance_fade",
        "animation_trigger": "after-previous",
        "animation_stagger": 0.3,
    }
    slides = spec["slides"]
    slides[0]["transition"] = "reveal"
    slides[0]["transition_duration"] = 1.2
    slides[0]["animation"] = "entrance_zoom"
    slides[1]["transition"] = "uncover"
    slides[1]["animation"] = "entrance_fly"
    slides[2]["transition"] = "split"
    slides[2]["animation"] = "entrance_wipe"
    slides[3]["transition_duration"] = 0.9  # inherits default_transition=fade
    slides[4]["group_animations"] = {
        "content-1": {"effect": "entrance_fly", "trigger": "after-previous", "delay": 0.2, "duration": 0.6},
        "card-1": {"effect": "entrance_zoom", "trigger": "with-previous", "duration": 0.8},
    }
    slides[5]["transition"] = "cover"
    slides[5]["animation"] = "entrance_peek"
    write_spec(deck, spec)
    for number in range(1, 7):
        write_svg(deck, number, make_grouped_svg(number))
    return deck


def test_differentiated_motion_builds_valid_native_package(tmp_path: Path) -> None:
    from scripts.ppt_master_runtime import validate_animation_package

    deck = _make_differentiated_motion_deck(tmp_path)
    report = build_pptx.build_deck(deck, backup=False, allow_unapproved=True)
    deck_path = deck / "06_output" / "deck.pptx"
    assert report["slide_count"] == 6
    assert report["transitions_applied"] == 6
    assert report["animated_slides"] == 6
    assert report["is_native_editable"] is True
    validate_animation_package(deck_path)

    xmls = _read_slide_xmls(deck_path)
    assert "<p:reveal" in xmls[1] or "reveal" in xmls[1].lower()
    # Distinct transition families are present across the deck.
    families = {
        tag
        for xml in xmls.values()
        for tag in ("<p:fade", "<p:push", "<p:wipe", "<p:cover", "<p:split", "<p:pull", "<p:reveal")
        if tag in xml
    }
    assert len(families) >= 3
    # Slide 1 customizes duration through the native p14:dur attribute.
    assert "1200" in xmls[1]
    assert 'presetClass="entr"' in xmls[5]


def test_resolve_motion_options_maps_duration_groups_and_stagger(tmp_path: Path) -> None:
    deck = _make_differentiated_motion_deck(tmp_path, "resolve-motion")
    spec = json.loads((deck / "03_spec.json").read_text(encoding="utf-8"))
    plans = [
        build_pptx.SlidePlan(
            slide_number=e["slide_number"],
            output_svg=e["output_svg"],
            svg_path=deck / "04_slides" / e["output_svg"],
            speaker_notes=None,
            transition=e.get("transition"),
            animation=e.get("animation"),
            transition_duration=e.get("transition_duration"),
            group_animations=e.get("group_animations"),
        )
        for e in spec["slides"]
    ]
    (*_, config, active, stagger) = build_pptx._resolve_motion_options(spec, plans, motion=True)
    assert active is True
    assert stagger == 0.3
    slides_cfg = config["slides"]
    assert slides_cfg["slide_01"]["transition"] == {"effect": "reveal", "duration": 1.2}
    # duration-only override inherits the non-none default transition effect
    assert slides_cfg["slide_04"]["transition"] == {"effect": "fade", "duration": 0.9}
    assert slides_cfg["slide_05"]["groups"]["content-1"]["effect"] == "entrance_fly"
    assert slides_cfg["slide_05"]["groups"]["card-1"]["trigger"] == "with-previous"

    # Default stagger is 0.15 when unspecified; group-only slides activate motion.
    spec["motion"].pop("animation_stagger")
    (*_, stagger_default) = build_pptx._resolve_motion_options(spec, plans, motion=True)
    assert stagger_default == 0.15
    group_only = [plans[4]]
    spec_no_motion = {k: v for k, v in spec.items() if k != "motion"}
    (*_, active_group, _s) = build_pptx._resolve_motion_options(spec_no_motion, group_only, motion=True)
    assert active_group is True


def test_motion_schema_accepts_new_values_and_rejects_bad_group_fields(tmp_path: Path) -> None:
    deck = _make_differentiated_motion_deck(tmp_path, "schema-motion")
    spec = json.loads((deck / "03_spec.json").read_text(encoding="utf-8"))
    spec["slides"][4]["group_animations"]["content-1"]["effect"] = "entrance_float"
    write_spec(deck, spec)
    result = build_fixture_cli(deck, "--no-backup", "--json", check=False)
    assert result.returncode != 0 and "SCHEMA_enum" in result.stderr

    spec["slides"][4]["group_animations"]["content-1"] = {"effect": "entrance_fly", "bogus": 1}
    write_spec(deck, spec)
    result = build_fixture_cli(deck, "--no-backup", "--json", check=False)
    assert result.returncode != 0
    assert "SCHEMA_additionalProperties" in result.stderr


def test_v5_01_mixed_project_build_protected(tmp_path):
    deck, _ = make_deck(tmp_path)
    (deck / "02_outline.json").write_text('{"schema_version":"1.0"}', encoding="utf-8")
    result = build_cli(deck, "--pilot", check=False)
    assert result.returncode and "read-only" in result.stderr
    assert not (deck / "06_output").exists()


def test_v5_02_reject_small_native_body_before_publication(tmp_path):
    deck, _ = make_deck(tmp_path)
    svg = deck / "04_slides/slide_02.svg"
    svg.write_text(svg.read_text("utf8").replace('font-size="18"', 'font-size="12"'), encoding="utf8")
    result = build_fixture_cli(deck, "--pilot", check=False)
    assert result.returncode and "FM-01" in result.stderr and "slide 2" in result.stderr
    assert not list((deck / "06_output").glob("*.pptx"))
