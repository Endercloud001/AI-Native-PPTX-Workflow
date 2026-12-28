"""Shortlist local layouts for a single slide before typesetting."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.ppt_master_runtime import REPO_ROOT
from scripts.template_layout import layout_canvas, layout_templates, load_layout_catalog, rank_layouts


def _require_text(obj, key, path):
    value = obj.get(key) if isinstance(obj, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{path}.{key}: expected nonempty text")
    return value


def _read_request(path, *, trials=False):
    slide = json.loads(path.read_text(encoding="utf-8-sig"))
    if trials and isinstance(slide, dict) and set(slide) == {"typography"}:
        return slide
    _require_text(slide, "reading_task", "$")
    _require_text(slide, "relation", "$")
    layout_canvas(slide.get("canvas"))
    blocks = slide.get("blocks")
    if not isinstance(blocks, list) or not blocks:
        raise ValueError("$.blocks: expected a nonempty array")
    seen = set()
    for i, block in enumerate(blocks):
        field = f"$.blocks[{i}]"
        bid = _require_text(block, "block_id", field)
        if bid in seen:
            raise ValueError(f"{field}.block_id: duplicate ID {bid!r}")
        seen.add(bid)
        content = block.get("content")
        text = _require_text(content, "text", field + ".content")
        phrases = content.get("keep_together", [])
        flattened = text.replace("\r", "").replace("\n", "")
        if not isinstance(phrases, list) or any(
                not isinstance(p, str) or not p.strip() or p not in flattened for p in phrases):
            raise ValueError(f"{field}.content.keep_together: expected a list of phrases in text")
        for key in ("date", "dimension", "center"):
            if key in content:
                _require_text(content, key, field + ".content")
    return slide


def _report(request, root, template):
    names = [template] if template is not None else layout_templates(root)
    rows = []
    registered = False
    for name in names:
        catalog = load_layout_catalog(root, name)
        registered |= not catalog.get("legacy", False)
        for row in rank_layouts(request, catalog, request["canvas"]):
            rows.append({"template_dir": name, **row})
    if not registered:
        from scripts.template_onboard import search_templates
        found = search_templates(root, template=template) if root.is_dir() else {}
        legacy = bool(found.get("scanned_templates"))
        return {"status": "manual", "code": "LEGACY_LIBRARY" if legacy else "NO_LIBRARY",
                "reason": "沿用元素检索，人工匹配版式。" if legacy else "没有模板库，可人工匹配版式。",
                "candidates": [], "rejected": [], "elements": found.get("results", [])}
    candidates = [row for row in rows if "code" not in row]
    pending = [row for row in rows if row.get("code") in {"MISSING_FONT", "MISSING_GLYPH"}]
    return {"status": "candidates" if candidates else "pending_review" if pending else "reflow",
            "candidates": candidates, "pending_review": pending,
            "rejected": [row for row in rows if "code" in row and row not in pending]}


def main(argv=None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] == "measure":
        from scripts.template_measure import main as measure_main
        return measure_main(args_list[1:])
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("request", type=Path, nargs="?", help="Single-slide JSON with canvas and blocks")
    parser.add_argument("--trials", type=Path, help="Write the three independent four-stage proofs here")
    parser.add_argument("--templates-root", type=Path, default=REPO_ROOT / "templates")
    parser.add_argument("--template", help="Required brand directory name")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(args_list)
    try:
        if args.trials:
            from scripts.typeset import trials
            if args.template is not None:
                raise ValueError("--trials uses independent geometry and cannot take --template")
            request = _read_request(args.request, trials=True) if args.request else {}
            if "canvas" in request and layout_canvas(request["canvas"]) != (1280, 720):
                raise ValueError("CANVAS: built-in trials use a 1280×720 canvas")
            report = trials(args.trials, request, args.request)
        elif args.request:
            request = _read_request(args.request)
            report = _report(request, args.templates_root, args.template)
        else:
            raise ValueError("Provide a slide request or --trials <directory>")
    except (OSError, ValueError, SyntaxError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(str(exc), file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({"ok": True, **report}, ensure_ascii=False, indent=2))
    else:
        if report["status"] == "manual":
            print(report["reason"])
        if report["status"] == "reflow":
            print("没有合适的版式，请重排。")
        for group, label in (("candidates", "候选"), ("rejected", "淘汰"), ("pending_review", "待核")):
            for row in report.get(group, []):
                blocks = "、".join(row.get("conflict_blocks", []))
                print(f"{label} {row.get('template_dir', '内置')}/{row['layout_id']}  {row['reason']} {blocks}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
