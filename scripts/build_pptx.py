#!/usr/bin/env python3
"""Single-entrypoint V7.2 native editable PPTX builder.

Supports:
- SVG -> DrawingML conversion via vendored third_party/ppt_master (read-only)
- Vertical eaVert directory title binding
- Declarative beat choreography & transitions
- Native object slots (charts, tables, videos) via scripts/native_slots.py
- Lossless partial revision of existing PPTX via scripts/opc_preserve.py
- Verbatim speaker notes roundtrip & optional SVG reference backup
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import time
from typing import Any, Callable, Sequence, TypeVar
import uuid
import zipfile
from xml.etree import ElementTree as ET

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jsonschema
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.opc.package import Part
from pptx.oxml import parse_xml
from pptx.oxml.ns import qn
from pptx.util import Emu

from scripts.choreography import compile_groups, validate_unique_timing_ids
from scripts.ppt_master_runtime import (
    REPO_ROOT,
    convert_svgs_to_native_pptx,
    validate_animation_package,
)
from scripts.project_io import replace_with_retry

EMU_PER_PX = 9525
PML_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
SVG_NS = "http://schemas.microsoft.com/office/drawing/2016/SVG/main"
SVG_BLIP_EXT_URI = "{96DAC541-7B7A-43D3-8B79-37D633B846F1}"
SPEC_SCHEMA_PATH = REPO_ROOT / "contracts" / "spec.schema.json"
_SLIDE_XML_RE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")
_TRANSIENT_WINERRORS = frozenset({5, 32, 33})
_T = TypeVar("_T")


def _is_transient_windows_lock(exc: BaseException) -> bool:
    """True for transient Windows AV/indexer file-lock errors (WinError 5/32/33)."""
    if isinstance(exc, PermissionError):
        return True
    return isinstance(exc, OSError) and getattr(exc, "winerror", None) in _TRANSIENT_WINERRORS


def _retry_transient_lock(
    fn: Callable[[], _T],
    *,
    cleanup: Callable[[], None] | None = None,
    delays: Sequence[float] = (0.2, 0.5, 1.0),
) -> _T:
    """Retry transient Windows file-lock errors with short backoff; never mask other errors."""
    for delay in (*delays, None):
        try:
            return fn()
        except OSError as exc:
            if delay is None or not _is_transient_windows_lock(exc):
                raise
            if cleanup is not None:
                try:
                    cleanup()
                except OSError:
                    pass
            time.sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover


class BuildError(Exception):
    """Boundary validation or PPTX assembly failure."""

    def __init__(self, messages: str | Sequence[str]) -> None:
        self.messages = [messages] if isinstance(messages, str) else list(messages)
        super().__init__("\n".join(self.messages))


@dataclass(frozen=True)
class SlidePlan:
    slide_number: int
    preserve_original: bool
    original_slide_index: int | None
    output_svg: str | None
    svg_path: Path | None
    speaker_notes: str | None
    transition: str | None = None
    animation: str | None = None
    transition_duration: float | None = None
    group_animations: dict[str, Any] | None = None
    choreography: dict[str, Any] | None = None
    native_slots: dict[str, Any] | None = None


def parse_slide_selection(spec: str | Sequence[int]) -> list[int]:
    """Parse '1,3-5,2' or an integer sequence into sorted unique positive slide numbers."""
    if isinstance(spec, str):
        numbers: set[int] = set()
        for raw_token in spec.split(","):
            token = raw_token.strip()
            if not token:
                continue
            if "-" in token:
                parts = token.split("-", 1)
                start, end = int(parts[0].strip()), int(parts[1].strip())
                if start < 1 or end < start:
                    raise ValueError(f"Invalid slide range: {token!r}")
                numbers.update(range(start, end + 1))
            else:
                num = int(token)
                if num < 1:
                    raise ValueError(f"Slide number must be >= 1: {token!r}")
                numbers.add(num)
        if not numbers:
            raise ValueError("Slide selection is empty")
        return sorted(numbers)
    result = sorted({int(n) for n in spec})
    if not result or result[0] < 1:
        raise ValueError("Slide selection must contain positive integers")
    return result


def _locate_spec(deck_path: Path) -> Path:
    for name in ("spec.json", "03_spec.json"):
        p = deck_path / name
        if p.is_file():
            return p
    raise BuildError(f"Deck spec not found in {deck_path} (expected spec.json)")


def _locate_slides_dir(deck_path: Path) -> Path:
    for name in ("slides", "04_slides"):
        p = deck_path / name
        if p.is_dir():
            return p
    return deck_path / "slides"


def _default_output_root(deck_path: Path) -> Path:
    if (deck_path / "06_output").is_dir() and not (deck_path / "output").is_dir():
        return deck_path / "06_output"
    return deck_path / "output"


def load_and_validate_spec(spec_path: Path) -> dict[str, Any]:
    spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    schema = json.loads(SPEC_SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(spec), key=lambda e: list(e.path))
    if errors:
        msgs = [f"{'/'.join(str(p) for p in e.path) or '/'}: {e.message}" for e in errors]
        raise BuildError(["spec.json schema validation failed:"] + msgs)
    return spec


def _normalize_notes(text: str | None) -> str | None:
    if not isinstance(text, str):
        return None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _select_slides(
    spec: dict[str, Any], *, slides: str | Sequence[int] | None, pilot: bool
) -> tuple[list[dict[str, Any]], bool]:
    if pilot and slides is not None:
        raise BuildError("Use either --slides or --pilot, not both")
    ordered = sorted(spec["slides"], key=lambda s: int(s["slide_number"]))
    by_num = {int(s["slide_number"]): s for s in ordered}

    if pilot:
        raw_pilots = spec.get("pilot_slides") or []
        # Skip preserve_original slides automatically during pilot selection
        selected_nums = [
            int(n) for n in raw_pilots
            if int(n) in by_num and not by_num[int(n)].get("preserve_original")
        ]
        if not selected_nums:
            selected_nums = [
                int(s["slide_number"]) for s in ordered if not s.get("preserve_original")
            ][:2]
        if not selected_nums:
            raise BuildError("No non-preserved slides available for pilot build")
        return [by_num[n] for n in sorted(set(selected_nums))], True

    if slides is not None:
        nums = parse_slide_selection(slides)
        missing = [n for n in nums if n not in by_num]
        if missing:
            raise BuildError(f"Selected slide(s) missing from spec.json: {missing}")
        return [by_num[n] for n in nums], True

    return ordered, False


def _apply_vertical_titles(slide: Any, svg_path: Path) -> bool:
    """Bind SVG elements with data-writing-mode='vertical-rl' to native OOXML eaVert."""
    root = ET.parse(svg_path).getroot()
    nodes = root.findall(".//{*}text[@data-writing-mode='vertical-rl']")
    if not nodes:
        return False
    changed = False
    for node in nodes:
        node_id = node.get("id")
        if not node_id:
            continue
        matches = [s for s in slide.shapes if s.name == node_id]
        if not matches:
            continue
        shape = matches[0]
        if node.get("data-slot-rect"):
            rect = json.loads(node.get("data-slot-rect", "[]"))
            if len(rect) == 4:
                shape.left, shape.top, shape.width, shape.height = (round(float(v) * EMU_PER_PX) for v in rect)
        frame = shape.text_frame
        if node.get("data-padding"):
            pad = json.loads(node.get("data-padding", "[]"))
            if len(pad) == 4:
                frame.margin_top, frame.margin_right, frame.margin_bottom, frame.margin_left = (
                    round(float(v) * EMU_PER_PX) for v in pad
                )
        frame.word_wrap = True
        frame.auto_size = MSO_AUTO_SIZE.NONE
        frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        if frame.paragraphs:
            frame.paragraphs[0].alignment = PP_ALIGN.CENTER
        body_pr = shape.element.find(".//" + qn("a:bodyPr"))
        if body_pr is not None:
            body_pr.set("vert", "eaVert")
            changed = True
    return changed


def _finalize_notes_and_vertical(pptx_path: Path, plans: Sequence[SlidePlan]) -> int:
    prs = Presentation(str(pptx_path))
    if len(prs.slides) != len(plans):
        raise BuildError(f"Assembled deck has {len(prs.slides)} slide(s), expected {len(plans)}")
    changed = False
    for plan, slide in zip(plans, prs.slides):
        if plan.svg_path and plan.svg_path.is_file():
            changed |= _apply_vertical_titles(slide, plan.svg_path)
        expected = _normalize_notes(plan.speaker_notes)
        if expected:
            frame = slide.notes_slide.notes_text_frame
            if frame.text != expected:
                frame.text = expected
                changed = True
    if changed:
        prs.save(str(pptx_path))

    written = 0
    verified = Presentation(str(pptx_path))
    for plan, slide in zip(plans, verified.slides):
        expected = _normalize_notes(plan.speaker_notes)
        if not expected:
            continue
        actual = slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else ""
        if actual != expected:
            raise BuildError(f"Speaker notes mismatch on slide {plan.slide_number}")
        written += 1
    return written


def _resolve_motion_options(
    spec: dict[str, Any], plans: Sequence[SlidePlan], *, motion: bool
) -> tuple[str | None, float, str | None, str, dict[str, Any] | None, bool, float]:
    if not motion:
        return None, 0.4, None, "after-previous", None, False, 0.15
    raw_motion = spec.get("motion")
    has_spec_motion = isinstance(raw_motion, dict)
    has_slide_motion = any(
        p.transition or p.animation or p.transition_duration or p.group_animations or p.choreography
        for p in plans
    )
    if not has_spec_motion and not has_slide_motion:
        return None, 0.4, None, "after-previous", None, False, 0.15

    cfg = raw_motion if has_spec_motion else {}
    def_trans = str(cfg.get("default_transition", "fade")) if has_spec_motion else "none"
    trans_dur = float(cfg.get("transition_duration", 0.4))
    def_anim = str(cfg.get("default_animation", "none")) if has_spec_motion else "none"
    anim_trig = str(cfg.get("animation_trigger", "after-previous"))
    stagger = float(cfg.get("animation_stagger", 0.15))

    overrides: dict[str, dict[str, Any]] = {}
    active = False
    for plan in plans:
        if plan.svg_path is None:
            continue
        scfg: dict[str, Any] = {}
        tcfg: dict[str, Any] = {}
        if plan.transition is not None:
            tcfg["effect"] = plan.transition
        if plan.transition_duration is not None:
            tcfg["duration"] = float(plan.transition_duration)
            if "effect" not in tcfg and def_trans != "none":
                tcfg["effect"] = def_trans
        if tcfg:
            scfg["transition"] = tcfg
        if plan.animation is not None:
            scfg["animation"] = {"effect": plan.animation}
        if plan.choreography:
            anchors = [n.get("id") for n in ET.parse(plan.svg_path).getroot()]
            scfg["groups"] = compile_groups(plan.choreography, anchors)
            scfg["animation"] = {"effect": "none"}
        elif plan.group_animations:
            scfg["groups"] = {str(k): dict(v) for k, v in plan.group_animations.items()}
        if scfg:
            overrides[plan.svg_path.stem] = scfg
        if (plan.transition or def_trans) != "none" or (plan.animation or def_anim) != "none" or plan.group_animations or plan.choreography:
            active = True

    anim_config = {"version": 1, "slides": overrides} if overrides else None
    return (
        None if def_trans == "none" else def_trans,
        trans_dur,
        None if def_anim == "none" else def_anim,
        anim_trig,
        anim_config,
        active,
        stagger,
    )


def inspect_pptx(pptx_path: str | Path) -> dict[str, Any]:
    """Return structural metrics proving native editability (text, charts, tables, videos)."""
    path = Path(pptx_path)
    prs = Presentation(str(path))
    sw, sh = int(prs.slide_width or 0), int(prs.slide_height or 0)
    total_text = total_non_pic = total_pic = total_full_raster = 0
    total_charts = total_tables = total_videos = 0

    for slide in prs.slides:
        texts: list[str] = []
        non_pic = pic = full_canvas = 0
        slide_charts = slide_tables = slide_videos = 0

        def walk(shapes) -> None:
            nonlocal non_pic, pic, full_canvas, slide_charts, slide_tables, slide_videos
            for shape in shapes:
                if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                    non_pic += 1
                    walk(shape.shapes)
                    continue
                if shape.shape_type == MSO_SHAPE_TYPE.MEDIA:
                    slide_videos += 1
                    non_pic += 1
                elif getattr(shape, "has_chart", False):
                    slide_charts += 1
                    non_pic += 1
                elif getattr(shape, "has_table", False):
                    slide_tables += 1
                    non_pic += 1
                elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                    pic += 1
                    if sw > 0 and sh > 0 and int(shape.width) >= 0.9 * sw and int(shape.height) >= 0.9 * sh:
                        full_canvas += 1
                else:
                    non_pic += 1
                if getattr(shape, "has_text_frame", False):
                    txt = shape.text_frame.text.strip()
                    if txt:
                        texts.append(txt)

        walk(slide.shapes)
        if len(texts) < 2 and slide_charts == 0 and slide_tables == 0 and slide_videos == 0:
            total_full_raster += full_canvas
        total_text += len(texts)
        total_non_pic += non_pic
        total_pic += pic
        total_charts += slide_charts
        total_tables += slide_tables
        total_videos += slide_videos

    return {
        "pptx_path": str(path),
        "slide_count": len(prs.slides),
        "total_text_shapes": total_text,
        "total_non_picture_shapes": total_non_pic,
        "total_picture_shapes": total_pic,
        "total_charts": total_charts,
        "total_tables": total_tables,
        "total_videos": total_videos,
        "full_page_raster_images": total_full_raster,
        "is_native_editable": total_non_pic > 0 and total_full_raster == 0,
    }


def _inspect_motion_counts(pptx_path: Path) -> tuple[int, int]:
    t_tag, tim_tag, ctn_tag = f"{{{PML_NS}}}transition", f"{{{PML_NS}}}timing", f"{{{PML_NS}}}cTn"
    transitions = animated = 0
    with zipfile.ZipFile(pptx_path) as zf:
        for name in sorted(zf.namelist()):
            if not _SLIDE_XML_RE.match(name):
                continue
            root = ET.fromstring(zf.read(name))
            if root.find(f".//{t_tag}") is not None:
                transitions += 1
            tim = root.find(f".//{tim_tag}")
            if tim is not None and any(e.tag == ctn_tag and e.get("presetClass") is not None for e in tim.iter()):
                animated += 1
    return transitions, animated


def _build_svg_backup(plans: Sequence[SlidePlan], out_path: Path, width_px: int, height_px: int) -> None:
    from PIL import Image

    prs = Presentation()
    prs.slide_width = Emu(int(width_px * EMU_PER_PX))
    prs.slide_height = Emu(int(height_px * EMU_PER_PX))
    blank = prs.slide_layouts[6]
    package = prs.part.package
    for plan in plans:
        if not plan.svg_path or not plan.svg_path.is_file():
            continue
        slide = prs.slides.add_slide(blank)
        buf = io.BytesIO()
        Image.new("RGB", (320, 180), "#F8FAFC").save(buf, format="PNG")
        pic = slide.shapes.add_picture(io.BytesIO(buf.getvalue()), 0, 0, width=prs.slide_width, height=prs.slide_height)
        part = Part(package.next_partname("/ppt/media/svg%d.svg"), "image/svg+xml", package, plan.svg_path.read_bytes())
        rid = slide.part.relate_to(part, RT.IMAGE)
        blip = pic._element.find(".//" + qn("a:blip"))
        if blip is not None:
            blip.append(
                parse_xml(
                    f'<a:extLst xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                    f'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                    f'xmlns:asvg="{SVG_NS}"><a:ext uri="{SVG_BLIP_EXT_URI}">'
                    f'<asvg:svgBlip r:embed="{rid}"/></a:ext></a:extLst>'
                )
            )
    prs.save(str(out_path))


def _scan_leftover_build_dirs(output_dir: Path) -> list[str]:
    """Report any leftover .pptx-build-* directories in output_dir without deleting them."""
    if not output_dir.is_dir():
        return []
    return sorted(child.name for child in output_dir.glob(".pptx-build-*") if child.is_dir())


def build_deck(
    deck_dir: str | Path,
    *,
    slides: str | Sequence[int] | None = None,
    pilot: bool = False,
    output: str | Path | None = None,
    backup: bool = False,
    motion: bool = True,
    verbose: bool = False,
) -> dict[str, Any]:
    """Assemble an editable native PPTX from a V7.2 deck workspace."""
    deck_path = Path(deck_dir).expanduser().resolve()
    if not deck_path.is_dir():
        raise BuildError(f"Deck directory not found: {deck_path}")

    spec = load_and_validate_spec(_locate_spec(deck_path))
    selected_entries, partial = _select_slides(spec, slides=slides, pilot=pilot)
    slides_dir = _locate_slides_dir(deck_path)

    plans: list[SlidePlan] = []
    for entry in selected_entries:
        preserve = bool(entry.get("preserve_original"))
        out_svg = entry.get("output_svg")
        svg_path = (slides_dir / out_svg) if out_svg else None
        if not preserve and (svg_path is None or not svg_path.is_file()):
            raise BuildError(f"Slide {entry['slide_number']}: SVG file missing ({svg_path})")
        plans.append(
            SlidePlan(
                slide_number=int(entry["slide_number"]),
                preserve_original=preserve,
                original_slide_index=int(entry["original_slide_index"]) if entry.get("original_slide_index") else None,
                output_svg=out_svg,
                svg_path=svg_path,
                speaker_notes=entry.get("speaker_notes"),
                transition=entry.get("transition"),
                animation=entry.get("animation"),
                transition_duration=entry.get("transition_duration"),
                group_animations=entry.get("group_animations"),
                choreography=entry.get("choreography"),
                native_slots=entry.get("native_slots"),
            )
        )

    out_root = _default_output_root(deck_path)
    if output is not None:
        primary_path = Path(output).expanduser().resolve()
    else:
        name = "pilot.pptx" if pilot else "preview.pptx" if partial else "deck.pptx"
        primary_path = (out_root / name).resolve()
    primary_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path = primary_path.with_name(f"{primary_path.stem}_svg_backup.pptx") if backup else None

    token = uuid.uuid4().hex[:12]
    temp_deck = primary_path.with_name(f".{primary_path.stem}.{token}.tmp.pptx")
    temp_rebuilt = primary_path.with_name(f".{primary_path.stem}.{token}.rebuilt.pptx")
    try:
        rebuilt_plans = [p for p in plans if not p.preserve_original]
        preserved_plans = [p for p in plans if p.preserve_original]

        if preserved_plans and not spec.get("source_pptx"):
            raise BuildError("preserve_original slides require top-level source_pptx in spec.json")

        target_for_svg = temp_rebuilt if preserved_plans else temp_deck
        notes_written = 0
        slot_summary: dict[str, Any] = {"charts": 0, "tables": 0, "videos": 0}
        motion_enabled = False

        if rebuilt_plans:
            notes_map = {
                p.svg_path.stem: _normalize_notes(p.speaker_notes)
                for p in rebuilt_plans
                if p.svg_path and _normalize_notes(p.speaker_notes)
            }
            m_trans, m_dur, m_anim, m_trig, m_cfg, motion_enabled, m_stagger = _resolve_motion_options(
                spec, rebuilt_plans, motion=motion
            )
            mkw = {"animation_stagger": m_stagger} if motion_enabled else {}
            _retry_transient_lock(
                lambda: convert_svgs_to_native_pptx(
                    [p.svg_path for p in rebuilt_plans if p.svg_path is not None],
                    target_for_svg,
                    resource_root=slides_dir,
                    notes=notes_map or None,
                    transition=m_trans,
                    transition_duration=m_dur,
                    animation=m_anim,
                    animation_trigger=m_trig,
                    animation_config=m_cfg,
                    **mkw,
                    verbose=verbose,
                    spec_fonts=spec["theme"].get("fonts"),
                    image_optimize=False,
                ),
                cleanup=lambda: target_for_svg.unlink(missing_ok=True),
            )
            notes_written = _retry_transient_lock(
                lambda: _finalize_notes_and_vertical(target_for_svg, rebuilt_plans)
            )

            # Slice 2 hook: inject native charts, tables, videos if declared
            if any(p.native_slots for p in rebuilt_plans):
                from scripts.native_slots import inject_native_slots

                slot_summary = inject_native_slots(
                    target_for_svg,
                    rebuilt_plans,
                    deck_dir=deck_path,
                    theme=spec["theme"],
                )

            if motion_enabled:
                timing_errs = validate_unique_timing_ids(target_for_svg)
                if timing_errs:
                    raise BuildError(timing_errs)
                if slot_summary.get("videos", 0) == 0:
                    validate_animation_package(target_for_svg)

        preserve_report: dict[str, Any] | None = None
        if preserved_plans:
            from scripts.opc_preserve import merge_preserved_deck

            src_info = spec["source_pptx"]
            src_pptx = (deck_path / src_info["path"]).resolve()
            preserve_report = merge_preserved_deck(
                source_pptx=src_pptx,
                rebuilt_pptx=target_for_svg if rebuilt_plans else None,
                plans=plans,
                output_pptx=temp_deck,
                expected_source_sha256=src_info.get("sha256"),
            )

        info = inspect_pptx(temp_deck)
        transitions_applied, animated_slides = _inspect_motion_counts(temp_deck)
        replace_with_retry(temp_deck, primary_path)

        if backup_path is not None:
            _build_svg_backup(
                rebuilt_plans, backup_path, int(spec["canvas"]["width_px"]), int(spec["canvas"]["height_px"])
            )

        leftover_build_dirs = _scan_leftover_build_dirs(primary_path.parent)
        report: dict[str, Any] = {
            "ok": True,
            "pptx_path": str(primary_path),
            "backup_path": str(backup_path) if backup_path else None,
            "slide_count": info["slide_count"],
            "slides_built": [p.slide_number for p in plans],
            "preserved_slides": [p.slide_number for p in preserved_plans],
            "notes_written": notes_written,
            "native_slots": slot_summary,
            "is_native_editable": info["is_native_editable"],
            "transitions_applied": transitions_applied,
            "animated_slides": animated_slides,
            "metrics": info,
            "leftover_build_dirs": leftover_build_dirs,
        }
        if preserve_report is not None:
            report["opc_preserve"] = preserve_report
        return report
    finally:
        for tmp in (temp_deck, temp_rebuilt):
            if tmp.exists():
                try:
                    _retry_transient_lock(lambda p=tmp: p.unlink(missing_ok=True), delays=(0.1, 0.3))
                except OSError:
                    pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deck_dir", type=Path, help="Deck directory containing spec.json and slides/")
    grp = parser.add_mutually_exclusive_group()
    grp.add_argument("--slides", help="Slide numbers/ranges, e.g. 1,3-5")
    grp.add_argument("--pilot", action="store_true", help="Build pilot_slides only")
    parser.add_argument("--output", type=Path, help="Explicit output .pptx path")
    parser.add_argument("--backup", action="store_true", help="Also write SVG reference backup .pptx")
    parser.add_argument("--no-motion", action="store_true", help="Disable transitions and animations")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = build_deck(
            args.deck_dir,
            slides=args.slides,
            pilot=args.pilot,
            output=args.output,
            backup=args.backup,
            motion=not args.no_motion,
            verbose=args.verbose and not args.json,
        )
    except Exception as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Built {report['slide_count']} slide(s): {report['pptx_path']}")
        if report.get("leftover_build_dirs"):
            print(
                f"WARN: leftover .pptx-build-* dir(s) in {Path(report['pptx_path']).parent}: "
                + ", ".join(report["leftover_build_dirs"]),
                file=sys.stderr,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
