#!/usr/bin/env python3
"""Deterministic single-writer PPTX assembly for the AI Native PPTX workflow.

Public entry points:
    build_deck(deck_dir, ...) -> dict report
    parse_slide_selection("1,2" | "1-3") -> list[int]
    inspect_pptx(path) -> structural metrics for native editability

CLI:
    python scripts/build_pptx.py <deck_dir>
    python scripts/build_pptx.py <deck_dir> --slides 1,2
    python scripts/build_pptx.py <deck_dir> --pilot
    python scripts/build_pptx.py <deck_dir> --allow-unapproved
    python scripts/build_pptx.py <deck_dir> --output path/to/deck.pptx
    python scripts/build_pptx.py <deck_dir> --no-backup --json
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence
from xml.etree import ElementTree as ET

ARTIFACT_ROOT = Path(__file__).resolve().parent.parent
if str(ARTIFACT_ROOT) not in sys.path:
    sys.path.insert(0, str(ARTIFACT_ROOT))

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.opc.package import Part
from pptx.oxml import parse_xml
from pptx.oxml.ns import qn
from pptx.util import Emu

from scripts import contract_versions, motion_audit, release_evidence, plan_validation, svg_validation
from scripts.choreography import compile_groups
from scripts.contract_checks import Issue
from scripts.density import native_density
from scripts.project_io import file_digest, local, read
from scripts.slide_inputs import check_approved_sizes
from scripts.slide_selection import parse_slide_selection
from scripts.native_text import audit_native_text
from scripts.claim_evidence import audit_claims
from scripts.ppt_master_runtime import (
    REPO_ROOT,
    convert_svgs_to_native_pptx,
    validate_animation_package,
)

EMU_PER_PX = 9525
PML_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
SVG_NS = "http://schemas.microsoft.com/office/drawing/2016/SVG/main"
SVG_BLIP_EXT_URI = "{96DAC541-7B7A-43D3-8B79-37D633B846F1}"
DEFAULT_TEMPLATES_ROOT = REPO_ROOT / "templates"
_SLIDE_XML_RE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")


class BuildError(Exception):
    """A boundary validation or assembly failure with human-readable messages."""

    def __init__(self, messages: str | Sequence[str]) -> None:
        if isinstance(messages, str):
            self.messages = [messages]
        else:
            self.messages = list(messages)
        super().__init__("\n".join(self.messages))


@dataclass(frozen=True)
class SlidePlan:
    slide_number: int
    output_svg: str
    svg_path: Path
    speaker_notes: str | None
    transition: str | None = None
    animation: str | None = None
    transition_duration: float | None = None
    group_animations: dict[str, Any] | None = None
    choreography: dict[str, Any] | None = None


def _format_issue(issue: Issue) -> str:
    page = f" slide {issue.slide_number}" if issue.slide_number is not None else ""
    return f"{issue.file}{page} {issue.path} [{issue.code}] {issue.message}"


def _issue_messages(issues: Sequence[Issue]) -> list[str]:
    return [_format_issue(issue) for issue in issues]


def _natural_slide_number(name: str) -> int:
    match = re.search(r"(\d+)", Path(name).stem)
    return int(match.group(1)) if match else 0


def _normalize_notes(text: str | None) -> str | None:
    if not isinstance(text, str):
        return None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _validate_spec_boundary(
    spec_path: Path,
    *,
    check_templates: bool,
    templates_root: Path,
    allow_unapproved: bool,
) -> dict[str, Any]:
    try:
        spec, issues = plan_validation.load_spec(
            spec_path, allow_unapproved=allow_unapproved,
            templates_root=templates_root, check_templates=True if check_templates else None,
        )
    except OSError as exc:
        raise BuildError(f"Cannot read deck spec {spec_path}: {exc}") from exc
    if issues:
        raise BuildError(["Deck spec validation failed:"] + _issue_messages(issues))
    return spec


def _select_slide_entries(
    spec: dict[str, Any],
    *,
    slides: str | Sequence[int] | None,
    pilot: bool,
) -> tuple[list[tuple[int, dict[str, Any]]], bool]:
    if pilot and slides is not None:
        raise BuildError("Use either --slides or --pilot, not both")
    ordered: list[tuple[int, int, dict[str, Any]]] = []
    for entry in spec["slides"]:
        number = int(entry["slide_number"])
        ordered.append(
            (number, _natural_slide_number(entry["output_svg"]), entry)
        )
    ordered.sort(key=lambda item: (item[0], item[1]))

    if pilot:
        try:
            selection = sorted({int(number) for number in spec["pilot_slides"]})
        except (TypeError, ValueError) as exc:
            raise BuildError(f"Invalid pilot_slides in deck spec: {exc}") from exc
        if not selection:
            raise BuildError("pilot_slides must contain at least one slide number")
    elif slides is not None:
        try:
            selection = parse_slide_selection(slides)
        except ValueError as exc:
            raise BuildError(str(exc)) from exc
    else:
        return [(number, entry) for number, _, entry in ordered], False

    by_number = {number: entry for number, _, entry in ordered}
    missing = [number for number in selection if number not in by_number]
    if missing:
        raise BuildError(
            "Selected slide(s) not present in 03_spec.json: "
            + ", ".join(str(number) for number in missing)
        )
    return [(number, by_number[number]) for number in selection], True


def _validate_selected_svgs(
    plans: Sequence[SlidePlan],
    *,
    canvas: dict[str, Any] | None = None, spec=None,
) -> None:
    expected_canvas: tuple[int, int] | None = None
    if canvas is not None:
        expected_canvas = (int(canvas["width_px"]), int(canvas["height_px"]))
    issues: list[Issue] = []
    for plan in plans:
        if not plan.svg_path.is_file():
            issues.append(
                Issue(
                    plan.svg_path,
                    "/",
                    "MISSING_SVG",
                    "Selected slide SVG does not exist",
                    plan.slide_number,
                )
            )
            continue
        try:
            issues.extend(
                svg_validation.validate_svg(plan.svg_path, canvas=expected_canvas, spec=spec)
            )
        except OSError as exc:
            issues.append(
                Issue(
                    plan.svg_path,
                    "/",
                    "IO",
                    str(exc),
                    plan.slide_number,
                )
            )
    if issues:
        raise BuildError(
            ["Selected slide SVG validation failed:"] + _issue_messages(issues)
        )


def _vertical_title(slide, plan, page):
    from scripts.template_measure import directory_page
    from pptx.enum.text import PP_ALIGN, MSO_ANCHOR, MSO_AUTO_SIZE
    nodes = ET.parse(plan.svg_path).findall(".//{*}text[@data-writing-mode='vertical-rl']")
    if not nodes:
        return False
    # Only these pages have passed the exact skeleton comparison in
    # check_layout_svg. Body-page metadata must never relocate native text.
    deck = plan.svg_path.parent.parent
    if (len(nodes) != 1 or nodes[0].get("id") != "toc-title" or not page.get("duty_refs")
            or page["layout_decision"]["mode"] != "selected"
            or not directory_page(deck, read(deck / "02_outline.json"), page)):
        raise BuildError("Vertical writing requires a measured directory title")
    node, = nodes
    shape, = [s for s in slide.shapes if s.name == "toc-title"]
    if shape.text != node.text:
        raise BuildError("Vertical title text changed")
    shape.left, shape.top, shape.width, shape.height = (
        round(v*9525) for v in json.loads(node.get("data-slot-rect")))
    frame = shape.text_frame
    frame.margin_top, frame.margin_right, frame.margin_bottom, frame.margin_left = (
        round(v*9525) for v in json.loads(node.get("data-padding")))
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    frame.paragraphs[0].alignment = PP_ALIGN.CENTER
    shape.element.find(".//" + qn("a:bodyPr")).set("vert", "eaVert")
    return True


def _finalize_deck_notes(pptx_path: Path, plans: Sequence[SlidePlan], spec) -> int:
    """Ensure every requested speaker note is stored verbatim in its notes slide."""
    prs = Presentation(str(pptx_path))
    if len(prs.slides) != len(plans):
        raise BuildError(
            f"Assembled deck has {len(prs.slides)} slide(s), expected {len(plans)}"
        )
    changed = False
    for plan, slide in zip(plans, prs.slides):
        if spec["schema_version"] == contract_versions.CANDIDATE:
            changed |= _vertical_title(slide, plan, spec["slides"][plan.slide_number-1])
        expected = _normalize_notes(plan.speaker_notes)
        if not expected:
            continue
        frame = slide.notes_slide.notes_text_frame
        if frame.text != expected:
            frame.text = expected
            changed = True
    if changed:
        prs.save(str(pptx_path))

    verified = Presentation(str(pptx_path))
    if len(verified.slides) != len(plans):
        raise BuildError(
            "Assembled deck slide count changed after writing speaker notes"
        )
    written = 0
    for plan, slide in zip(plans, verified.slides):
        expected = _normalize_notes(plan.speaker_notes)
        if not expected:
            continue
        if not slide.has_notes_slide:
            raise BuildError(
                f"Speaker notes missing after assembly for slide {plan.slide_number}"
            )
        actual = slide.notes_slide.notes_text_frame.text
        if actual != expected:
            raise BuildError(
                f"Speaker notes mismatch on slide {plan.slide_number}: "
                f"expected {expected!r}, got {actual!r}"
            )
        written += 1
    return written


def _is_full_page_picture(shape: Any, slide_width: int, slide_height: int) -> bool:
    if slide_width <= 0 or slide_height <= 0:
        return False
    try:
        width = int(shape.width)
        height = int(shape.height)
        left = int(shape.left)
        top = int(shape.top)
    except Exception:  # pragma: no cover - malformed shape geometry
        return False
    if width <= 0 or height <= 0:
        return False
    return (
        width >= 0.9 * slide_width
        and height >= 0.9 * slide_height
        and left <= 0.05 * slide_width
        and top <= 0.05 * slide_height
    )


def inspect_pptx(pptx_path: Path, *, scenario: str = "live_talk") -> dict[str, Any]:
    """Return structural metrics proving native editable text and vector shapes."""
    prs = Presentation(str(pptx_path))
    slide_width = int(prs.slide_width or 0)
    slide_height = int(prs.slide_height or 0)
    slide_reports: list[dict[str, Any]] = []
    total_text_shapes = 0
    total_non_picture_shapes = 0
    total_picture_shapes = 0
    total_full_page_rasters = 0
    total_background_images = 0

    for index, slide in enumerate(prs.slides, start=1):
        texts: list[str] = []
        non_picture = 0
        pictures = 0
        full_canvas = 0

        def walk(shapes) -> None:
            nonlocal non_picture, pictures, full_canvas
            for shape in shapes:
                if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                    non_picture += 1
                    walk(shape.shapes)
                    continue
                if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                    pictures += 1
                    if _is_full_page_picture(shape, slide_width, slide_height):
                        full_canvas += 1
                else:
                    non_picture += 1
                if getattr(shape, "has_text_frame", False):
                    text = shape.text_frame.text.strip()
                    if text:
                        texts.append(text)

        walk(slide.shapes)
        # A full-canvas picture on a slide with real native text is a background
        # texture/photo; only text-less slides count as true FM-08 rasterization.
        if len(texts) >= 2:
            full_page = 0
            background = full_canvas
        else:
            full_page = full_canvas
            background = 0
        total_background_images += background
        total_text_shapes += len(texts)
        total_non_picture_shapes += non_picture
        total_picture_shapes += pictures
        total_full_page_rasters += full_page
        slide_reports.append(
            {
                "slide_number": index,
                "text_count": len(texts),
                "density": native_density(slide.element, scenario),
                "motion": motion_audit.native_motion(slide.element),
                "sample_texts": texts[:5],
                "non_picture_shapes": non_picture,
                "picture_shapes": pictures,
                "full_page_raster_images": full_page,
                "background_images": background,
            }
        )

    return {
        "pptx_path": str(pptx_path),
        "slide_count": len(prs.slides),
        "total_text_shapes": total_text_shapes,
        "total_non_picture_shapes": total_non_picture_shapes,
        "total_picture_shapes": total_picture_shapes,
        "full_page_raster_images": total_full_page_rasters,
        "background_images": total_background_images,
        "is_native_editable": (
            total_text_shapes > 0
            and total_non_picture_shapes > 0
            and total_full_page_rasters == 0
        ),
        "slides": slide_reports,
    }


def _hex_rgb(value: Any, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    if isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
        return tuple(int(value[i : i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]
    return fallback


def _fallback_reference_png(
    slide_name: str, theme: dict[str, Any], width_px: int, height_px: int
) -> bytes:
    """Create a small raster fallback for viewers that cannot render embedded SVG."""
    from PIL import Image, ImageDraw

    palette = theme.get("palette", {}) if isinstance(theme, dict) else {}
    bg = _hex_rgb(palette.get("bg_primary"), (248, 250, 252))
    fg = _hex_rgb(palette.get("text_primary"), (15, 23, 42))
    accent = _hex_rgb(palette.get("accent_primary"), (29, 78, 216))
    width = 640
    height = max(1, round(width * height_px / max(1, width_px)))
    image = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(image)
    draw.rectangle([2, 2, width - 3, height - 3], outline=accent, width=4)
    draw.text((24, 24), f"SVG reference: {slide_name}", fill=fg)
    draw.text(
        (24, 48),
        "Embedded vector SVG (view in PowerPoint 2016+)",
        fill=fg,
    )
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _build_svg_reference_backup(
    plans: Sequence[SlidePlan],
    output_path: Path,
    *,
    width_px: int,
    height_px: int,
    theme: dict[str, Any],
) -> None:
    """Write a clean PPTX that embeds each source SVG as a full-slide reference.

    The vendored native converter no longer supports ``use_native_shapes=False``
    and no SVG rasterizer is installed, so the backup embeds the raw SVG bytes
    as a proper OOXML SVG picture with a small PNG fallback plus exact notes.
    """
    prs = Presentation()
    prs.slide_width = Emu(int(width_px * EMU_PER_PX))
    prs.slide_height = Emu(int(height_px * EMU_PER_PX))
    blank_layout = prs.slide_layouts[6]
    package = prs.part.package

    for plan in plans:
        slide = prs.slides.add_slide(blank_layout)
        svg_bytes = plan.svg_path.read_bytes()
        fallback = _fallback_reference_png(
            plan.output_svg, theme, width_px, height_px
        )
        picture = slide.shapes.add_picture(
            io.BytesIO(fallback),
            0,
            0,
            width=prs.slide_width,
            height=prs.slide_height,
        )
        picture.name = f"SVG Reference {plan.slide_number:02d}"

        partname = package.next_partname("/ppt/media/svg%d.svg")
        svg_part = Part(partname, "image/svg+xml", package, svg_bytes)
        svg_rid = slide.part.relate_to(svg_part, RT.IMAGE)
        blip = picture._element.find(".//" + qn("a:blip"))
        if blip is None:
            raise BuildError(
                f"Cannot attach embedded SVG reference to slide {plan.slide_number}"
            )
        ext_xml = (
            f'<a:extLst xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            f'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            f'xmlns:asvg="{SVG_NS}">'
            f'<a:ext uri="{SVG_BLIP_EXT_URI}">'
            f'<asvg:svgBlip r:embed="{svg_rid}"/>'
            f"</a:ext></a:extLst>"
        )
        blip.append(parse_xml(ext_xml))

        expected = _normalize_notes(plan.speaker_notes)
        if expected:
            slide.notes_slide.notes_text_frame.text = expected

    prs.save(str(output_path))


def _verify_backup(backup_path: Path, plans: Sequence[SlidePlan]) -> None:
    prs = Presentation(str(backup_path))
    if len(prs.slides) != len(plans):
        raise BuildError(
            f"SVG reference backup has {len(prs.slides)} slide(s), expected {len(plans)}"
        )
    for plan, slide in zip(plans, prs.slides):
        expected = _normalize_notes(plan.speaker_notes)
        if expected:
            actual = slide.notes_slide.notes_text_frame.text
            if actual != expected:
                raise BuildError(
                    f"SVG reference backup notes mismatch on slide {plan.slide_number}"
                )
    try:
        with zipfile.ZipFile(backup_path) as archive:
            svg_parts = [
                name for name in archive.namelist() if name.lower().endswith(".svg")
            ]
            if len(svg_parts) != len(plans):
                raise BuildError(
                    "SVG reference backup is missing embedded SVG payloads: "
                    f"found {len(svg_parts)}, expected {len(plans)}"
                )
            expected_hashes = {
                hashlib.sha256(plan.svg_path.read_bytes()).hexdigest()
                for plan in plans
            }
            actual_hashes = {
                hashlib.sha256(archive.read(name)).hexdigest() for name in svg_parts
            }
        if expected_hashes != actual_hashes:
            raise BuildError(
                "SVG reference backup payload differs from source slide SVG files"
            )
    except zipfile.BadZipFile as exc:
        raise BuildError(f"SVG reference backup is not a valid PPTX: {exc}") from exc


def _temporary_pptx_path(final_path: Path, token: str) -> Path:
    return final_path.with_name(f".{final_path.stem}.{token}.tmp.pptx")


_DEFAULT_STAGGER = 0.15


def _resolve_motion_options(
    spec: dict[str, Any],
    plans: Sequence[SlidePlan],
    *,
    motion: bool,
) -> tuple[str | None, float, str | None, str, dict[str, Any] | None, bool, float]:
    """Resolve native ppt_master motion arguments from 03_spec.json."""
    if not motion:
        return None, 0.4, None, "after-previous", None, False, _DEFAULT_STAGGER

    raw_motion = spec.get("motion")
    has_spec_motion = isinstance(raw_motion, dict)
    has_slide_motion = any(
        plan.transition is not None
        or plan.animation is not None
        or plan.transition_duration is not None
        or bool(plan.group_animations or plan.choreography)
        for plan in plans
    )
    if not has_spec_motion and not has_slide_motion:
        return None, 0.4, None, "after-previous", None, False, _DEFAULT_STAGGER

    motion_cfg = raw_motion if has_spec_motion else {}
    default_transition = (
        str(motion_cfg.get("default_transition", "fade"))
        if has_spec_motion
        else "none"
    )
    transition_duration = float(motion_cfg.get("transition_duration", 0.4))
    default_animation = (
        str(motion_cfg.get("default_animation", "none"))
        if has_spec_motion
        else "none"
    )
    animation_trigger = str(motion_cfg.get("animation_trigger", "after-previous"))
    animation_stagger = float(motion_cfg.get("animation_stagger", _DEFAULT_STAGGER))

    effective_transition = None if default_transition == "none" else default_transition
    effective_animation = None if default_animation == "none" else default_animation

    slide_overrides: dict[str, dict[str, Any]] = {}
    has_active_motion = False
    for plan in plans:
        slide_cfg: dict[str, Any] = {}
        transition_cfg: dict[str, Any] = {}
        if plan.transition is not None:
            transition_cfg["effect"] = plan.transition
        if plan.transition_duration is not None:
            transition_cfg["duration"] = float(plan.transition_duration)
            if "effect" not in transition_cfg and default_transition != "none":
                transition_cfg["effect"] = default_transition
            if transition_cfg.get("effect", default_transition) == "none":
                transition_cfg.pop("duration")
        if transition_cfg:
            slide_cfg["transition"] = transition_cfg
        if plan.animation is not None:
            slide_cfg["animation"] = {"effect": plan.animation}
        if plan.choreography:
            anchors = [node.get("id") for node in ET.parse(plan.svg_path).getroot()]
            try:
                slide_cfg["groups"] = compile_groups(plan.choreography, anchors)
            except ValueError as exc:
                raise BuildError(f"Slide {plan.slide_number} choreography: {exc}") from exc
            slide_cfg["animation"] = {"effect": "none"}
        elif plan.group_animations:
            slide_cfg["groups"] = {
                str(group_id): dict(group_cfg)
                for group_id, group_cfg in plan.group_animations.items()
            }
        if slide_cfg:
            slide_overrides[plan.svg_path.stem] = slide_cfg

        resolved_transition = (
            plan.transition if plan.transition is not None else default_transition
        )
        resolved_animation = (
            plan.animation if plan.animation is not None else default_animation
        )
        if (
            resolved_transition != "none"
            or resolved_animation != "none"
            or bool(plan.group_animations or plan.choreography)
        ):
            has_active_motion = True

    animation_config = (
        {"version": 1, "slides": slide_overrides} if slide_overrides else None
    )
    return (
        effective_transition,
        transition_duration,
        effective_animation,
        animation_trigger,
        animation_config,
        has_active_motion,
        animation_stagger,
    )


def _inspect_pptx_motion(pptx_path: Path) -> tuple[int, int]:
    """Count slides with <p:transition> and slides with object animations in <p:timing>."""
    transition_tag = f"{{{PML_NS}}}transition"
    timing_tag = f"{{{PML_NS}}}timing"
    ctn_tag = f"{{{PML_NS}}}cTn"
    transitions_applied = 0
    animated_slides = 0
    with zipfile.ZipFile(pptx_path) as archive:
        slide_names = sorted(
            name for name in archive.namelist() if _SLIDE_XML_RE.match(name)
        )
        for name in slide_names:
            root = ET.fromstring(archive.read(name))
            if root.find(f".//{transition_tag}") is not None:
                transitions_applied += 1
            timing = root.find(f".//{timing_tag}")
            if timing is not None and any(
                elem.tag == ctn_tag and elem.get("presetClass") is not None
                for elem in timing.iter()
            ):
                animated_slides += 1
    return transitions_applied, animated_slides


def build_deck(
    deck_dir: str | Path,
    *,
    slides: str | Sequence[int] | None = None,
    pilot: bool = False,
    allow_unapproved: bool = False,
    output: str | Path | None = None,
    backup: bool = True,
    motion: bool = True,
    check_templates: bool = False,
    templates_root: str | Path | None = None,
    verbose: bool = False,
    auto_repair: bool = False,
) -> dict[str, Any]:
    """Validate boundaries and assemble an editable native PPTX for a deck."""
    deck_path = Path(deck_dir).expanduser().resolve()
    if pilot and slides is not None:
        raise BuildError("Use either --slides or --pilot, not both")
    if not deck_path.is_dir():
        raise BuildError(f"Deck directory not found: {deck_path}")
    try:
        contract_versions.check_migration(deck_path)
        version = contract_versions.project_version(deck_path)
        if version == "1.0":
            raise BuildError("Legacy projects are read-only.")
        if version == contract_versions.CANDIDATE:
            contract_versions.require_current(deck_path)
            if allow_unapproved:
                raise BuildError("1.3 requires actual approval records, including in fixtures")
    except json.JSONDecodeError as exc:
        raise BuildError(f"JSON_PARSE: {exc}") from exc
    except (ValueError, OSError) as exc:
        raise BuildError(str(exc)) from exc
    final = not pilot and slides is None and not allow_unapproved
    repair_round = None
    token = uuid.uuid4().hex
    if auto_repair and not final:
        raise BuildError("--auto-repair requires a production final")
    if final:
        try:
            with release_evidence.build_lock(deck_path, "final"):
                from scripts.critic_findings import require_organized
                require_organized(deck_path)
                from scripts.project_artifacts import capture_round
                if version == contract_versions.CANDIDATE:
                    capture_round(deck_path, "before_build")
                if auto_repair:
                    from scripts.signoff import start_repair
                    repair_round = start_repair(deck_path)
                release_evidence.start_final(deck_path, token)
        except (ValueError, OSError, KeyError) as exc:
            raise BuildError(str(exc)) from exc
    try:
        result = _prepare_build(deck_path, slides, pilot, allow_unapproved, output, backup, motion,
                              check_templates, templates_root, verbose, token)
        if auto_repair:
            result["repair_round"] = repair_round
        return result
    except Exception as exc:
        if final:
            release_evidence.fail_final(deck_path, token, exc)
        if isinstance(exc, BuildError):
            raise
        raise BuildError(str(exc)) from exc


def require_preview_access(deck_path, spec, numbers):
    """Gate 1 authorizes the pilot subset. Other V6 pages require a current Gate 2."""
    if spec["schema_version"] == contract_versions.CANDIDATE:
        from scripts.template_duties import pilot_sizes
        pilots = set(spec["pilot_slides"])
        if len(pilots) not in pilot_sizes(len(spec["slides"])):
            raise BuildError("Gate 2 requires a proper subset of two or three original pages")
        if not numbers <= pilots:
            from scripts.pilot_approval import gate2_record
            try:
                gate2_record(deck_path)
            except (ValueError, OSError) as exc:
                raise BuildError("Only registered pilot pages are available before Gate 2") from exc


def _prepare_build(deck_path, slides, pilot, allow_unapproved, output, backup, motion,
                   check_templates, templates_root, verbose, token):
    spec_path = deck_path / "03_spec.json"
    if not spec_path.is_file():
        raise BuildError(f"Deck spec not found: {spec_path}")

    templates_path = (
        Path(templates_root).expanduser().resolve()
        if templates_root is not None
        else DEFAULT_TEMPLATES_ROOT
    )
    spec = _validate_spec_boundary(
        spec_path,
        check_templates=bool(check_templates),
        templates_root=templates_path,
        allow_unapproved=allow_unapproved,
    )
    try:
        contract_versions.require_current(deck_path)
    except (ValueError, OSError) as exc:
        raise BuildError(str(exc)) from exc
    outline_path = deck_path / "02_outline.json"
    scenario = "live_talk"
    if outline_path.is_file():
        outline = read(outline_path)
        scenario = outline.get("scenario")
        if not isinstance(scenario, str) or not scenario:
            raise BuildError("02_outline.json: missing presentation scenario")
    selected, partial = _select_slide_entries(spec, slides=slides, pilot=pilot)
    if spec["schema_version"] == contract_versions.CANDIDATE and outline_path.is_file():
        from scripts.template_measure import require_ready
        for _, page in selected:
            require_ready(outline, page)
    if partial:
        require_preview_access(deck_path, spec, {n for n, _ in selected})
    purpose = "pilot" if pilot else "preview" if slides is not None else "final"
    if not allow_unapproved and not outline_path.is_file():
        raise BuildError("Gate 1: missing 02_outline.json")
    if not partial and not allow_unapproved:
        blockers = release_evidence.check_release(deck_path, "build")
        if blockers:
            raise BuildError(blockers)
        if output is not None and Path(output).resolve() != deck_path / "06_output/deck.pptx":
            raise BuildError("Production final requires 06_output/deck.pptx")
    slides_dir = deck_path / "04_slides"
    plans = [
        SlidePlan(
            slide_number=number,
            output_svg=entry["output_svg"],
            svg_path=slides_dir / entry["output_svg"],
            speaker_notes=entry.get("speaker_notes"),
            transition=entry.get("transition"),
            animation=entry.get("animation"),
            transition_duration=entry.get("transition_duration"),
            group_animations=entry.get("group_animations"),
            choreography=entry.get("choreography"),
        )
        for number, entry in selected
    ]
    if not plans:
        raise BuildError("No slides selected for assembly")

    output_root = deck_path / "06_output"
    if output is not None:
        primary_path = Path(output).expanduser()
        if not primary_path.is_absolute():
            primary_path = (Path.cwd() / primary_path)
        primary_path = primary_path.resolve()
    else:
        primary_path = (
            output_root / (f"{purpose}.pptx" if partial else "deck.pptx")
        ).resolve()
    backup_path = (
        primary_path.with_name(f"{primary_path.stem}_svg_backup.pptx")
        if backup
        else None
    )
    if not partial and not allow_unapproved:
        local(output_root / "deck.pptx")
        local(output_root / "deck_svg_backup.pptx")
    if allow_unapproved and (output_root / "review/builds/latest-final.json").exists():
        release_evidence.protect_output(deck_path, primary_path, backup_path)
    if partial and spec["schema_version"] == contract_versions.CANDIDATE:
        if primary_path != output_root / f"{purpose}.pptx":
            raise BuildError("Candidate preview and pilot paths are reserved by purpose")
    if partial:
        try:
            if allow_unapproved:
                # Fixtures may target a temporary directory outside the project.
                if primary_path.is_relative_to(output_root):
                    release_evidence.protect_output(deck_path, primary_path, backup_path)
            else:
                release_evidence.protect_output(deck_path, primary_path, backup_path)
        except ValueError as exc:
            raise BuildError(str(exc)) from exc
    attempt = None
    try:
        if not allow_unapproved:
            attempt = release_evidence.BuildAttempt(deck_path, token, purpose,
                                                    plans, primary_path)
        _validate_selected_svgs(plans, canvas=spec["canvas"], spec=spec)
        if attempt:
            from scripts.layout_decision import check_layout_svg
            for plan in plans:
                errors = check_layout_svg(spec["slides"][plan.slide_number-1], plan.svg_path)
                if errors:
                    raise BuildError(errors)
            if spec["schema_version"] == "1.3" and purpose != "preview":
                attempt.record["native_audit"] = "roles-v1" if motion else "diagnostic"
            attempt.capture(spec)
        report = _assemble(spec, plans, slides_dir, primary_path, backup_path, token,
                           motion, verbose, scenario, attempt)
        return dict(report, purpose="fixture" if allow_unapproved else purpose, build_id=token)
    except (ValueError, KeyError, OSError, ET.ParseError, BuildError) as exc:
        if attempt:
            attempt.fail(exc)
        if isinstance(exc, BuildError):
            raise
        raise BuildError(str(exc)) from exc


def _assemble(spec, plans, slides_dir, primary_path, backup_path, token, motion, verbose, scenario, attempt):
    output_directory = primary_path.parent
    try:
        output_directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BuildError(
            f"Cannot create output directory {output_directory}: {exc}"
        ) from exc

    temp_deck = _temporary_pptx_path(primary_path, token)
    temp_backup = (
        _temporary_pptx_path(backup_path, token) if backup_path is not None else None
    )
    try:
        notes_map = {
            plan.svg_path.stem: _normalize_notes(plan.speaker_notes)
            for plan in plans
            if _normalize_notes(plan.speaker_notes)
        }
        (
            motion_transition,
            motion_transition_duration,
            motion_animation,
            motion_animation_trigger,
            motion_animation_config,
            motion_enabled,
            motion_stagger,
        ) = _resolve_motion_options(spec, plans, motion=bool(motion))
        motion_kwargs: dict[str, Any] = (
            {"animation_stagger": motion_stagger} if motion_enabled else {}
        )
        try:
            convert_svgs_to_native_pptx(
                [plan.svg_path for plan in plans],
                temp_deck,
                resource_root=slides_dir,
                notes=notes_map or None,
                transition=motion_transition,
                transition_duration=motion_transition_duration,
                animation=motion_animation,
                animation_trigger=motion_animation_trigger,
                animation_config=motion_animation_config,
                **motion_kwargs,
                verbose=verbose,
                spec_fonts=spec["theme"].get("fonts"),
                image_optimize=(spec.get("schema_version") != "1.3"),
            )
        except BuildError:
            raise
        except Exception as exc:
            raise BuildError(f"PPTX assembly failed: {exc}") from exc
        if not temp_deck.is_file() or temp_deck.stat().st_size == 0:
            raise BuildError(
                f"PPTX assembly did not produce a readable file for {primary_path.name}"
            )

        notes_written = _finalize_deck_notes(temp_deck, plans, spec)
        if attempt:
            attempt.package_sha256 = file_digest(temp_deck)
        try:
            native_text = audit_native_text(temp_deck, [(p.slide_number, p.svg_path) for p in plans])
        except ValueError as exc:
            raise BuildError(f"Native text audit failed: {exc}") from exc
        if native_text["errors"]:
            raise BuildError(native_text["errors"])
        outline_path = slides_dir.parent / "02_outline.json"
        claim_evidence = {"errors": [], "manual_review": [], "landings": []}
        outline = {}
        if outline_path.exists():
            outline = read(outline_path)
            if attempt:
                check_approved_sizes(outline, plans, native_text)
            claim_evidence = audit_claims(slides_dir.parent, outline,
                                          spec, [p.slide_number for p in plans], native_text)
            if claim_evidence["errors"]:
                raise BuildError(claim_evidence["errors"])
        from scripts.contrast import audit_contrast
        contrast = audit_contrast(temp_deck, [(p.slide_number, p.svg_path) for p in plans], native_text)
        if contrast["errors"]:
            raise BuildError(contrast["errors"])
        from scripts.numeric_evidence import audit_numeric_evidence
        numeric = audit_numeric_evidence(slides_dir.parent, spec, [p.slide_number for p in plans],
                                         native_text, temp_deck)
        if numeric["errors"]:
            raise BuildError(numeric["errors"])
        claim_evidence["numeric_checks"] = numeric["checks"]
        claim_evidence["manual_review"].extend(numeric["manual_review"])
        if motion_enabled:
            try:
                validate_animation_package(temp_deck)
            except Exception as exc:
                raise BuildError(f"Animation package validation failed: {exc}") from exc
        transitions_applied, animated_slides = _inspect_pptx_motion(temp_deck)
        if spec["schema_version"] == contract_versions.CANDIDATE:
            from scripts.template_duties import duties
            from scripts.fulfillment import _require_structure, structural
            numbers = [p.slide_number for p in plans]
            if attempt and attempt.record["purpose"] != "preview" and motion:
                from scripts.native_delivery import inspect_package
                native = inspect_package(slides_dir.parent, temp_deck, numbers, native_text=native_text)
                _require_structure(duties(outline), native["contribution"])
            elif duties(outline):
                structural(slides_dir.parent, temp_deck, numbers)
            if any(spec["slides"][n-1]["layout_pattern"] in ("navigation", "prediction")
                   and spec["slides"][n-1].get("duty_refs") for n in numbers):
                from scripts.template_story import audit
                audit(slides_dir.parent, temp_deck, numbers)
        if spec["schema_version"] in contract_versions.MULTI:
            from scripts.media_slots import check_media
            check_media(slides_dir.parent, spec, pages=[p.slide_number for p in plans], package=temp_deck)
        deck_info = inspect_pptx(temp_deck, scenario=scenario)
        if deck_info["slide_count"] != len(plans):
            raise BuildError(
                f"Assembled deck has {deck_info['slide_count']} slide(s), "
                f"expected {len(plans)}"
            )
        motion_report = {}
        if motion_enabled:
            motion_report["motion_audit"] = motion_audit.native_summary(
                spec, outline, [p.slide_number for p in plans],
                (item["motion"] for item in deck_info["slides"]),
            )

            if errors := motion_report["motion_audit"]["errors"]:
                raise BuildError([f"{item['code']}: {motion_audit.warning_message(item)}"
                                  for item in errors])

        if backup_path is not None and temp_backup is not None:
            canvas = spec["canvas"]
            _build_svg_reference_backup(
                plans,
                temp_backup,
                width_px=int(canvas["width_px"]),
                height_px=int(canvas["height_px"]),
                theme=spec["theme"],
            )
            if attempt:
                attempt.backup_sha256 = file_digest(temp_backup)
            _verify_backup(temp_backup, plans)

        report = {
            "pptx_path": str(primary_path),
            "backup_path": str(backup_path) if backup_path is not None else None,
            "slide_count": len(plans),
            "slides_built": [plan.slide_number for plan in plans],
            "native_text": native_text,
            "contrast": contrast,
            "claim_evidence": claim_evidence,
            "density": [{"slide_number": plan.slide_number, **item["density"]}
                        for plan, item in zip(plans, deck_info["slides"])],
            "notes_written": notes_written,
            "is_native_editable": bool(deck_info["is_native_editable"]),
            "transitions_applied": transitions_applied,
            "animated_slides": animated_slides,
            **motion_report,
        }
        from contextlib import nullcontext
        from scripts.publish_pair import publish_pair
        with attempt.publication() if attempt else nullcontext():
            if attempt:
                attempt.recheck()
            expected = (attempt.package_sha256, getattr(attempt, "backup_sha256", None)) if attempt else None
            publish_pair(temp_deck, primary_path, temp_backup, backup_path, expected=expected)
            if attempt:
                attempt.finish(primary_path, backup_path, report)
        return report
    except OSError as exc:
        raise BuildError(f"Cannot publish PPTX output: {exc}") from exc
    finally:
        for temporary in (temp_deck, temp_backup):
            if temporary is None:
                continue
            try:
                if temporary.exists():
                    temporary.unlink()
            except OSError:
                pass



def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Assemble per-slide SVG files into a native editable PPTX with "
            "speaker notes, atomic output, and an SVG reference backup."
        ),
        allow_abbrev=False,
    )
    parser.add_argument("deck_dir", type=Path, help="Deck directory containing 03_spec.json and 04_slides/")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--slides",
        help="Comma-separated slide numbers/ranges to build, e.g. 1,2 or 1-3",
    )
    group.add_argument(
        "--pilot",
        action="store_true",
        help="Build only pilot_slides declared in 03_spec.json",
    )
    parser.add_argument(
        "--allow-unapproved",
        action="store_true",
        help="Allow full deck assembly when 03_spec.json pilot_approved_by_user is not true (for testing)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Explicit primary .pptx output path (backup uses <stem>_svg_backup.pptx)",
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="Skip the SVG reference backup .pptx",
    )
    parser.add_argument(
        "--no-motion",
        action="store_true",
        help="Disable native slide transitions and object entrance animations",
    )
    parser.add_argument(
        "--check-templates",
        action="store_true",
        help="Validate template references under --templates-root (auto for user_template)",
    )
    parser.add_argument(
        "--templates-root",
        type=Path,
        default=DEFAULT_TEMPLATES_ROOT,
        help="Template library root used when validating user templates",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print the machine-readable assembly report",
    )
    parser.add_argument("--auto-repair", action="store_true", help="Consume one of two reviewed final repair rounds")
    parser.add_argument("--verbose", action="store_true", help="Enable converter diagnostics")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        report = build_deck(
            args.deck_dir,
            slides=args.slides,
            pilot=args.pilot, auto_repair=args.auto_repair,
            allow_unapproved=bool(args.allow_unapproved),
            output=args.output,
            backup=not args.no_backup,
            motion=not args.no_motion,
            check_templates=args.check_templates,
            templates_root=args.templates_root,
            verbose=bool(args.verbose and not args.json),
        )
    except BuildError as exc:
        if args.json:
            print(
                json.dumps(
                    {"ok": False, "errors": exc.messages},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        for message in exc.messages:
            print(f"ERROR: {message}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Built {report['slide_count']} slide(s): {report['pptx_path']}")
        print(
            "Slides: " + ", ".join(str(number) for number in report["slides_built"])
        )
        print(f"Speaker notes written: {report['notes_written']}")
        print(
            f"SVG reference backup: {report['backup_path']}"
            if report["backup_path"]
            else "SVG reference backup: skipped"
        )
        print(
            "Native editable: "
            + ("yes" if report["is_native_editable"] else "no")
        )
        for warning in report.get("motion_audit", {}).get("warnings", []):
            print(f"WARNING [{warning['code']}] {motion_audit.warning_message(warning)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
