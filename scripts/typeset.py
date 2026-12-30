"""Measure slide text before drawing any production SVG or PowerPoint package."""
from __future__ import annotations

import json
from itertools import accumulate
import math
import os
from pathlib import Path
import re

from PIL import Image, ImageDraw, ImageFont
import uharfbuzz as hb

from scripts.ppt_master_runtime import _split_font_stack, font_is_installed, get_installed_windows_fonts


_STAGES = (
    ("识别请求，", "只读用户输入"),
    ("拟定步骤，", "尚未执行"),
    ("首次调用", "外部工具，", "仍须人工授权"),
    ("汇总执行结果，", "保留操作记录"),
)
_LABELS = {"axis": "单轴", "columns": "四栏", "stage_table": "阶段表"}
_WORD = r"[A-Za-z0-9]+(?:[._/-][A-Za-z0-9]+)*"
_QUANTITY = re.compile(
    r"[+＋−-]?[¥￥$]?\d+(?:,\d{3})*(?:\.\d+)?"
    r"(?:[ \u00a0　]*(?:[%％‰℃]|°[CF]|个?百分点|个月|[千百十]?[万亿]?"
    r"(?:美元|元|人|户|次|件|家|台|吨|公里|小时|分钟|秒|天|周|月|年|倍|个)"
    r"|[万亿]|[A-Za-z]+(?:/[A-Za-z]+)?))?"
)
_WEIGHTS = {"regular": 400, "normal": 400, "book": 400, "light": 300, "medium": 500,
            "semibold": 600, "demibold": 600, "bold": 700, "extrabold": 800, "black": 900}


def _font_paths(family):
    import winreg

    for hive, folder in (
        (winreg.HKEY_CURRENT_USER, Path(os.environ["LOCALAPPDATA"]) / "Microsoft/Windows/Fonts"),
        (winreg.HKEY_LOCAL_MACHINE, Path(os.environ["WINDIR"]) / "Fonts"),
    ):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as key:
                for i in range(winreg.QueryInfoKey(key)[1]):
                    label, filename, _ = winreg.EnumValue(key, i)
                    if family.casefold() in label.casefold() and isinstance(filename, str):
                        yield folder / filename
        except OSError:
            continue


def font_faces():
    """Resolve aliases from each face's own name table, not a guessed style suffix."""
    for path in dict.fromkeys(_font_paths("")):
        try:
            blob = hb.Blob.from_file_path(str(path))
            for index in range(hb.Face(blob).count):
                face = hb.Face(blob, index)
                aliases = {face.get_name(n.name_id, n.language) for n in face.list_names()
                           if n.name_id in {1, 4, 6, 16}}
                table = face.reference_table("OS/2").data
                if len(table) >= 6:
                    yield path, index, {a for a in aliases if a}, int.from_bytes(table[4:6], "big")
        except (OSError, RuntimeError, ValueError):
            continue


def _face(style):
    family = style["family"]
    if not font_is_installed(family, get_installed_windows_fonts()):
        return None
    for path in _font_paths(family):
        try:
            blob = hb.Blob.from_file_path(str(path))
            for index in range(hb.Face(blob).count):
                font = ImageFont.truetype(str(path), style["size_px"], index=index)
                name, variant = font.getname()
                weight = _WEIGHTS.get(variant.casefold().replace(" ", ""))
                if name.casefold() == family.casefold() and weight == style["weight"]:
                    return font
        except (OSError, RuntimeError):
            continue
    return None


def optical_center_y(text: str, box_top: float, box_height: float, style: dict) -> float:
    """Return the SVG baseline that centers measured ink in the supplied box."""
    center = box_top + box_height / 2
    font = _face({"weight": 400, **style})
    if font is None:
        return center + style["size_px"] * .35
    _, top, _, bottom = font.getbbox(text, anchor="ls")
    return center - (top + bottom) / 2


