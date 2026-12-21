"""Index imported template elements and share byte-identical, self-contained SVGs.

Dry run by default. --apply creates the index and hard links. --detach turns
shared paths into independent copies before any in-place editing. Interruption
is safe to retry: each path changes atomically, without overwriting SVG bytes.
"""
from __future__ import annotations

import argparse
import base64
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time

from lxml import etree as ET


ROOT = Path(__file__).resolve().parents[1] / "templates"


def imported(root):
    sources = {p.name for p in (root / "_inbox").glob("*.pptx")}
    for brand in sorted(root.glob("*/brand.json")):
        source = json.loads(brand.read_text(encoding="utf-8")).get("source_file")
        if source not in sources:
            continue
        for path in sorted((brand.parent / "elements").glob("*.svg")):
            if path.resolve() != path or not path.is_file():
                raise ValueError(f"Unsafe path: {path}")
            yield path


def inspect_svg(data):
    """Record image bytes separately from the containing SVG's geometry."""
    xml = ET.fromstring(data, ET.XMLParser(no_network=True, resolve_entities=False))
    if xml.getroottree().docinfo.doctype:
        raise ValueError("DTD in element")
    images = []
    for node in xml.iter(ET.Element):
        for key, value in node.items():
            if ET.QName(key).localname in {"href", "src"} and not value.startswith("#"):
                if not value.startswith("data:image/") or ";base64," not in value:
                    raise ValueError(f"External dependency: {value[:100]}")
                binary = base64.b64decode(value.split(",", 1)[1], validate=True)
                images.append(sha256(binary).hexdigest())
            if re.search(r"""url\(\s*['"]?(?![#'"]|\s)""", value, re.I):
                raise ValueError("External CSS dependency")
        if ET.QName(node).localname in {"style", "script"}:
            raise ValueError("Unexpected active content")
    return images


def scan(root):
    groups, images, counts = {}, {}, Counter()
    for p in imported(root):
        stat = p.stat()
        counts[stat.st_dev, stat.st_ino] += 1
        data = p.read_bytes()
        digest = sha256(data).hexdigest()
        if digest not in groups:
            refs = inspect_svg(data)
            groups[digest] = dict(bytes=len(data), paths=[], images=refs)
            for image in set(refs):
                images.setdefault(image, []).append(digest)
        groups[digest]["paths"].append(p.relative_to(root).as_posix())
    if not groups:
        raise ValueError("No imported template elements")
    for group in groups.values():
        for rel in group["paths"]:
            stat = (root / rel).stat()
            if stat.st_nlink != counts[stat.st_dev, stat.st_ino]:
                raise ValueError(f"Hard link outside selected files: {rel}")
    return dict(version=1, elements=groups, image_to_elements=images), len(counts)


def change(root, groups, detach):
    # Stage on the same volume. Failure leaves each path at either the original
    # or a byte-identical replacement. A retry skips already completed paths.
    with tempfile.TemporaryDirectory(dir=root) as temp:
        staged = Path(temp) / "replacement"
        for digest, group in groups.items():
            first, *rest = [root / rel for rel in group["paths"]]
            for target in rest:
                if detach:
                    if target.stat().st_nlink == 1:
                        continue
                    shutil.copy2(target, staged)
                else:
                    if first.samefile(target):
                        continue
                    os.link(first, staged)
                content = staged.read_bytes()
                if sha256(content).hexdigest() != digest or content != target.read_bytes():
                    raise ValueError(f"Content changed during processing: {target}")
                for attempt in range(10):
                    try:
                        os.replace(staged, target)
                        break
                    except PermissionError as exc:
                        if getattr(exc, "winerror", None) not in (5, 32) or attempt == 9:
                            raise
                        time.sleep(0.04 * (attempt + 1))


def run(root=ROOT, action="dry-run", expected=None):
    root = root.resolve()
    index, before = scan(root)
    groups = index["elements"]
    total = sum(len(g["paths"]) for g in groups.values())
    if expected is not None and total != expected:
        raise ValueError(f"Expected {expected} paths, found {total}")
    index_dir = root / "_index"
    if index_dir.resolve() != index_dir:
        raise ValueError("Unsafe index directory")
    after = before
    if action in {"apply", "detach"}:
        index_dir.mkdir(exist_ok=True)
        change(root, groups, action == "detach")
        verified, after = scan(root)
        if verified != index or after != (total if action == "detach" else len(groups)):
            raise ValueError("Element verification failed")
        with tempfile.TemporaryDirectory(dir=index_dir) as temp:
            path = Path(temp) / "elements.json"
            path.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(path, index_dir / path.name)
    return dict(action=action, templates=len({p.split("/")[0] for g in groups.values() for p in g["paths"]}),
                instances=total, unique=len(groups), files_before=before, files_after=after,
                duplicate_groups=sum(len(g["paths"]) > 1 for g in groups.values()),
                duplicate_bytes=sum((len(g["paths"]) - 1) * g["bytes"] for g in groups.values()),
                image_references=sum(len(g["images"]) * len(g["paths"]) for g in groups.values()),
                unique_images=len(index["image_to_elements"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    for option in ("apply", "detach"):
        mode.add_argument("--" + option, action="store_const", dest="action", const=option)
    parser.add_argument("--expect-count", type=int)
    args = parser.parse_args()
    print(json.dumps(run(action=args.action or "dry-run", expected=args.expect_count)))
