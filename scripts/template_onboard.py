"""Import PowerPoint templates into the workflow's portable 1280x720 SVG library."""
from __future__ import annotations

import argparse
import base64
from collections import Counter, deque
from copy import deepcopy
import hashlib
import json
from math import isfinite
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from tempfile import TemporaryDirectory
from typing import Sequence
from urllib.parse import unquote
from zipfile import BadZipFile, ZipFile

from lxml import etree as ET

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.ppt_master_runtime import REPO_ROOT, ensure_ppt_master_on_path
from scripts.validate import ALLOWED_IMAGE_SUFFIXES, check_template_refs, collect_small_font_warnings, validate_svg

ensure_ppt_master_on_path()
from pptx_to_svg.color_resolver import ColorPalette
from pptx_to_svg.ooxml_loader import OoxmlPackage, SlideRef
from pptx_to_svg.slide_to_svg import assemble_slide
from template_import.manifest import parse_theme

SVG = "{http://www.w3.org/2000/svg}"
CANVAS = dict(width_px=1280, height_px=720, aspect_ratio="16:9")
HEX = re.compile(r"#[0-9a-fA-F]{6}")
GEOMETRY = {"rect", "path", "circle", "ellipse", "line", "polyline", "polygon", "image", "use"}

_URL_REF_RE = re.compile(r"""url\(\s*(['"]?)#([^)'"\s]+)\1\s*\)""")
_DATA_IMG_RE = re.compile(r"^data:(image/[^;,\s]+)(?:;[^,]*)?;base64,(.*)$", re.I | re.S)
_SKIP_TEMPLATE_DIRS = {"_inbox", "_index", "icons"}

_MIME_TO_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
    "image/bmp": ".bmp",
    "image/tiff": ".tiff",
}

_EXT_TO_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".bmp": "image/bmp",
    ".tiff": "image/tiff",
}


def _svg_parser(*, huge_tree: bool = False) -> ET.XMLParser:
    return ET.XMLParser(huge_tree=huge_tree, resolve_entities=False, no_network=True)


def _tag(node) -> str:
    return ET.QName(node).localname


def _clean(svg: str):
    """Retain the visible preview, dropping native round-trip payloads and effects."""
    root = ET.fromstring(svg.encode("utf-8"), _svg_parser(huge_tree=True))
    for node in list(root.iterdescendants(ET.Element)):
        tag = _tag(node).lower()
        if (tag in {"script", "foreignobject", "mask", "filter", "style", "metadata", "link",
                    "fegaussianblur", "fedropshadow"} or node.get("visibility") == "hidden"):
            node.getparent().remove(node)
            continue
        frame = node.get("data-pptx-frame")
        if frame and node.getparent() is root and node.get("data-pptx-prst") == "rect":
            bounds = list(map(float, frame.split()))
            page = [0, 0, float(root.get("width")), float(root.get("height"))]
            if len(bounds) == 4 and all(abs(a - b) < 1 for a, b in zip(bounds, page)):
                node.set("class", "page-background")
        for key, value in list(node.attrib.items()):
            attr = ET.QName(key).localname.lower()
            if (attr.startswith(("data-", "on")) or attr in {"filter", "mask", "backdrop-filter"}
                    or "javascript:" in re.sub(r"\s+", "", value.lower())
                    or (tag in {"text", "tspan", "textpath"} and value.startswith("url("))
                    or (attr == "style" and re.search(r"filter\s*:|url\(", value, re.I))):
                del node.attrib[key]
    return root


def _store_asset(
    out: Path,
    data: bytes,
    suffix: str,
    digest: str,
    hash_to_relpath: dict[str, str],
    *,
    prefix: str = "assets/",
) -> str:
    if digest in hash_to_relpath:
        return hash_to_relpath[digest]
    ext = suffix.lower()
    if not ext.startswith("."):
        ext = "." + ext
    relpath = f"{prefix}img_{digest[:12]}{ext}"
    dest = out / relpath
    if dest.exists() and dest.read_bytes() != data:
        relpath = f"{prefix}img_{digest[:16]}{ext}"
        dest = out / relpath
    if not dest.exists():
        dest.write_bytes(data)
    hash_to_relpath[digest] = relpath
    return relpath


def _suffix_from_mime(mime: str) -> str:
    lower = mime.lower().strip()
    if lower in _MIME_TO_EXT:
        return _MIME_TO_EXT[lower]
    if lower.startswith("image/"):
        sub = lower.split("/", 1)[1].split("+", 1)[0]
        if re.fullmatch(r"[a-z0-9]{1,10}", sub):
            return f".{sub}"
    return ".png"


def _store_inline_image(
    match: re.Match[str], out: Path, hash_to_relpath: dict[str, str], *, prefix: str = "assets/",
) -> str:
    mime, payload = match.groups()
    raw = base64.b64decode(re.sub(r"\s+", "", payload), validate=True)
    if not raw:
        raise ValueError("Empty inline image")
    digest = hashlib.sha256(raw).hexdigest()
    return _store_asset(out, raw, _suffix_from_mime(mime), digest, hash_to_relpath, prefix=prefix)


def _externalize_images(root, out: Path, hash_to_relpath: dict[str, str]) -> None:
    """Decode inline data:image/*;base64 payloads to deduplicated assets/ files."""
    for node in root.iter(ET.Element):
        for key, value in list(node.attrib.items()):
            if ET.QName(key).localname != "href":
                continue
            match = _DATA_IMG_RE.match(value.strip())
            if not match:
                continue
            relpath = _store_inline_image(match, out, hash_to_relpath)
            node.set(key, f"../{relpath}")


def _write(path, source, nodes):
    # Fit the original page without stretching logos on 4:3 or portrait sources.
    w, h = float(source.get("width")), float(source.get("height"))
    scale = min(1280 / w, 720 / h)
    x, y = (1280 - w * scale) / 2, (720 - h * scale) / 2
    root = ET.Element(SVG + "svg", nsmap=source.nsmap, width="1280", height="720",
                      viewBox="0 0 1280 720")
    for defs in source.findall(SVG + "defs"):
        root.append(deepcopy(defs))
    group = ET.SubElement(root, SVG + "g", transform=f"translate({x:.8g} {y:.8g}) scale({scale:.10g})")
    group.extend(deepcopy(nodes))
    ET.ElementTree(root).write(str(path), encoding="utf-8", pretty_print=True)


def _extract_local_refs(subtree) -> tuple[list[str], list[str]]:
    refs: list[str] = []
    unparseable: list[str] = []
    for node in subtree.iter(ET.Element):
        if _tag(node).lower() == "style":
            unparseable.append("unsupported <style> block during defs pruning")
            continue
        for key, value in node.attrib.items():
            if ET.QName(key).localname == "href":
                stripped = value.strip()
                if stripped == "#":
                    unparseable.append("empty local href='#'")
                elif stripped.startswith("#"):
                    refs.append(stripped[1:])
            if "url(" in value:
                for match in _URL_REF_RE.finditer(value):
                    refs.append(match.group(2))
                remainder = _URL_REF_RE.sub("", value)
                if re.search(r"url\s*\(", remainder, re.I):
                    unparseable.append(f"unparseable url() reference in {key}: {value!r}")
    return refs, unparseable


