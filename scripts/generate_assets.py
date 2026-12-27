#!/usr/bin/env python3
"""Issue 07: pluggable AI image generation slots with zero-blocking fallback.

Reads ``image_slot`` (1.1) or ``image_slots`` (1.2/1.3) from a deck's ``03_spec.json`` and
resolves each one through a pluggable image provider (OpenAI-compatible,
Gemini, or a custom OpenAI-compatible endpoint).  Generated images are cached
under ``<deck>/04_slides/assets/`` with a secret-free ``assets_manifest.json``.
1.2 names include the final PNG digest so repeated requests for the same
prompt can safely produce different pictures.

Secrets are read strictly from environment variables and are never written to
the spec, cache, manifest, logs, stdout, or stderr.

When no provider key is configured, or when a provider call times out, returns
a non-2xx status, or otherwise fails, the command does not fail the pipeline:
it exits ``0`` with a structured ``degraded_to_vector_only`` report, records
the fallback in the manifest, and leaves ``resolved_asset_path`` unset so the
SVG stage can render a pure-vector slide.

CLI usage::

    python scripts/generate_assets.py <deck_dir_or_spec_json> \
        [--slide N --slot-id NAME [--refresh]] \
        [--assets-dir <dir>] [--update-spec [--role coordinator]] \
        [--provider auto|openai|gemini|custom] [--timeout 30] [--json]

Environment variables (never commit real keys)::

    PPT_IMAGE_PROVIDER   auto|openai|gemini|custom
    PPT_IMAGE_API_KEY    generic provider API key
    PPT_IMAGE_BASE_URL   provider base URL override
    PPT_IMAGE_MODEL      provider model override
    OPENAI_API_KEY       OpenAI fallback key (also OPENAI_BASE_URL)
    GEMINI_API_KEY       Gemini fallback key (also GOOGLE_API_KEY)

Library usage::

    from scripts.generate_assets import generate_assets
    report = generate_assets("decks/my-deck", update_spec=True, role="coordinator")
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import re
import sys
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import requests

from scripts import media_slots, validate
from scripts.contract_versions import MULTI, require_current

SCHEMA_VERSION = "1.0"
ASSETS_DIRNAME = "assets"
ASSETS_SUBDIR = Path("04_slides") / ASSETS_DIRNAME
MANIFEST_FILENAME = "assets_manifest.json"
SPEC_FILENAME = "03_spec.json"

ENV_PROVIDER = "PPT_IMAGE_PROVIDER"
ENV_API_KEY = "PPT_IMAGE_API_KEY"
ENV_BASE_URL = "PPT_IMAGE_BASE_URL"
ENV_MODEL = "PPT_IMAGE_MODEL"

PROVIDER_NAMES = ("openai", "gemini", "custom")
DEFAULT_TIMEOUT = 30.0

FALLBACK_MODE_VECTOR_ONLY = "vector_only"
STATUS_OK = "ok"
STATUS_DEGRADED = "degraded_to_vector_only"
STATUS_NO_SLOTS = "no_image_slots"

GENERATED = "generated"
CACHED = "cached"

# Manifest entries intentionally contain ONLY these non-secret metadata fields.
MANIFEST_ENTRY_KEYS = (
    "prompt_hash",
    "aspect_ratio",
    "slide_number",
    "status",
    "provider",
    "relative_path",
    "fallback_reason",
)

OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1"
OPENAI_DEFAULT_MODEL = "gpt-image-1"
GEMINI_DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_DEFAULT_MODEL = "gemini-2.5-flash-image-preview"

OPENAI_SIZE_BY_ASPECT = {
    "16:9": "1536x1024",
    "4:3": "1024x768",
    "1:1": "1024x1024",
    "3:4": "1024x1536",
}

_SECRET_ENV_RE = re.compile(r"(?:API_KEY|SECRET|TOKEN)$", re.IGNORECASE)
_BEARER_RE = re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]+")
_SK_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{6,}\b")


class GenerateAssetsError(Exception):
    """A boundary/I/O error that prevents the asset stage from running."""


class ProviderFailure(Exception):
    """A provider failure that must degrade to vector-only instead of crashing."""

    def __init__(self, reason: str, detail: str = "") -> None:
        self.reason = reason or "provider_error"
        self.detail = detail or ""
        super().__init__(self.detail or self.reason)


# ---------------------------------------------------------------------------
# Secret hygiene helpers
# ---------------------------------------------------------------------------


def collect_secrets(env: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """Collect configured secret environment values for redaction."""
    source = os.environ if env is None else env
    values: set[str] = set()
    for name, value in source.items():
        if not isinstance(value, str):
            continue
        upper = str(name).upper()
        if (
            upper in {
                ENV_API_KEY,
                "PPT_IMAGE_KEY",
                "PPT_OPENAI_API_KEY",
                "PPT_GEMINI_API_KEY",
                "OPENAI_API_KEY",
                "GEMINI_API_KEY",
                "GOOGLE_API_KEY",
                "CUSTOM_IMAGE_API_KEY",
            }
            or upper.startswith("PPT_IMAGE_")
            or _SECRET_ENV_RE.search(upper)
        ):
            stripped = value.strip()
            if len(stripped) >= 4:
                values.add(stripped)
    return tuple(sorted(values, key=len, reverse=True))


def sanitize_text(text: Any, secrets: tuple[str, ...] = ()) -> str:
    """Remove any configured secret values and common token shapes from text."""
    if text is None:
        return ""
    result = str(text)
    for secret in secrets:
        if secret:
            result = result.replace(secret, "[redacted]")
    result = _BEARER_RE.sub("Bearer [redacted]", result)
    result = _SK_RE.sub("[redacted]", result)
    return result


# ---------------------------------------------------------------------------
# Content hashing and cache keys
# ---------------------------------------------------------------------------


def _sha256_json(payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_prompt_hash(prompt: str, aspect_ratio: str) -> str:
    """Deterministic SHA-256 over ``(prompt, aspect_ratio)`` for local caching."""
    return _sha256_json({"aspect_ratio": aspect_ratio, "prompt": prompt})


def compute_cache_key(
    provider: str,
    model: str | None,
    prompt: str,
    aspect_ratio: str,
) -> str:
    """Deterministic SHA-256 over provider, model, prompt, and aspect ratio."""
    return _sha256_json(
        {
            "aspect_ratio": aspect_ratio,
            "model": model or "",
            "prompt": prompt,
            "provider": provider or "",
        }
    )


# ---------------------------------------------------------------------------
# Pluggable provider adapters
# ---------------------------------------------------------------------------


class ImageProvider(ABC):
    """Base adapter for an image generation backend.

    Subclasses only need to implement :meth:`generate`.  Secrets are stored in
    memory for Authorization headers and are deliberately excluded from
    ``repr`` output.
    """

    name = "base"
    default_model = ""
    default_base_url = ""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.api_key = api_key.strip() if isinstance(api_key, str) and api_key.strip() else None
        self.base_url = (
            base_url.strip().rstrip("/")
            if isinstance(base_url, str) and base_url.strip()
            else self.default_base_url.rstrip("/")
        )
        self.model = model.strip() if isinstance(model, str) and model.strip() else self.default_model
        self.timeout = float(timeout)

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(name={self.name!r}, model={self.model!r}, "
            f"configured={self.configured})"
        )

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    @property
    def missing_reason(self) -> str:
        return "missing_api_key"

    @abstractmethod
    def generate(self, prompt: str, aspect_ratio: str) -> bytes:
        """Return raw image bytes for the prompt/aspect ratio."""

    # -- shared HTTP helpers ------------------------------------------------

    def _check_response(self, response: Any) -> None:
        status = getattr(response, "status_code", None)
        if isinstance(status, bool):
            status = None
        if isinstance(status, int):
            if not (200 <= status < 300):
                raise ProviderFailure(
                    "provider_http_error", f"provider returned HTTP {status}"
                )
            return
        ok = getattr(response, "ok", None)
        if isinstance(ok, bool) and not ok:
            raise ProviderFailure("provider_http_error", "provider request failed")
        checker = getattr(response, "raise_for_status", None)
        if callable(checker):
            try:
                checker()
            except requests.HTTPError as exc:
                raise ProviderFailure(
                    "provider_http_error", "provider returned HTTP error"
                ) from exc

    def _post_json(self, url: str, payload: dict[str, Any], headers: dict[str, str]) -> Any:
        try:
            response = requests.post(
                url, headers=headers, json=payload, timeout=self.timeout
            )
        except requests.Timeout as exc:
            raise ProviderFailure("provider_timeout", "request timed out") from exc
        except requests.RequestException as exc:
            raise ProviderFailure("provider_request_error", str(exc)) from exc
        self._check_response(response)
        return response

    def _download(self, url: str) -> bytes:
        try:
            response = requests.get(url, timeout=self.timeout)
        except requests.Timeout as exc:
            raise ProviderFailure("provider_timeout", "image download timed out") from exc
        except requests.RequestException as exc:
            raise ProviderFailure("provider_request_error", str(exc)) from exc
        self._check_response(response)
        content = getattr(response, "content", b"")
        if not isinstance(content, (bytes, bytearray)) or not content:
            raise ProviderFailure("invalid_image_payload", "image download was empty")
        return bytes(content)


class OpenAICompatibleProvider(ImageProvider):
    """OpenAI-compatible ``POST {base_url}/images/generations`` adapter."""

    name = "openai"
    default_model = OPENAI_DEFAULT_MODEL
    default_base_url = OPENAI_DEFAULT_BASE_URL

    def generate(self, prompt: str, aspect_ratio: str) -> bytes:
        if not self.api_key:
            raise ProviderFailure(self.missing_reason, "no API key configured in environment")
        url = f"{self.base_url}/images/generations"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "n": 1,
            "size": OPENAI_SIZE_BY_ASPECT.get(aspect_ratio, "1536x1024"),
        }
        response = self._post_json(url, payload, headers)
        try:
            data = response.json()
        except Exception as exc:
            raise ProviderFailure(
                "invalid_image_payload", "provider response was not valid JSON"
            ) from exc
        if not isinstance(data, dict):
            raise ProviderFailure(
                "invalid_image_payload", "provider response JSON was not an object"
            )
        items = data.get("data")
        if not isinstance(items, list) or not items:
            items = [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            b64 = item.get("b64_json") or item.get("b64")
            if isinstance(b64, str) and b64.strip():
                try:
                    raw = base64.b64decode(b64)
                except Exception as exc:
                    raise ProviderFailure(
                        "invalid_image_payload", "provider returned invalid base64 image"
                    ) from exc
                if raw:
                    return raw
            image_url = item.get("url")
            if isinstance(image_url, str) and image_url.strip():
                return self._download(image_url.strip())
        raise ProviderFailure(
            "invalid_image_payload",
            "provider response contained neither b64_json nor url",
        )


class GeminiProvider(ImageProvider):
    """Gemini ``:generateContent`` image generation adapter."""

    name = "gemini"
    default_model = GEMINI_DEFAULT_MODEL
    default_base_url = GEMINI_DEFAULT_BASE_URL

    def generate(self, prompt: str, aspect_ratio: str) -> bytes:
        if not self.api_key:
            raise ProviderFailure(self.missing_reason, "no API key configured in environment")
        url = f"{self.base_url}/models/{self.model}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
        }
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {
                            "text": (
                                f"Generate a {aspect_ratio} presentation illustration. "
                                f"{prompt}"
                            )
                        }
                    ],
                }
            ],
            "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
        }
        response = self._post_json(url, payload, headers)
        try:
            data = response.json()
        except Exception as exc:
            raise ProviderFailure(
                "invalid_image_payload", "provider response was not valid JSON"
            ) from exc
        if not isinstance(data, dict):
            raise ProviderFailure(
                "invalid_image_payload", "provider response JSON was not an object"
            )
        candidates = data.get("candidates")
        if isinstance(candidates, list):
            for candidate in candidates:
                if not isinstance(candidate, dict):
                    continue
                content = candidate.get("content")
                if not isinstance(content, dict):
                    continue
                parts = content.get("parts")
                if not isinstance(parts, list):
                    continue
                for part in parts:
                    if not isinstance(part, dict):
                        continue
                    inline = part.get("inlineData") or part.get("inline_data")
                    if not isinstance(inline, dict):
                        continue
                    encoded = inline.get("data")
                    if isinstance(encoded, str) and encoded.strip():
                        try:
                            raw = base64.b64decode(encoded)
                        except Exception as exc:
                            raise ProviderFailure(
                                "invalid_image_payload",
                                "provider returned invalid base64 image",
                            ) from exc
                        if raw:
                            return raw
        raise ProviderFailure(
            "invalid_image_payload",
            "provider response contained no inline image data",
        )


class CustomProvider(OpenAICompatibleProvider):
    """Custom OpenAI-compatible endpoint; requires an explicit base URL."""

    name = "custom"
    default_model = "custom-image"
    default_base_url = ""

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.base_url)

    @property
    def missing_reason(self) -> str:
        if not self.api_key:
            return "missing_api_key"
        if not self.base_url:
            return "missing_base_url"
        return "missing_api_key"


def _env_value(env: Mapping[str, str], *names: str) -> str | None:
    for name in names:
        value = env.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def resolve_provider_name(requested: str | None, env: Mapping[str, str]) -> str:
    """Resolve ``auto`` via ``PPT_IMAGE_PROVIDER`` / available keys, else CLI."""
    choice = (requested or "auto").strip().lower()
    if choice != "auto":
        if choice not in PROVIDER_NAMES:
            raise GenerateAssetsError(
                f"Unsupported image provider {choice!r}; expected auto, openai, gemini, or custom"
            )
        return choice
    env_choice = (env.get(ENV_PROVIDER) or "").strip().lower()
    if env_choice in PROVIDER_NAMES:
        return env_choice
    base = _env_value(env, ENV_BASE_URL, "CUSTOM_IMAGE_BASE_URL") or ""
    if _env_value(env, "OPENAI_API_KEY"):
        return "openai"
    if _env_value(env, "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        return "gemini"
    if _env_value(env, ENV_API_KEY):
        if "generativelanguage" in base.lower() or "gemini" in base.lower():
            return "gemini"
        return "openai"
    if "generativelanguage" in base.lower() or "gemini" in base.lower():
        return "gemini"
    return "none"


def build_provider(
    name: str,
    env: Mapping[str, str],
    *,
    timeout: float = DEFAULT_TIMEOUT,
) -> ImageProvider | None:
    """Build the selected provider adapter from environment configuration."""
    if name == "openai":
        return OpenAICompatibleProvider(
            api_key=_env_value(env, ENV_API_KEY, "OPENAI_API_KEY"),
            base_url=_env_value(env, ENV_BASE_URL, "OPENAI_BASE_URL"),
            model=_env_value(env, ENV_MODEL, "OPENAI_IMAGE_MODEL"),
            timeout=timeout,
        )
    if name == "gemini":
        return GeminiProvider(
            api_key=_env_value(env, ENV_API_KEY, "GEMINI_API_KEY", "GOOGLE_API_KEY"),
            base_url=_env_value(env, ENV_BASE_URL, "GEMINI_BASE_URL"),
            model=_env_value(env, ENV_MODEL, "GEMINI_IMAGE_MODEL"),
            timeout=timeout,
        )
    if name == "custom":
        return CustomProvider(
            api_key=_env_value(env, ENV_API_KEY, "CUSTOM_IMAGE_API_KEY"),
            base_url=_env_value(env, ENV_BASE_URL, "CUSTOM_IMAGE_BASE_URL"),
            model=_env_value(env, ENV_MODEL, "CUSTOM_IMAGE_MODEL"),
            timeout=timeout,
        )
    if name == "none":
        return None
    raise GenerateAssetsError(f"Unsupported image provider {name!r}")


# ---------------------------------------------------------------------------
# Filesystem helpers
# ---------------------------------------------------------------------------


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _ensure_png(data: Any) -> bytes:
    """Validate provider bytes and normalize them to a PNG payload."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ProviderFailure("invalid_image_payload", "provider returned empty image data")
    payload = bytes(data)
    try:
        from PIL import Image

        with Image.open(io.BytesIO(payload)) as image:
            if image.format == "PNG":
                image.load()
                return payload
            if image.mode in ("RGBA", "LA") or (
                image.mode == "P" and "transparency" in image.info
            ):
                converted = image.convert("RGBA")
            else:
                converted = image.convert("RGB")
            buffer = io.BytesIO()
            converted.save(buffer, format="PNG")
            return buffer.getvalue()
    except Exception as exc:
        raise ProviderFailure(
            "invalid_image_payload", "provider returned a non-image payload"
        ) from exc


