#!/usr/bin/env python3
"""Issue 01 smoke CLI: compile a single SVG into an editable native .pptx and inspect it."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from scripts.ppt_master_runtime import convert_svgs_to_native_pptx


DEFAULT_SVG = REPO_ROOT / "tests" / "fixtures" / "smoke_slide.svg"
DEFAULT_OUTPUT = REPO_ROOT / "decks" / "_smoke" / "06_output" / "smoke.pptx"


def inspect_native_pptx(pptx_path: Path) -> dict[str, object]:
    """Return structural metrics proving slides contain native text & editable shapes."""
    prs = Presentation(str(pptx_path))
    slide_reports: list[dict[str, object]] = []
    total_text_shapes = 0
    total_non_picture_shapes = 0
    total_picture_shapes = 0

    for idx, slide in enumerate(prs.slides, start=1):
        texts: list[str] = []
        non_pic = 0
        pic = 0

        def walk_shapes(shapes) -> None:
            nonlocal non_pic, pic
            for shape in shapes:
                if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                    non_pic += 1
                    walk_shapes(shape.shapes)
                    continue
                if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                    pic += 1
                else:
                    non_pic += 1
                if getattr(shape, "has_text_frame", False):
                    txt = shape.text_frame.text.strip()
                    if txt:
                        texts.append(txt)

        walk_shapes(slide.shapes)
        total_text_shapes += len(texts)
        total_non_picture_shapes += non_pic
        total_picture_shapes += pic
        slide_reports.append(
            {
                "slide_number": idx,
                "text_count": len(texts),
                "sample_texts": texts[:5],
                "non_picture_shapes": non_pic,
                "picture_shapes": pic,
            }
        )

    return {
        "pptx_path": str(pptx_path),
        "slide_count": len(prs.slides),
        "total_text_shapes": total_text_shapes,
        "total_non_picture_shapes": total_non_picture_shapes,
        "total_picture_shapes": total_picture_shapes,
        "is_native_editable": total_text_shapes > 0 and total_non_picture_shapes > 0,
        "slides": slide_reports,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compile a test SVG into a native editable DrawingML .pptx and verify it."
    )
    parser.add_argument(
        "--svg",
        type=Path,
        default=DEFAULT_SVG,
        help="Input SVG file path (default: tests/fixtures/smoke_slide.svg)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Output .pptx file path (default: decks/_smoke/06_output/smoke.pptx)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable verbose converter output",
    )
    args = parser.parse_args(argv)

    if not args.svg.is_file():
        print(f"ERROR: Input SVG not found: {args.svg}", file=sys.stderr)
        return 2

    out_path = convert_svgs_to_native_pptx(
        svg_files=[args.svg],
        output_path=args.output,
        resource_root=args.svg.parent,
        verbose=args.verbose,
    )
    report = inspect_native_pptx(out_path)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["is_native_editable"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
