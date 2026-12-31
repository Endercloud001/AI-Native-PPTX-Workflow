#!/usr/bin/env python3
"""Template onboarding, deduplicated element search/extraction, and directory helpers."""
from __future__ import annotations

import argparse
import base64
from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
from typing import Any, Sequence
from urllib.parse import unquote
from zipfile import ZipFile

from lxml import etree as ET

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import ppt_master_runtime as runtime
from scripts.ppt_master_runtime import REPO_ROOT
from scripts.project_io import write_text

SVG = "{http://www.w3.org/2000/svg}"
HEX_RE = re.compile(r"#[0-9A-Fa-f]{6}")
DATA_IMG_RE = re.compile(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", re.S | re.I)
URL_REF_RE = re.compile(r"""url\(\s*(['"]?)#([^)'"\s]+)\1\s*\)""")
GEOMETRY = {"rect", "path", "circle", "ellipse", "line", "polyline", "polygon", "image", "use"}
MIME_TO_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
}


def _svg_parser() -> ET.XMLParser:
    return ET.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)


def _tag(node: ET._Element) -> str:
    return ET.QName(node).localname


def _store_asset(out: Path, data: bytes, ext: str, cache: dict[str, str], prefix: str = "assets/") -> str:
    digest = hashlib.sha256(data).hexdigest()
    if digest in cache:
        return cache[digest]
    suffix = ext.lower() if ext.startswith(".") else f".{ext.lower()}"
    rel = f"{prefix}img_{digest[:12]}{suffix}"
    dest = out / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        dest.write_bytes(data)
    cache[digest] = rel
    return rel


def _clean_svg(svg_text: str) -> ET._Element:
    root = ET.fromstring(svg_text.encode("utf-8"), _svg_parser())
    for node in list(root.iterdescendants(ET.Element)):
        tag = _tag(node).lower()
        if tag in {"script", "foreignobject", "filter", "mask", "style", "metadata"} or node.get("visibility") == "hidden":
            parent = node.getparent()
            if parent is not None:
                parent.remove(node)
            continue
        for key, value in list(node.attrib.items()):
            attr = ET.QName(key).localname.lower()
            if attr.startswith(("data-", "on")) or attr in {"filter", "mask"} or "javascript:" in value.lower():
                del node.attrib[key]
    return root


def _externalize_images(root: ET._Element, out: Path, cache: dict[str, str]) -> None:
    for node in root.iter(ET.Element):
        for key, value in list(node.attrib.items()):
            if ET.QName(key).localname != "href":
                continue
            match = DATA_IMG_RE.match(value.strip())
            if not match:
                continue
            mime, payload = match.groups()
            raw = base64.b64decode("".join(payload.split()))
            rel = _store_asset(out, raw, MIME_TO_EXT.get(mime.lower(), ".png"), cache)
            node.set(key, f"../{rel}")


