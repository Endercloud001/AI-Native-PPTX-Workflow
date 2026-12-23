"""Behavior tests for Issue #4: deterministic dual-track media fetcher (offline)."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest
import requests
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
FETCH_SCRIPT = REPO_ROOT / "scripts" / "fetch_media.py"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import fetch_media, generate_assets, validate

PALETTE = {
    "bg_primary": "#F8FAFC",
    "bg_surface": "#FFFFFF",
    "text_primary": "#0F172A",
    "text_secondary": "#475569",
    "accent_primary": "#1D4ED8",
}
FONTS = {"heading": "Arial", "body": "Arial", "mono": "Consolas"}
UA_PREFIX = "AI-Native-PPTX-Workflow/"


def image_bytes(fmt: str, size=(800, 450), mode: str = "RGB", **kwargs) -> bytes:
    color = (29, 78, 216, 128) if mode == "RGBA" else (29, 78, 216)
    image = Image.new(mode, size, color)
    if mode == "P":
        image = Image.new("RGB", size, color).convert("P")
    buffer = io.BytesIO()
    image.save(buffer, format=fmt, **kwargs)
    return buffer.getvalue()


class FakeStreamResponse:
    def __init__(self, body: bytes = b"", status_code: int = 200, headers=None,
                 chunk_count: int | None = None, chunk: bytes = b"", url: str = ""):
        self.status_code = status_code
        self.headers = headers or {}
        self._body = body
        self._chunk_count = chunk_count
        self._chunk = chunk
        self.chunks_served = 0
        self.closed = False
        self.url = url

    def raise_for_status(self):
        if not 200 <= self.status_code < 300:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size=65536):
        if self._chunk_count is not None:
            for _ in range(self._chunk_count):
                self.chunks_served += 1
                yield self._chunk
            return
        for start in range(0, len(self._body), chunk_size):
            self.chunks_served += 1
            yield self._body[start:start + chunk_size]

    def close(self):
        self.closed = True


class FakeGet:
    def __init__(self, response: FakeStreamResponse | Exception):
        self.response = response
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def make_spec(slot_slides: dict[int, dict] | None = None, layout=None) -> dict:
    slot_slides = slot_slides or {}
    slides = []
    for number in range(1, 4):
        slide = {
            "slide_number": number,
            "output_svg": f"slide_{number:02d}.svg",
            "layout_pattern": (layout or {}).get(number, "grid_cards"),
            "action_title": f"Action title {number}",
            "blocks": [{"block_id": "b", "kind": "text_card", "content": {"heading": "h"}}],
        }
        if number in slot_slides:
            slide["image_slot"] = slot_slides[number]
        slides.append(slide)
    return {
        "schema_version": "1.0",
        "project_slug": "issue4-demo",
        "canvas": {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
        "theme": {"source_type": "builtin_style", "name": "T", "palette": dict(PALETTE),
                  "fonts": dict(FONTS)},
        "pilot_slides": [1],
        "slides": slides,
    }


def make_deck(tmp_path: Path, slot_slides=None, layout=None) -> Path:
    deck = tmp_path / "deck"
    (deck / "04_slides").mkdir(parents=True)
    (deck / "03_spec.json").write_text(
        json.dumps(make_spec(slot_slides, layout), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return deck


def web_slot(url="https://upload.wikimedia.org/a.jpg", **extra) -> dict:
    slot = {"prompt": "real photo", "aspect_ratio": "16:9", "fallback_mode": "vector_only",
            "acquisition_mode": "web_photo", "source_url": url}
    slot.update(extra)
    return slot


def read_spec(deck: Path) -> dict:
    return json.loads((deck / "03_spec.json").read_text(encoding="utf-8"))


def read_media_manifest(deck: Path) -> dict:
    return json.loads((deck / "04_slides" / "assets" / "media_manifest.json").read_text(encoding="utf-8"))


def run_cli(*args):
    return subprocess.run([sys.executable, "-X", "utf8", str(FETCH_SCRIPT), *map(str, args)],
                          capture_output=True, encoding="utf-8", cwd=REPO_ROOT, check=False)


# --------------------------------------------------------------------------- remote


def test_url_download_png_headers_timeout_manifest(tmp_path, monkeypatch):
    deck = make_deck(tmp_path)
    body = image_bytes("PNG")
    url = "https://upload.wikimedia.org/wikipedia/commons/a.png"
    fake = FakeGet(FakeStreamResponse(body, headers={"Content-Length": str(len(body))}))
    monkeypatch.setattr(fetch_media.requests, "get", fake)

    report = fetch_media.fetch_media(deck, slide=2, url=url, credit="Jane / CC BY 4.0", timeout=12)

    assert report["ok"] is True
    assert len(fake.calls) == 1
    called_url, kwargs = fake.calls[0]
    assert called_url == url
    assert kwargs["timeout"] == 12
    assert kwargs["stream"] is True
    assert kwargs["headers"]["User-Agent"].startswith(UA_PREFIX)
    key = hashlib.sha256(url.encode("utf-8")).hexdigest()
    item = report["media"][0]
    assert item["relative_path"] == f"04_slides/assets/media_{key[:12]}.png"
    assert item["svg_href"] == f"assets/media_{key[:12]}.png"
    assert (deck / item["relative_path"]).is_file()
    assert (item["width"], item["height"], item["format"]) == (800, 450, "PNG")
    assert item["sha256"] == key
    assert item["cache_hit"] is False
    assert item["credit"] == "Jane / CC BY 4.0"
    assert not item["watermark_warning"]
    manifest = read_media_manifest(deck)
    assert manifest["schema_version"] == "1.0"
    entry = manifest["media"][0]
    assert entry["slide_number"] == 2
    assert entry["source"] == url
    assert entry["source_type"] == "web_photo"
    for field in ("relative_path", "sha256", "width", "height", "format", "credit",
                  "watermark_warning", "cache_hit"):
        assert field in entry
    leftovers = [p.name for p in (deck / "04_slides" / "assets").iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


def test_url_idempotent_cache_skips_second_request(tmp_path, monkeypatch):
    deck = make_deck(tmp_path)
    fake = FakeGet(FakeStreamResponse(image_bytes("PNG")))
    monkeypatch.setattr(fetch_media.requests, "get", fake)
    url = "https://example.org/photo.png"
    first = fetch_media.fetch_media(deck, slide=1, url=url)
    second = fetch_media.fetch_media(deck, slide=1, url=url)
    assert len(fake.calls) == 1
    assert first["media"][0]["cache_hit"] is False
    assert second["media"][0]["cache_hit"] is True
    assert first["media"][0]["relative_path"] == second["media"][0]["relative_path"]
    assert len(read_media_manifest(deck)["media"]) == 1


def test_url_webp_is_transcoded_to_png(tmp_path, monkeypatch):
    deck = make_deck(tmp_path)
    body = image_bytes("WEBP")
    assert body[:4] == b"RIFF"
    monkeypatch.setattr(fetch_media.requests, "get", FakeGet(FakeStreamResponse(body)))
    report = fetch_media.fetch_media(deck, slide=1, url="https://example.org/x.webp")
    item = report["media"][0]
    assert item["relative_path"].endswith(".png") and item["format"] == "PNG"
    saved = (deck / item["relative_path"]).read_bytes()
    assert saved.startswith(b"\x89PNG\r\n\x1a\n")


def test_opaque_jpeg_is_preserved_as_jpg(tmp_path, monkeypatch):
    deck = make_deck(tmp_path)
    body = image_bytes("JPEG")
    monkeypatch.setattr(fetch_media.requests, "get", FakeGet(FakeStreamResponse(body)))
    item = fetch_media.fetch_media(deck, slide=1, url="https://example.org/x.jpg")["media"][0]
    assert item["relative_path"].endswith(".jpg") and item["format"] == "JPEG"
    assert (deck / item["relative_path"]).read_bytes() == body
    with Image.open(deck / item["relative_path"]) as img:
        assert img.format == "JPEG"


def test_rgba_webp_keeps_alpha_in_png(tmp_path, monkeypatch):
    deck = make_deck(tmp_path)
    body = image_bytes("WEBP", mode="RGBA", lossless=True)
    monkeypatch.setattr(fetch_media.requests, "get", FakeGet(FakeStreamResponse(body)))
    item = fetch_media.fetch_media(deck, slide=1, url="https://example.org/a.webp")["media"][0]
    with Image.open(deck / item["relative_path"]) as img:
        assert img.format == "PNG" and img.mode == "RGBA"


@pytest.mark.parametrize("bad", [
    "file:///etc/passwd", "ftp://example.org/a.png", "javascript:alert(1)",
    "data:image/png;base64,AAAA", "//example.org/a.png", "example.org/a.png", "",
])
def test_non_http_schemes_rejected_without_network(tmp_path, monkeypatch, bad):
    deck = make_deck(tmp_path)
    fake = FakeGet(FakeStreamResponse(image_bytes("PNG")))
    monkeypatch.setattr(fetch_media.requests, "get", fake)
    with pytest.raises(fetch_media.FetchMediaError, match="(?i)http"):
        fetch_media.fetch_media(deck, slide=1, url=bad)
    assert fake.calls == []


def test_size_cap_aborts_streaming_before_exhausting_response(tmp_path, monkeypatch):
    deck = make_deck(tmp_path)
    assert fetch_media.MAX_DOWNLOAD_BYTES == 15 * 1024 * 1024
    response = FakeStreamResponse(chunk_count=1000, chunk=b"x" * (1024 * 1024))
    monkeypatch.setattr(fetch_media.requests, "get", FakeGet(response))
    with pytest.raises(fetch_media.FetchMediaError, match="(?i)15 ?MB|size"):
        fetch_media.fetch_media(deck, slide=1, url="https://example.org/huge.jpg")
    assert response.chunks_served <= 17
    assert response.closed is True
    assert not list((deck / "04_slides").rglob("media_*"))


def test_content_length_over_cap_rejected_early(tmp_path, monkeypatch):
    deck = make_deck(tmp_path)
    response = FakeStreamResponse(image_bytes("PNG"),
                                  headers={"Content-Length": str(16 * 1024 * 1024)})
    monkeypatch.setattr(fetch_media.requests, "get", FakeGet(response))
    with pytest.raises(fetch_media.FetchMediaError, match="(?i)15 ?MB|size"):
        fetch_media.fetch_media(deck, slide=1, url="https://example.org/big.png")
    assert response.chunks_served == 0


def test_min_width_default_and_configurable(tmp_path, monkeypatch):
    deck = make_deck(tmp_path)
    small = image_bytes("PNG", size=(639, 400))
    monkeypatch.setattr(fetch_media.requests, "get", FakeGet(FakeStreamResponse(small)))
    with pytest.raises(fetch_media.FetchMediaError, match="(?i)width"):
        fetch_media.fetch_media(deck, slide=1, url="https://example.org/s.png")
    assert not list((deck / "04_slides").rglob("media_*.png"))
    ok = fetch_media.fetch_media(deck, slide=1, url="https://example.org/s.png", min_width=600)
    assert ok["media"][0]["width"] == 639
    exact = image_bytes("PNG", size=(640, 360))
    monkeypatch.setattr(fetch_media.requests, "get", FakeGet(FakeStreamResponse(exact)))
    assert fetch_media.fetch_media(deck, slide=2, url="https://example.org/e.png")["ok"]


def test_http_error_and_timeout_and_non_image(tmp_path, monkeypatch):
    deck = make_deck(tmp_path)
    monkeypatch.setattr(fetch_media.requests, "get",
                        FakeGet(FakeStreamResponse(b"", status_code=403)))
    with pytest.raises(fetch_media.FetchMediaError, match="403"):
        fetch_media.fetch_media(deck, slide=1, url="https://example.org/a.png")
    monkeypatch.setattr(fetch_media.requests, "get", FakeGet(requests.Timeout("slow")))
    with pytest.raises(fetch_media.FetchMediaError, match="(?i)timed out|timeout"):
        fetch_media.fetch_media(deck, slide=1, url="https://example.org/a.png")
    monkeypatch.setattr(fetch_media.requests, "get",
                        FakeGet(FakeStreamResponse(b"<html>nope</html>")))
    with pytest.raises(fetch_media.FetchMediaError, match="(?i)image"):
        fetch_media.fetch_media(deck, slide=1, url="https://example.org/a.png")
    assert not list((deck / "04_slides").rglob("media_*.png"))


@pytest.mark.parametrize("url", [
    "https://mmbiz.qpic.cn/mmbiz_jpg/abc/0", "https://www.shutterstock.com/image-photo/x",
    "https://media.gettyimages.com/photos/x.jpg", "https://img.alamy.com/x.jpg",
    "https://image.baidu.com/x.jpg", "https://q.zhimg.com/x.jpg",
])
def test_watermark_risk_domains_are_flagged(tmp_path, monkeypatch, url):
    deck = make_deck(tmp_path)
    monkeypatch.setattr(fetch_media.requests, "get", FakeGet(FakeStreamResponse(image_bytes("PNG"))))
    item = fetch_media.fetch_media(deck, slide=1, url=url)["media"][0]
    assert isinstance(item["watermark_warning"], str) and item["watermark_warning"]
    assert read_media_manifest(deck)["media"][0]["watermark_warning"]


def test_watermark_detector_exact_domain_matching():
    assert fetch_media.watermark_warning("https://img.shutterstock.com/a.jpg")
    assert fetch_media.watermark_warning("https://SHUTTERSTOCK.COM/a.jpg")
    assert not fetch_media.watermark_warning("https://upload.wikimedia.org/a.jpg")
    assert not fetch_media.watermark_warning("https://notshutterstock.com.example.org/a.jpg")
    assert not fetch_media.watermark_warning("https://fakebaidu.com/a.jpg")


# --------------------------------------------------------------------------- local


def test_local_webp_transcodes_to_png_real_pillow(tmp_path):
    deck = make_deck(tmp_path)
    source = tmp_path / "photo.webp"
    data = image_bytes("WEBP", size=(1024, 576))
    source.write_bytes(data)
    report = fetch_media.fetch_media(deck, slide=3, local=source, credit="Own work")
    item = report["media"][0]
    key = hashlib.sha256(data).hexdigest()
    assert item["relative_path"] == f"04_slides/assets/media_{key[:12]}.png"
    assert item["source_type"] == "local"
    assert item["sha256"] == key
    out = deck / item["relative_path"]
    assert out.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    with Image.open(out) as img:
        assert img.size == (1024, 576)
    assert read_media_manifest(deck)["media"][0]["credit"] == "Own work"
    # idempotent
    again = fetch_media.fetch_media(deck, slide=3, local=source)
    assert again["media"][0]["cache_hit"] is True


def test_local_validation_errors(tmp_path):
    deck = make_deck(tmp_path)
    with pytest.raises(fetch_media.FetchMediaError, match="(?i)not found|exist"):
        fetch_media.fetch_media(deck, slide=1, local=tmp_path / "missing.png")
    junk = tmp_path / "junk.png"
    junk.write_bytes(b"not an image")
    with pytest.raises(fetch_media.FetchMediaError, match="(?i)image"):
        fetch_media.fetch_media(deck, slide=1, local=junk)
    small = tmp_path / "small.jpg"
    small.write_bytes(image_bytes("JPEG", size=(320, 200)))
    with pytest.raises(fetch_media.FetchMediaError, match="(?i)width"):
        fetch_media.fetch_media(deck, slide=1, local=small)
    assert fetch_media.fetch_media(deck, slide=1, local=small, min_width=300)["ok"]
    with pytest.raises(fetch_media.FetchMediaError, match="(?i)slide"):
        fetch_media.fetch_media(deck, slide=99, local=small, min_width=300, update_spec=True)


# --------------------------------------------------------------------------- spec


def test_update_spec_matches_generate_assets_path_convention(tmp_path, monkeypatch):
    deck = make_deck(tmp_path, {2: {"prompt": "p", "aspect_ratio": "16:9",
                                    "fallback_mode": "vector_only"}})
    monkeypatch.setattr(fetch_media.requests, "get", FakeGet(FakeStreamResponse(image_bytes("PNG"))))
    url = "https://upload.wikimedia.org/x.png"
    report = fetch_media.fetch_media(deck, slide=2, url=url, credit="Credit X", update_spec=True)
    assert report["spec_updated"] is True
    slot = read_spec(deck)["slides"][1]["image_slot"]
    rel = report["media"][0]["relative_path"]
    assert slot["resolved_asset_path"] == rel
    assert rel.startswith("04_slides/assets/media_")
    # Same convention as generate_assets: relative to the deck root, posix.
    probe = deck / "04_slides" / "assets" / "img_x.png"
    assert generate_assets._relative_path(probe, deck).startswith("04_slides/assets/")
    assert slot["acquisition_mode"] == "web_photo"
    assert slot["source_url"] == url and slot["credit"] == "Credit X"
    assert slot["prompt"] == "p"
    assert validate.validate_spec(deck / "03_spec.json") == []


def test_update_spec_creates_image_slot_when_missing(tmp_path, monkeypatch):
    deck = make_deck(tmp_path, layout={1: "hero_photo"}) if False else make_deck(tmp_path)
    monkeypatch.setattr(fetch_media.requests, "get", FakeGet(FakeStreamResponse(image_bytes("PNG"))))
    fetch_media.fetch_media(deck, slide=1, url="https://example.org/a.png", update_spec=True)
    slot = read_spec(deck)["slides"][0]["image_slot"]
    assert slot["fallback_mode"] == "vector_only" and slot["aspect_ratio"] == "16:9"
    assert slot["resolved_asset_path"].startswith("04_slides/assets/media_")
    assert validate.validate_spec(deck / "03_spec.json") == []


def test_failed_fetch_leaves_spec_untouched(tmp_path, monkeypatch):
    deck = make_deck(tmp_path, {1: web_slot()})
    before = (deck / "03_spec.json").read_bytes()
    monkeypatch.setattr(fetch_media.requests, "get", FakeGet(FakeStreamResponse(b"", status_code=404)))
    with pytest.raises(fetch_media.FetchMediaError):
        fetch_media.fetch_media(deck, slide=1, url="https://example.org/a.png", update_spec=True)
    assert (deck / "03_spec.json").read_bytes() == before


def test_from_spec_fetches_only_web_photo_slots(tmp_path, monkeypatch):
    deck = make_deck(tmp_path, {
        1: web_slot("https://example.org/one.png", credit="From spec"),
        2: {"prompt": "ai", "aspect_ratio": "16:9", "fallback_mode": "vector_only"},
        3: web_slot("https://example.org/three.png"),
    })
    fake = FakeGet(FakeStreamResponse(image_bytes("PNG")))
    monkeypatch.setattr(fetch_media.requests, "get", fake)
    report = fetch_media.fetch_media(deck, from_spec=True, update_spec=True)
    assert report["ok"] is True
    assert [c[0] for c in fake.calls] == ["https://example.org/one.png", "https://example.org/three.png"]
    assert [m["slide_number"] for m in report["media"]] == [1, 3]
    assert report["media"][0]["credit"] == "From spec"
    spec = read_spec(deck)
    assert spec["slides"][0]["image_slot"]["resolved_asset_path"].startswith("04_slides/assets/media_")
    assert "resolved_asset_path" not in spec["slides"][1]["image_slot"]
    assert validate.validate_spec(deck / "03_spec.json") == []


def test_from_spec_reports_web_photo_without_source_url_and_partial_failure(tmp_path, monkeypatch):
    slot_missing = web_slot()
    del slot_missing["source_url"]
    deck = make_deck(tmp_path, {1: slot_missing, 2: web_slot("https://example.org/bad.png")})
    monkeypatch.setattr(fetch_media.requests, "get", FakeGet(FakeStreamResponse(b"", status_code=500)))
    report = fetch_media.fetch_media(deck, from_spec=True)
    assert report["ok"] is False
    assert len(report["errors"]) == 1 and "500" in report["errors"][0]["error"]
    assert report["skipped"][0]["slide_number"] == 1
    assert report["skipped"][0]["reason"] == "missing_source_url"


# --------------------------------------------------------------------------- manifest / CLI


def test_manifest_merges_by_slide_and_replaces_same_slide(tmp_path):
    deck = make_deck(tmp_path)
    a = tmp_path / "a.png"
    b = tmp_path / "b.png"
    c = tmp_path / "c.png"
    a.write_bytes(image_bytes("PNG", size=(700, 400)))
    b.write_bytes(image_bytes("PNG", size=(800, 400)))
    c.write_bytes(image_bytes("PNG", size=(900, 400)))
    fetch_media.fetch_media(deck, slide=1, local=a)
    fetch_media.fetch_media(deck, slide=2, local=b)
    fetch_media.fetch_media(deck, slide=1, local=c)
    media = read_media_manifest(deck)["media"]
    assert [m["slide_number"] for m in media] == [1, 2]
    assert media[0]["width"] == 900


def test_cli_local_json_update_spec(tmp_path):
    deck = make_deck(tmp_path)
    source = tmp_path / "p.webp"
    source.write_bytes(image_bytes("WEBP", size=(1280, 720)))
    result = run_cli(deck, "--slide", 1, "--local", source, "--credit", "Me", "--update-spec", "--json")
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    item = payload["media"][0]
    assert payload["ok"] is True and payload["spec_updated"] is True
    assert item["svg_href"] == item["relative_path"].removeprefix("04_slides/")
    slot = read_spec(deck)["slides"][0]["image_slot"]
    assert slot["resolved_asset_path"] == item["relative_path"]
    assert slot["acquisition_mode"] == "local_asset"
    assert "source_url" not in slot
    assert fetch_media.fetch_media(deck, from_spec=True)["skipped"] == []
    checked = subprocess.run(
        [sys.executable, "-X", "utf8", REPO_ROOT / "scripts" / "validate.py",
         "spec", deck / "03_spec.json"], capture_output=True, encoding="utf-8",
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr


@pytest.mark.parametrize("credit", [None, "New illustrator"])
def test_local_replacement_drops_previous_web_provenance(tmp_path, credit):
    deck = make_deck(tmp_path, {1: web_slot(
        credit="Old photographer", watermark_checked=True,
        resolved_asset_path="04_slides/assets/media_123456789abc.jpg",
    )})
    source = tmp_path / "replacement.png"
    source.write_bytes(image_bytes("PNG"))
    fetch_media.fetch_media(deck, slide=1, local=source, credit=credit, update_spec=True)
    slot = read_spec(deck)["slides"][0]["image_slot"]
    assert slot["acquisition_mode"] == "local_asset"
    assert "source_url" not in slot and "watermark_checked" not in slot
    assert slot.get("credit") == credit
    assert slot["prompt"] == "real photo"
    assert validate.validate_spec(deck / "03_spec.json") == []


def test_reimport_same_local_asset_preserves_provenance(tmp_path):
    source = tmp_path / "same.png"
    source.write_bytes(image_bytes("PNG"))
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:12]
    original = web_slot(
        acquisition_mode="local_asset", credit="Original credit", watermark_checked=True,
        resolved_asset_path=f"04_slides/assets/media_{digest}.png",
    )
    deck = make_deck(tmp_path, {1: original})
    report = fetch_media.fetch_media(deck, slide=1, local=source, update_spec=True)
    assert report["spec_updated"] is False
    assert read_spec(deck)["slides"][0]["image_slot"] == original


@pytest.mark.parametrize("mode", ["local_asset", "web_photo", "ai_generate"])
def test_cli_override_local_acquisition_mode(tmp_path, mode):
    deck = make_deck(tmp_path)
    source = tmp_path / "image.png"
    source.write_bytes(image_bytes("PNG"))
    result = run_cli(deck, "--slide", 1, "--local", source, "--mode", mode, "--update-spec")
    assert result.returncode == 0, result.stderr
    assert read_spec(deck)["slides"][0]["image_slot"]["acquisition_mode"] == mode
    assert read_media_manifest(deck)["media"][0]["source_type"] == "local"
    assert validate.validate_spec(deck / "03_spec.json") == []


def test_cli_errors_use_nonzero_exit(tmp_path):
    deck = make_deck(tmp_path)
    bad = run_cli(deck, "--slide", 1, "--url", "file:///etc/passwd", "--json")
    assert bad.returncode == 2
    assert json.loads(bad.stdout)["ok"] is False
    missing_mode = run_cli(deck, "--slide", 1)
    assert missing_mode.returncode == 2
    conflicting = run_cli(deck, "--from-spec", "--slide", 1, "--url", "https://example.org/a.png")
    assert conflicting.returncode == 2
    no_deck = run_cli(tmp_path / "nope", "--from-spec")
    assert no_deck.returncode == 2
