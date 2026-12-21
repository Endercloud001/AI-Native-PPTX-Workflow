"""Import PowerPoint templates into the workflow's portable 1280x720 SVG library."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from lxml import etree as ET

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.ppt_master_runtime import REPO_ROOT, ensure_ppt_master_on_path
from scripts.validate import validate_svg

ensure_ppt_master_on_path()
from pptx_to_svg.color_resolver import ColorPalette
from pptx_to_svg.ooxml_loader import OoxmlPackage, SlideRef
from pptx_to_svg.slide_to_svg import assemble_slide
from template_import.manifest import parse_theme

SVG = "{http://www.w3.org/2000/svg}"
CANVAS = dict(width_px=1280, height_px=720, aspect_ratio="16:9")
HEX = re.compile(r"#[0-9a-fA-F]{6}")
GEOMETRY = {"rect", "path", "circle", "ellipse", "line", "polyline", "polygon", "image", "use"}


def _tag(node):
    return ET.QName(node).localname


def _clean(svg):
    """Retain the visible preview, dropping native round-trip payloads and effects."""
    root = ET.fromstring(svg.encode(), ET.XMLParser(resolve_entities=False, no_network=True))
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


def extract_svg_inner_group(path: Path, prefix: str | None = None) -> str:
    """Return a pure <g> markup fragment for insertion into a target SVG.

    All internal ``id`` attributes and ``href`` / ``url(#...)`` references are
    prefixed so repeated insertions never collide.
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"SVG file not found: {path}")
    root = ET.parse(str(path), ET.XMLParser(resolve_entities=False, no_network=True)).getroot()
    if _tag(root).lower() != "svg":
        raise ValueError(f"Expected an <svg> root element: {path}")
    resolved_prefix = (prefix if prefix is not None else path.stem).strip()
    if not resolved_prefix:
        raise ValueError("Element ID prefix must not be empty")
    ids = {n.get("id"): f"{resolved_prefix}-{n.get('id')}" for n in root.iter() if n.get("id")}
    for node in root.iter(ET.Element):
        if node.get("id"):
            node.set("id", ids[node.get("id")])
        for key, value in node.attrib.items():
            if ET.QName(key).localname == "href" and value.startswith("#") and value[1:] in ids:
                node.set(key, "#" + ids[value[1:]])
            elif "url(" in value and "#" in value:
                node.set(
                    key,
                    re.sub(
                        r"""url\(\s*(['"]?)#([^)'"\s]+)\1\s*\)""",
                        lambda m: f"url({m[1]}#{ids.get(m[2], m[2])}{m[1]})",
                        value,
                    ),
                )
    children = list(root.iterchildren(ET.Element))
    if len(children) == 1 and _tag(children[0]).lower() == "g":
        return ET.tostring(children[0], encoding="unicode")
    nsmap = dict(root.nsmap)
    nsmap.setdefault(None, "http://www.w3.org/2000/svg")
    wrapper = ET.Element(SVG + "g", nsmap=nsmap)
    wrapper.extend(children)
    return ET.tostring(wrapper, encoding="unicode")


def _font_warnings(names):
    directory = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    if os.name != "nt" or not directory.is_dir():
        return []
    import winreg
    installed = {file.stem.casefold() for file in directory.iterdir()}
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as key:
                for i in range(winreg.QueryInfoKey(key)[1]):
                    label = winreg.EnumValue(key, i)[0].split(" (")[0]
                    installed.update(name.casefold() for name in label.split(" & "))
        except OSError:
            continue
    return [f"Missing font: {name}" for name in names if name.casefold() not in installed]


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


def _elements(directory, root, nodes, number):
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
        _write(directory / f"{kind}_{number:02}_{i:02}.svg", root, [shape])


def _media(source, out):
    paths = {}
    with ZipFile(source) as archive:
        for part in sorted(archive.namelist()):
            if not part.startswith("ppt/media/") or part.endswith("/"):
                continue
            suffix = Path(part).suffix.lower()
            if not re.fullmatch(r"\.[a-z0-9]{1,10}", suffix):
                continue
            path = f"assets/media_{len(paths)+1:02}{suffix}"
            (out / path).write_bytes(archive.read(part))
            paths[part] = path
    return paths