def _prune_and_normalize_element_svg(source, shape) -> tuple[bytes, list[str]]:
    """Build a 1280x720 element SVG with reachable-only <defs> and deterministic IDs.

    Falls back conservatively to preserving original <defs> with a warning if
    dangling references or unparseable structures are encountered.
    """
    w, h = float(source.get("width")), float(source.get("height"))
    scale = min(1280 / w, 720 / h)
    x, y = (1280 - w * scale) / 2, (720 - h * scale) / 2
    root = ET.Element(
        SVG + "svg",
        nsmap=source.nsmap,
        width="1280",
        height="720",
        viewBox="0 0 1280 720",
    )
    group = ET.Element(
        SVG + "g",
        transform=f"translate({x:.8g} {y:.8g}) scale({scale:.10g})",
    )
    group.append(deepcopy(shape))

    orig_defs_list = [deepcopy(defs) for defs in source.findall(SVG + "defs")]
    all_defs_items = [child for defs in orig_defs_list for child in defs.iterchildren(ET.Element)]

    unparseable: list[str] = []
    group_ids: set[str] = set()
    for node in group.iter(ET.Element):
        node_id = node.get("id")
        if node_id:
            if node_id in group_ids:
                unparseable.append(f"duplicate id {node_id!r} in rendered element")
            group_ids.add(node_id)

    defs_id_to_idx: dict[str, int] = {}
    for idx, item in enumerate(all_defs_items):
        for node in item.iter(ET.Element):
            node_id = node.get("id")
            if node_id:
                if node_id in defs_id_to_idx or node_id in group_ids:
                    unparseable.append(f"duplicate id {node_id!r} in <defs>")
                else:
                    defs_id_to_idx[node_id] = idx

    start_refs, bad_group = _extract_local_refs(group)
    unparseable.extend(bad_group)
    queue = deque(start_refs)
    visited_indices: list[int] = []
    visited_set: set[int] = set()
    dangling: list[str] = []

    while queue:
        ref_id = queue.popleft()
        if ref_id in group_ids:
            continue
        if ref_id in defs_id_to_idx:
            idx = defs_id_to_idx[ref_id]
            if idx not in visited_set:
                visited_set.add(idx)
                visited_indices.append(idx)
                sub_refs, bad_def = _extract_local_refs(all_defs_items[idx])
                unparseable.extend(bad_def)
                queue.extend(sub_refs)
        elif ref_id not in dangling:
            dangling.append(ref_id)

    if dangling or unparseable:
        reasons: list[str] = []
        if dangling:
            reasons.append("dangling reference(s): " + ", ".join(dangling))
        if unparseable:
            reasons.append("; ".join(dict.fromkeys(unparseable)))
        warning = "Preserved original <defs> due to " + "; ".join(reasons)
        for defs in orig_defs_list:
            if len(defs):
                root.append(defs)
        root.append(group)
        return ET.tostring(root, encoding="utf-8", pretty_print=True), [warning]

    if visited_indices:
        pruned_defs = ET.SubElement(root, SVG + "defs")
        for idx in visited_indices:
            item = all_defs_items[idx]
            item.tail = None
            pruned_defs.append(item)
    root.append(group)

    id_map: dict[str, str] = {}
    counter = 0
    for node in root.iter(ET.Element):
        old_id = node.get("id")
        if old_id is not None:
            counter += 1
            id_map[old_id] = f"id-{counter}"

    if id_map:
        for node in root.iter(ET.Element):
            old_id = node.get("id")
            if old_id in id_map:
                node.set("id", id_map[old_id])
            for key, value in list(node.attrib.items()):
                if ET.QName(key).localname == "href":
                    stripped = value.strip()
                    if stripped.startswith("#") and stripped[1:] in id_map:
                        node.set(key, "#" + id_map[stripped[1:]])
                elif "url(" in value and "#" in value:
                    node.set(
                        key,
                        _URL_REF_RE.sub(
                            lambda m: f"url({m[1]}#{id_map.get(m[2], m[2])}{m[1]})",
                            value,
                        ),
                    )

    return ET.tostring(root, encoding="utf-8", pretty_print=True), []


def _resolve_local_image_source(svg_path: Path, raw_href: str) -> Path:
    filename = unquote(raw_href.split("#")[0].split("?")[0]).strip()
    if not filename or re.match(r"^[\w+.-]+:|^[/\\]", filename) or Path(filename).is_absolute():
        raise ValueError(f"Unsupported non-local image href: {raw_href!r}")
    src_img = (svg_path.parent / filename).resolve()
    boundary = (
        svg_path.parent.parent.resolve()
        if svg_path.parent.name in {"elements", "layouts"}
        else svg_path.parent.resolve()
    )
    if not src_img.is_relative_to(boundary):
        raise ValueError(f"Image href escapes allowed directory boundary: {raw_href!r}")
    if not src_img.is_file():
        raise FileNotFoundError(f"Referenced local image not found: {raw_href!r} ({src_img})")
    if src_img.suffix.lower() not in ALLOWED_IMAGE_SUFFIXES:
        raise ValueError(f"Unsupported image extension: {src_img.suffix!r}")
    return src_img


def _normalize_href_prefix(prefix: str) -> str:
    cleaned = prefix.replace("\\", "/").strip()
    cleaned = re.sub(r"/+", "/", cleaned).strip("/")
    if cleaned in {"", "."}:
        return ""
    if ".." in cleaned.split("/"):
        raise ValueError(f"Unsafe asset_href_prefix: {prefix!r}")
    return cleaned


def _copy_image_asset(
    path: Path, href: str, dest_dir: Path, inline_assets: dict[str, str],
) -> tuple[Path, Path] | None:
    """Use the source SVG as provenance for inline data, never the Base64 payload."""
    if href[:5].lower() == "data:":
        match = _DATA_IMG_RE.match(href)
        if not match:
            return None
        dest_dir.mkdir(parents=True, exist_ok=True)
        filename = _store_inline_image(match, dest_dir, inline_assets, prefix="")
        return path, dest_dir / filename

    source = _resolve_local_image_source(path, href)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / source.name
    if dest.exists():
        raw = source.read_bytes()
        if dest.read_bytes() != raw:
            digest8 = hashlib.sha256(raw).hexdigest()[:8]
            dest = dest_dir / f"{source.stem}_{digest8}{source.suffix}"
    if not dest.exists():
        shutil.copy2(source, dest)
    return source, dest


