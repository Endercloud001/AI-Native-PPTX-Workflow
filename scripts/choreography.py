"""Declarative slide choreography compiler, motion linter, and safe <p:timing> video merger."""
from __future__ import annotations

from copy import deepcopy
from typing import Any
from xml.etree import ElementTree as ET

from lxml import etree as LET

PML_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
P = f"{{{PML_NS}}}"


def compile_groups(choreography: dict[str, Any], anchors: list[str] | None = None) -> dict[str, Any]:
    """Compile declarative beats into native ppt_master group animation directives."""
    visible = set(choreography["stage_0_visible"])
    targets = set(visible)
    groups: dict[str, Any] = {}
    order = 0
    for index, beat in enumerate(choreography["beats"], 1):
        if beat["beat"] != index:
            raise ValueError(f"expected consecutive beat {index}")
        rows: list[tuple[str, dict[str, Any]]] = []
        if swap := beat.get("swap_in_place"):
            old = swap["out"]
            if old not in visible:
                raise ValueError(f"beat {index}: cannot replace invisible {old}")
            visible.remove(old)
            rows.append((old, {"effect": "exit_fade"}))
            incoming = [swap["in"]]
        else:
            incoming = beat["groups"]
        effect: dict[str, Any] = {"effect": beat.get("effect", "entrance_wipe" if swap else "entrance_fade")}
        for key in ("effect_options", "after_effect"):
            if key in beat:
                effect[key] = beat[key]
        for name in incoming:
            if name in targets:
                raise ValueError(f"beat {index}: duplicate entrance for {name}")
            targets.add(name)
            visible.add(name)
            rows.append((name, effect))
        for offset, (name, config) in enumerate(rows):
            order += 1
            groups.setdefault(name, {"effects": []})["effects"].append(
                dict(config, order=order, trigger="with-previous" if offset else "on-click")
            )
    if anchors is not None:
        invalid = sorted(name for name in targets if anchors.count(name) != 1)
        if invalid:
            raise ValueError(f"missing or ambiguous top-level SVG targets: {invalid}")
    return groups


def expected_events(choreography: dict[str, Any]) -> list[list[Any]]:
    """Ordered [click, SVG id, preset class] rows for verifying native playback."""
    rows: list[list[Any]] = []
    for beat in choreography["beats"]:
        n = beat["beat"]
        if swap := beat.get("swap_in_place"):
            rows.extend([[n, swap["out"], "exit"], [n, swap["in"], "entr"]])
        else:
            rows.extend([n, name, "entr"] for name in beat["groups"])
    return rows


def count_slide_clicks(slide_element: Any) -> int:
    """Count main-sequence on-click animation triggers in a slide's <p:timing>."""
    timing = slide_element.find(f"{P}timing")
    if timing is None:
        return 0
    clicks = 0
    for ctn in timing.iter(f"{P}cTn"):
        if ctn.get("nodeType") == "clickEffect" and ctn.get("presetClass"):
            clicks += 1
    return clicks


def renumber_timing_ids(timing_el: LET._Element) -> int:
    """Assign globally unique sequential ``id`` attributes to every ``<p:cTn>`` inside ``timing_el``."""
    counter = 0
    for ctn in timing_el.iter(f"{P}cTn"):
        counter += 1
        ctn.set("id", str(counter))
    return counter