def _style(request):
    data = request.get("typography", {})
    if not isinstance(data, dict) or data.keys() - {"family", "size_px", "weight", "line_height_px"}:
        raise ValueError("typography: expected family, size_px, weight and optional line_height_px")
    style = {"family": "Microsoft YaHei", "size_px": 28, "weight": 400, **data}
    if not isinstance(style["family"], str) or not style["family"].strip():
        raise ValueError("typography.family: expected a font name")
    if type(style["weight"]) is not int or style["weight"] not in range(100, 1000, 100):
        raise ValueError("typography.weight: expected 100, 200, …, 900")
    for key in ("size_px", "line_height_px"):
        if key in style and (type(style[key]) not in (int, float)
                             or not math.isfinite(style[key]) or style[key] <= 0):
            raise ValueError(f"typography.{key}: expected a positive pixel length")
    style.setdefault("line_height_px", math.ceil(style["size_px"] * 1.4))
    return style


def _missing(body, style, blocks):
    if body is None:
        return {"code": "MISSING_FONT", "conflict_blocks": [],
                "reason": f"缺少指定字体或字重 {style['family']} {style['weight']}，待复核。"}
    font = hb.Font(hb.Face(hb.Blob.from_file_path(body.path), body.index))
    missing = {}
    for block in blocks:
        content = block["content"]
        chars = {c for c in content["text"] + content.get("date", "") if not c.isspace()}
        absent = sorted(f"U+{ord(c):04X}" for c in chars if not font.get_nominal_glyph(ord(c)))
        if absent:
            missing[block["block_id"]] = absent
    if missing:
        return {"code": "MISSING_GLYPH", "conflict_blocks": list(missing), "glyphs": missing,
                "reason": "指定字形缺失，待复核字体覆盖范围。"}
    return None


def _geometry(name):
    slots = []
    for i in range(4):
        if name == "stage_table":
            rect, baseline, count = [276, 205 + 91 * i, 925, 80], 255 + 91 * i, 1
        elif name == "axis":
            rect, baseline, count = [56 + 294 * i, 340, 284, 106], 382, 2
        else:
            rect, baseline, count = [80 + 293 * i, 340, 240, 106], 382, 2
        slots.append({"slot_id": f"s{i+1}", "rect": rect, "padding": [10, 16, 10, 16],
                      "baseline": baseline, "max_lines": count})
    return {"layout_id": name, "slots": slots, "reserved": []}


def _pieces(content):
    phrases = sorted(content.get("keep_together", []), key=len, reverse=True)
    # Match complete words and protected phrases before trying individual CJK characters.
    pattern = "|".join([*(re.escape(p) for p in phrases), _WORD, r"\r\n|[\r\n]", r"."])
    parts = []
    for token in re.findall(pattern, content["text"]):
        if parts and token in "，。！？、；：）】」,.?!;:" and not parts[-1].endswith("\n"):
            parts[-1] += token
        else:
            parts.append(token)
    return parts


def _wrap(content, body, width):
    line = ""
    for part in _pieces(content):
        if part in ("\r", "\n", "\r\n"):
            yield line
            line = ""
            continue
        if line and body.getlength(line + part) > width:
            yield line
            line = ""
        line += part
    yield line


def _intersects(box, rect):
    x, y, w, h = rect
    return box[0] < x+w and x < box[2] and box[1] < y+h and y < box[3]


def _split_words(lines, phrases):
    """Test every boundary, including later occurrences of an otherwise intact phrase."""
    joined = "".join(line["text"] for line in lines)
    edge = 0
    for line in lines[:-1]:
        edge += len(line["text"])
        for phrase in phrases:
            reach = len(phrase) - 1
            if phrase in joined[max(0, edge - reach):edge + reach]:
                yield phrase