def _extract_svg_inner_group_with_assets(
    path: Path,
    prefix: str | None = None,
    *,
    copy_assets_to: Path | str | None = None,
    asset_href_prefix: str = "assets",
    embed_images: bool = False,
    template_ref: str | None = None,
) -> tuple[str, list[dict[str, str]]]:
    if copy_assets_to is not None and embed_images:
        raise ValueError("Cannot use both copy_assets_to and embed_images")
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"SVG file not found: {path}")
    root = ET.parse(str(path), _svg_parser(huge_tree=True)).getroot()
    if _tag(root).lower() != "svg":
        raise ValueError(f"Expected an <svg> root element: {path}")
    resolved_prefix = (prefix if prefix is not None else path.stem).strip()
    if not resolved_prefix:
        raise ValueError("Element ID prefix must not be empty")

    dest_dir: Path | None = None
    norm_prefix = ""
    if copy_assets_to is not None:
        dest_dir = Path(copy_assets_to).expanduser().resolve()
        norm_prefix = _normalize_href_prefix(asset_href_prefix)

    copied_assets: list[dict[str, str]] = []
    copied_seen: set[tuple[str, str, str]] = set()
    inline_assets: dict[str, str] = {}
    ids = {n.get("id"): f"{resolved_prefix}-{n.get('id')}" for n in root.iter() if n.get("id")}

    for node in root.iter(ET.Element):
        if node.get("id"):
            node.set("id", ids[node.get("id")])
        is_image = _tag(node).lower() == "image"
        for key, value in list(node.attrib.items()):
            local = ET.QName(key).localname
            if local == "href":
                stripped = value.strip()
                if stripped.startswith("#") and stripped[1:] in ids:
                    node.set(key, "#" + ids[stripped[1:]])
                elif is_image and stripped and not stripped.startswith("#"):
                    if dest_dir is not None:
                        copied = _copy_image_asset(path, stripped, dest_dir, inline_assets)
                        if copied is None:
                            continue
                        src_img, dest_file = copied
                        new_href = f"{norm_prefix}/{dest_file.name}" if norm_prefix else dest_file.name
                        node.set(key, new_href)
                        record_key = (str(src_img), str(dest_file), new_href)
                        if record_key not in copied_seen:
                            copied_seen.add(record_key)
                            copied_assets.append(
                                {
                                    "source": str(src_img),
                                    "dest": str(dest_file),
                                    "href": new_href,
                                }
                            )
                    elif embed_images and stripped[:5].lower() != "data:":
                        src_img = _resolve_local_image_source(path, stripped)
                        raw = src_img.read_bytes()
                        mime = _EXT_TO_MIME.get(src_img.suffix.lower(), "application/octet-stream")
                        b64 = base64.b64encode(raw).decode("ascii")
                        node.set(key, f"data:{mime};base64,{b64}")
            elif "url(" in value and "#" in value:
                node.set(
                    key,
                    _URL_REF_RE.sub(
                        lambda m: f"url({m[1]}#{ids.get(m[2], m[2])}{m[1]})",
                        value,
                    ),
                )

    if template_ref is None:
        owner = path.parent.parent.name if path.parent.name == "elements" else path.parent.name
        template_ref = f"{owner}/{path.stem}"
    children = list(root.iterchildren(ET.Element))
    if len(children) == 1 and _tag(children[0]).lower() == "g":
        children[0].set("data-template-ref", template_ref)
        return ET.tostring(children[0], encoding="unicode"), copied_assets
    nsmap = dict(root.nsmap)
    nsmap.setdefault(None, "http://www.w3.org/2000/svg")
    wrapper = ET.Element(SVG + "g", nsmap=nsmap)
    wrapper.set("data-template-ref", template_ref)
    wrapper.extend(children)
    return ET.tostring(wrapper, encoding="unicode"), copied_assets


def extract_svg_inner_group(
    path: Path,
    prefix: str | None = None,
    *,
    copy_assets_to: Path | str | None = None,
    asset_href_prefix: str = "assets",
    embed_images: bool = False,
) -> str:
    """Return a pure <g> markup fragment for insertion into a target SVG.

    All internal ``id`` attributes and ``href`` / ``url(#...)`` references are
    prefixed so repeated insertions never collide. Optionally migrates or
    embeds local ``<image>`` dependencies for offline portability.
    """
    markup, _ = _extract_svg_inner_group_with_assets(
        path,
        prefix=prefix,
        copy_assets_to=copy_assets_to,
        asset_href_prefix=asset_href_prefix,
        embed_images=embed_images,
    )
    return markup


def _font_warnings(names, *, installed=None):
    if installed is None:
        directory = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        if os.name != "nt" or not directory.is_dir():
            return []
        import winreg
        installed_set = {file.stem.casefold() for file in directory.iterdir()}
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as key:
                    for i in range(winreg.QueryInfoKey(key)[1]):
                        label = winreg.EnumValue(key, i)[0].split(" (")[0]
                        installed_set.update(name.casefold() for name in label.split(" & "))
            except OSError:
                continue
    else:
        installed_set = {str(item).casefold() for item in installed}

    def _is_installed(font_name: str) -> bool:
        target = font_name.casefold()
        if target in installed_set:
            return True
        prefix_space = f"{target} "
        prefix_hyphen = f"{target}-"
        return any(
            entry.startswith(prefix_space) or entry.startswith(prefix_hyphen)
            for entry in installed_set
        )

    return [f"Missing font: {name}" for name in names if not _is_installed(name)]


class Styles:
    """Prefer observed slide colors and type over unused Office theme defaults."""
    def __init__(self):
        self.colors = Counter()
        self.backgrounds = Counter()
        self.text = Counter()
        self.fills = Counter()
        self.fonts = Counter()
        self.sizes = Counter()

    def observe(self, nodes, root):
        for stop in root.iter(SVG + "stop"):
            color = stop.get("stop-color", "").upper()
            if HEX.fullmatch(color):
                self.colors[color] += 1
        for index, item in enumerate(nodes):
            for node in item.iter(ET.Element):
                for attr in ("fill", "stroke", "stop-color"):
                    color = node.get(attr, "").upper()
                    if not HEX.fullmatch(color):
                        continue
                    self.colors[color] += 1
                    if _tag(node) in {"text", "tspan"}:
                        self.text[color] += 1
                    elif index == 0 and attr == "fill":
                        self.backgrounds[color] += 1
                    else:
                        self.fills[color] += 1
                family = node.get("font-family", "").split(",")[0].strip(" '\"")
                if family and not family.startswith("+"):
                    self.fonts[family] += 1
                    size = re.match(r"[\d.]+", node.get("font-size", "0"))
                    if size:
                        self.sizes[family] = max(self.sizes[family], float(size[0]))

    def tokens(self, theme):
        bg = self.backgrounds.most_common(1)[0][0] if self.backgrounds else "#FFFFFF"
        dark = sum(bytes.fromhex(bg[1:])) < 384
        text = [color for color, _ in self.text.most_common()]
        fills = [c for c, _ in self.fills.most_common() if c != bg]
        def saturation(color):
            rgb = bytes.fromhex(color[1:])
            return max(rgb) - min(rgb)
        accents = sorted(fills, key=saturation, reverse=True)
        accents.extend(theme["colors"].get(f"accent{i}", fallback)
                       for i, fallback in enumerate(["#2864DC", "#18A999"], 1))
        accents = list(dict.fromkeys([*accents, "#2864DC", "#18A999"]))
        palette = dict(bg_primary=bg,
                       bg_surface=min(fills, key=saturation) if len(fills) > 1 else bg,
                       text_primary=text[0] if text else ("#FFFFFF" if dark else "#172033"),
                       text_secondary=text[1] if len(text) > 1 else ("#CBD5E1" if dark else "#475569"),
                       accent_primary=accents[0], accent_secondary=accents[1])
        heading = max(self.sizes, key=self.sizes.get, default=theme["fonts"].get("majorLatin", "Microsoft YaHei"))
        body = next((f for f, _ in self.fonts.most_common() if f != heading),
                    next(iter(self.fonts), theme["fonts"].get("minorLatin", "Segoe UI")))
        mono = next((f for f in self.fonts if re.search("mono|consolas|courier", f, re.I)), "Consolas")
        fonts = dict(heading=heading, body=body, mono=mono)
        return dict(palette=palette, fonts=fonts, detected_fonts=list(self.fonts),
                    missing_font_warnings=_font_warnings(dict.fromkeys([*self.fonts, *fonts.values()])),
                    extracted_colors=[dict(color=c, count=n) for c, n in self.colors.most_common()])


