#!/usr/bin/env python3
"""Unified media toolkit: local image/video preprocessing (ffmpeg/ffprobe), web fetch, AI image gen, and 641 bundled icons."""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any
from urllib.parse import urlparse
from xml.etree import ElementTree as ET

from PIL import Image

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.ppt_master_runtime import REPO_ROOT

ICON_INDEX = REPO_ROOT / "templates" / "icons" / "index.json"
MAX_DIRECT_VIDEO_BYTES = 50 * 1024 * 1024


class MediaError(RuntimeError):
    """Raised when media processing, fetch, or generation fails."""


# ---------------------------------------------------------------------------
# 641 bundled SVG icon search & embed
# ---------------------------------------------------------------------------


def search_icons(query: str, limit: int = 6) -> list[dict[str, Any]]:
    if limit < 1:
        raise ValueError("limit must be >= 1")
    rows = json.loads(ICON_INDEX.read_text(encoding="utf-8"))
    terms = set(query.lower().replace("-", " ").split())

    def score(row: dict[str, Any]) -> tuple[int, bool, int]:
        words = (row["en"] + " " + row["zh"] + " " + row["category"]).lower().split()
        stem = Path(row["path"]).stem
        hits = sum(t in words or (not t.isascii() and t in row["zh"]) for t in terms)
        return (hits, query.lower() == stem or stem in terms, -len(stem))

    return [r for r in sorted(rows, key=score, reverse=True) if score(r)[0] > 0][:limit]


def embed_icon(path: str | Path, size: int = 40, color: str = "#000000") -> str:
    if size <= 0 or not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
        raise ValueError("Expected positive size and #RRGGBB color")
    svg_path = Path(path).resolve()
    svg = ET.parse(svg_path).getroot()
    width = float(svg.attrib["viewBox"].split()[2])
    group = ET.Element("g", {"data-icon": f"chunk-filled/{svg_path.stem}", "transform": f"scale({size / width:g})"})
    for node in svg:
        node.tag = node.tag.split("}")[-1]
        node.set("fill", color)
        group.append(node)
    return ET.tostring(group, encoding="unicode")


# ---------------------------------------------------------------------------
# Video probing, poster frame extraction & H.264/AAC .mp4 transcoding
# ---------------------------------------------------------------------------


def probe_video(video_path: str | Path) -> dict[str, Any]:
    """Probe local video metadata with ffprobe; degrade gracefully if ffprobe is absent."""
    path = Path(video_path).resolve()
    if not path.is_file():
        raise MediaError(f"Video file not found: {path}")
    size_bytes = path.stat().st_size
    warnings: list[str] = []
    if size_bytes > MAX_DIRECT_VIDEO_BYTES:
        warnings.append(f"Video size {size_bytes / (1024 * 1024):.1f} MiB exceeds 50 MiB recommendation")

    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        warnings.append("ffprobe not found on PATH; video metadata unavailable")
        return {
            "width": None,
            "height": None,
            "aspect_ratio": None,
            "duration_sec": None,
            "video_codec": None,
            "audio_codec": None,
            "size_bytes": size_bytes,
            "needs_transcode": path.suffix.lower() != ".mp4",
            "compatibility_warnings": warnings,
        }

    proc = subprocess.run(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        warnings.append(f"ffprobe failed: {proc.stderr.strip()}")
        return {
            "width": None,
            "height": None,
            "aspect_ratio": None,
            "duration_sec": None,
            "video_codec": None,
            "audio_codec": None,
            "size_bytes": size_bytes,
            "needs_transcode": path.suffix.lower() != ".mp4",
            "compatibility_warnings": warnings,
        }

    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), {})
    fmt = data.get("format", {})

    width = int(v_stream["width"]) if v_stream.get("width") else None
    height = int(v_stream["height"]) if v_stream.get("height") else None
    aspect = round(width / height, 4) if width and height else None
    dur_raw = v_stream.get("duration") or fmt.get("duration")
    duration = round(float(dur_raw), 3) if dur_raw is not None else None
    vcodec = v_stream.get("codec_name")
    acodec = a_stream.get("codec_name")

    needs_transcode = path.suffix.lower() != ".mp4" or (vcodec is not None and vcodec.lower() != "h264")
    if needs_transcode:
        warnings.append(
            f"Container/codec ({path.suffix.lower()}, {vcodec}) may fail in PowerPoint/WPS; "
            "run prepare-video --transcode for H.264/AAC .mp4"
        )

    return {
        "width": width,
        "height": height,
        "aspect_ratio": aspect,
        "duration_sec": duration,
        "video_codec": vcodec,
        "audio_codec": acodec,
        "size_bytes": size_bytes,
        "needs_transcode": needs_transcode,
        "compatibility_warnings": warnings,
    }


