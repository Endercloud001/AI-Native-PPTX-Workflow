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