def _catalog(out, brand):
    layouts, elements = ([p.relative_to(out).as_posix() for p in sorted((out / folder).glob("*.svg"))]
                         for folder in ("layouts", "elements"))
    snippet = dict(theme=dict(source_type="user_template", template_dir=brand["template_name"],
                              name=brand["template_name"], palette=brand["palette"], fonts=brand["fonts"]),
                   slides=[dict(template_layout_ref=layouts[0], element_refs=elements[:1])])
    lines = [f"# {brand['template_name']}", "", "1280 × 720 · 16:9"]
    for key in ("palette", "fonts", "missing_font_warnings", "logos", "media"):
        values = brand[key]
        lines.extend(["", f"## {key}", ""])
        if isinstance(values, dict):
            values = [f"{k} = {v}" for k, v in values.items()]
        lines.extend(f"- {value}" for value in values or ["None"])
    for heading, refs in [("Layouts", layouts), ("Elements (page, object)", elements)]:
        lines.extend(["", f"## {heading}", ""])
        for ref in refs:
            page = ET.parse(str(out / ref)).getroot()
            sample = " ".join("".join(n.itertext()) for n in page.iter(SVG + "text"))
            colors = dict.fromkeys(n.get("fill") for n in page.iter(ET.Element)
                                   if HEX.fullmatch(n.get("fill", "")))
            details = [" ".join(sample.split())[:64], " ".join(list(colors)[:6])]
            if page.find(".//" + SVG + "image") is not None:
                details.append("image")
            lines.append((f"- `{ref}` " + " · ".join(filter(None, details))).rstrip())
    lines.extend(["", "## 03_spec.json (merge into theme and slide)", "", "```json",
                  json.dumps(snippet, ensure_ascii=False, indent=2), "```", ""])
    (out / "catalog.md").write_text("\n".join(lines), encoding="utf-8")


def _build(source, name, out):
    for folder in ("layouts", "elements", "assets"):
        (out / folder).mkdir()
    styles = Styles()
    media = _media(source, out)
    logos = set()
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
            _elements(out / "elements", root, nodes, slide.index)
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
                                asset = media.get(owner.resolve_rel(rid))
                                if asset:
                                    logos.add(asset)
    brand = dict(schema_version="1.0", template_name=name, source_file=source.name,
                 canvas=CANVAS, logos=sorted(logos), media=list(media.values()), **styles.tokens(theme))
    (out / "brand.json").write_text(json.dumps(brand, ensure_ascii=False, indent=2), encoding="utf-8")
    _catalog(out, brand)
    for folder in ("layouts", "elements"):
        errors = validate_svg(out / folder)
        if errors:
            raise ValueError(str(errors[0]))


def onboard_template(source, name, templates_root=REPO_ROOT / "templates", *, force=False):
    source, root = Path(source).resolve(), Path(templates_root).resolve()
    if not name.strip() or name != name.strip() or name in {".", ".."} or re.search(r'[\\/:*?"<>|\x00-\x1f]', name) or name.endswith("."):
        raise ValueError("Expected a single template directory name")
    target = root / name
    if target.is_symlink() or target.resolve() != target or source.is_relative_to(target):
        raise ValueError("Unsafe template destination")
    if target.exists() and not force:
        raise FileExistsError(f"{target} exists. Use --force to replace it.")
    if target.exists() and not target.is_dir():
        raise ValueError(f"Not a directory: {target}")
    if source.suffix.lower() != ".pptx" or not source.is_file():
        raise ValueError(f"Expected a .pptx file: {source}")
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root) as tmp:
        staged, previous = Path(tmp) / "new", Path(tmp) / "old"
        staged.mkdir()
        _build(source, name, staged)
        if target.exists():
            if not force:
                raise FileExistsError(target)
            target.rename(previous)
        try:
            staged.rename(target)
        except OSError:
            if previous.exists():
                previous.rename(target)
            raise
    return target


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
        markup = extract_svg_inner_group(source_path, prefix=args.prefix)
        output_path: Path | None = None
        if args.output is not None:
            output_path = args.output.expanduser().resolve()
            _atomic_write_text(output_path, markup + "\n")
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
        print(
            json.dumps(
                {
                    "ok": True,
                    "source_svg": str(source_path),
                    "prefix": effective_prefix,
                    "output_path": str(output_path) if output_path is not None else None,
                    "markup": markup,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    elif output_path is not None:
        print(output_path)
    else:
        print(markup)
    return 0


def _main_onboard(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Subcommand: template_onboard.py extract-element <element_svg> --prefix <prefix> [--output <path>] [--json]",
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
    if args_list and args_list[0] == "extract-element":
        return _main_extract_element(args_list[1:])
    return _main_onboard(args_list)


if __name__ == "__main__":
    raise SystemExit(main())