def _write_scaled_svg(path: Path, source: ET._Element, nodes: list[ET._Element]) -> bytes:
    w, h = float(source.get("width", "1280")), float(source.get("height", "720"))
    scale = min(1280 / w, 720 / h)
    x, y = (1280 - w * scale) / 2, (720 - h * scale) / 2
    root = ET.Element(SVG + "svg", nsmap=source.nsmap, width="1280", height="720", viewBox="0 0 1280 720")
    for defs in source.findall(SVG + "defs"):
        root.append(deepcopy(defs))
    grp = ET.SubElement(root, SVG + "g", transform=f"translate({x:.6g} {y:.6g}) scale({scale:.8g})")
    grp.extend(deepcopy(nodes))
    data = ET.tostring(root, encoding="utf-8", pretty_print=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def _inspect_tree(root: ET._Element, svg_dir: Path) -> tuple[list[str], list[str]]:
    colors: Counter[str] = Counter()
    img_hashes: set[str] = set()
    for node in root.iter(ET.Element):
        for attr in ("fill", "stroke", "stop-color"):
            val = (node.get(attr) or "").strip().upper()
            if HEX_RE.fullmatch(val):
                colors[val] += 1
        if _tag(node).lower() == "image":
            for k, v in node.attrib.items():
                if ET.QName(k).localname != "href":
                    continue
                val = v.strip()
                m = DATA_IMG_RE.match(val)
                if m:
                    img_hashes.add(hashlib.sha256(base64.b64decode("".join(m.group(2).split()))).hexdigest())
                elif val and not val.startswith("#"):
                    cand = (svg_dir / unquote(val.split("?")[0].split("#")[0])).resolve()
                    if cand.is_file():
                        img_hashes.add(hashlib.sha256(cand.read_bytes()).hexdigest())
    return [c for c, _ in colors.most_common()], sorted(img_hashes)


def onboard_template(
    source: str | Path,
    name: str,
    templates_root: str | Path = REPO_ROOT / "templates",
    *,
    force: bool = False,
) -> Path:
    """Convert a .pptx template into a portable 1280x720 SVG template library."""
    src = Path(source).resolve()
    root = Path(templates_root).resolve()
    if not src.is_file() or src.suffix.lower() != ".pptx":
        raise ValueError(f"Expected a .pptx file: {src}")
    if not name.strip() or re.search(r'[\\/:*?"<>|]', name):
        raise ValueError(f"Invalid template name: {name!r}")
    target = root / name
    if target.exists() and not force:
        raise FileExistsError(f"Template already exists: {target}. Pass --force to replace.")

    runtime.ensure_ppt_master_on_path()
    from pptx_to_svg.color_resolver import ColorPalette
    from pptx_to_svg.ooxml_loader import OoxmlPackage, SlideRef
    from pptx_to_svg.slide_to_svg import assemble_slide
    from template_import.manifest import parse_theme

    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root) as tmp:
        staged = Path(tmp) / name
        for folder in ("layouts", "elements", "assets"):
            (staged / folder).mkdir(parents=True)

        asset_cache: dict[str, str] = {}
        unique_elements: dict[str, dict[str, Any]] = {}
        colors_all: Counter[str] = Counter()
        fonts_all: Counter[str] = Counter()

        with OoxmlPackage(src) as pkg:
            slides = list(pkg.iter_slides()) or [
                SlideRef(i, layout, None, master)
                for i, (layout, master) in enumerate(pkg.iter_all_layouts_with_parent(), 1)
            ]
            if not slides:
                raise ValueError("Template PPTX contains no slides or layouts")
            theme: dict[str, Any] = {"colors": {}, "fonts": {}}
            for slide in slides:
                part = pkg.resolve_theme(slide.master)
                theme = parse_theme(part.xml if part else None)
                svg_str, _ = assemble_slide(
                    pkg, slide, ColorPalette(slide.master, part), theme_fonts=theme["fonts"], embed_images=True
                )
                svg_root = _clean_svg(svg_str)
                _externalize_images(svg_root, staged, asset_cache)
                nodes = [n for n in svg_root.iterchildren(ET.Element) if _tag(n) != "defs"]
                _write_scaled_svg(staged / "layouts" / f"layout_{slide.index:02d}.svg", svg_root, nodes)

                for obj_idx, item in enumerate(nodes, 1):
                    for n in item.iter(ET.Element):
                        for attr in ("fill", "stroke"):
                            c = (n.get(attr) or "").upper()
                            if HEX_RE.fullmatch(c):
                                colors_all[c] += 1
                        fam = (n.get("font-family") or "").split(",")[0].strip(" '\"")
                        if fam and not fam.startswith("+"):
                            fonts_all[fam] += 1
                    shape = deepcopy(item)
                    if _tag(shape) == "text":
                        continue
                    for txt in shape.findall(".//" + SVG + "text"):
                        p = txt.getparent()
                        if p is not None:
                            p.remove(txt)
                    if not any(_tag(n) in GEOMETRY for n in shape.iter(ET.Element)):
                        continue
                    kind = "background" if obj_idx == 1 else "decor"
                    tmp_path = staged / "elements" / f"_tmp_{slide.index}_{obj_idx}.svg"
                    raw_el = _write_scaled_svg(tmp_path, svg_root, [shape])
                    tmp_path.unlink(missing_ok=True)
                    digest = hashlib.sha256(raw_el).hexdigest()
                    if digest not in unique_elements:
                        rel = f"elements/el_{digest[:12]}.svg"
                        (staged / rel).write_bytes(raw_el)
                        el_colors, img_hashes = _inspect_tree(
                            ET.fromstring(raw_el, _svg_parser()), staged / "elements"
                        )
                        unique_elements[digest] = {
                            "element_path": rel,
                            "sha256": digest,
                            "kind": kind,
                            "colors": el_colors,
                            "image_hashes": img_hashes,
                            "usage_count": 0,
                            "occurrences": [],
                        }
                    entry = unique_elements[digest]
                    entry["occurrences"].append({"slide_number": slide.index, "object_index": obj_idx, "kind": kind})
                    entry["usage_count"] = len(entry["occurrences"])

        elements_list = list(unique_elements.values())
        write_text(
            staged / "elements_index.json",
            json.dumps(
                {
                    "schema_version": "2.0",
                    "template_name": name,
                    "total_occurrences": sum(e["usage_count"] for e in elements_list),
                    "unique_elements": len(elements_list),
                    "elements": elements_list,
                },
                ensure_ascii=False,
                indent=2,
            ) + "\n",
        )

        ranked_colors = [c for c, _ in colors_all.most_common()]
        top_font = fonts_all.most_common(1)[0][0] if fonts_all else "Microsoft YaHei"
        installed = runtime.get_installed_windows_fonts()
        missing = [f for f in fonts_all if installed and not runtime.font_is_installed(f, installed)]
        brand = {
            "schema_version": "2.0",
            "template_name": name,
            "source_file": src.name,
            "canvas": {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
            "palette": {
                "bg_primary": ranked_colors[0] if ranked_colors else "#F8FAFC",
                "bg_surface": "#FFFFFF",
                "text_primary": "#0F172A",
                "text_secondary": "#475569",
                "accent_primary": ranked_colors[1] if len(ranked_colors) > 1 else "#1E3A8A",
                "accent_secondary": ranked_colors[2] if len(ranked_colors) > 2 else "#0F766E",
            },
            "fonts": {"heading": top_font, "body": top_font, "mono": "Consolas"},
            "detected_fonts": list(fonts_all),
            "missing_font_warnings": [f"Missing font: {f}" for f in missing],
        }
        write_text(staged / "brand.json", json.dumps(brand, ensure_ascii=False, indent=2) + "\n")
        if target.exists():
            shutil.rmtree(target)
        shutil.move(str(staged), str(target))
    return target


def _load_elements(tpl_dir: Path) -> list[dict[str, Any]]:
    idx = tpl_dir / "elements_index.json"
    if idx.is_file():
        data = json.loads(idx.read_text(encoding="utf-8-sig"))
        rows = []
        for e in data.get("elements", []):
            slides = sorted({int(o["slide_number"]) for o in e.get("occurrences", []) if "slide_number" in o})
            rows.append(
                {
                    "template_name": tpl_dir.name,
                    "element_path": e["element_path"],
                    "sha256": str(e["sha256"]).lower(),
                    "kind": e.get("kind", "decor"),
                    "colors": [c.upper() for c in e.get("colors", [])],
                    "image_hashes": sorted(e.get("image_hashes", [])),
                    "usage_count": int(e.get("usage_count", 1)),
                    "slides": slides,
                }
            )
        return rows
    elements_dir = tpl_dir / "elements"
    if not elements_dir.is_dir():
        return []
    rows = []
    for svg_file in sorted(elements_dir.glob("*.svg")):
        raw = svg_file.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        colors, img_hashes = _inspect_tree(ET.fromstring(raw, _svg_parser()), elements_dir)
        kind = "background" if svg_file.stem.startswith("background") else "decor"
        rows.append(
            {
                "template_name": tpl_dir.name,
                "element_path": svg_file.relative_to(tpl_dir).as_posix(),
                "sha256": digest,
                "kind": kind,
                "colors": colors,
                "image_hashes": img_hashes,
                "usage_count": 1,
                "slides": [1],
            }
        )
    return rows


def search_templates(
    templates_root: str | Path = REPO_ROOT / "templates",
    *,
    template: str | Sequence[str] | None = None,
    kind: str | None = None,
    color: str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Read-only search over onboarded template elements."""
    root = Path(templates_root).expanduser().resolve()
    allow = {template} if isinstance(template, str) else set(template) if template else None
    norm_color = f"#{color.lstrip('#').upper()}" if color else None
    tpl_dirs = [
        d for d in sorted(root.iterdir())
        if d.is_dir() and not d.name.startswith(("_", ".")) and d.name != "icons" and (allow is None or d.name in allow)
    ]
    results: list[dict[str, Any]] = []
    for tpl_dir in tpl_dirs:
        for rec in _load_elements(tpl_dir):
            if kind and rec["kind"] != kind:
                continue
            if norm_color and norm_color not in rec["colors"]:
                continue
            results.append(
                {
                    **rec,
                    "sample_element_path": f"{rec['template_name']}/{rec['element_path']}",
                }
            )
    results.sort(key=lambda r: (-r["usage_count"], r["kind"], r["sha256"]))
    total = len(results)
    if limit is not None:
        results = results[:limit]
    return {"ok": True, "scanned_templates": [d.name for d in tpl_dirs], "total_matched": total, "results": results}


def extract_element(
    element_svg: str | Path,
    *,
    prefix: str | None = None,
    copy_assets_to: str | Path | None = None,
    asset_href_prefix: str = "assets",
    embed_images: bool = False,
) -> str:
    """Extract a prefixed, embeddable ``<g>`` fragment from a template element SVG."""
    if copy_assets_to is not None and embed_images:
        raise ValueError("Cannot use both copy_assets_to and embed_images")
    path = Path(element_svg).resolve()
    root = ET.parse(str(path), _svg_parser()).getroot()
    pfx = (prefix or path.stem).strip()
    ids = {n.get("id"): f"{pfx}-{n.get('id')}" for n in root.iter(ET.Element) if n.get("id")}
    dest_dir = Path(copy_assets_to).resolve() if copy_assets_to else None

    for node in root.iter(ET.Element):
        if node.get("id"):
            node.set("id", ids[node.get("id")])
        is_img = _tag(node).lower() == "image"
        for k, v in list(node.attrib.items()):
            local = ET.QName(k).localname
            if local == "href":
                s = v.strip()
                if s.startswith("#") and s[1:] in ids:
                    node.set(k, "#" + ids[s[1:]])
                elif is_img and s and not s.startswith("#"):
                    if dest_dir is not None and not s.lower().startswith("data:"):
                        src_img = (path.parent / unquote(s)).resolve()
                        if src_img.is_file():
                            dest_dir.mkdir(parents=True, exist_ok=True)
                            dest_file = dest_dir / src_img.name
                            if not dest_file.exists():
                                shutil.copy2(src_img, dest_file)
                            href_p = asset_href_prefix.strip("/")
                            node.set(k, f"{href_p}/{dest_file.name}" if href_p else dest_file.name)
                    elif embed_images and not s.lower().startswith("data:"):
                        src_img = (path.parent / unquote(s)).resolve()
                        if src_img.is_file():
                            ext = src_img.suffix.lower().lstrip(".") or "png"
                            mime = "image/jpeg" if ext in {"jpg", "jpeg"} else f"image/{ext}"
                            b64 = base64.b64encode(src_img.read_bytes()).decode("ascii")
                            node.set(k, f"data:{mime};base64,{b64}")
            elif "url(" in v and "#" in v:
                node.set(k, URL_REF_RE.sub(lambda m: f"url({m[1]}#{ids.get(m[2], m[2])}{m[1]})", v))

    owner = path.parent.parent.name if path.parent.name == "elements" else path.parent.name
    ref = f"{owner}/{path.stem}"
    children = list(root.iterchildren(ET.Element))
    if len(children) == 1 and _tag(children[0]).lower() == "g":
        children[0].set("data-template-ref", ref)
        return ET.tostring(children[0], encoding="unicode")
    wrapper = ET.Element(SVG + "g", nsmap={None: "http://www.w3.org/2000/svg"})
    wrapper.set("data-template-ref", ref)
    wrapper.extend(children)
    return ET.tostring(wrapper, encoding="unicode")


def check_directory_compatibility(title: str, slot_rect: Sequence[float], font_size_px: float = 40.0) -> dict[str, Any]:
    """Check whether a vertical directory title fits a measured slot box."""
    _x, _y, w, h = (float(v) for v in slot_rect)
    chars = len(title.strip())
    vertical_fits = h >= chars * font_size_px * 1.15 and w >= font_size_px * 1.1
    return {
        "compatible": vertical_fits,
        "recommended_mode": "vertical-rl" if vertical_fits else "horizontal-tb",
        "title_length": chars,
        "slot_rect": [float(v) for v in slot_rect],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_on = sub.add_parser("onboard")
    p_on.add_argument("pptx", type=Path)
    p_on.add_argument("--name", required=True)
    p_on.add_argument("--templates-root", type=Path, default=REPO_ROOT / "templates")
    p_on.add_argument("--force", action="store_true")

    p_sr = sub.add_parser("search")
    p_sr.add_argument("--templates-root", type=Path, default=REPO_ROOT / "templates")
    p_sr.add_argument("--template", action="append")
    p_sr.add_argument("--kind", choices=["background", "decor"])
    p_sr.add_argument("--color")
    p_sr.add_argument("--limit", type=int)
    p_sr.add_argument("--json", action="store_true")

    p_ex = sub.add_parser("extract-element")
    p_ex.add_argument("element_svg", type=Path)
    p_ex.add_argument("--prefix")
    p_ex.add_argument("--copy-assets-to", type=Path)
    p_ex.add_argument("--asset-href-prefix", default="assets")
    p_ex.add_argument("--embed-images", action="store_true")
    p_ex.add_argument("--output", type=Path)

    args = parser.parse_args(argv)
    if args.cmd == "onboard":
        out = onboard_template(args.pptx, args.name, args.templates_root, force=args.force)
        print(out)
    elif args.cmd == "search":
        res = search_templates(args.templates_root, template=args.template, kind=args.kind, color=args.color, limit=args.limit)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"Matched {res['total_matched']} element(s)")
    elif args.cmd == "extract-element":
        frag = extract_element(
            args.element_svg,
            prefix=args.prefix,
            copy_assets_to=args.copy_assets_to,
            asset_href_prefix=args.asset_href_prefix,
            embed_images=args.embed_images,
        )
        if args.output:
            write_text(args.output, frag + "\n")
            print(args.output)
        else:
            print(frag)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
