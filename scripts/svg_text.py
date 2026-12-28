"""Early native text diagnostics for the SVG boundary. Never rewrite the input."""

from collections import defaultdict
import re

from lxml import etree

if __package__:
    from .native_runs import MIN_PT
    from .ppt_master_runtime import ensure_ppt_master_on_path
else:
    from native_runs import MIN_PT
    from ppt_master_runtime import ensure_ppt_master_on_path


def _chain(node):
    while node is not None:
        yield node
        node = node.getparent()


def _inherited(node, name):
    return next((a.get(name).strip() for a in _chain(node) if name in a.attrib), "")


def _label(node):
    return _inherited(node, "id") or _inherited(node, "data-block-id") or f"line {node.sourceline}"


def _anchors(style):
    for part in style.split(";"):
        prop, sep, value = part.partition(":")
        if sep and prop.strip().lower() == "text-anchor":
            yield value.strip()


def _stylesheet_anchors(root):
    """Check only declarations actually targeting a text object or its ancestors."""
    rules = []
    for style in root.iter("{*}style"):
        css = re.sub(r"/\*.*?\*/", "", "".join(style.itertext()), flags=re.S)
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            for value in _anchors(body):
                rules.append((selector, re.sub(r"\s*!important$", "", value, flags=re.I)))
    if not rules:
        return
    # Use the project's XML/CSS selector engine only for embedded anchor rules.
    # Matching by document order also works for anonymous groups and repeated IDs.
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(etree.tostring(root, encoding="unicode"), "xml")
    elements = {id(tag): elem for tag, elem in zip(soup.find_all(True), root.iter(etree.Element))}
    for selector, value in rules:
        try:
            targets = soup.select(selector)
        except (SyntaxError, NotImplementedError):
            continue
        for tag in targets:
            if id(tag) in elements:
                yield elements[id(tag)], value


def _declared_anchors(root, items):
    for item in items:
        node = item["node"]
        if "text-anchor" in node.attrib:
            yield node, node.get("text-anchor")
        for value in _anchors(node.get("style", "")):
            yield node, value
    yield from _stylesheet_anchors(root)


def _sentences(content):
    if isinstance(content, str):
        yield "".join(content.split())
    elif isinstance(content, list):
        for value in content:
            yield from _sentences(value)
    elif isinstance(content, dict):
        for key, value in content.items():
            if key not in {"notes", "speaker_notes", "evidence"}:
                yield from _sentences(value)


def _split_bodies(frames, slide):
    """A block can contain several independent values. Only flag an exact split."""
    by_block = defaultdict(list)
    for frame in frames:
        block = _inherited(frame, "data-block-id")
        role = _inherited(frame, "data-text-role").lower()
        text = "".join("".join(frame.itertext()).split())
        if text and block and role in {"", "body"}:
            by_block[block].append((frame, text))
    for block in slide.get("blocks", []):
        if block.get("kind") not in {"text_card", "bullet_list", "quote"}:
            continue
        key = block.get("block_id")
        rows = by_block.get(key, [])
        if len(rows) < 2:
            continue
        for sentence in dict.fromkeys(_sentences(block["content"])):
            if not sentence or any(sentence in part for _, part in rows):
                continue
            for start, (first, part) in enumerate(rows):
                if not sentence.startswith(part):
                    continue
                combined = part
                for last, more in rows[start + 1:]:
                    combined += more
                    if not sentence.startswith(combined):
                        break
                    if combined == sentence:
                        yield first, "TEXT_SEGMENT", (
                            f"Block {key!r} splits one content value between {_label(first)!r} "
                            f"and {_label(last)!r}. Keep one <text> with direct <tspan> lines.")
                        break


def conversion_issues(root, items, slide):
    frames = [it["node"] for it in items if it["tag"] == "text"]
    if not frames:
        return
    # The native converter checks every declaration, even one later overridden.
    owners = {}
    for frame in frames:
        for ancestor in _chain(frame):
            owners.setdefault(ancestor, frame)
        for child in frame.iterdescendants("{*}tspan"):
            owners[child] = frame
            if child.getparent() is frame:
                continue
            ensure_ppt_master_on_path()
            from svg_finalize.flatten_tspan import _positional_tspan_attribute
            position = _positional_tspan_attribute(child)
            if position:
                yield child, "TEXT_SEGMENT", (
                    f"{_label(frame)!r} cannot export nested <tspan> with {position}. "
                    "Move x/y/non-zero dy to a direct child of <text>.")
    for target, value in _declared_anchors(root, items):
        if target not in owners:
            continue
        frame = owners[target]
        if target is not frame and etree.QName(target).localname == "tspan":
            yield target, "TEXT_ANCHOR", (
                f"{_label(frame)!r} cannot export text-anchor={value!r} on <tspan>. "
                "Place it on <text> or the parent group.")
        elif value not in {"start", "middle", "end"}:
            yield frame, "TEXT_ANCHOR", (
                f"{_label(frame)!r} cannot export text-anchor={value!r} from "
                f"{_label(target)!r}. Expected start, middle or end.")
    if slide:
        yield from _split_bodies(frames, slide)


def readability_hints(items, length):
    """Only project explicit role declarations. The package audit remains decisive."""
    for item in items:
        if item["tag"] not in {"text", "tspan"} or item["opacity"] == 0:
            continue
        node = item["node"]
        if not ((node.text or "").strip() or any((c.tail or "").strip() for c in node)):
            continue
        role = _inherited(node, "data-text-role").lower().replace("-", "_")
        size = length(item.get("size"))
        floor = MIN_PT.get(role, 12)
        if role and size and size * .75 < floor:
            yield node, (f"{_label(node)!r} {role} projects to {size * .75:g} pt "
                         f"below {floor} pt. Reflow and check native runs after export.")