def _inspect_element_tree(
    root,
    *,
    svg_dir: Path,
    relpath_to_hash: dict[str, str] | None = None,
) -> tuple[list[str], list[str]]:
    colors_counter: Counter[str] = Counter()
    image_hashes: set[str] = set()
    for node in root.iter(ET.Element):
        for attr in ("fill", "stroke", "stop-color"):
            val = node.get(attr, "").strip().upper()
            if HEX.fullmatch(val):
                colors_counter[val] += 1
        style = node.get("style", "")
        if style:
            for match in HEX.findall(style):
                colors_counter[match.upper()] += 1
        if _tag(node).lower() == "image":
            for key, value in node.attrib.items():
                if ET.QName(key).localname != "href":
                    continue
                val = value.strip()
                if not val or val.startswith("#"):
                    continue
                data_match = _DATA_IMG_RE.match(val)
                if data_match:
                    raw = base64.b64decode(re.sub(r"\s+", "", data_match.group(2)))
                    image_hashes.add(hashlib.sha256(raw).hexdigest())
                else:
                    clean_rel = unquote(val.split("#")[0].split("?")[0]).strip()
                    if relpath_to_hash and clean_rel.startswith("../") and clean_rel[3:] in relpath_to_hash:
                        image_hashes.add(relpath_to_hash[clean_rel[3:]])
                    else:
                        candidate = (svg_dir / clean_rel).resolve()
                        if candidate.is_file():
                            image_hashes.add(hashlib.sha256(candidate.read_bytes()).hexdigest())
    colors = [c for c, _ in sorted(colors_counter.items(), key=lambda kv: (-kv[1], kv[0]))]
    return colors, sorted(image_hashes)


def _elements(
    out: Path,
    root,
    nodes,
    number: int,
    unique_elements: dict[str, dict],
    relpath_to_hash: dict[str, str],
    defs_warnings: list[dict],
) -> None:
    elements_dir = out / "elements"
    for i, item in enumerate(nodes, 1):
        shape = deepcopy(item)
        if _tag(shape) == "text":
            continue
        for text in shape.findall(".//" + SVG + "text"):
            text.getparent().remove(text)
        if not any(_tag(n) in GEOMETRY and (_tag(n) in {"image", "use"} or
                   n.get("fill") != "none" or n.get("stroke", "none") != "none")
                   for n in shape.iter(ET.Element)):
            continue
        kind = "background" if i == 1 else "decor"
        legacy_name = f"{kind}_{number:02}_{i:02}.svg"
        svg_bytes, prune_warnings = _prune_and_normalize_element_svg(root, shape)
        for warning in prune_warnings:
            defs_warnings.append(
                {
                    "slide_number": number,
                    "object_index": i,
                    "legacy_name": legacy_name,
                    "message": warning,
                }
            )
        digest = hashlib.sha256(svg_bytes).hexdigest()
        if digest not in unique_elements:
            el_relpath = f"elements/el_{digest[:12]}.svg"
            dest = out / el_relpath
            if dest.exists() and dest.read_bytes() != svg_bytes:
                el_relpath = f"elements/el_{digest[:16]}.svg"
                dest = out / el_relpath
            if not dest.exists():
                dest.write_bytes(svg_bytes)
            el_root = ET.fromstring(svg_bytes, _svg_parser(huge_tree=True))
            colors, image_hashes = _inspect_element_tree(
                el_root, svg_dir=elements_dir, relpath_to_hash=relpath_to_hash
            )
            unique_elements[digest] = {
                "element_path": el_relpath,
                "sha256": digest,
                "kind": kind,
                "image_hashes": image_hashes,
                "colors": colors,
                "usage_count": 0,
                "occurrences": [],
            }
        entry = unique_elements[digest]
        if kind == "background":
            entry["kind"] = "background"
        entry["occurrences"].append(
            {
                "slide_number": number,
                "object_index": i,
                "legacy_name": legacy_name,
                "kind": kind,
            }
        )
        entry["usage_count"] = len(entry["occurrences"])


def _media(source: Path, out: Path) -> tuple[dict[str, str], dict[str, str]]:
    media_parts: dict[str, str] = {}
    hash_to_relpath: dict[str, str] = {}
    with ZipFile(source) as archive:
        for part in sorted(archive.namelist()):
            if not part.startswith("ppt/media/") or part.endswith("/"):
                continue
            suffix = Path(part).suffix.lower()
            if not re.fullmatch(r"\.[a-z0-9]{1,10}", suffix):
                continue
            data = archive.read(part)
            digest = hashlib.sha256(data).hexdigest()
            relpath = _store_asset(out, data, suffix, digest, hash_to_relpath)
            media_parts[part] = relpath
    return media_parts, hash_to_relpath


def _catalog(out: Path, brand: dict, elements_index: dict) -> None:
    layouts = [p.relative_to(out).as_posix() for p in sorted((out / "layouts").glob("*.svg"))]
    element_entries = elements_index["elements"]
    element_refs = [entry["element_path"] for entry in element_entries]
    snippet = dict(
        theme=dict(
            source_type="user_template",
            template_dir=brand["template_name"],
            name=brand["template_name"],
            palette=brand["palette"],
            fonts=brand["fonts"],
        ),
        slides=[dict(template_layout_ref=layouts[0], element_refs=element_refs[:1])],
    )
    lines = [f"# {brand['template_name']}", "", "1280 × 720 · 16:9"]
    for key in ("palette", "fonts", "missing_font_warnings", "small_font_warnings", "logos", "media"):
        values = brand.get(key)
        lines.extend(["", f"## {key}", ""])
        if isinstance(values, dict):
            rendered = [f"{k} = {v}" for k, v in values.items()]
        elif key == "small_font_warnings" and values:
            rendered = [
                f"{w['file']} (slide {w['slide_number']}, {w['font_size']}): {w['message']}"
                if w.get("slide_number") is not None
                else f"{w['file']} ({w['font_size']}): {w['message']}"
                for w in values
            ]
        else:
            rendered = values or []
        lines.extend(f"- {value}" for value in rendered or ["None"])

    lines.extend(["", "## Layouts", ""])
    for ref in layouts:
        page = ET.parse(str(out / ref), _svg_parser(huge_tree=True)).getroot()
        sample = " ".join("".join(n.itertext()) for n in page.iter(SVG + "text"))
        colors = dict.fromkeys(
            n.get("fill") for n in page.iter(ET.Element) if HEX.fullmatch(n.get("fill", ""))
        )
        details = [" ".join(sample.split())[:64], " ".join(list(colors)[:6])]
        if page.find(".//" + SVG + "image") is not None:
            details.append("image")
        lines.append((f"- `{ref}` " + " · ".join(filter(None, details))).rstrip())

    lines.extend([
        "",
        "## Elements (unique, deduplicated)",
        "",
        f"Total occurrences: {elements_index['total_occurrences']} · "
        f"Unique elements: {elements_index['unique_elements']}",
        "",
    ])
    for entry in element_entries:
        slides = sorted({occ["slide_number"] for occ in entry["occurrences"]})
        slides_label = ", ".join(str(s) for s in slides)
        details = [
            entry["kind"],
            f"used {entry['usage_count']}x (slides {slides_label})",
            " ".join(entry["colors"][:6]),
        ]
        if entry["image_hashes"]:
            details.append("image")
        lines.append((f"- `{entry['element_path']}` " + " · ".join(filter(None, details))).rstrip())

    lines.extend([
        "",
        "## 03_spec.json (merge into theme and slide)",
        "",
        "```json",
        json.dumps(snippet, ensure_ascii=False, indent=2),
        "```",
        "",
    ])
    (out / "catalog.md").write_text("\n".join(lines), encoding="utf-8")