def _measure(layout, slot, block, body, line_height):
    x, y, w, h = slot["rect"]
    top, right, bottom, left = slot["padding"]
    width = w - right - left
    lines, issues = [], set()
    content = block["content"]
    words = []
    for i, text in enumerate(_wrap(content, body, width)):
        baseline = slot["baseline"] + i * line_height
        advance = body.getlength(text)
        x1, y1, x2, y2 = body.getbbox(text, anchor="ls")
        box = [x + left + x1, baseline + y1, x + left + x2, baseline + y2]
        problems = []
        if advance > width or x1 < 0 or x2 > width:
            problems.append("WIDTH_OVERFLOW")
        if advance > width:
            # Keep the original word visible in the proof. Splitting it to fit would lose meaning.
            words.append(text)
        if (box[1] < y + top or box[3] > y + h - bottom or
                (lines and box[1] < lines[-1]["bbox"][3])):
            problems.append("BASELINE")
        if any(_intersects(box, area) for area in layout["reserved"]):
            problems.append("RESERVED")
        collisions = [other["slot_id"] for other in layout["slots"]
                      if other["slot_id"] != slot["slot_id"] and
                      (_intersects(box, other["rect"]) or
                       ("date_rect" in other and _intersects(box, other["date_rect"])))]
        if collisions:
            problems.append("NODE_COLLISION")
        issues.update(problems)
        lines.append({"baseline": baseline, "text": text, "width_px": advance,
                      "bbox": box, "issues": problems, "collides_with": collisions})
    extra = max(0, len(lines) - slot["max_lines"])
    if extra:
        issues.add("LINE_OVERFLOW")
    protected = set(content.get("keep_together", [])) | set(re.findall(_WORD, content["text"]))
    words.extend(_split_words(lines, sorted(protected)))
    if words:
        issues.add("WORD_BREAK")
    return {**slot, "block_id": block["block_id"], "text": content["text"], "lines": lines,
            "usable_width_px": width, "required_lines": len(lines), "overflow_lines": extra,
            "broken_words": list(dict.fromkeys(words)), "issues": sorted(issues)}


def _assess(layout, blocks, body, line_height):
    slots = []
    for slot, block in zip(layout["slots"], blocks):
        result = _measure(layout, slot, block, body, line_height)
        if "date_rect" in slot and "date" in block["content"]:
            date = block["content"]["date"]
            heading = {"slot_id": slot["slot_id"], "rect": slot["date_rect"],
                       "padding": [0, 0, 0, 0], "baseline": slot["date_baseline"], "max_lines": 1}
            title = {"block_id": block["block_id"], "content": {"text": date, "keep_together": [date]}}
            result["date"] = _measure(layout, heading, title, body, line_height)
            left, top, right, bottom = result["date"]["lines"][0]["bbox"]
            ink = (left, top, right - left, bottom - top)
            if any(_intersects(line["bbox"], ink) for line in result["lines"]):
                result["issues"].append("DATE_COLLISION")
            if result["date"]["issues"]:
                result["issues"].append("DATE")
                result["overflow_lines"] += result["date"]["overflow_lines"]
        slots.append(result)
    conflicts = [s["block_id"] for s in slots if s["issues"]]
    extra = sum(s["overflow_lines"] for s in slots)
    result = {"layout_id": layout["layout_id"], "slots": slots, "conflict_blocks": conflicts,
              "overflow_lines": extra, "reason": "给定字形可放入全部槽位。"}
    if conflicts:
        why = f"超出 {extra} 行" if extra else "存在断词、越界或位置冲突"
        result.update(code="TYPESET", reason=f"{why}，改用宽列或重新分组。")
    return result


def _result(layout, blocks, style, body, missing):
    if missing:
        slots = [{**slot, "block_id": block["block_id"], "text": block["content"]["text"],
                  "required_lines": None, "overflow_lines": None}
                 for slot, block in zip(layout["slots"], blocks)]
        return {"layout_id": layout["layout_id"], "slots": slots, "typography": style,
                "overflow_lines": None, **missing}
    return {"typography": style, **_assess(layout, blocks, body, style["line_height_px"])}


