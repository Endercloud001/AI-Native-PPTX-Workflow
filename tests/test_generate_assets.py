"""Behavior tests for Issue 07: pluggable image slots and graceful fallback."""

from __future__ import annotations

import base64
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import requests
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "scripts"
GENERATE_SCRIPT = SCRIPTS / "generate_assets.py"
VALIDATE_SCRIPT = SCRIPTS / "validate.py"
BUILD_SCRIPT = SCRIPTS / "build_pptx.py"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import generate_assets, validate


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
DEFAULT_PROMPT = "Abstract editorial illustration of a modular workflow dashboard, blue gradient"
IMAGE_ENV_EXACT = (
    "PPT_IMAGE_PROVIDER",
    "PPT_IMAGE_API_KEY",
    "PPT_IMAGE_BASE_URL",
    "PPT_IMAGE_MODEL",
    "PPT_IMAGE_KEY",
    "PPT_OPENAI_API_KEY",
    "PPT_GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_IMAGE_MODEL",
    "OPENAI_MODEL",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GEMINI_BASE_URL",
    "GEMINI_IMAGE_MODEL",
    "GEMINI_MODEL",
    "CUSTOM_IMAGE_API_KEY",
    "CUSTOM_IMAGE_BASE_URL",
    "CUSTOM_IMAGE_MODEL",
)


def clear_image_env(monkeypatch) -> None:
    """Remove any real or injected image provider env vars."""
    for name in list(os.environ):
        upper = name.upper()
        if (
            name in IMAGE_ENV_EXACT
            or upper.startswith("PPT_IMAGE_")
            or upper.endswith("_API_KEY")
        ):
            monkeypatch.delenv(name, raising=False)
    for name in IMAGE_ENV_EXACT:
        monkeypatch.delenv(name, raising=False)


def clean_subprocess_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for name, value in os.environ.items():
        upper = name.upper()
        if (
            name in IMAGE_ENV_EXACT
            or upper.startswith("PPT_IMAGE_")
            or upper.endswith("_API_KEY")
        ):
            continue
        env[name] = value
    env["PYTHONUTF8"] = "1"
    return env


