"""Observe main-sequence clicks and the native objects revealed together."""
from collections import defaultdict
from dataclasses import dataclass
import hashlib
import re

P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def _key(text):
    return hashlib.sha256("".join(text.split()).casefold().encode()).hexdigest()


@dataclass(frozen=True)
class _Box:
    name: str
    click: int
    x: int
    y: int
    w: int
    h: int
    text: str


def _boxes(shape, name, click):
    # Native PPT Master groups keep child offsets in slide coordinates.
    for child in shape.iter():
        if child.tag not in (P+"sp", P+"pic", P+"cxnSp"):
            continue
        pos = child.find(f"{P}spPr/{A}xfrm/{A}off")
        size = child.find(f"{P}spPr/{A}xfrm/{A}ext")
        if pos is None or size is None:
            continue
        text = "\n".join("".join(t.text or "" for t in p.iter(A+"t"))
                         for p in child.iter(A+"p")).strip()
        yield _Box(name, click, int(pos.get("x")), int(pos.get("y")),
                   int(size.get("cx")), int(size.get("cy")), text)


def _peer_pair(static, revealed):
    families = {}
    for box in static + revealed:
        match = re.fullmatch(r"(.+?)[-_]?\d+", box.name)
        if match and " " not in box.name:
            prefix = match[1]
            if prefix in families and not families[prefix].click and box.click:
                return [families[prefix].name, box.name]
            families[prefix] = box
    # Flattened siblings lose group names. Look for equal-size, aligned labels.
    for first in static:
        for other in revealed:
            if first.h and first.h == other.h and (first.x == other.x or first.y == other.y):
                return [first.name, other.name]
    return []


def _caption_pair(graphics, revealed):
    for art in graphics:
        for caption in revealed:
            gap = caption.y - art.y - art.h
            if (art.h >= 2 * caption.h and art.w >= caption.h * 2
                    and 0 <= gap <= art.h / 2
                    and abs(art.x + art.w/2 - caption.x - caption.w/2) <= art.w/4):
                return [art.name, caption.name]
    return []


def observe(root, timing):
    if timing is None:
        return {}
    clicks = 0
    entrances = {}
    events = []
    deferred = []
    names = {n.get("id"): n.get("name") for n in root.iter(P+"cNvPr")}
    for row in timing.iter(P+"cTn"):
        kind = row.get("nodeType")
        if kind not in {"clickEffect", "withEffect", "afterEffect"} or not row.get("presetClass"):
            continue
        if any(p.get("nodeType") == "interactiveSeq" for p in row.iterancestors(P+"cTn")):
            continue
        clicks += int(kind == "clickEffect")
        target = row.find(f".//{P}spTgt")
        if target is None:
            continue
        sid = target.get("spid")
        events.append([clicks, names.get(sid), row.get("presetClass")])
        # Native hide/dim behaviors belong to this effect, not the main sequence.
        for behavior in row.findall(f"{P}subTnLst/*/{P}cBhvr"):
            node = behavior.find(P+"cTn")
            child = behavior.find(f"{P}tgtEl/{P}spTgt")
            if (node is not None and node.get("afterEffect") == "1"
                    and node.get("masterRel") == "nextClick"
                    and child is not None and child.get("spid") == sid):
                deferred.append((clicks + 1, names.get(sid)))
        if row.get("presetClass") == "entr":
            entrances.setdefault(sid, clicks)

    boxes = []
    for shape in root.find(f"{P}cSld/{P}spTree"):
        props = shape.find(f"*/{P}cNvPr")
        if props is not None:
            boxes.extend(_boxes(shape, props.get("name", ""), entrances.get(props.get("id"), 0)))
    automatic = {names.get(sid) for sid, n in entrances.items() if n == 0}
    static = [b for b in boxes if b.text and not b.click and b.name != "title"
              and b.name not in automatic]
    revealed = [b for b in boxes if b.text and b.click]
    graphics = [b for b in boxes if not b.click and not b.text and b.name not in automatic]
    lines = defaultdict(list)
    for b in revealed:
        lines[b.click].append(b)
    # A lone label on a substantial card is not an isolated text click.
    micro = [n for n, row in lines.items() if len(row) == 1 and "\n" not in row[0].text
             and len(row[0].text.strip()) < 15 and not any(b.click == n and not b.text for b in boxes)]
    # Short text-only lead and tail sandwiching a dense composite (including
    # paired labels on one line) also fragment a comparison into three clicks.
    for n, row in lines.items():
        if len(row) >= 5 and all(0 < len(lines.get(i, [])) <= 2 and
                all(len(b.text) <= 20 for b in lines[i]) and
                not any(b.click == i and not b.text and b.h > max(t.h for t in lines[i])*2
                        for b in boxes) for i in (n-1, n+1)):
            micro.extend([n-1, n+1])
    top = min((b.y for b in boxes if b.name == "title"), default=0)
    return dict(clicks=clicks, events=events, deferred=deferred, peers=_peer_pair(static, revealed),
                caption=_caption_pair(graphics, revealed), micro=sorted(set(micro)),
                body=any(b.y >= top and not b.text.isdigit() for b in static),
                lines={n: [_key(b.text) for b in row] for n, row in lines.items()})


def lint(slide, chapter, observed):
    if not observed:
        return
    choreography = slide.get("choreography", {})
    def issue(code, detail):
        return dict(code=code, pages=[slide["slide_number"]], detail=detail)

    answers = {_key(a) for a in chapter.get("prediction_answers", [])}
    answer_clicks = set()
    reveals = [b for b in choreography.get("beats", []) if b.get("intent") == "reveal_answer"]
    if len(answers) >= 2 or reveals:
        for beat in reveals:
            if len(beat.get("groups", [])) > 1:
                yield issue("BULK_QUIZ_REVEAL_ERROR", f"click {beat['beat']} reveals multiple answers")
                break
        for n, texts in observed["lines"].items():
            count = len(answers.intersection(texts))
            if count:
                answer_clicks.add(n)
            if count > 1 and not any(len(b.get("groups", [])) > 1 for b in reveals):
                yield issue("BULK_QUIZ_REVEAL_ERROR", f"click {n} reveals {count} answers")
                break
        first = observed["lines"].get(1, [])
        if 1 in answer_clicks and set(first) - answers and not observed["body"]:
            yield issue("BLANK_QUIZ_STAGE0_WARNING", "no prompt before first question and answer")
    else:
        if pair := observed["peers"]:
            yield issue("ASYMMETRIC_CLICK0_PEER_WARNING", f"static and clicked peers: {pair}")
        if pair := observed["caption"]:
            yield issue("GRAPHIC_CAPTION_SPLIT_WARNING", f"static graphic and clicked caption: {pair}")
    exempt = {b["beat"] for b in choreography.get("beats", [])
              if b.get("intent") in {"reveal_answer", "reveal_conclusion"} or "swap_in_place" in b}
    fragments = sorted(set(observed["micro"]) - exempt - answer_clicks)
    if observed["clicks"] > choreography.get("max_clicks", 5) or fragments:
        yield issue("MICRO_CLICK_FRAGMENTATION_WARNING",
                    f"{observed['clicks']} clicks, isolated text at {fragments}")