def merge_video_timing(
    slide_el: LET._Element,
    video_spid: int,
    *,
    play_mode: str = "on_click",
    loop: bool = False,
    mute: bool = False,
) -> LET._Element:
    """Ensure a single valid ``<p:timing>`` on ``slide_el`` merging existing animations with a video media node.

    Guarantees:
    - Exactly one ``<p:timing>`` element on the slide (merges duplicates if ``add_movie`` created a second one).
    - Preserves existing main-sequence animations intact.
    - Configures ``play_mode`` (``on_click`` vs ``auto``), ``loop`` (``repeatCount="indefinite"``), and ``mute`` (``vol="0"``).
    - Renumbers every ``<p:cTn id="...">`` so IDs are 100% unique within the slide.
    """
    timings = slide_el.findall(f"{P}timing")
    if not timings:
        timing = LET.SubElement(slide_el, f"{P}timing")
        tn_lst = LET.SubElement(timing, f"{P}tnLst")
        par = LET.SubElement(tn_lst, f"{P}par")
        root_ctn = LET.SubElement(par, f"{P}cTn", id="1", dur="indefinite", restart="never", nodeType="tmRoot")
        child_lst = LET.SubElement(root_ctn, f"{P}childTnLst")
    else:
        timing = timings[0]
        # Merge any duplicate <p:timing> nodes (e.g. produced by python-pptx add_movie)
        root_ctn = timing.find(f"{P}tnLst/{P}par/{P}cTn")
        if root_ctn is None:
            tn_lst = timing.find(f"{P}tnLst")
            if tn_lst is None:
                tn_lst = LET.SubElement(timing, f"{P}tnLst")
            par = LET.SubElement(tn_lst, f"{P}par")
            root_ctn = LET.SubElement(par, f"{P}cTn", id="1", dur="indefinite", restart="never", nodeType="tmRoot")
        child_lst = root_ctn.find(f"{P}childTnLst")
        if child_lst is None:
            child_lst = LET.SubElement(root_ctn, f"{P}childTnLst")
        for extra in timings[1:]:
            extra_children = extra.find(f"{P}tnLst/{P}par/{P}cTn/{P}childTnLst")
            if extra_children is not None:
                for ch in list(extra_children):
                    # Skip duplicate default <p:video> for the same video_spid; we build the canonical one below
                    tgt = ch.find(f".//{P}spTgt")
                    if ch.tag == f"{P}video" and tgt is not None and tgt.get("spid") == str(video_spid):
                        continue
                    child_lst.append(deepcopy(ch))
            slide_el.remove(extra)

    # Remove any existing <p:video> referencing this exact spid before inserting the configured node
    for existing_vid in list(child_lst.findall(f"{P}video")):
        tgt = existing_vid.find(f".//{P}spTgt")
        if tgt is not None and tgt.get("spid") == str(video_spid):
            child_lst.remove(existing_vid)

    # Remove any interactive/auto <p:seq> or <p:par> media trigger referencing this spid
    video_el = LET.SubElement(child_lst, f"{P}video")
    c_media = LET.SubElement(video_el, f"{P}cMediaNode", vol="0" if mute else "80000")
    if mute:
        c_media.set("mute", "1")
    v_ctn = LET.SubElement(c_media, f"{P}cTn", id="999", fill="hold")
    if loop:
        v_ctn.set("repeatCount", "indefinite")
    st_lst = LET.SubElement(v_ctn, f"{P}stCondLst")
    if play_mode == "auto":
        LET.SubElement(st_lst, f"{P}cond", delay="0")
    else:
        cond = LET.SubElement(st_lst, f"{P}cond", evt="onClick", delay="0")
        tgt_el = LET.SubElement(cond, f"{P}tgtEl")
        LET.SubElement(tgt_el, f"{P}spTgt", spid=str(video_spid))
    tgt_el = LET.SubElement(c_media, f"{P}tgtEl")
    LET.SubElement(tgt_el, f"{P}spTgt", spid=str(video_spid))

    renumber_timing_ids(timing)
    return timing


def validate_unique_timing_ids(pptx_bytes_or_path: Any) -> list[str]:
    """Verify every slide in a PPTX has <= 1 <p:timing> and globally unique cTn IDs per slide."""
    import zipfile

    errors: list[str] = []
    with zipfile.ZipFile(pptx_bytes_or_path) as zf:
        for name in sorted(zf.namelist()):
            if not (name.startswith("ppt/slides/slide") and name.endswith(".xml")):
                continue
            root = ET.fromstring(zf.read(name))
            timings = root.findall(f"{P}timing")
            if len(timings) > 1:
                errors.append(f"{name}: found {len(timings)} <p:timing> elements (expected <= 1)")
            if timings:
                ids = [n.get("id") for n in timings[0].iter(f"{P}cTn")]
                if len(ids) != len(set(ids)):
                    errors.append(f"{name}: duplicate <p:cTn id> values: {ids}")
    return errors
