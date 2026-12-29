"""Deck-wide layout budgets for declared plans and legacy SVG evidence."""
from collections import defaultdict
from math import log2
import re

from lxml import etree

from scripts.contract_checks import library_root


def template_warnings(path, outline, templates_root=None):
    """Measure selected originals against the library, excluding navigation and covers."""
    strategy = outline.get("visual_strategy")
    slides = outline.get("slides")
    if not isinstance(strategy, dict) or not isinstance(slides, list):
        return
    used, structural = defaultdict(set), defaultdict(set)
    for duty in strategy.get("template_duties") or []:
        if not isinstance(duty, dict) or not isinstance(duty.get("source"), dict):
            continue
        source = duty["source"]
        name, key = source.get("template_id"), source.get("layout_id")
        if not isinstance(name, str) or not isinstance(key, str):
            continue
        for n in duty.get("target_slides") or []:
            if type(n) is int and 1 <= n <= len(slides) and isinstance(slides[n-1], dict):
                nav = slides[n-1].get("page_type") in ("cover", "toc", "section_divider", "ending")
                (structural if nav else used)[name].add(key)
    if not used and not structural:
        return
    root = (templates_root or library_root(path.parent)).resolve()
    for name in sorted(used.keys() | structural.keys()):
        folder = (root / name / "layouts").resolve()
        if folder.parent.parent != root or folder.parent.name != name:
            continue
        available = {p.stem.removeprefix("layout_") for p in folder.glob("layout_*.svg")}
        available -= structural[name] - used[name]
        unused = sorted(available - used[name])
        reasons = {r["layout_id"]: r["reason"] for r in strategy.get("discarded_layouts") or []
                   if isinstance(r, dict) and r.get("template_id") == name
                   and isinstance(r.get("layout_id"), str) and str(r.get("reason") or "").strip()}
        missing = [k for k in unused if k not in reasons]
        if missing and len(available & used[name]) < .4 * len(available):
            yield dict(file=str(path), path="$.visual_strategy.discarded_layouts",
                       code="LAYOUT_UNUSED", unused=unused, template_id=name, missing=missing,
                       message=f"{name} uses <40% of content layouts. Explain unused {missing} at Gate 1.")


def _geometry(folder, filename):
    """Identify repeated visual anchors in normalized coordinates, independent of copy and IDs."""
    if not isinstance(filename, str) or not re.fullmatch(r"[^/\\:]+\.svg", filename):
        return None
    try:
        source = (folder / filename).resolve()
        if source.parent != folder.resolve():
            return None
        root = etree.parse(str(source), etree.XMLParser(resolve_entities=False)).getroot()
        _, _, w, h = map(float, root.get("viewBox", "").replace(",", " ").split())
        lines = [(float(l.get("x1", 0))/w, float(l.get("y1", 0))/h,
                  float(l.get("x2", 0))/w, float(l.get("y2", 0))/h) for l in root.iter("{*}line")]
        if (any(abs(x-.5)<.08 and abs(x-u)<.01 and abs(y-v)>.45 for x,y,u,v in lines)
                and any(abs(y-.55)<.12 and abs(y-v)<.01 and abs(x-u)>.6 for x,y,u,v in lines)):
            return "interactive_scenario_grid"
        circles = [(float(c.get("cx", 0))/w, float(c.get("cy", 0))/h)
                   for c in root.iter("{*}circle") if float(c.get("r", 0)) > .12*h]
        if any(all(any(abs(x-center)<.1 and abs(y-row)<.05 for x,y in circles)
                   for center in (.2,.5,.8)) for _,row in circles):
            return "three_column_badges"
        anchors = [(float(t.get("x", 0))/w, float(t.get("y", 0))/h) for t in root.iter("{*}text")]
        cards = [(float(r.get("x", 0))/w, float(r.get("y", 0))/h, float(r.get("width", 0))/w)
                 for r in root.iter("{*}rect") if float(r.get("height", 0)) > .1*h]
        if any(.35 < width < .5 and abs(width-other) < .03 and abs(y-v) < .02
               and abs(u-x-.5) < .065 for x,y,width in cards for u,v,other in cards):
            return "dual_evidence_compare"
        for _, y in anchors:
            if not .22 < y < .8:
                continue
            row = sorted(x for x, v in anchors if abs(v-y) < .02)
            gaps = [b-a for a, b in zip(row, row[1:])]
            if len(gaps) >= 2 and min(gaps) > .17 and max(gaps) < 1.2 * min(gaps):
                return "horizontal_list"
            if len(row) == 2 and abs(row[1]-row[0]-.5) < .065:
                return "dual_evidence_compare"
            if (len(row) == 4 and row[1] < .5 < row[2]
                    and gaps[1] > 1.3 * max(gaps[0], gaps[2])):
                return "dual_evidence_compare"
    except (OSError, ValueError, ZeroDivisionError, etree.XMLSyntaxError):
        return None


def layout_warnings(path, slides, outline):
    pages = defaultdict(list)
    previous = None
    count = 0

    def warning(code, numbers, message, **details):
        return dict(file=str(path), path="$.slides", code=code, pages=numbers,
                    message=f"{message} (pages {numbers})", **details)

    chapters = outline.get("slides")
    for number, slide in enumerate(slides, 1):
        kind = slide.get("layout_archetype")
        chapter = chapters[number-1] if isinstance(chapters, list) and number <= len(chapters) else {}
        role = chapter.get("page_type") if isinstance(chapter, dict) else None
        # The retrospective counts the closing call to action, excluding cover and navigation.
        if kind in ("cover_hero", "toc_nav", "section_divider") or role in ("cover", "toc", "section_divider"):
            previous = None
            continue
        if slide.get("layout_pattern") == "three_column_badges":
            kind = "three_column_badges"
        elif not kind:
            kind = _geometry(path.parent / "04_slides", slide.get("output_svg"))
        count += 1
        series = slide.get("series_id")
        if kind and isinstance(kind, str):
            pages[kind].append(number)
            if previous and previous[0] == kind and not (series and series == previous[1]):
                yield warning("LAYOUT_ADJACENT", [number-1, number], f"Consecutive {kind}", archetype=kind)
        previous = kind, series

    for kind, numbers in pages.items():
        if len(numbers) * 4 > count:
            yield warning("LAYOUT_SHARE", numbers, f"{kind}: {len(numbers)}/{count} > 25%",
                          archetype=kind, total=count)
        limit = {"interactive_scenario_grid": 1, "three_column_badges": 1,
                 "dual_evidence_compare": 2}.get(kind)
        if limit and len(numbers) > limit:
            yield warning("LAYOUT_CAP", numbers, f"{kind} exceeds {limit}", archetype=kind)
    if count >= 10 and pages:
        known = sum(map(len, pages.values()))
        entropy = -sum(len(ns)/known * log2(len(ns)/known) for ns in pages.values())
        if len(pages) < 5 or entropy + 1e-9 < log2(5):
            yield warning("LAYOUT_ENTROPY", sorted(n for ns in pages.values() for n in ns),
                          f"{len(pages)} archetypes, {entropy:.2f} bits across {known}/{count} pages. "
                          "Aim for five equally represented archetypes.", entropy_bits=entropy)
