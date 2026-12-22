"""Behavior smoke tests for Issue 01: trimmed ppt-master core & SVG -> native PPTX."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from scripts.smoke_svg_to_pptx import inspect_native_pptx

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_ppt_master_license_preserved_and_edge_tts_trimmed() -> None:
    license_file = REPO_ROOT / "third_party" / "ppt_master" / "LICENSE"
    notice_file = REPO_ROOT / "third_party" / "ppt_master" / "UPSTREAM_NOTICE.md"
    assert license_file.is_file(), "Upstream MIT LICENSE must be preserved"
    assert "MIT License" in license_file.read_text(encoding="utf-8")
    assert "Hugo He" in license_file.read_text(encoding="utf-8")
    assert notice_file.is_file(), "Upstream attribution notice must exist"

    vendored_scripts = REPO_ROOT / "third_party" / "ppt_master" / "scripts"
    assert not (vendored_scripts / "notes_to_audio.py").exists()
    assert not (vendored_scripts / "tts_backends").exists()
    assert not (vendored_scripts / "powerpoint_video.py").exists()
    assert not (vendored_scripts / "confirm_ui").exists()

    req_lines = [
        line.strip().lower()
        for line in (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert not any(line.startswith("edge-tts") for line in req_lines)


def test_smoke_cli_compiles_svg_to_native_editable_pptx(tmp_path: Path) -> None:
    output_pptx = tmp_path / "smoke.pptx"
    cmd = [
        sys.executable,
        str(REPO_ROOT / "scripts" / "smoke_svg_to_pptx.py"),
        "--svg",
        str(REPO_ROOT / "tests" / "fixtures" / "smoke_slide.svg"),
        "--output",
        str(output_pptx),
    ]
    result = subprocess.run(cmd, capture_output=True, encoding="utf-8", check=False)
    assert result.returncode == 0, f"Smoke CLI failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    assert output_pptx.is_file()

    payload = json.loads(result.stdout)
    assert payload["slide_count"] == 1
    assert payload["is_native_editable"] is True
    assert payload["total_text_shapes"] >= 4
    assert payload["total_non_picture_shapes"] >= 6
    assert payload["total_picture_shapes"] == 0

    inspected = inspect_native_pptx(output_pptx)
    joined_texts = " ".join(inspected["slides"][0]["sample_texts"])
    assert "本地原生 PPTX 管线烟雾测试通过" in joined_texts


# ---------------------------------------------------------------------------
# Issue #2: CJK OOXML font binding
# ---------------------------------------------------------------------------
import re as _re
import zipfile as _zipfile

import pytest

from scripts import ppt_master_runtime as _runtime

_SONGTI_CN = "\u601d\u6e90\u5b8b\u4f53 CN Medium"
_EA_PAIR_RE = _re.compile(
    r'<a:latin typeface="([^"]*)"[^>]*/>\s*<a:ea typeface="([^"]*)"'
)


def _write_font_svg(path: Path, stack: str, extra_stack: str | None = None) -> Path:
    extra = (
        f'<text x="40" y="200" font-family="{extra_stack}" font-size="24">Latin only</text>'
        if extra_stack
        else ""
    )
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" width="1280" height="720">'
        '<rect width="1280" height="720" fill="#FFFFFF"/>'
        f'<text x="40" y="100" font-family="{stack}" font-size="36">'
        "\u4e2d\u6587\u6807\u9898 Title</text>"
        f"{extra}</svg>",
        encoding="utf-8",
    )
    return path


def _ea_pairs(pptx_path: Path) -> list[tuple[str, str]]:
    with _zipfile.ZipFile(pptx_path) as zf:
        xml = zf.read("ppt/slides/slide1.xml").decode("utf-8")
    return _EA_PAIR_RE.findall(xml)


def _build_font_deck(tmp_path: Path, stack: str, extra_stack: str | None = None):
    svg = _write_font_svg(tmp_path / "slide_01.svg", stack, extra_stack)
    out = tmp_path / "plain.pptx"
    _runtime.convert_svgs_to_native_pptx([svg], out)
    return svg, out


def test_fix_cjk_font_bindings_restores_installed_cjk_family_and_keeps_latin(tmp_path):
    svg, out = _build_font_deck(tmp_path, f"Georgia, '{_SONGTI_CN}', serif")
    before = _ea_pairs(out)
    assert before and all(latin == "Georgia" for latin, _ea in before)
    assert all(ea != _SONGTI_CN for _latin, ea in before)

    report = _runtime.fix_cjk_font_bindings(
        out,
        {"heading": f"Georgia, '{_SONGTI_CN}', serif", "body": "Georgia, serif", "mono": "Consolas"},
        {_SONGTI_CN.casefold(), "georgia"},
        svg_files=[svg],
    )
    after = _ea_pairs(out)
    assert ("Georgia", _SONGTI_CN) in after
    assert all(latin == "Georgia" for latin, _ea in after)
    assert report["runs_rewritten"] >= 1


def test_fix_cjk_font_bindings_accepts_family_prefix_install(tmp_path):
    svg, out = _build_font_deck(tmp_path, "'Noto Serif SC', Georgia, serif")
    assert all(ea == "SimSun" for _latin, ea in _ea_pairs(out))
    _runtime.fix_cjk_font_bindings(
        out,
        {"heading": "'Noto Serif SC', Georgia, serif", "body": "Georgia", "mono": "Consolas"},
        {"noto serif sc medium", "georgia"},
        svg_files=[svg],
    )
    assert all(ea == "Noto Serif SC" for _latin, ea in _ea_pairs(out))


def test_fix_cjk_font_bindings_leaves_uninstalled_cjk_untouched(tmp_path):
    svg, out = _build_font_deck(tmp_path, f"Georgia, '{_SONGTI_CN}', serif")
    before = _ea_pairs(out)
    report = _runtime.fix_cjk_font_bindings(
        out,
        {"heading": f"Georgia, '{_SONGTI_CN}', serif", "body": "Georgia", "mono": "Consolas"},
        {"georgia", "arial"},
        svg_files=[svg],
    )
    assert _ea_pairs(out) == before
    assert report["runs_rewritten"] == 0


@pytest.mark.parametrize("stack", ["Georgia, serif", "Inter, Arial, sans-serif", "InfraRed, Consolas"])
def test_fix_cjk_font_bindings_never_writes_latin_font_into_ea(tmp_path, stack):
    svg, out = _build_font_deck(tmp_path, stack)
    before = _ea_pairs(out)
    _runtime.fix_cjk_font_bindings(
        out,
        {"heading": stack, "body": stack, "mono": "Consolas"},
        {"georgia", "inter", "arial", "infrared", "consolas", "segoe ui", "times new roman"},
        svg_files=[svg],
    )
    after = _ea_pairs(out)
    assert after == before
    latin_names = {"georgia", "inter", "arial", "infrared", "consolas", "segoe ui", "times new roman"}
    assert not any(ea.casefold() in latin_names for _latin, ea in after)


def test_fix_cjk_font_bindings_without_spec_or_install_is_noop(tmp_path):
    svg, out = _build_font_deck(tmp_path, f"Georgia, '{_SONGTI_CN}', serif")
    before = out.read_bytes()
    report = _runtime.fix_cjk_font_bindings(out, None, set(), svg_files=[svg])
    assert report["runs_rewritten"] == 0
    assert out.read_bytes() == before


def test_convert_svgs_with_spec_fonts_rebinds_cjk_when_installed(tmp_path):
    svg = _write_font_svg(tmp_path / "slide_01.svg", f"Georgia, '{_SONGTI_CN}', serif")
    out = tmp_path / "bound.pptx"
    _runtime.convert_svgs_to_native_pptx(
        [svg],
        out,
        spec_fonts={"heading": f"Georgia, '{_SONGTI_CN}', serif", "body": "Georgia", "mono": "Consolas"},
        installed_fonts={_SONGTI_CN.casefold(), "georgia"},
    )
    assert ("Georgia", _SONGTI_CN) in _ea_pairs(out)


def test_build_theme_font_spec_only_when_cjk_installed():
    from svg_to_pptx.drawingml.theme_fonts import ThemeFontSpec

    _runtime.ensure_ppt_master_on_path()
    fonts = {"heading": f"Georgia, '{_SONGTI_CN}', serif", "body": "Georgia, serif", "mono": "Consolas"}
    spec = _runtime.build_theme_font_spec(fonts, installed_fonts={_SONGTI_CN.casefold()})
    assert isinstance(spec, ThemeFontSpec)
    assert spec.major.ea == _SONGTI_CN
    assert spec.major.latin == "Georgia"
    assert _runtime.build_theme_font_spec(fonts, installed_fonts={"georgia"}) is None
    assert _runtime.build_theme_font_spec(None, installed_fonts={"georgia"}) is None
    assert (
        _runtime.build_theme_font_spec(
            {"heading": "Georgia", "body": "Inter", "mono": "Consolas"},
            installed_fonts={"georgia", "inter"},
        )
        is None
    )


def test_get_installed_windows_fonts_is_safe_set(monkeypatch):
    assert isinstance(_runtime.get_installed_windows_fonts(), set)
    monkeypatch.setattr(_runtime.os, "name", "posix")
    assert _runtime.get_installed_windows_fonts() == set()


def test_font_is_installed_requires_word_boundary():
    installed = {"noto serif sc medium", "arialic", "infrared-bold"}
    assert _runtime.font_is_installed("Noto Serif SC", installed)
    assert _runtime.font_is_installed("InfraRed", installed)
    assert not _runtime.font_is_installed("Arial", installed)
    assert not _runtime.font_is_installed("Noto Serif", {"noto serifx"})
