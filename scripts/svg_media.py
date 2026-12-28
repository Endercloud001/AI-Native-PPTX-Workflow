"""Decode inline images and verify local SVG and raster resources for template audits."""
import base64
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
from io import BytesIO
from pathlib import Path, PureWindowsPath
import re
from urllib.parse import unquote
from lxml import etree

ALLOWED_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".svg"}
ALLOWED_RASTER_FORMATS = {"PNG", "JPEG", "BMP", "GIF"}
DATA_IMG_RE = re.compile(r"^data:(image/[^;,\s]+)(?:;[^,]*)?;base64,(.*)$", re.I | re.S)


def decode_inline_image(payload: str) -> bytes:
    """Ignore whitespace only. Reject malformed data even in preflight checks."""
    return base64.b64decode("".join(payload.split()), validate=True)


def valid_raster_image(candidate):
    from PIL import Image

    try:
        with Image.open(candidate) as img:
            if (img.format or "").upper() not in ALLOWED_RASTER_FORMATS:
                return False
            img.verify()
        return True
    except Exception:
        return False


def read_svg(path, *, raw=None):
    source = str(path) if isinstance(path, Path) else path
    if raw is not None:
        source = BytesIO(raw)
    tree = etree.parse(source, etree.XMLParser(resolve_entities=False, no_network=True))
    root = tree.getroot()
    if tree.docinfo.doctype or etree.QName(root).localname != "svg":
        raise ValueError(f"{path}: expected SVG without a document type")
    return root


def resource(base, ref, boundary):
    """Allow ../assets from template elements, never external files or URLs."""
    if not ref or ":" in ref or PureWindowsPath(ref).anchor:
        raise ValueError(f"Invalid local reference: {ref!r}")
    path = (base / ref).resolve()
    if not path.is_relative_to(boundary) or not path.is_file():
        raise ValueError(f"Missing or outside {boundary}: {ref!r}")
    return path


def image_digest(raw, label, *, is_svg=False):
    if is_svg:
        try:
            read_svg(BytesIO(raw))
        except (ValueError, etree.XMLSyntaxError) as exc:
            raise ValueError(f"Invalid SVG image: {label}") from exc
    elif not valid_raster_image(BytesIO(raw)):
        raise ValueError(f"Invalid raster image: {label}")
    return hashlib.sha256(raw).hexdigest()


def _href(node):
    return node.get("href") or node.get("{http://www.w3.org/1999/xlink}href", "")


def image_data(node, path, root):
    href = _href(node)
    if match := DATA_IMG_RE.fullmatch(href):
        raw = decode_inline_image(match.group(2))
        is_svg = match.group(1).lower() == "image/svg+xml"
    else:
        name = unquote(href.split("#")[0].split("?")[0])
        asset = resource(path.parent, name, root)
        raw = asset.read_bytes()
        is_svg = asset.suffix.lower() == ".svg"
    return image_digest(raw, path.name, is_svg=is_svg), raw


_INLINE = ContextVar("verified_inline_images", default=None)


@contextmanager
def reuse_inline_media():
    """Scope content-addressed image digests to this inspection, including nested calls."""
    token = _INLINE.set({})
    try:
        yield
    finally:
        _INLINE.reset(token)


def original_image_digests(path):
    """Re-read every SVG. Only self-contained originals can reuse decoded image digests."""
    cache = _INLINE.get()
    raw = None
    if cache is not None:
        raw = path.read_bytes()
        key = hashlib.sha256(raw).digest()
        if key in cache:
            return cache[key]
    images = list(read_svg(path, raw=raw).iter("{*}image"))
    hashes = tuple(image_data(node, path, path.parent.parent)[0] for node in images)
    if cache is not None and all(DATA_IMG_RE.fullmatch(_href(node)) for node in images):
        # Replace rather than mutate so a copied execution context remains independent.
        _INLINE.set({**cache, key: hashes})
    return hashes