def measure_layout(layout, slide):
    """Measure a structurally compatible local layout with the requested face."""
    style = _style(slide)
    body = _face(style)
    return _result(layout, slide["blocks"], style, body, _missing(body, style, slide["blocks"]))


def role_font(fonts, role, text):
    script = "cjk" if re.search(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", text) else "latin"
    return fonts.get(f"{role}_{script}", fonts[role])


def suggest_title(page, canvas, theme):
    """Measure the approved title at a fixed projection size, without modifying the page."""
    if theme["source_type"] == "user_template" or page["template_layout_ref"] or page.get("element_refs"):
        return {"status": "manual", "code": "TEMPLATE_GEOMETRY",
                "reason": "模板未声明可用标题区，请作者按实际留白排版。"}
    text = page["action_title"]
    if text.splitlines() != [text]:
        return {"status": "manual", "code": "EXPLICIT_BREAK", "reason": "请作者保留已批准的标题换行。"}
    scale = canvas["width_px"] / 1280
    width = canvas["width_px"] - 2 * round(72 * scale)
    families = _split_font_stack(role_font(theme["fonts"], "heading", text))
    if not families or not families[0]:
        return {"status": "manual", "code": "MISSING_FONT", "reason": "请作者核对主题的标题字体。"}
    style = _style({"typography": {"family": families[0], "size_px": round(36 * scale), "weight": 700}})
    face = _face(style)
    if missing := _missing(face, style, [{"block_id": "title", "content": {"text": text}}]):
        return {"status": "manual", "code": missing["code"], "reason": missing["reason"]}

    def measure(line):
        left, _, right, _ = face.getbbox(line, anchor="ls")
        return max(right, face.getlength(line)) - min(left, 0)

    hint = {"status": "suggested", "typography": style, "usable_width_px": width}
    length = measure(text)
    if length <= width:
        return {**hint, "lines": [{"text": text, "width_px": length}]}

    # An approved title has at most 60 characters. Compare every legal two-line break.
    # Quantities can overlap words such as 2030Q1. Keep both sets of boundaries intact.
    pieces = _pieces({"text": text})
    protected = {i for match in _QUANTITY.finditer(text) for i in range(match.start() + 1, match.end())}
    best, difference = None, math.inf
    for edge in accumulate(map(len, pieces[:-1])):
        first, second = text[:edge], text[edge:]
        if (edge in protected or not first.strip() or second[0].isspace()
                or first.rstrip()[-1] in "（【「『《〈“‘([{"
                or second[0] in "，。！？、；：）】」』》〉”’…,.?!;:)]}%％‰"):
            continue
        a, b = measure(first), measure(second)
        if max(a, b) <= width and abs(a - b) < difference:
            best = [{"text": first, "width_px": a}, {"text": second, "width_px": b}]
            difference = abs(a - b)
    if best:
        return {**hint, "lines": best}
    return {"status": "manual", "code": "TITLE_REFLOW", "reason": "原字号两行放不下，请作者调整标题区。"}


def _paint(row, image_path, body):
    image = Image.new("RGB", (1280, 720), "#FAF9F6")
    draw = ImageDraw.Draw(image)
    name = row["layout_id"]
    ink, teal, rust, muted = "#102F40", "#00675D", "#AC3723", "#486273"
    rule = "#BDCFCD"
    ui = _face({"family": "Microsoft YaHei", "size_px": 18, "weight": 400}) or body
    bold = _face({"family": "Microsoft YaHei", "size_px": 20, "weight": 700}) or ui

    def label(x, y, text, font=ui, color=muted, anchor="ls"):
        draw.text((x, y), text, font=font, anchor=anchor, fill=color)

    conflict = bool(row["conflict_blocks"])
    label(72, 58, f"试排方案     0{list(_LABELS).index(name) + 1} / 03", color=teal)
    label(72, 120, f"四阶段操作流程  ·  {_LABELS[name]}", bold.font_variant(size=42), ink)
    status = "需要重排" if conflict else "可供选用"
    label(1208, 115, status, bold.font_variant(size=26), rust if conflict else teal, "rs")
    draw.line((72, 153, 1208, 153), fill=ink, width=2)
    if name == "axis":
        draw.line((72, 290, 1208, 290), fill=teal, width=3)
        draw.polygon([(1208, 290), (1192, 282), (1192, 298)], fill=teal)
    elif name == "stage_table":
        label(112, 189, "阶段", color=teal)
        label(292, 189, "操作与限制条件", color=teal)
        draw.line((72, 569, 1208, 569), fill=rule)
    for i, slot in enumerate(row["slots"]):
        x, y, w, h = slot["rect"]
        start = x + slot["padding"][3]
        color = rust if slot["issues"] else teal
        number = f"0{i+1}"
        if name == "stage_table":
            if i % 2 == 0:
                draw.rectangle((72, y, 1208, y+90), fill="#EDF3F0")
            draw.line((72, y, 1208, y), fill=rule)
            label(112, slot["baseline"], number, bold.font_variant(size=28), color)
        else:
            if name == "axis":
                draw.ellipse((start-9, 281, start+9, 299), fill=color)
            else:
                draw.line((x, 296, x+w, 296), fill=color, width=4)
            label(start, 263, number, bold.font_variant(size=48), color)
            draw.rectangle((x, y, x+w, y+h), fill="#F9EAE5" if slot["issues"] else "#EAF2EF")
            if slot["overflow_lines"]:
                draw.line((x, y+h, x+10, y+h), fill=rust, width=2)
                draw.line((x+w-10, y+h, x+w, y+h), fill=rust, width=2)
            label(start, 532, f"{slot['required_lines']} / {slot['max_lines']} 行", bold, color)
        for j, line in enumerate(slot["lines"]):
            over = j >= slot["max_lines"] or line["issues"]
            label(start, line["baseline"], line["text"], body, rust if over else ink)
    draw.line((72, 608, 1208, 608), fill=rule)
    width = row["slots"][0]["usable_width_px"]
    summary = f"可用宽度 {width} px"
    if row["overflow_lines"]:
        summary += f"     ·     超出 {row['overflow_lines']} 行"
    label(72, 663, summary, bold, rust if conflict else teal)
    style = row["typography"]
    label(1208, 663, f"{style['family']}   /   {style['size_px']} px   /   {style['weight']} 字重",
          anchor="rs")
    image.save(image_path)


def trials(out: Path, request: dict, source: Path | None = None) -> dict:
    style = _style(request)
    body = _face(style)
    blocks = request.get("blocks") or [
        {"block_id": f"stage-{i+1}", "content": {"text": "".join(parts), "keep_together": parts}}
        for i, parts in enumerate(_STAGES)]
    if len(blocks) != 4:
        raise ValueError("Built-in trials require exactly four blocks")
    for name in _LABELS:
        for ext in (".png", ".json"):
            target = out / (name + ext)
            if target.is_symlink() or (source and source.exists() and target.exists() and target.samefile(source)):
                raise ValueError(f"Unsafe trial destination: {target}")
    missing = _missing(body, style, blocks)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for name in _LABELS:
        row = _result(_geometry(name), blocks, style, body, missing)
        png, summary = out / f"{name}.png", out / f"{name}.json"
        if not missing:
            _paint(row, png, body)
            row["proof_file"] = png.name
        elif summary.is_file() and png.is_file():
            previous = json.loads(summary.read_text(encoding="utf-8"))
            if previous.get("proof_file") == png.name and previous.get("layout_id") == name:
                png.unlink()
        summary.write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
        rows.append(row)
    if missing:
        return {"status": "pending_review", "candidates": [], "rejected": [], "pending_review": rows}
    candidates = [r for r in rows if not r["conflict_blocks"]]
    return {"status": "candidates" if candidates else "reflow", "candidates": candidates,
            "rejected": [r for r in rows if r["conflict_blocks"]]}