def resolve_spec_path(target: str | Path) -> tuple[Path, Path]:
    """Return ``(spec_path, workspace_root)`` for a deck dir or spec JSON path."""
    candidate = Path(target).expanduser().resolve()
    if candidate.is_dir():
        spec_path = candidate / SPEC_FILENAME
        workspace_root = candidate
    elif candidate.is_file() or candidate.suffix.lower() == ".json":
        spec_path = candidate
        workspace_root = candidate.parent
    else:
        raise GenerateAssetsError(
            f"Deck directory or spec JSON not found: {candidate}"
        )
    if not spec_path.is_file():
        raise GenerateAssetsError(f"Deck spec not found: {spec_path}")
    return spec_path, workspace_root


def _read_spec(spec_path: Path) -> dict[str, Any]:
    try:
        data = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise GenerateAssetsError(f"Cannot read deck spec {spec_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise GenerateAssetsError(f"Deck spec must be a JSON object: {spec_path}")
    return data


def _relative_path(asset_path: Path, workspace_root: Path) -> str:
    try:
        relative = asset_path.resolve().relative_to(workspace_root.resolve())
    except ValueError:
        try:
            relative = Path(
                os.path.relpath(asset_path.resolve(), workspace_root.resolve())
            )
        except ValueError:
            relative = asset_path.resolve()
    return relative.as_posix()


def _write_spec_atomic(spec_path: Path, spec: dict[str, Any]) -> None:
    serialized = json.dumps(spec, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{spec_path.name}.", suffix=".tmp", dir=str(spec_path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(serialized)
            stream.flush()
            os.fsync(stream.fileno())
        tmp_path = Path(tmp_name)
        issues = validate.validate_spec(tmp_path)
        if issues:
            details = "; ".join(
                f"{issue.path} [{issue.code}] {issue.message}" for issue in issues
            )
            raise GenerateAssetsError(
                f"Updated deck spec failed validation: {details}"
            )
        os.replace(tmp_path, spec_path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# Manifest handling
# ---------------------------------------------------------------------------


def _manifest_entry(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Return a manifest record containing only allowed non-secret fields."""
    entry: dict[str, Any] = {}
    for key in MANIFEST_ENTRY_KEYS:
        value = raw.get(key)
        if key == "slide_number":
            entry[key] = value if isinstance(value, int) else None
        elif key in ("relative_path", "fallback_reason", "provider"):
            entry[key] = value if isinstance(value, str) and value else None
        else:
            entry[key] = value if isinstance(value, str) and value else None
    return entry


def load_manifest(manifest_path: Path) -> list[dict[str, Any]]:
    if not manifest_path.is_file():
        return []
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    if isinstance(data, dict):
        assets = data.get("assets")
    elif isinstance(data, list):
        assets = data
    else:
        assets = None
    if not isinstance(assets, list):
        return []
    return [
        _manifest_entry(item) for item in assets if isinstance(item, dict)
    ]


def write_manifest(
    manifest_path: Path,
    entries: list[dict[str, Any]],
    *,
    secrets: tuple[str, ...] = (),
) -> None:
    cleaned = []
    for entry in sorted(
        entries,
        key=lambda item: (
            item.get("slide_number") if isinstance(item.get("slide_number"), int) else 0,
            str(item.get("prompt_hash") or ""),
            str(item.get("aspect_ratio") or ""),
        ),
    ):
        record = _manifest_entry(entry)
        for key, value in record.items():
            if isinstance(value, str):
                record[key] = sanitize_text(value, secrets)
        cleaned.append(record)
    payload = {"schema_version": SCHEMA_VERSION, "assets": cleaned}
    data = (
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    _atomic_write_bytes(manifest_path, data)


def _resolve_manifest_file(
    entry: Mapping[str, Any], workspace_root: Path
) -> Path | None:
    raw = entry.get("relative_path")
    if not isinstance(raw, str) or not raw.strip():
        return None
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = workspace_root / candidate
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    return resolved if resolved.is_file() else None


def verify_cached_generation(
    entry: Mapping[str, Any], path: Path, root: Path, prompt: str, aspect_ratio: str
) -> None:
    """Reject unverifiable 1.2 provenance before a cache hit or native build."""
    prefix = f"assets_manifest.json slide {entry['slide_number']} slot {entry['slot_id']}"
    if entry.get("status") not in (GENERATED, CACHED):
        raise ValueError(f"{prefix}: invalid generation status")
    for field in ("provider", "model"):
        if not isinstance(entry.get(field), str) or not entry[field].strip():
            raise ValueError(f"{prefix}: missing {field}")
    if entry.get("aspect_ratio") != aspect_ratio or entry.get("prompt_hash") != compute_prompt_hash(
        prompt, aspect_ratio
    ):
        raise ValueError(f"{prefix}: prompt or aspect_ratio mismatch")
    expected = compute_cache_key(entry["provider"], entry["model"], prompt, aspect_ratio)
    if entry.get("cache_key") != expected:
        raise ValueError(f"{prefix}: cache_key mismatch")
    if not re.fullmatch(r"[a-f0-9]{64}", str(entry.get("raw_sha256", ""))):
        raise ValueError(f"{prefix}: invalid raw_sha256")
    root = root.resolve()
    path = path.resolve()
    if (not path.is_relative_to(root / ASSETS_SUBDIR) or path.suffix.lower() != ".png"
            or entry.get("relative_path") != path.relative_to(root).as_posix() or not path.is_file()):
        raise ValueError(f"{prefix}: missing or unsafe relative_path")
    if hashlib.sha256(path.read_bytes()).hexdigest() != entry.get("final_sha256"):
        raise ValueError(f"{prefix}: final_sha256 mismatch")


# ---------------------------------------------------------------------------
# Core generation flow
# ---------------------------------------------------------------------------


def _extract_slots(spec: dict[str, Any]) -> list[tuple[int, int, dict[str, Any]]]:
    slides = spec.get("slides")
    if not isinstance(slides, list):
        raise GenerateAssetsError("Deck spec has no slides array")
    slots: list[tuple[int, int, dict[str, Any]]] = []
    for index, slide in enumerate(slides):
        if not isinstance(slide, dict):
            continue
        number = slide.get("slide_number")
        if not isinstance(number, int) or isinstance(number, bool):
            number = index + 1
        blocks = slide.get("blocks")
        if isinstance(blocks, list):
            for block_idx, block in enumerate(blocks):
                if isinstance(block, dict) and block.get("kind") == "image_slot":
                    raise GenerateAssetsError(
                        f"Unsupported blocks[{block_idx}].kind == 'image_slot' on slide {number} "
                        f"($.slides[{index}].blocks[{block_idx}].kind): declare image slots "
                        f"exclusively on slide-level $.slides[{index}].image_slot"
                    )
        if "image_slot" not in slide or slide["image_slot"] is None:
            continue
        slot = slide["image_slot"]
        if not isinstance(slot, dict):
            raise GenerateAssetsError(
                f"Invalid image_slot on slide {number} ($.slides[{index}].image_slot): "
                "expected a JSON object"
            )
        slots.append((index, number, slot))
    return slots


def _degraded_result(
    *,
    prompt_hash: str,
    aspect_ratio: str,
    slide_number: int,
    provider_name: str,
    reason: str,
    detail: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    entry = {
        "prompt_hash": prompt_hash,
        "aspect_ratio": aspect_ratio,
        "slide_number": slide_number,
        "status": STATUS_DEGRADED,
        "provider": provider_name,
        "relative_path": None,
        "fallback_reason": reason,
    }
    result = dict(entry)
    result.update(
        {
            "fallback_mode": FALLBACK_MODE_VECTOR_ONLY,
            "reason": reason,
            "detail": detail or None,
            "cache_hit": False,
            "resolved_asset_path": None,
        }
    )
    return entry, result


def generate_assets(
    target: str | Path,
    *,
    slide: int | None = None,
    slot_id: str | None = None,
    refresh: bool = False,
    assets_dir: str | Path | None = None,
    update_spec: bool = False,
    role: str | None = None,
    provider: str = "auto",
    timeout: float = DEFAULT_TIMEOUT,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Resolve all AI slots or one named 1.2 slot, with vector fallback.

    Returns a structured, secret-free report.  Provider/network failures never
    raise; they are recorded as ``degraded_to_vector_only``.
    """
    environment = os.environ if env is None else env
    secrets = collect_secrets(environment)
    spec_path, workspace_root = resolve_spec_path(target)
    spec = _read_spec(spec_path)
    per_slot = spec.get("schema_version") in MULTI
    if per_slot and spec_path != workspace_root / SPEC_FILENAME:
        raise GenerateAssetsError("Multi-slot generation requires the project's 03_spec.json")
    if slide is not None or slot_id is not None or refresh:
        if not per_slot:
            raise GenerateAssetsError("--slide, --slot-id and --refresh require a 1.2 or 1.3 project")
        if type(slide) is not int or slide < 1 or not slot_id:
            raise GenerateAssetsError("Targeted generation and --refresh require --slide N --slot-id NAME")
    if per_slot and update_spec and role != "coordinator":
        raise GenerateAssetsError("Multi-slot --update-spec requires --role coordinator")
    try:
        require_current(workspace_root, spec=spec_path)
    except (OSError, ValueError) as exc:
        raise GenerateAssetsError(str(exc)) from exc
    slides_dir = workspace_root / "04_slides"
    if assets_dir is None:
        assets_root = slides_dir / ASSETS_DIRNAME
    else:
        assets_root = Path(assets_dir).expanduser().resolve()

    if per_slot:
        if not assets_root.resolve().is_relative_to(workspace_root / ASSETS_SUBDIR):
            raise GenerateAssetsError("Multi-slot --assets-dir must be inside the project's 04_slides/assets")
        issues = validate.validate_spec(spec_path, check_media=False)
        if issues:
            raise GenerateAssetsError("; ".join(f"{i.path} [{i.code}] {i.message}" for i in issues))
        slots = [(index, page["slide_number"], slot)
                 for index, page in enumerate(spec["slides"]) for slot in media_slots.slots_for(page)]
        if slide is not None:
            slots = [item for item in slots if item[1] == slide and item[2]["slot_id"] == slot_id]
            if not slots:
                raise GenerateAssetsError(f"slide {slide} slot {slot_id}: unknown image slot")
            if slots[0][2].get("acquisition_mode", "ai_generate") != "ai_generate":
                raise GenerateAssetsError(f"slide {slide} slot {slot_id}: expected ai_generate")
    else:
        slots = _extract_slots(spec)
    ai_slots: list[tuple[int, int, dict[str, Any]]] = []
    skipped_slots: list[dict[str, Any]] = []
    for index, slide_number, slot in slots:
        mode = slot.get("acquisition_mode")
        if mode is None or mode == "ai_generate":
            ai_slots.append((index, slide_number, slot))
        else:
            skipped_slots.append(
                {
                    "slide_number": slide_number,
                    **({"slot_id": slot["slot_id"]} if per_slot else {}),
                    "acquisition_mode": str(mode),
                    "reason": "non_ai_acquisition_mode",
                }
            )
    slots = ai_slots
    try:
        timeout_value = float(timeout)
    except (TypeError, ValueError):
        timeout_value = DEFAULT_TIMEOUT
    if timeout_value <= 0:
        timeout_value = DEFAULT_TIMEOUT

    provider_name = resolve_provider_name(provider, environment)
    provider_obj = build_provider(provider_name, environment, timeout=timeout_value)
    provider_label = provider_obj.name if provider_obj is not None else "none"
    model = provider_obj.model if provider_obj is not None else None
    manifest_path = (workspace_root / ASSETS_SUBDIR if per_slot else assets_root) / MANIFEST_FILENAME

    report: dict[str, Any] = {
        "ok": True,
        "status": STATUS_NO_SLOTS,
        "fallback_mode": None,
        "reason": None,
        "provider": provider_label,
        "model": model,
        "spec_path": str(spec_path),
        "workspace_root": str(workspace_root),
        "assets_dir": str(assets_root),
        "manifest_path": str(manifest_path),
        "update_spec": bool(update_spec),
        "spec_updated": False,
        "generated": 0,
        "cached": 0,
        "degraded": 0,
        "skipped_count": len(skipped_slots),
        "skipped": skipped_slots,
        "assets": [],
    }
    if per_slot:
        report["schema_version"] = spec["schema_version"]

    if not slots:
        return report

    if per_slot:
        try:
            media_slots.check_resolved_inputs(workspace_root, spec)
            existing_entries = media_slots.records(workspace_root, "assets")
        except ValueError as exc:
            raise GenerateAssetsError(str(exc)) from exc
    else:
        existing_entries = load_manifest(manifest_path)
    cache_by_prompt: dict[tuple[str, str], tuple[dict[str, Any], Path]] = {}
    cache_by_slot: dict[tuple[int, str, str, str], tuple[dict[str, Any], Path]] = {}
    for entry in existing_entries:
        if entry.get("status") not in (GENERATED, CACHED):
            continue
        if per_slot and provider_obj and provider_obj.configured and (
            entry.get("provider") != provider_label or entry.get("model") != model
        ):
            continue
        prompt_key = entry.get("prompt_hash")
        aspect_key = entry.get("aspect_ratio")
        if not isinstance(prompt_key, str) or not isinstance(aspect_key, str):
            continue
        if per_slot:
            relative = entry.get("relative_path")
            cached_file = workspace_root / (relative if isinstance(relative, str) else "")
            identity = (entry["slide_number"], entry["slot_id"], prompt_key, aspect_key)
            cache_by_slot[identity] = (entry, cached_file)
        else:
            cached_file = _resolve_manifest_file(entry, workspace_root)
        if not per_slot and cached_file is not None:
            cache_by_prompt.setdefault((prompt_key, aspect_key), (entry, cached_file))

    results: list[dict[str, Any]] = []
    current_entries: list[dict[str, Any]] = []
    result_by_index: dict[int, dict[str, Any]] = {}
    processed_numbers: set[int] = set()

    for index, slide_number, slot in slots:
        prompt = slot.get("prompt")
        prompt = prompt if isinstance(prompt, str) else ("" if prompt is None else str(prompt))
        aspect_ratio = slot.get("aspect_ratio")
        if not isinstance(aspect_ratio, str) or not aspect_ratio.strip():
            aspect_ratio = "16:9"
        aspect_ratio = aspect_ratio.strip()
        prompt_hash = compute_prompt_hash(prompt, aspect_ratio)
        cache_key = compute_cache_key(provider_label, model, prompt, aspect_ratio)

        entry: dict[str, Any] | None = None
        result: dict[str, Any] | None = None
        path: Path | None = None
        # A 1.2 cache hit needs the provider's original byte digest as well as the PNG.
        # A matching prompt on a different slot does not identify this picture.
        if refresh:
            cached = None
        elif per_slot:
            cached = cache_by_slot.get((slide_number, slot["slot_id"], prompt_hash, aspect_ratio))
        else:
            cached = cache_by_prompt.get((prompt_hash, aspect_ratio))
        if cached is not None:
            original, path = cached
            if per_slot:
                try:
                    verify_cached_generation(original, path, workspace_root, prompt, aspect_ratio)
                except ValueError as exc:
                    raise GenerateAssetsError(str(exc)) from exc
                if slot.get("resolved_asset_path") == original["relative_path"]:
                    for field in ("cache_key", "raw_sha256", "final_sha256"):
                        if slot.get(field) != original[field]:
                            raise GenerateAssetsError(
                                f"slide {slide_number} slot {slot['slot_id']}: "
                                f"{field} differs from assets_manifest.json"
                            )
        elif not per_slot:
            direct_path = assets_root / f"img_{cache_key[:12]}.png"
            if direct_path.is_file():
                path = direct_path

        if path is not None:
            status = CACHED
            relative = _relative_path(path, workspace_root)
            entry = {
                "prompt_hash": prompt_hash,
                "aspect_ratio": aspect_ratio,
                "slide_number": slide_number,
                "status": status,
                "provider": provider_label,
                "relative_path": relative,
                "fallback_reason": None,
            }
            result = dict(entry)
            result.update(
                {
                    "fallback_mode": None,
                    "reason": None,
                    "detail": None,
                    "cache_hit": True,
                    "resolved_asset_path": relative,
                }
            )
        else:
            failure_reason: str | None = None
            failure_detail: str = ""
            if provider_obj is None or not provider_obj.configured:
                failure_reason = (
                    provider_obj.missing_reason if provider_obj is not None else "missing_api_key"
                )
                failure_detail = "no image provider API key configured in environment"
            else:
                try:
                    raw = provider_obj.generate(prompt, aspect_ratio)
                    png_bytes = _ensure_png(raw)
                    if per_slot:
                        final_digest = hashlib.sha256(png_bytes).hexdigest()
                        output_path = assets_root / f"img_{cache_key[:12]}_{final_digest}.png"
                    else:
                        output_path = assets_root / f"img_{cache_key[:12]}.png"
                    if not per_slot or not output_path.exists() or output_path.read_bytes() != png_bytes:
                        _atomic_write_bytes(output_path, png_bytes)
                    relative = _relative_path(output_path, workspace_root)
                    entry = {
                        "prompt_hash": prompt_hash,
                        "aspect_ratio": aspect_ratio,
                        "slide_number": slide_number,
                        "status": GENERATED,
                        "provider": provider_label,
                        "relative_path": relative,
                        "fallback_reason": None,
                    }
                    result = dict(entry)
                    result.update(
                        {
                            "fallback_mode": None,
                            "reason": None,
                            "detail": None,
                            "cache_hit": False,
                            "resolved_asset_path": relative,
                        }
                    )
                    if not per_slot:
                        cache_by_prompt[(prompt_hash, aspect_ratio)] = (entry, output_path)
                except ProviderFailure as exc:
                    failure_reason = exc.reason or "provider_error"
                    failure_detail = sanitize_text(exc.detail, secrets)
                except requests.Timeout:
                    failure_reason = "provider_timeout"
                    failure_detail = "request timed out"
                except requests.RequestException as exc:
                    failure_reason = "provider_request_error"
                    failure_detail = sanitize_text(str(exc), secrets)
                except Exception as exc:  # never block the pipeline
                    failure_reason = "provider_error"
                    failure_detail = sanitize_text(
                        f"{type(exc).__name__}: {exc}", secrets
                    )

            if entry is None or result is None:
                entry, result = _degraded_result(
                    prompt_hash=prompt_hash,
                    aspect_ratio=aspect_ratio,
                    slide_number=slide_number,
                    provider_name=provider_label,
                    reason=failure_reason or "provider_error",
                    detail=failure_detail,
                )

        if per_slot:
            entry.update(slot_id=slot["slot_id"], model=model, cache_key=cache_key)
            if entry["status"] == GENERATED:
                entry.update(raw_sha256=hashlib.sha256(raw).hexdigest(), final_sha256=final_digest)
            elif cached is not None:
                for field in ("provider", "model", "cache_key", "raw_sha256", "final_sha256"):
                    entry[field] = original[field]
            result.update(entry)
        current_entries.append(entry)
        results.append(result)
        result_by_index[index] = result
        processed_numbers.add(slide_number)

    if per_slot:
        try:
            report["spec_updated"] = media_slots.publish_records(
                workspace_root, spec, "assets", current_entries,
                update_spec=update_spec, write_spec=_write_spec_atomic, report=report,
            )
        except ValueError as exc:
            raise GenerateAssetsError(str(exc)) from exc
    else:
        merged_entries = [
            entry for entry in existing_entries
            if entry.get("slide_number") not in processed_numbers
        ] + current_entries
        write_manifest(manifest_path, merged_entries, secrets=secrets)

    if update_spec and not per_slot:
        changed = False
        for index, slide in enumerate(spec.get("slides", [])):
            if not isinstance(slide, dict):
                continue
            slot = slide.get("image_slot")
            if not isinstance(slot, dict):
                continue
            if index not in result_by_index:
                continue
            result = result_by_index.get(index)
            new_path = (
                result.get("relative_path")
                if result is not None
                and result.get("status") in (GENERATED, CACHED)
                else None
            )
            if new_path:
                if slot.get("resolved_asset_path") != new_path:
                    slot["resolved_asset_path"] = new_path
                    changed = True
            elif "resolved_asset_path" in slot:
                slot.pop("resolved_asset_path", None)
                changed = True
        if changed:
            _write_spec_atomic(spec_path, spec)
            report["spec_updated"] = True

    generated_count = sum(1 for item in results if item["status"] == GENERATED)
    cached_count = sum(1 for item in results if item["status"] == CACHED)
    degraded_results = [
        item for item in results if item["status"] == STATUS_DEGRADED
    ]
    report["assets"] = results
    report["generated"] = generated_count
    report["cached"] = cached_count
    report["degraded"] = len(degraded_results)
    if degraded_results:
        report["status"] = STATUS_DEGRADED
        report["fallback_mode"] = FALLBACK_MODE_VECTOR_ONLY
        report["reason"] = degraded_results[0].get("reason") or "provider_error"
    else:
        report["status"] = STATUS_OK
        report["fallback_mode"] = None
        report["reason"] = None
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="generate_assets.py",
        description=(
            "Resolve optional image_slot or image_slots entries from 03_spec.json via a "
            "pluggable AI image provider, caching by content hash and "
            "degrading gracefully to pure-vector slides on any failure."
        ),
        allow_abbrev=False,
    )
    parser.add_argument(
        "target",
        type=Path,
        help="Deck directory containing 03_spec.json or a direct path to the spec JSON",
    )
    parser.add_argument(
        "--slide", type=int, help="Original 1.2/1.3 slide number (requires --slot-id)",
    )
    parser.add_argument(
        "--slot-id", help="Generate only this 1.2/1.3 image slot (requires --slide)",
    )
    parser.add_argument(
        "--refresh", action="store_true", help="Bypass the selected slot's cached generation",
    )
    parser.add_argument(
        "--assets-dir",
        type=Path,
        default=None,
        help="Asset cache directory (default: <deck>/04_slides/assets)",
    )
    parser.add_argument(
        "--update-spec",
        action="store_true",
        help="Atomically write resolved_asset_path back into 03_spec.json",
    )
    parser.add_argument(
        "--role",
        help="Use --role coordinator to authorize --update-spec on 1.2/1.3 projects",
    )
    parser.add_argument(
        "--provider",
        choices=("auto", "openai", "gemini", "custom"),
        default="auto",
        help="Image provider backend (auto reads PPT_IMAGE_PROVIDER / available keys)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help="Per-request HTTP timeout in seconds (default: 30)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print the structured machine-readable report",
    )
    return parser


def _format_human_report(report: Mapping[str, Any]) -> str:
    lines = [
        f"Assets status: {report.get('status')}",
        f"Fallback mode: {report.get('fallback_mode') or 'none'}",
        f"Reason: {report.get('reason') or 'none'}",
        f"Provider: {report.get('provider')}"
        + (f" ({report.get('model')})" if report.get("model") else ""),
        f"Slots: {len(report.get('assets') or [])} "
        f"(generated={report.get('generated', 0)}, "
        f"cached={report.get('cached', 0)}, degraded={report.get('degraded', 0)}, "
        f"skipped={report.get('skipped_count', 0)})",
        f"Assets dir: {report.get('assets_dir')}",
    ]
    if report.get("proposal_path"):
        lines.append(f"Staged proposal: {report['proposal_path']}")
    elif report.get("manifest_path"):
        lines.append(f"Manifest: {report.get('manifest_path')}")
    if report.get("spec_updated"):
        lines.append(f"Spec updated: {report.get('spec_path')}")
    for asset in report.get("assets") or []:
        reason = asset.get("reason")
        extra = f" reason={reason}" if reason else ""
        path = asset.get("relative_path") or "(unset)"
        slot = f" slot {asset['slot_id']}" if "slot_id" in asset else ""
        lines.append(
            f"  slide {asset.get('slide_number')}{slot}: {asset.get('status')} "
            f"[{asset.get('aspect_ratio')}] {path}{extra}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    env = os.environ
    secrets = collect_secrets(env)
    try:
        report = generate_assets(
            args.target,
            slide=args.slide,
            slot_id=args.slot_id,
            refresh=args.refresh,
            assets_dir=args.assets_dir,
            update_spec=bool(args.update_spec),
            role=args.role,
            provider=args.provider,
            timeout=args.timeout,
            env=env,
        )
    except GenerateAssetsError as exc:
        message = sanitize_text(str(exc), secrets)
        if args.json:
            print(
                sanitize_text(
                    json.dumps(
                        {"ok": False, "status": "error", "error": message, "errors": [message]},
                        ensure_ascii=False,
                        indent=2,
                    ),
                    secrets,
                )
            )
        print(f"ERROR: {message}", file=sys.stderr)
        return 2
    except OSError as exc:
        message = sanitize_text(str(exc), secrets)
        if args.json:
            print(
                sanitize_text(
                    json.dumps(
                        {"ok": False, "status": "error", "error": message, "errors": [message]},
                        ensure_ascii=False,
                        indent=2,
                    ),
                    secrets,
                )
            )
        print(f"ERROR: {message}", file=sys.stderr)
        return 2

    if report.get("schema_version") in MULTI:
        # Provider and model are provenance. Continue redacting credentials and base URLs.
        secrets = collect_secrets({k: v for k, v in env.items() if k not in (ENV_PROVIDER, ENV_MODEL)})
    if args.json:
        print(
            sanitize_text(
                json.dumps(report, ensure_ascii=False, indent=2), secrets
            )
        )
    else:
        print(sanitize_text(_format_human_report(report), secrets))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