def extract_poster(
    video_path: str | Path,
    poster_path: str | Path,
    *,
    duration_sec: float | None = None,
    seek_sec: float | None = None,
) -> Path | None:
    """Extract a non-black poster PNG frame via ffmpeg at min(1.0s, duration * 0.1)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    src = Path(video_path).resolve()
    dst = Path(poster_path).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    if seek_sec is None:
        seek_sec = min(1.0, max(0.0, float(duration_sec) * 0.1)) if duration_sec else 0.1

    def _grab(ts: float) -> bool:
        proc = subprocess.run(
            [ffmpeg, "-y", "-ss", f"{ts:.3f}", "-i", str(src), "-frames:v", "1", "-q:v", "2", str(dst)],
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode == 0 and dst.is_file() and dst.stat().st_size > 0

    if not _grab(seek_sec) and not _grab(0.0):
        return None

    # If the sampled frame is nearly solid black and video has more duration, retry deeper.
    try:
        with Image.open(dst) as img:
            extrema = img.convert("L").getextrema()
            if extrema[1] <= 12 and duration_sec and duration_sec > seek_sec + 0.5:
                _grab(min(duration_sec * 0.35, 3.0))
    except OSError:
        return None
    return dst


def prepare_video(
    video_path: str | Path,
    out_dir: str | Path,
    *,
    transcode: bool = False,
    poster_path: str | Path | None = None,
) -> dict[str, Any]:
    """Probe a video, extract poster PNG, and optionally transcode to H.264/AAC .mp4."""
    src = Path(video_path).resolve()
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    info = probe_video(src)
    final_video = src

    if transcode and info.get("needs_transcode"):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise MediaError("ffmpeg is required for --transcode")
        target = out / f"{src.stem}_h264.mp4"
        proc = subprocess.run(
            [
                ffmpeg, "-y", "-i", str(src),
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "medium", "-crf", "22",
                "-c:a", "aac", "-b:a", "128k",
                "-movflags", "+faststart",
                str(target),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0 or not target.is_file():
            raise MediaError(f"ffmpeg transcode failed: {proc.stderr.strip()}")
        final_video = target
        info = probe_video(final_video)

    poster_dst = Path(poster_path).resolve() if poster_path else out / f"{final_video.stem}_poster.png"
    extracted = extract_poster(final_video, poster_dst, duration_sec=info.get("duration_sec"))
    return {
        "ok": True,
        "video_path": str(final_video),
        "poster_path": str(extracted) if extracted else None,
        "transcoded": final_video != src,
        **info,
    }


# ---------------------------------------------------------------------------
# Local/web image fetch and optional AI image generation
# ---------------------------------------------------------------------------


def fetch_image(source: str, out_dir: str | Path, *, name: str | None = None) -> dict[str, Any]:
    """Copy a local image or download an http(s) image into out_dir, returning dimensions and sha256."""
    dest_dir = Path(out_dir).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    parsed = urlparse(source)
    if parsed.scheme in {"http", "https"}:
        import requests

        resp = requests.get(source, timeout=20, headers={"User-Agent": "AI-Native-PPTX-Workflow/7.2"})
        resp.raise_for_status()
        raw = resp.content
        stem = name or Path(parsed.path).stem or "web_image"
    else:
        p = Path(source).expanduser().resolve()
        if not p.is_file():
            raise MediaError(f"Image not found: {source}")
        raw = p.read_bytes()
        stem = name or p.stem

    with Image.open(io.BytesIO(raw)) as img:
        w, h = img.size
        fmt = (img.format or "PNG").lower()
        ext = "jpg" if fmt == "jpeg" else fmt
    digest = hashlib.sha256(raw).hexdigest()
    safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", stem).strip("_") or "img"
    target = dest_dir / f"{safe}_{digest[:8]}.{ext}"
    if not target.exists():
        target.write_bytes(raw)
    return {"ok": True, "path": str(target), "width": w, "height": h, "sha256": digest}


def generate_image(prompt: str, output_path: str | Path, *, size: str = "1536x1024") -> dict[str, Any]:
    """Generate a PNG image via configured OpenAI-compatible or Gemini API endpoint."""
    import requests

    out = Path(output_path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    openai_key = os.environ.get("OPENAI_API_KEY")
    if openai_key:
        base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        model = os.environ.get("OPENAI_IMAGE_MODEL", "gpt-image-1")
        resp = requests.post(
            f"{base}/images/generations",
            headers={"Authorization": f"Bearer {openai_key}"},
            json={"model": model, "prompt": prompt, "size": size, "response_format": "b64_json"},
            timeout=90,
        )
        resp.raise_for_status()
        b64 = resp.json()["data"][0]["b64_json"]
        raw = base64.b64decode(b64)
        out.write_bytes(raw)
        return {"ok": True, "provider": "openai", "path": str(out), "sha256": hashlib.sha256(raw).hexdigest()}
    raise MediaError("No image generation API key configured (set OPENAI_API_KEY)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_is = sub.add_parser("icon-search")
    p_is.add_argument("query")
    p_is.add_argument("--limit", type=int, default=6)
    p_is.add_argument("--json", action="store_true")

    p_ie = sub.add_parser("icon-embed")
    p_ie.add_argument("path", type=Path)
    p_ie.add_argument("--size", type=int, default=40)
    p_ie.add_argument("--color", default="#000000")

    p_pv = sub.add_parser("prepare-video")
    p_pv.add_argument("video", type=Path)
    p_pv.add_argument("--out-dir", type=Path, required=True)
    p_pv.add_argument("--transcode", action="store_true")
    p_pv.add_argument("--poster", type=Path)
    p_pv.add_argument("--json", action="store_true")

    p_fi = sub.add_parser("fetch-image")
    p_fi.add_argument("source")
    p_fi.add_argument("--out-dir", type=Path, required=True)
    p_fi.add_argument("--name")
    p_fi.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "icon-search":
        hits = search_icons(args.query, args.limit)
        print(json.dumps(hits, ensure_ascii=False, indent=2) if args.json else "\n".join(h["path"] for h in hits))
    elif args.cmd == "icon-embed":
        print(embed_icon(args.path, args.size, args.color))
    elif args.cmd == "prepare-video":
        res = prepare_video(args.video, args.out_dir, transcode=args.transcode, poster_path=args.poster)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else res["video_path"])
    elif args.cmd == "fetch-image":
        res = fetch_image(args.source, args.out_dir, name=args.name)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else res["path"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