def _build(source: Path, name: str, out: Path) -> None:
    for folder in ("layouts", "elements", "assets"):
        (out / folder).mkdir()
    styles = Styles()
    media_parts, hash_to_relpath = _media(source, out)
    logos: set[str] = set()
    unique_elements: dict[str, dict] = {}
    defs_warnings: list[dict] = []

    with OoxmlPackage(source) as pkg:
        slides = list(pkg.iter_slides())
        if not slides:
            slides = [SlideRef(i, layout, None, master)
                      for i, (layout, master) in enumerate(pkg.iter_all_layouts_with_parent(), 1)]
        if not slides:
            raise ValueError("No slides or layouts found")
        for slide in slides:
            part = pkg.resolve_theme(slide.master)
            theme = parse_theme(part.xml if part else None)
            svg, _ = assemble_slide(pkg, slide, ColorPalette(slide.master, part),
                                    theme_fonts=theme["fonts"], embed_images=True)
            root = _clean(svg)
            _externalize_images(root, out, hash_to_relpath)
            relpath_to_hash = {rel: digest for digest, rel in hash_to_relpath.items()}
            nodes = [n for n in root.iterchildren(ET.Element) if _tag(n) != "defs"]
            if not nodes or _tag(nodes[0]) not in {"rect", "image"}:
                nodes.insert(0, ET.Element(SVG + "rect", width=root.get("width"),
                                           height=root.get("height"), fill="#FFFFFF"))
            # A common downloaded template places a solid full-slide shape over
            # the inherited Office background. Count the visible layer only.
            if len(nodes) > 1 and nodes[1].get("class") == "page-background" and any(
                HEX.fullmatch(n.get("fill", "")) and n.get("fill-opacity", "1") == "1"
                and _tag(n) in {"rect", "path"} for n in nodes[1].iter(ET.Element)
            ):
                nodes.pop(0)
            styles.observe(nodes, root)
            _write(out / "layouts" / f"layout_{slide.index:02}.svg", root, nodes)
            _elements(out, root, nodes, slide.index, unique_elements, relpath_to_hash, defs_warnings)
            for owner in (slide.part, slide.layout, slide.master):
                if not owner:
                    continue
                for pic in owner.xml.findall(".//{*}pic"):
                    label = pic.find(".//{*}cNvPr")
                    if label is None or not re.search("logo|标志|徽标", str(label.attrib), re.I):
                        continue
                    for blip in pic.findall(".//{*}blip"):
                        for key, rid in blip.attrib.items():
                            if key.endswith("}embed"):
                                asset = media_parts.get(owner.resolve_rel(rid))
                                if asset:
                                    logos.add(asset)

    elements_list = list(unique_elements.values())
    elements_index = {
        "schema_version": "1.0",
        "template_name": name,
        "total_occurrences": sum(e["usage_count"] for e in elements_list),
        "unique_elements": len(elements_list),
        "elements": elements_list,
    }
    (out / "elements_index.json").write_text(
        json.dumps(elements_index, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    out_resolved = out.resolve()
    small_font_warnings = []
    for item in collect_small_font_warnings(out / "layouts"):
        w_path = Path(item["file"]).resolve()
        rel_file = w_path.relative_to(out_resolved).as_posix()
        match = re.fullmatch(r"layout_(\d+)", w_path.stem, re.I)
        small_font_warnings.append(
            {
                "file": rel_file,
                "slide_number": int(match.group(1)) if match else None,
                "path": item["path"],
                "font_size": item["font_size"],
                "size_px": item["size_px"],
                "unit": item["unit"],
                "message": item["message"],
            }
        )

    brand = dict(
        schema_version="1.0",
        template_name=name,
        source_file=source.name,
        canvas=CANVAS,
        logos=sorted(logos),
        media=sorted(set(hash_to_relpath.values())),
        small_font_warnings=small_font_warnings,
        defs_prune_warnings=defs_warnings,
        **styles.tokens(theme),
    )
    (out / "brand.json").write_text(
        json.dumps(brand, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    _catalog(out, brand, elements_index)
    for folder in ("layouts", "elements"):
        errors = validate_svg(out / folder, asset_root=out, allow_small_fonts=True)
        if errors:
            raise ValueError(str(errors[0]))


def onboard_template(source, name, templates_root=REPO_ROOT / "templates", *, force=False):
    source, root = Path(source).resolve(), Path(templates_root).resolve()
    if not name.strip() or name != name.strip() or name in {".", ".."} or re.search(r'[\\/:*?"<>|\x00-\x1f]', name) or name.endswith("."):
        raise ValueError("Expected a single template directory name")
    target = root / name
    if target.is_symlink() or target.resolve() != target or source.is_relative_to(target):
        raise ValueError("Unsafe template destination")
    if target.exists() and not target.is_dir():
        raise ValueError(f"Not a directory: {target}")
    capacity = target / "layout_capacity.json"

    def check_destination():
        # A clean checkout may have only the manual registration, no generated library.
        if target.exists() and not force and list(target.iterdir()) != [capacity]:
            raise FileExistsError(f"{target} exists. Use --force to replace it.")
        if capacity.is_symlink():
            raise ValueError(f"Unsafe layout capacity path: {capacity}")

    check_destination()
    if source.suffix.lower() != ".pptx" or not source.is_file():
        raise ValueError(f"Expected a .pptx file: {source}")
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root) as tmp:
        staged, previous = Path(tmp) / "new" / name, Path(tmp) / "old"
        staged.mkdir(parents=True)
        _build(source, name, staged)
        if target.exists():
            check_destination()
            if capacity.exists():
                shutil.copyfile(capacity, staged / capacity.name)
                load_layout_catalog(staged.parent, name)
            target.rename(previous)
        try:
            staged.rename(target)
        except OSError:
            if previous.exists():
                previous.rename(target)
            raise
    return target


def _normalize_color_filter(color: str | None) -> str | None:
    if color is None:
        return None
    cleaned = color.strip().lstrip("#").upper()
    if re.fullmatch(r"[0-9A-F]{3}", cleaned):
        cleaned = "".join(ch * 2 for ch in cleaned)
    if not re.fullmatch(r"[0-9A-F]{6}", cleaned):
        raise ValueError(f"Invalid hex color filter: {color!r}")
    return "#" + cleaned


def _iter_template_dirs(
    templates_root: Path,
    template_names: Sequence[str] | None = None,
) -> list[Path]:
    root = Path(templates_root).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Templates root not found: {root}")
    allowed = {name.strip() for name in template_names if name and name.strip()} if template_names else None
    result: list[Path] = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if not entry.is_dir():
            continue
        if entry.name.startswith(".") or entry.name in _SKIP_TEMPLATE_DIRS:
            continue
        if not ((entry / "elements_index.json").is_file() or (entry / "brand.json").is_file()):
            continue
        if allowed is not None and entry.name not in allowed:
            continue
        result.append(entry)
    return result


def layout_canvas(canvas: dict) -> tuple[int, int]:
    if not isinstance(canvas, dict):
        raise ValueError("CANVAS: missing canvas")
    size = canvas.get("width_px"), canvas.get("height_px")
    if size not in ((1280, 720), (1920, 1080)) or canvas.get("aspect_ratio", "16:9") != "16:9":
        raise ValueError(f"CANVAS: expected 1280×720 or 1920×1080, got {canvas!r}")
    return size


def layout_templates(templates_root: Path) -> list[str]:
    """Discover registered layouts without parsing unrelated legacy SVG libraries."""
    if not templates_root.is_dir():
        return []
    return [d.name for d in _iter_template_dirs(templates_root)
            if (d / "layout_capacity.json").is_file()]


def _capacity_rect(rect, size, field):
    if not _four_lengths(rect):
        raise ValueError(f"{field}: expected [x, y, width, height]")
    x, y, width, height = rect
    if not width or not height or x + width > size[0] or y + height > size[1]:
        raise ValueError(f"{field}: empty or outside the canvas")
    return rect


def _four_lengths(values):
    return isinstance(values, list) and len(values) == 4 and all(
        type(v) in (int, float) and isfinite(v) and v >= 0 for v in values)


def _check_layout_geometry(item, size):
    name = item["layout_id"]
    _capacity_rect(item.get("main_visual"), size, f"{name}.main_visual")
    if not isinstance(item.get("reserved"), list):
        raise ValueError(f"{name}.reserved: expected a list of rectangles")
    for rect in item["reserved"]:
        _capacity_rect(rect, size, f"{name}.reserved")
    slots = item.get("slots")
    if not isinstance(slots, list) or not slots:
        raise ValueError(f"{name}.slots: expected nonempty slot list")
    seen = set()
    for i, slot in enumerate(slots):
        field = f"{name}.slots[{i}]"
        sid = slot.get("slot_id") if isinstance(slot, dict) else None
        if not isinstance(sid, str) or not sid.strip() or sid in seen:
            raise ValueError(f"{field}.slot_id: missing or duplicate ID")
        seen.add(sid)
        _, y, w, h = _capacity_rect(slot.get("rect"), size, f"{field}.rect")
        if not _four_lengths(slot.get("padding")):
            raise ValueError(f"{field}.padding: expected [top, right, bottom, left]")
        top, right, bottom, left = slot["padding"]
        if left + right >= w or top + bottom >= h:
            raise ValueError(f"{field}.padding: no usable area")
        baseline = slot.get("baseline")
        if type(baseline) not in (int, float) or not y + top <= baseline <= y + h - bottom:
            raise ValueError(f"{field}.baseline: outside the usable area")
        if item["relation"] == "same_dimension" and baseline != slots[0]["baseline"]:
            raise ValueError(f"{field}.baseline: comparisons must share a baseline")
        if type(slot.get("max_lines")) is not int or slot["max_lines"] < 1:
            raise ValueError(f"{field}.max_lines: expected a positive integer")
        if "date_rect" in slot or "date_baseline" in slot:
            _, y, _, h = _capacity_rect(slot.get("date_rect"), size, f"{field}.date_rect")
            date_y = slot.get("date_baseline")
            if type(date_y) not in (int, float) or not y <= date_y <= y + h:
                raise ValueError(f"{field}.date_baseline: outside date_rect")


def load_layout_catalog(templates_root: Path, template: str) -> dict:
    """Read a manually calibrated layout inventory without rewriting the template."""
    root = templates_root.resolve()
    directory = (root / template).resolve()
    if not template or directory.parent != root or directory.name != template or not directory.is_dir():
        raise ValueError(f"TEMPLATE_DIR: missing or invalid template {template!r}")
    table = (directory / "layout_capacity.json").resolve()
    if table.parent != directory:
        raise ValueError(f"LAYOUT_REF: invalid capacity path for {template}")
    metadata = (directory / "brand.json").resolve()
    if metadata.parent != directory or not metadata.is_file():
        raise ValueError(f"TEMPLATE_METADATA: missing brand.json for {template}")
    brand = json.loads(metadata.read_text(encoding="utf-8-sig"))
    if not isinstance(brand, dict) or brand.get("template_name") != template:
        raise ValueError(f"TEMPLATE_METADATA: brand.json does not identify {template}")
    size = layout_canvas(brand.get("canvas"))
    if not table.exists():
        return {"canvas": brand["canvas"], "layouts": [], "legacy": True}
    catalog = json.loads(table.read_text(encoding="utf-8-sig"))
    if not isinstance(catalog, dict) or not isinstance(catalog.get("layouts"), list):
        raise ValueError(f"{table}: expected a layouts array")
    seen = set()
    for item in catalog["layouts"]:
        fields = ("layout_id", "reading_task", "relation", "template_layout_ref")
        if not isinstance(item, dict) or not all(
                isinstance(item.get(key), str) and item[key].strip() for key in fields):
            raise ValueError(f"LAYOUT_REF: missing layout fields in {table}")
        if item["layout_id"] in seen:
            raise ValueError(f"{table}: duplicate layout_id {item['layout_id']}")
        seen.add(item["layout_id"])
        _check_layout_geometry(item, size)
    refs = {"theme": {"template_dir": template}, "slides": [
        {"template_layout_ref": item["template_layout_ref"]} for item in catalog["layouts"]]}
    errors = check_template_refs(table, refs, root)
    if errors:
        raise ValueError(f"{errors[0].code}: {errors[0].message}")
    if layout_canvas(catalog.get("canvas")) != size:
        raise ValueError(f"CANVAS: {table} does not match brand.json")
    for item in catalog["layouts"]:
        ref = item["template_layout_ref"]
        if not re.fullmatch(r"layouts/[^/\\:]+\.svg", ref):
            raise ValueError(f"LAYOUT_REF: expected layouts/<name>.svg, got {ref!r}")
        try:
            svg = ET.parse(str(directory / ref), _svg_parser(huge_tree=True)).getroot()
            viewbox = tuple(map(float, re.split(r"[\s,]+", svg.get("viewBox", "").strip())))
        except (ET.XMLSyntaxError, ValueError) as exc:
            raise ValueError(f"CANVAS: invalid SVG or viewBox in {ref}") from exc
        if svg.tag not in ("svg", SVG + "svg") or viewbox != (0, 0, *size):
            raise ValueError(f"CANVAS: {ref} viewBox {viewbox} does not match {size}")
    return {"canvas": catalog["canvas"], "layouts": catalog["layouts"]}


def _load_template_elements_readonly(tpl_dir: Path) -> list[dict]:
    index_path = tpl_dir / "elements_index.json"
    if index_path.is_file():
        data = json.loads(index_path.read_text(encoding="utf-8-sig"))
        records = []
        for entry in data.get("elements", []):
            occurrences = entry.get("occurrences", [])
            slides = sorted({int(occ["slide_number"]) for occ in occurrences if "slide_number" in occ})
            records.append(
                {
                    "template_name": tpl_dir.name,
                    "element_path": entry["element_path"],
                    "sha256": str(entry["sha256"]).lower(),
                    "kind": entry.get("kind", "decor"),
                    "image_hashes": sorted({h.lower() for h in entry.get("image_hashes", [])}),
                    "colors": [c.upper() for c in entry.get("colors", [])],
                    "usage_count": int(entry.get("usage_count", len(occurrences) or 1)),
                    "slides": slides,
                }
            )
        return records

    # Legacy template directory (e.g. demo-corp without elements_index.json).
    elements_dir = tpl_dir / "elements"
    if not elements_dir.is_dir():
        return []
    grouped: dict[str, dict] = {}
    for svg_file in sorted(elements_dir.glob("*.svg")):
        raw = svg_file.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        match = re.fullmatch(r"(background|decor)_(\d+)_(\d+)", svg_file.stem)
        if match:
            kind = match.group(1)
            slide_num = int(match.group(2))
        else:
            kind = "background" if svg_file.stem.startswith("background") else "decor"
            slide_num = 1
        rel_path = svg_file.relative_to(tpl_dir).as_posix()
        if digest not in grouped:
            el_root = ET.fromstring(raw, _svg_parser(huge_tree=True))
            colors, image_hashes = _inspect_element_tree(el_root, svg_dir=elements_dir)
            grouped[digest] = {
                "template_name": tpl_dir.name,
                "element_path": rel_path,
                "sha256": digest,
                "kind": kind,
                "image_hashes": image_hashes,
                "colors": colors,
                "usage_count": 0,
                "slides": set(),
            }
        rec = grouped[digest]
        if kind == "background":
            rec["kind"] = "background"
        rec["usage_count"] += 1
        rec["slides"].add(slide_num)
    result = []
    for rec in grouped.values():
        rec["slides"] = sorted(rec["slides"])
        result.append(rec)
    return result


def search_templates(
    templates_root: Path | str = REPO_ROOT / "templates",
    *,
    template: str | Sequence[str] | None = None,
    kind: str | None = None,
    color: str | None = None,
    image_hash: str | None = None,
    limit: int | None = None,
) -> dict:
    """Read-only cross-template aggregated search over deduplicated elements."""
    if kind is not None and kind not in {"background", "decor"}:
        raise ValueError(f"Unsupported kind filter: {kind!r}")
    if limit is not None and limit < 1:
        raise ValueError("--limit must be >= 1")
    norm_color = _normalize_color_filter(color)
    norm_image_hash = image_hash.strip().lower() if image_hash and image_hash.strip() else None

    if isinstance(template, str):
        template_filter: list[str] | None = [template]
    elif template is not None:
        template_filter = list(template)
    else:
        template_filter = None

    root = Path(templates_root).expanduser().resolve()
    tpl_dirs = _iter_template_dirs(root, template_filter)
    scanned_templates = [d.name for d in tpl_dirs]

    aggregated: dict[str, dict] = {}
    for tpl_dir in tpl_dirs:
        for rec in _load_template_elements_readonly(tpl_dir):
            digest = rec["sha256"]
            if digest not in aggregated:
                aggregated[digest] = {
                    "sha256": digest,
                    "kind": rec["kind"],
                    "colors": list(rec["colors"]),
                    "image_hashes": list(rec["image_hashes"]),
                    "total_usage_count": 0,
                    "templates": [],
                    "_slides": set(),
                }
            agg = aggregated[digest]
            if rec["kind"] == "background":
                agg["kind"] = "background"
            for c in rec["colors"]:
                if c not in agg["colors"]:
                    agg["colors"].append(c)
            for h in rec["image_hashes"]:
                if h not in agg["image_hashes"]:
                    agg["image_hashes"].append(h)
            agg["image_hashes"].sort()
            agg["total_usage_count"] += rec["usage_count"]
            agg["_slides"].update(rec["slides"])
            agg["templates"].append(
                {
                    "template_name": rec["template_name"],
                    "element_path": rec["element_path"],
                    "usage_count": rec["usage_count"],
                    "slides": rec["slides"],
                }
            )

    matched: list[dict] = []
    for agg in aggregated.values():
        if kind is not None and agg["kind"] != kind:
            continue
        if norm_color is not None and norm_color not in agg["colors"]:
            continue
        if norm_image_hash is not None and not any(
            h.startswith(norm_image_hash) for h in agg["image_hashes"]
        ):
            continue
        slides = sorted(agg.pop("_slides"))
        template_names = sorted({t["template_name"] for t in agg["templates"]})
        first = agg["templates"][0]
        first_abs = root / first["template_name"] / first["element_path"]
        try:
            display_path = first_abs.relative_to(REPO_ROOT).as_posix()
        except ValueError:
            display_path = str(first_abs)
        has_images = bool(agg["image_hashes"])
        prefix_hint = f"el_{agg['sha256'][:8]}"
        extract_cmd = f"template_onboard.py extract-element {display_path} --prefix {prefix_hint}"
        extract_args: dict[str, str] = {
            "element_svg": display_path,
            "prefix": prefix_hint,
        }
        if has_images:
            extract_cmd += " --copy-assets-to decks/<slug>/04_slides/assets"
            extract_args["copy_assets_to"] = "decks/<slug>/04_slides/assets"
            extract_args["asset_href_prefix"] = "assets"
        agg["has_images"] = has_images
        agg["slides"] = slides
        agg["template_names"] = template_names
        agg["sample_element_path"] = f"{first['template_name']}/{first['element_path']}"
        agg["suggested_extract"] = extract_cmd
        agg["suggested_extract_args"] = extract_args
        matched.append(agg)

    matched.sort(key=lambda item: (-item["total_usage_count"], item["kind"], item["sha256"]))
    total_matched = len(matched)
    returned = matched[:limit] if limit is not None else matched
    return {
        "ok": True,
        "templates_root": str(root),
        "scanned_templates": scanned_templates,
        "filters": {
            "template": template_filter,
            "kind": kind,
            "color": norm_color,
            "image_hash": norm_image_hash,
            "limit": limit,
        },
        "total_matched": total_matched,
        "returned_count": len(returned),
        "results": returned,
    }


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def refresh_template_brand(name, templates_root=REPO_ROOT / "templates", *, installed_fonts=None) -> dict:
    """Recompute ``missing_font_warnings`` in ``templates/<name>/brand.json`` only.

    Never touches elements/, layouts/, assets/ or elements_index.json.
    """
    from scripts import ppt_master_runtime as runtime

    root = Path(templates_root).expanduser().resolve()
    raw_name = str(name).strip()
    template_dir = (root / raw_name).resolve() if raw_name else root
    if not raw_name or template_dir == root or not template_dir.is_relative_to(root) or not template_dir.is_dir():
        raise ValueError(f"Template directory not found under {root}: {name!r}")
    brand_path = template_dir / "brand.json"
    if not brand_path.is_file():
        raise FileNotFoundError(f"brand.json not found: {brand_path}")
    brand = json.loads(brand_path.read_text(encoding="utf-8-sig"))
    if not isinstance(brand, dict):
        raise ValueError(f"brand.json must contain a JSON object: {brand_path}")

    fonts = brand.get("fonts") if isinstance(brand.get("fonts"), dict) else {}
    detected = brand.get("detected_fonts") if isinstance(brand.get("detected_fonts"), list) else []
    names = [str(n) for n in dict.fromkeys([*detected, *fonts.values()]) if str(n).strip()]
    installed = runtime.get_installed_windows_fonts() if installed_fonts is None else set(installed_fonts)
    if installed_fonts is None and not installed:
        missing = []  # font inventory unavailable (non-Windows): same convention as _font_warnings
    else:
        missing = [f"Missing font: {n}" for n in names if not runtime.font_is_installed(n, installed)]
    previous = list(brand.get("missing_font_warnings") or [])
    brand["missing_font_warnings"] = missing
    _atomic_write_text(brand_path, json.dumps(brand, ensure_ascii=False, indent=2) + "\n")
    return {
        "ok": True,
        "template_name": brand.get("template_name", template_dir.name),
        "brand_path": str(brand_path),
        "previous_warnings": previous,
        "missing_font_warnings": missing,
        "removed_warnings": [w for w in previous if w not in missing],
    }


def _main_refresh_brand(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="template_onboard.py refresh-brand",
        description="Recompute missing_font_warnings in an onboarded template's brand.json.",
        allow_abbrev=False,
    )
    parser.add_argument("template_name", help="Template directory name under --templates-root")
    parser.add_argument("--templates-root", type=Path, default=REPO_ROOT / "templates")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output")
    args = parser.parse_args(argv)
    try:
        payload = refresh_template_brand(args.template_name, args.templates_root)
    except (OSError, ValueError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        print(f"Brand refresh failed: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            f"{payload['template_name']}: {len(payload['missing_font_warnings'])} missing font warning(s), "
            f"{len(payload['removed_warnings'])} cleared -> {payload['brand_path']}"
        )
    return 0


def _main_extract_element(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="template_onboard.py extract-element",
        description="Extract a prefixed, directly embeddable <g> fragment from a template element SVG.",
        allow_abbrev=False,
    )
    parser.add_argument("element_svg", type=Path, help="Path to template element SVG file")
    parser.add_argument(
        "--prefix",
        default=None,
        help="Prefix for SVG element IDs and internal references (default: file stem)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional output path to write the extracted <g> fragment",
    )
    asset_mode = parser.add_mutually_exclusive_group()
    asset_mode.add_argument(
        "--copy-assets-to",
        type=Path,
        default=None,
        help="Copy local and inline Base64 images into this directory and rewrite hrefs",
    )
    asset_mode.add_argument(
        "--embed-images",
        action="store_true",
        help="Inline referenced local images as data:image/...;base64 URIs",
    )
    parser.add_argument(
        "--asset-href-prefix",
        default="assets",
        help="POSIX href prefix used when --copy-assets-to is enabled (default: assets)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print structured JSON output",
    )
    args = parser.parse_args(argv)
    try:
        source_path = args.element_svg.expanduser().resolve()
        effective_prefix = (
            args.prefix if args.prefix is not None else args.element_svg.stem
        ).strip()
        markup, copied_assets = _extract_svg_inner_group_with_assets(
            source_path,
            prefix=args.prefix,
            copy_assets_to=args.copy_assets_to,
            asset_href_prefix=args.asset_href_prefix,
            embed_images=args.embed_images,
        )
        output_path: Path | None = None
        if args.output is not None:
            output_path = args.output.expanduser().resolve()
            _atomic_write_text(output_path, markup + "\n")
            markup_bytes = output_path.stat().st_size
    except (OSError, ValueError, ET.XMLSyntaxError) as exc:
        if args.json:
            print(
                json.dumps(
                    {"ok": False, "error": str(exc)},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        print(f"Element extraction failed: {exc}", file=sys.stderr)
        return 1

    if args.json:
        report = {
            "ok": True,
            "source_svg": str(source_path),
            "prefix": effective_prefix,
            "output_path": str(output_path) if output_path is not None else None,
            "copied_assets": copied_assets,
        }
        if output_path is None:
            report["markup"] = markup
        else:
            report["markup_bytes"] = markup_bytes
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif output_path is not None:
        print(output_path)
    else:
        print(markup)
    return 0


def _main_search(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="template_onboard.py search",
        description="Read-only cross-template aggregated search over onboarded SVG elements.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--templates-root",
        type=Path,
        default=REPO_ROOT / "templates",
        help="Root directory containing onboarded template directories",
    )
    parser.add_argument(
        "--template",
        action="append",
        default=None,
        help="Filter to a specific template directory name (repeatable)",
    )
    parser.add_argument(
        "--kind",
        choices=["background", "decor"],
        default=None,
        help="Filter by element kind",
    )
    parser.add_argument(
        "--color",
        default=None,
        help="Filter by hex color (e.g. #1E3A8A or 1E3A8A)",
    )
    parser.add_argument(
        "--image-hash",
        default=None,
        help="Filter by referenced image SHA-256 hash or 12-char prefix",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of aggregated results to return",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print structured JSON output",
    )
    args = parser.parse_args(argv)
    try:
        payload = search_templates(
            args.templates_root,
            template=args.template,
            kind=args.kind,
            color=args.color,
            image_hash=args.image_hash,
            limit=args.limit,
        )
    except (OSError, ValueError, ET.XMLSyntaxError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        print(f"Template search failed: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    results = payload["results"]
    if not results:
        print("No matching elements found.")
        return 0
    print(
        f"Matched {payload['total_matched']} unique element(s) across "
        f"{len(payload['scanned_templates'])} template(s) "
        f"(showing {payload['returned_count']}):"
    )
    for item in results:
        slides_str = ", ".join(str(s) for s in item["slides"])
        tpl_str = ", ".join(item["template_names"])
        colors_str = " ".join(item["colors"][:6]) or "-"
        img_tag = f" · images={len(item['image_hashes'])}" if item["has_images"] else ""
        print(
            f"- {item['sha256'][:12]} [{item['kind']}] used {item['total_usage_count']}x "
            f"| templates: {tpl_str} | slides: [{slides_str}] | colors: {colors_str}{img_tag}"
        )
        print(f"  extract: {item['suggested_extract']}")
    return 0


def _main_onboard(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=(
            "Subcommands: "
            "template_onboard.py extract-element <element_svg> [--prefix <p>] "
            "[--copy-assets-to <dir> | --embed-images] [--asset-href-prefix <prefix>] "
            "[--output <path>] [--json] | "
            "template_onboard.py search [--templates-root <dir>] [--template <name>] "
            "[--kind background|decor] [--color <#RRGGBB>] [--image-hash <hash>] "
            "[--limit <N>] [--json] | "
            "template_onboard.py refresh-brand <template-name> [--templates-root <dir>] [--json]"
        ),
    )
    parser.add_argument("input", type=Path)
    parser.add_argument("--name", required=True)
    parser.add_argument("--templates-root", type=Path, default=REPO_ROOT / "templates")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    try:
        print(onboard_template(args.input, args.name, args.templates_root, force=args.force))
    except (OSError, ValueError, BadZipFile, ET.XMLSyntaxError, KeyError) as exc:
        parser.exit(1, f"Template import failed: {exc}\n")
    return 0


def main(argv=None):
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] in {"calibrate", "preselect"}:
        from scripts.template_preselect import main as preselect_main
        return preselect_main(args_list)
    if args_list and args_list[0] == "extract-element":
        return _main_extract_element(args_list[1:])
    if args_list and args_list[0] == "refresh-brand":
        return _main_refresh_brand(args_list[1:])
    if args_list and args_list[0] == "search":
        return _main_search(args_list[1:])
    return _main_onboard(args_list)


if __name__ == "__main__":
    raise SystemExit(main())