def tiny_png_bytes(width: int = 128, height: int = 72) -> bytes:
    image = Image.new("RGB", (width, height), (29, 78, 216))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class FakeResponse:
    """Minimal requests.Response stand-in used to mock provider HTTP calls."""

    def __init__(
        self,
        status_code: int = 200,
        payload: object | None = None,
        content: bytes = b"",
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        self.content = content
        self.ok = 200 <= status_code < 300

    def json(self):
        if self._payload is None:
            raise ValueError("response has no JSON payload")
        return self._payload

    def raise_for_status(self):
        if not self.ok:
            raise requests.HTTPError(f"HTTP {self.status_code}")


def make_spec(
    *,
    image_slides: tuple[int, ...] = (1,),
    prompt: str = DEFAULT_PROMPT,
    aspect_ratio: str = "16:9",
) -> dict:
    slides = []
    for number in range(1, 4):
        slide = {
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
            "speaker_notes": f"第 {number} 页演讲者备注 / speaker notes {number}.",
        }
        if number in image_slides:
            slide["image_slot"] = {
                "prompt": prompt,
                "aspect_ratio": aspect_ratio,
                "fallback_mode": "vector_only",
            }
        slides.append(slide)
    return {
        "schema_version": "1.1",
        "project_slug": "issue07-demo",
        "canvas": {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
        "theme": {
            "source_type": "builtin_style",
            "name": "Issue07 Test Theme",
            "palette": dict(PALETTE),
            "fonts": dict(FONTS),
        },
        "pilot_slides": [1],
        "pilot_approved_by_user": True,
        "slides": slides,
    }


def make_svg(number: int, *, image_href: str | None = None) -> str:
    image = ""
    if image_href:
        image = (
            f'\n  <image href="{image_href}" x="668" y="190" width="540" height="304" '
            f'preserveAspectRatio="xMidYMid slice" />'
        )
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" width="1280" height="720">
  <rect x="0" y="0" width="1280" height="720" fill="#F8FAFC" />
  <rect x="0" y="0" width="1280" height="12" fill="#1D4ED8" />
  <text x="72" y="96" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="38" font-weight="700" fill="#0F172A">第 {number} 页 · SLIDE-{number:02d}</text>
  <text x="72" y="138" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="20" fill="#475569">纯矢量版式 Pure vector layout · Issue 07 fixture</text>
  <rect x="72" y="190" width="540" height="390" rx="16" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="2" />
  <text x="104" y="252" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="26" font-weight="700" fill="#1E293B">Card {number:02d} 卡片</text>
  <text x="104" y="312" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="18" fill="#334155">原生可编辑文本框与矢量形状</text>
  <rect x="668" y="190" width="540" height="304" rx="16" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="2" />{image}
  <text x="72" y="676" font-family="Segoe UI, Arial" font-size="16" fill="#64748B">AI Native PPTX Workflow · SLIDE-{number:02d}</text>
</svg>
"""


def make_deck(
    tmp_path: Path,
    *,
    image_slides: tuple[int, ...] = (1,),
    prompt: str = DEFAULT_PROMPT,
    aspect_ratio: str = "16:9",
    name: str = "deck",
) -> tuple[Path, dict]:
    deck = tmp_path / name
    (deck / "04_slides").mkdir(parents=True)
    spec = make_spec(
        image_slides=image_slides, prompt=prompt, aspect_ratio=aspect_ratio
    )
    (deck / "03_spec.json").write_text(
        json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    for number in range(1, 4):
        (deck / "04_slides" / f"slide_{number:02d}.svg").write_text(
            make_svg(number), encoding="utf-8"
        )
    return deck, spec


def run_script(script: Path, *args, env: dict[str, str] | None = None):
    command = [
        sys.executable,
        "-X",
        "utf8",
        str(script),
        *[str(arg) for arg in args],
    ]
    return subprocess.run(
        command,
        capture_output=True,
        encoding="utf-8",
        cwd=REPO_ROOT,
        env=env,
        check=False,
    )


def count_pictures(shapes) -> int:
    total = 0
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            total += count_pictures(shape.shapes)
        elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
            total += 1
    return total


def read_manifest(deck: Path) -> dict:
    path = deck / "04_slides" / "assets" / "assets_manifest.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_no_key_graceful_fallback_and_pure_vector_downstream(tmp_path, capsys):
    deck, _ = make_deck(tmp_path, image_slides=(1,))
    env = clean_subprocess_env()

    result = run_script(GENERATE_SCRIPT, deck, "--json", env=env)
    assert result.returncode == 0, f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    report = json.loads(result.stdout)
    assert report["ok"] is True
    assert report["status"] == "degraded_to_vector_only"
    assert report["fallback_mode"] == "vector_only"
    assert report["reason"] == "missing_api_key"
    assert report["degraded"] == 1
    assert report["generated"] == 0
    assert report["cached"] == 0
    assert len(report["assets"]) == 1
    asset = report["assets"][0]
    assert asset["slide_number"] == 1
    assert asset["status"] == "degraded_to_vector_only"
    assert asset["fallback_mode"] == "vector_only"
    assert asset["reason"] == "missing_api_key"
    assert asset["relative_path"] is None
    assert asset["resolved_asset_path"] is None
    assert asset["cache_hit"] is False

    spec_path = deck / "03_spec.json"
    spec_data = json.loads(spec_path.read_text(encoding="utf-8"))
    assert "resolved_asset_path" not in spec_data["slides"][0]["image_slot"]
    assert "resolved_asset_path" not in spec_data["slides"][1]

    manifest_path = deck / "04_slides" / "assets" / "assets_manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = manifest["assets"]
    assert len(entries) == 1
    assert set(entries[0]) == set(generate_assets.MANIFEST_ENTRY_KEYS)
    assert entries[0]["status"] == "degraded_to_vector_only"
    assert entries[0]["fallback_reason"] == "missing_api_key"
    assert entries[0]["relative_path"] is None
    assert entries[0]["slide_number"] == 1
    assert entries[0]["aspect_ratio"] == "16:9"
    assert len(entries[0]["prompt_hash"]) == 64
    assert list((deck / "04_slides" / "assets").glob("img_*.png")) == []

    # Downstream validate.py spec + svg and build_pptx.py still succeed.
    validation = run_script(VALIDATE_SCRIPT, "spec", spec_path, "--json", env=env)
    assert validation.returncode == 0, validation.stderr
    assert json.loads(validation.stdout)["ok"] is True
    svg_validation = run_script(
        VALIDATE_SCRIPT, "svg", deck / "04_slides", "--json", env=env
    )
    assert svg_validation.returncode == 0, svg_validation.stderr
    assert json.loads(svg_validation.stdout)["ok"] is True

    build = run_script(BUILD_SCRIPT, deck, "--allow-unapproved", "--no-backup", "--json", env=env)
    assert build.returncode == 0, f"STDOUT:\n{build.stdout}\nSTDERR:\n{build.stderr}"
    build_report = json.loads(build.stdout)
    assert build_report["slide_count"] == 3
    assert build_report["is_native_editable"] is True
    prs = Presentation(build_report["pptx_path"])
    assert len(prs.slides) == 3
    assert sum(count_pictures(slide.shapes) for slide in prs.slides) == 0


def test_timeout_degrades_with_explicit_status_and_no_secret_leak(
    tmp_path, monkeypatch, capsys
):
    clear_image_env(monkeypatch)
    secret = "sk-timeout-secret-abc1234567890"
    monkeypatch.setenv("PPT_IMAGE_PROVIDER", "openai")
    monkeypatch.setenv("PPT_IMAGE_API_KEY", secret)
    deck, _ = make_deck(tmp_path, image_slides=(1,))

    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        raise requests.Timeout("simulated provider timeout")

    monkeypatch.setattr(generate_assets.requests, "post", fake_post)

    code = generate_assets.main([str(deck), "--update-spec", "--json"])
    captured = capsys.readouterr()
    assert code == 0
    assert len(calls) == 1
    report = json.loads(captured.out)
    assert report["status"] == "degraded_to_vector_only"
    assert report["fallback_mode"] == "vector_only"
    assert report["reason"] == "provider_timeout"
    asset = report["assets"][0]
    assert asset["status"] == "degraded_to_vector_only"
    assert asset["fallback_mode"] == "vector_only"
    assert asset["reason"] == "provider_timeout"
    assert asset["relative_path"] is None
    assert asset["resolved_asset_path"] is None

    manifest = read_manifest(deck)
    assert manifest["assets"][0]["status"] == "degraded_to_vector_only"
    assert manifest["assets"][0]["fallback_reason"] == "provider_timeout"
    assert manifest["assets"][0]["relative_path"] is None

    spec_text = (deck / "03_spec.json").read_text(encoding="utf-8")
    manifest_text = (deck / "04_slides" / "assets" / "assets_manifest.json").read_text(
        encoding="utf-8"
    )
    assert secret not in captured.out
    assert secret not in captured.err
    assert secret not in spec_text
    assert secret not in manifest_text
    spec_data = json.loads(spec_text)
    assert "resolved_asset_path" not in spec_data["slides"][0]["image_slot"]
    assert validate.validate_spec(deck / "03_spec.json") == []
    assert list((deck / "04_slides" / "assets").glob("img_*.png")) == []


def test_http_500_degrades_without_secret_leak(tmp_path, monkeypatch, capsys):
    clear_image_env(monkeypatch)
    secret = "sk-http500-secret-zyx987654321"
    monkeypatch.setenv("PPT_IMAGE_API_KEY", secret)
    deck, _ = make_deck(tmp_path, image_slides=(1,))

    def fake_post(url, **kwargs):
        return FakeResponse(
            status_code=500, payload={"error": {"message": "internal server error"}}
        )

    monkeypatch.setattr(generate_assets.requests, "post", fake_post)

    code = generate_assets.main([str(deck), "--json"])
    captured = capsys.readouterr()
    assert code == 0
    report = json.loads(captured.out)
    assert report["status"] == "degraded_to_vector_only"
    assert report["fallback_mode"] == "vector_only"
    assert report["reason"] == "provider_http_error"
    assert "http" in report["reason"].lower()
    assert report["assets"][0]["status"] == "degraded_to_vector_only"
    assert report["assets"][0]["reason"] == "provider_http_error"

    manifest = read_manifest(deck)
    assert manifest["assets"][0]["status"] == "degraded_to_vector_only"
    assert manifest["assets"][0]["fallback_reason"] == "provider_http_error"
    assert manifest["assets"][0]["relative_path"] is None

    spec_text = (deck / "03_spec.json").read_text(encoding="utf-8")
    manifest_text = (deck / "04_slides" / "assets" / "assets_manifest.json").read_text(
        encoding="utf-8"
    )
    assert secret not in captured.out
    assert secret not in captured.err
    assert secret not in spec_text
    assert secret not in manifest_text
    assert "resolved_asset_path" not in json.loads(spec_text)["slides"][0]["image_slot"]


def test_cache_hit_updates_spec_and_avoids_second_api_call(
    tmp_path, monkeypatch, capsys
):
    clear_image_env(monkeypatch)
    secret = "sk-cache-secret-1234567890abcdef"
    monkeypatch.setenv("PPT_IMAGE_PROVIDER", "openai")
    monkeypatch.setenv("PPT_IMAGE_API_KEY", secret)
    deck, _ = make_deck(tmp_path, image_slides=(1,))
    png = tiny_png_bytes()
    calls: list[str] = []

    def fake_post(url, **kwargs):
        calls.append(url)
        return FakeResponse(
            status_code=200,
            payload={
                "data": [
                    {"b64_json": base64.b64encode(png).decode("ascii")}
                ]
            },
        )

    monkeypatch.setattr(generate_assets.requests, "post", fake_post)
    spec_path = deck / "03_spec.json"

    first_code = generate_assets.main([str(deck), "--update-spec", "--json"])
    first_out = capsys.readouterr()
    assert first_code == 0
    assert len(calls) == 1
    first_report = json.loads(first_out.out)
    assert first_report["status"] == "ok"
    assert first_report["fallback_mode"] is None
    assert first_report["reason"] is None
    assert first_report["generated"] == 1
    first_asset = first_report["assets"][0]
    assert first_asset["status"] == "generated"
    assert first_asset["cache_hit"] is False
    relative = first_asset["relative_path"]
    assert re.fullmatch(r"04_slides/assets/img_[0-9a-f]{12}\.png", relative)
    cache_file = deck / relative
    assert cache_file.is_file()
    assert cache_file.read_bytes() == png
    assert cache_file.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")

    first_spec = json.loads(spec_path.read_text(encoding="utf-8"))
    assert first_spec["slides"][0]["image_slot"]["resolved_asset_path"] == relative
    assert validate.validate_spec(spec_path) == []
    first_manifest = read_manifest(deck)
    assert first_manifest["assets"][0]["status"] == "generated"
    assert first_manifest["assets"][0]["relative_path"] == relative
    assert first_manifest["assets"][0]["fallback_reason"] is None
    first_spec_text = spec_path.read_text(encoding="utf-8")
    first_manifest_text = (
        deck / "04_slides" / "assets" / "assets_manifest.json"
    ).read_text(encoding="utf-8")
    assert secret not in first_spec_text
    assert secret not in first_manifest_text
    assert secret not in first_out.out
    assert secret not in first_out.err

    # Second run: exact same prompt/aspect ratio hits local cache with 0 API calls.
    second_code = generate_assets.main([str(deck), "--update-spec", "--json"])
    second_out = capsys.readouterr()
    assert second_code == 0
    assert len(calls) == 1
    second_report = json.loads(second_out.out)
    assert second_report["status"] == "ok"
    assert second_report["generated"] == 0
    assert second_report["cached"] == 1
    second_asset = second_report["assets"][0]
    assert second_asset["status"] == "cached"
    assert second_asset["cache_hit"] is True
    assert second_asset["relative_path"] == relative
    second_spec = json.loads(spec_path.read_text(encoding="utf-8"))
    assert second_spec["slides"][0]["image_slot"]["resolved_asset_path"] == relative
    assert validate.validate_spec(spec_path) == []
    second_manifest = read_manifest(deck)
    assert second_manifest["assets"][0]["status"] == "cached"
    assert second_manifest["assets"][0]["relative_path"] == relative
    assert secret not in second_out.out
    assert secret not in second_out.err


def test_generated_asset_resolves_in_svg_and_pptx(tmp_path, monkeypatch, capsys):
    clear_image_env(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-integration-secret-1234567890")
    deck, _ = make_deck(tmp_path, image_slides=(1,))
    png = tiny_png_bytes()

    monkeypatch.setattr(
        generate_assets.requests,
        "post",
        lambda url, **kwargs: FakeResponse(
            status_code=200,
            payload={
                "data": [{"b64_json": base64.b64encode(png).decode("ascii")}]
            },
        ),
    )

    code = generate_assets.main([str(deck), "--update-spec", "--json"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    report = json.loads(captured.out)
    assert report["status"] == "ok"
    relative = report["assets"][0]["relative_path"]
    asset_path = deck / relative
    assert asset_path.is_file()

    # SVG hrefs are relative to the owning slide SVG under 04_slides/.
    href = asset_path.relative_to(deck / "04_slides").as_posix()
    assert href == f"assets/{asset_path.name}"
    svg_path = deck / "04_slides" / "slide_01.svg"
    svg_path.write_text(make_svg(1, image_href=href), encoding="utf-8")
    assert validate.validate_svg(svg_path) == []

    env = clean_subprocess_env()
    build = run_script(BUILD_SCRIPT, deck, "--allow-unapproved", "--no-backup", "--json", env=env)
    assert build.returncode == 0, f"STDOUT:\n{build.stdout}\nSTDERR:\n{build.stderr}"
    build_report = json.loads(build.stdout)
    assert build_report["slide_count"] == 3
    prs = Presentation(build_report["pptx_path"])
    assert len(prs.slides) == 3
    assert count_pictures(prs.slides[0].shapes) >= 1


def test_secret_hygiene_across_spec_manifest_stdout_and_stderr(
    tmp_path, monkeypatch, capsys
):
    clear_image_env(monkeypatch)
    secret = "sk-hygiene-supersecret-0123456789"
    monkeypatch.setenv("OPENAI_API_KEY", secret)
    monkeypatch.setenv("PPT_IMAGE_PROVIDER", "openai")
    png = tiny_png_bytes()

    success_deck, _ = make_deck(
        tmp_path, image_slides=(1,), name="deck-success"
    )
    monkeypatch.setattr(
        generate_assets.requests,
        "post",
        lambda url, **kwargs: FakeResponse(
            status_code=200,
            payload={
                "data": [{"b64_json": base64.b64encode(png).decode("ascii")}]
            },
        ),
    )
    success_code = generate_assets.main(
        [str(success_deck), "--update-spec", "--json"]
    )
    success_out = capsys.readouterr()
    assert success_code == 0
    success_report = json.loads(success_out.out)
    assert success_report["status"] == "ok"
    sanitized = generate_assets.sanitize_text(f"key={secret}", (secret,))
    assert secret not in sanitized
    assert "[redacted]" in sanitized
    provider = generate_assets.build_provider(
        "openai", {"OPENAI_API_KEY": secret}
    )
    assert secret not in repr(provider)

    failure_deck, _ = make_deck(
        tmp_path, image_slides=(1,), name="deck-failure"
    )

    def failing_post(url, **kwargs):
        raise requests.ConnectionError(f"connection failed calling {url}")

    monkeypatch.setattr(generate_assets.requests, "post", failing_post)
    failure_code = generate_assets.main(
        [str(failure_deck), "--update-spec", "--json"]
    )
    failure_out = capsys.readouterr()
    assert failure_code == 0
    failure_report = json.loads(failure_out.out)
    assert failure_report["status"] == "degraded_to_vector_only"
    assert failure_report["reason"] == "provider_request_error"

    for text in (
        success_out.out,
        success_out.err,
        failure_out.out,
        failure_out.err,
    ):
        assert secret not in text
    for deck in (success_deck, failure_deck):
        for path in deck.rglob("*"):
            if path.is_file():
                assert secret.encode("utf-8") not in path.read_bytes(), (
                    f"secret leaked into {path}"
                )
        spec_text = (deck / "03_spec.json").read_text(encoding="utf-8")
        manifest_text = (
            deck / "04_slides" / "assets" / "assets_manifest.json"
        ).read_text(encoding="utf-8")
        assert secret not in spec_text
        assert secret not in manifest_text
        manifest = json.loads(manifest_text)
        assert all(
            set(entry) == set(generate_assets.MANIFEST_ENTRY_KEYS)
            for entry in manifest["assets"]
        )
        assert manifest["assets"][0]["fallback_reason"] == (
            None
            if deck == success_deck
            else "provider_request_error"
        )


def test_no_image_slots_deck_exits_zero(tmp_path, monkeypatch, capsys):
    clear_image_env(monkeypatch)
    monkeypatch.setenv("PPT_IMAGE_API_KEY", "sk-unused-secret-1234567890")
    deck, _ = make_deck(tmp_path, image_slides=())
    calls: list[int] = []

    def forbidden_post(*args, **kwargs):
        calls.append(1)
        raise AssertionError("provider API must not be called without image_slot")

    monkeypatch.setattr(generate_assets.requests, "post", forbidden_post)

    code = generate_assets.main([str(deck), "--update-spec", "--json"])
    captured = capsys.readouterr()
    assert code == 0
    report = json.loads(captured.out)
    assert report["ok"] is True
    assert report["status"] == "no_image_slots"
    assert report["assets"] == []
    assert report["generated"] == 0
    assert report["cached"] == 0
    assert report["degraded"] == 0
    assert calls == []
    assert validate.validate_spec(deck / "03_spec.json") == []
    assert not (
        deck / "04_slides" / "assets" / "assets_manifest.json"
    ).exists()


def test_openai_url_response_is_downloaded_and_cached(tmp_path, monkeypatch, capsys):
    clear_image_env(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-url-secret-1234567890")
    deck, _ = make_deck(tmp_path, image_slides=(1,))
    png = tiny_png_bytes(96, 54)
    post_calls: list[dict] = []
    get_calls: list[dict] = []

    def fake_post(url, **kwargs):
        post_calls.append({"url": url, **kwargs})
        return FakeResponse(
            status_code=200,
            payload={
                "data": [{"url": "https://images.example.test/generated.png"}]
            },
        )

    def fake_get(url, **kwargs):
        get_calls.append({"url": url, **kwargs})
        return FakeResponse(status_code=200, content=png)

    monkeypatch.setattr(generate_assets.requests, "post", fake_post)
    monkeypatch.setattr(generate_assets.requests, "get", fake_get)

    code = generate_assets.main([str(deck), "--update-spec", "--json"])
    captured = capsys.readouterr()
    assert code == 0
    report = json.loads(captured.out)
    assert report["status"] == "ok"
    assert report["assets"][0]["status"] == "generated"
    assert len(post_calls) == 1
    assert len(get_calls) == 1
    assert get_calls[0]["url"] == "https://images.example.test/generated.png"
    relative = report["assets"][0]["relative_path"]
    assert (deck / relative).read_bytes() == png
    assert "sk-url-secret" not in captured.out
    assert "sk-url-secret" not in captured.err

    second_code = generate_assets.main([str(deck), "--update-spec", "--json"])
    second_out = capsys.readouterr()
    assert second_code == 0
    assert len(post_calls) == 1
    assert len(get_calls) == 1
    second_report = json.loads(second_out.out)
    assert second_report["assets"][0]["status"] == "cached"
    assert second_report["assets"][0]["relative_path"] == relative


def test_gemini_provider_sends_key_in_header_and_reads_inline_data(
    tmp_path, monkeypatch, capsys
):
    clear_image_env(monkeypatch)
    secret = "AIza-test-gemini-secret-1234567890"
    monkeypatch.setenv("GEMINI_API_KEY", secret)
    monkeypatch.setenv("PPT_IMAGE_BASE_URL", "https://gemini.example.test/v1beta")
    deck, _ = make_deck(tmp_path, image_slides=(1,))
    png = tiny_png_bytes()
    captured_request: dict = {}

    def fake_post(url, **kwargs):
        captured_request["url"] = url
        captured_request["headers"] = kwargs.get("headers", {})
        return FakeResponse(
            status_code=200,
            payload={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "data": base64.b64encode(png).decode("ascii")
                                    }
                                }
                            ]
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(generate_assets.requests, "post", fake_post)

    code = generate_assets.main([str(deck), "--update-spec", "--json"])
    captured = capsys.readouterr()
    assert code == 0
    report = json.loads(captured.out)
    assert report["provider"] == "gemini"
    assert report["status"] == "ok"
    assert captured_request["url"].endswith(":generateContent")
    assert secret not in captured_request["url"]
    assert captured_request["headers"].get("x-goog-api-key") == secret
    assert secret not in captured.out
    assert secret not in captured.err
    manifest_text = (
        deck / "04_slides" / "assets" / "assets_manifest.json"
    ).read_text(encoding="utf-8")
    assert secret not in manifest_text
    assert (deck / report["assets"][0]["relative_path"]).read_bytes() == png


def test_invalid_image_payload_degrades_to_vector_only(tmp_path, monkeypatch, capsys):
    clear_image_env(monkeypatch)
    monkeypatch.setenv("PPT_IMAGE_API_KEY", "sk-bad-image-secret-1234567890")
    deck, _ = make_deck(tmp_path, image_slides=(1,))

    def fake_post(url, **kwargs):
        return FakeResponse(
            status_code=200,
            payload={
                "data": [
                    {
                        "b64_json": base64.b64encode(b"not-an-image").decode(
                            "ascii"
                        )
                    }
                ]
            },
        )

    monkeypatch.setattr(generate_assets.requests, "post", fake_post)

    code = generate_assets.main([str(deck), "--update-spec", "--json"])
    captured = capsys.readouterr()
    assert code == 0
    report = json.loads(captured.out)
    assert report["status"] == "degraded_to_vector_only"
    assert report["fallback_mode"] == "vector_only"
    assert report["reason"] == "invalid_image_payload"
    assert report["assets"][0]["relative_path"] is None
    manifest = read_manifest(deck)
    assert manifest["assets"][0]["fallback_reason"] == "invalid_image_payload"
    assert list((deck / "04_slides" / "assets").glob("img_*.png")) == []
    spec_data = json.loads((deck / "03_spec.json").read_text(encoding="utf-8"))
    assert "resolved_asset_path" not in spec_data["slides"][0]["image_slot"]


def test_spec_json_input_path_uses_spec_dir_assets(tmp_path, monkeypatch, capsys):
    clear_image_env(monkeypatch)
    monkeypatch.setenv("PPT_IMAGE_API_KEY", "sk-specpath-secret-1234567890")
    deck, _ = make_deck(tmp_path, image_slides=(2,))
    png = tiny_png_bytes()
    monkeypatch.setattr(
        generate_assets.requests,
        "post",
        lambda url, **kwargs: FakeResponse(
            status_code=200,
            payload={
                "data": [{"b64_json": base64.b64encode(png).decode("ascii")}]
            },
        ),
    )

    code = generate_assets.main([str(deck / "03_spec.json"), "--update-spec", "--json"])
    captured = capsys.readouterr()
    assert code == 0
    report = json.loads(captured.out)
    assert report["status"] == "ok"
    assert report["assets_dir"] == str(deck / "04_slides" / "assets")
    relative = report["assets"][0]["relative_path"]
    assert relative.startswith("04_slides/assets/img_")
    assert (deck / relative).is_file()
    spec_data = json.loads((deck / "03_spec.json").read_text(encoding="utf-8"))
    assert (
        spec_data["slides"][1]["image_slot"]["resolved_asset_path"] == relative
    )
    assert "resolved_asset_path" not in spec_data["slides"][0]


def test_blocks_image_slot_kind_rejected_by_schema_and_generate_assets(
    tmp_path, monkeypatch, capsys
):
    clear_image_env(monkeypatch)
    deck, spec = make_deck(tmp_path, image_slides=(), name="blocks-image-slot")
    spec["slides"][0]["blocks"].append(
        {
            "block_id": "legacy-slot",
            "kind": "image_slot",
            "content": {
                "prompt": DEFAULT_PROMPT,
                "aspect_ratio": "16:9",
                "fallback_mode": "vector_only",
            },
        }
    )
    spec_path = deck / "03_spec.json"
    spec_path.write_text(
        json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    # Schema validation must reject blocks[].kind == "image_slot" explicitly.
    issues = validate.validate_spec(spec_path)
    assert any(
        issue.code == "SCHEMA_enum" and "blocks[1].kind" in issue.path
        for issue in issues
    ), f"Expected SCHEMA_enum for blocks[].kind == 'image_slot', got {issues}"

    # generate_assets must fail explicitly rather than silently returning no_image_slots.
    with pytest.raises(generate_assets.GenerateAssetsError, match="image_slot"):
        generate_assets.generate_assets(deck, env={})

    code = generate_assets.main([str(deck), "--json"])
    captured = capsys.readouterr()
    assert code != 0
    payload = json.loads(captured.out)
    assert payload["ok"] is False
    assert "image_slot" in payload["error"]
    assert "blocks" in captured.err


def test_non_dict_top_level_image_slot_raises_error_instead_of_silent_ignore(
    tmp_path, monkeypatch
):
    clear_image_env(monkeypatch)
    deck, spec = make_deck(tmp_path, image_slides=(), name="bad-slot-type")
    spec["slides"][1]["image_slot"] = "not-an-object"
    (deck / "03_spec.json").write_text(
        json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    with pytest.raises(generate_assets.GenerateAssetsError, match="slide 2"):
        generate_assets.generate_assets(deck, env={})



# --- Issue #4: dual-track acquisition_mode filtering ---------------------------


def test_non_ai_slots_are_skipped_without_api_or_degradation(
    tmp_path, monkeypatch, capsys
):
    clear_image_env(monkeypatch)
    deck, spec = make_deck(tmp_path, image_slides=(), name="non-ai-slots")
    spec["slides"][0]["image_slot"] = {
        "prompt": "Real photo of a server rack",
        "aspect_ratio": "16:9",
        "fallback_mode": "vector_only",
        "acquisition_mode": "web_photo",
        "source_url": "https://upload.wikimedia.org/wikipedia/commons/a.jpg",
        "resolved_asset_path": "04_slides/assets/media_123456789abc.jpg",
    }
    spec["slides"][1]["image_slot"] = {
        "prompt": "Reusable corporate template banner",
        "aspect_ratio": "16:9",
        "fallback_mode": "vector_only",
        "acquisition_mode": "template_asset",
        "resolved_asset_path": "04_slides/assets/tpl_banner.png",
    }
    spec["slides"][2]["image_slot"] = {
        "prompt": "Locally supplied illustration",
        "aspect_ratio": "16:9",
        "fallback_mode": "vector_only",
        "acquisition_mode": "local_asset",
        "resolved_asset_path": "04_slides/assets/media_abc123def456.png",
    }
    spec_path = deck / "03_spec.json"
    spec_path.write_text(
        json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    called = False

    def fail_post(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("Provider HTTP API must not be called for non-AI slots")

    monkeypatch.setattr(generate_assets.requests, "post", fail_post)

    code = generate_assets.main([str(deck), "--update-spec", "--json"])
    captured = capsys.readouterr()
    assert code == 0
    report = json.loads(captured.out)
    assert report["ok"] is True
    assert report["degraded"] == 0
    assert report["generated"] == 0
    assert report["cached"] == 0
    assert report["assets"] == []
    assert report["skipped_count"] == 3
    assert [(s["slide_number"], s["acquisition_mode"]) for s in report["skipped"]] == [
        (1, "web_photo"),
        (2, "template_asset"),
        (3, "local_asset"),
    ]
    assert called is False

    # Preserve every non-AI slot, including its existing resolved_asset_path.
    reloaded = json.loads(spec_path.read_text(encoding="utf-8"))
    assert reloaded["slides"] == spec["slides"]


def test_mixed_acquisition_modes_processes_only_ai_and_preserves_web_photo(
    tmp_path, monkeypatch
):
    clear_image_env(monkeypatch)
    deck, spec = make_deck(tmp_path, image_slides=(), name="mixed-slots")
    # Slide 1: legacy slot without acquisition_mode -> defaults to ai_generate
    spec["slides"][0]["image_slot"] = {
        "prompt": "Legacy AI editorial illustration",
        "aspect_ratio": "16:9",
        "fallback_mode": "vector_only",
    }
    # Slide 2: explicit ai_generate
    spec["slides"][1]["image_slot"] = {
        "prompt": "Explicit AI architectural concept",
        "aspect_ratio": "4:3",
        "fallback_mode": "vector_only",
        "acquisition_mode": "ai_generate",
    }
    # Slide 3: web_photo already fetched by fetch_media.py
    spec["slides"][2]["image_slot"] = {
        "prompt": "Real photo from Wikimedia",
        "aspect_ratio": "16:9",
        "fallback_mode": "vector_only",
        "acquisition_mode": "web_photo",
        "source_url": "https://upload.wikimedia.org/wikipedia/commons/b.jpg",
        "resolved_asset_path": "04_slides/assets/media_abcdef012345.jpg",
    }
    spec_path = deck / "03_spec.json"
    spec_path.write_text(
        json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    encoded = base64.b64encode(tiny_png_bytes()).decode("ascii")
    calls: list[dict] = []

    def fake_post(url, *, json=None, headers=None, timeout=None):
        calls.append(json)
        return FakeResponse(200, payload={"data": [{"b64_json": encoded}]})

    monkeypatch.setattr(generate_assets.requests, "post", fake_post)

    report = generate_assets.generate_assets(
        deck,
        update_spec=True,
        provider="openai",
        env={"OPENAI_API_KEY": "sk-test-mixed-0000"},
    )
    assert report["ok"] is True
    assert report["status"] == generate_assets.STATUS_OK
    assert report["generated"] == 2
    assert report["degraded"] == 0
    assert report["skipped_count"] == 1
    assert report["skipped"][0]["slide_number"] == 3
    assert report["skipped"][0]["acquisition_mode"] == "web_photo"
    assert len(calls) == 2

    reloaded = json.loads(spec_path.read_text(encoding="utf-8"))
    assert reloaded["slides"][0]["image_slot"]["resolved_asset_path"].startswith(
        "04_slides/assets/img_"
    )
    assert reloaded["slides"][1]["image_slot"]["resolved_asset_path"].startswith(
        "04_slides/assets/img_"
    )
    assert (
        reloaded["slides"][2]["image_slot"]["resolved_asset_path"]
        == "04_slides/assets/media_abcdef012345.jpg"
    )


def test_v5_01_custom_legacy_spec_is_read_only(tmp_path, capsys):
    spec = tmp_path / "prior.json"
    spec.write_text('{"schema_version":"1.0","slides":[]}', encoding="utf-8")
    assert generate_assets.main([str(spec), "--update-spec"]) != 0
    assert "read-only" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == [spec]
