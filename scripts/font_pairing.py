"""Font policy shared by onboarding, SVG and final DrawingML checks."""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import os
import re

from scripts.ppt_master_runtime import _split_font_stack, font_is_installed, get_installed_windows_fonts
from scripts.typeset import font_faces


@dataclass(frozen=True)
class Run:
    location: str
    family: str
    text: str
    bold: bool
    role: str = ""
    card: str = ""


@dataclass(frozen=True)
class Finding:
    code: str
    family: str
    location: str
    page: int | None = None

    def __str__(self):
        return f"{self.code} {self.page or 'theme'} {self.location}: {self.family}"


@lru_cache(maxsize=1)
def _catalog():
    faces = defaultdict(set)
    if os.name == "nt":
        for path, index, aliases, weight in font_faces():
            for alias in aliases:
                faces[alias.casefold()].add(weight)
    return faces


_LIGHT = re.compile(r"thin|hairline|extlt|light\b|极细|纤细", re.I)
_DISPLAY = re.compile(r"ragnorth|wagon[- ]?extra|display|script\b|calligraphy|花体|之云体", re.I)
_MONO = re.compile(r"mono|consolas|courier|cascadia code", re.I)
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_COMMAND = re.compile(r"(?:^|\s)(?:/[\w-]+|--?[a-zA-Z]|[a-zA-Z0-9]+[-_][a-zA-Z0-9])")
_BODY = {"body", "body_cjk", "body_latin", "axis_label", "required_qualifier", "mono", "command", "code"}


def _light(name):
    weights = _catalog().get(name.casefold())
    return max(weights) <= 300 if weights else bool(_LIGHT.search(name))


def display(name):
    return _light(name) or bool(_DISPLAY.search(name))


def _style(name):
    if _MONO.search(name):
        return "mono"
    if re.search(r"之云体|宋体|serif|georgia|cambria|times new roman|楷体", name, re.I):
        return "serif"
    return "display" if display(name) else "sans"


@lru_cache(maxsize=512)
def _missing(name):
    installed = get_installed_windows_fonts()
    return bool(installed and not font_is_installed(name, installed) and name.casefold() not in _catalog())


def theme_issues(fonts):
    for slot, stack in fonts.items():
        names = _split_font_stack(stack)
        if names and _missing(names[0]):
            yield Finding("MISSING_FONT_FACE_WARNING", names[0], slot)
        if slot in _BODY:
            for name in names:
                if display(name):
                    yield Finding("DISPLAY_FONT_IN_BODY_ERROR", name, slot)


def check_runs(runs, page):
    families = set()
    cards = defaultdict(set)
    for run in runs:
        name = run.family
        if not name or not run.text.strip():
            continue
        if name not in families and _missing(name):
            yield Finding("MISSING_FONT_FACE_WARNING", name, run.location, page)
        families.add(name)
        if run.card and _CJK.search(run.text):
            cards[run.card].add(name)
        if run.bold and _light(name):
            yield Finding("FAUX_BOLD_ON_LIGHT_FONT_ERROR", name, run.location, page)
        elif run.bold and (weights := _catalog().get(name.casefold())) and max(weights) < 600:
            yield Finding("MISSING_FONT_FACE_WARNING", name, run.location + " bold", page)
        if display(name) and (run.role in _BODY or _COMMAND.search(run.text)):
            yield Finding("DISPLAY_FONT_IN_BODY_ERROR", name, run.location, page)
    if len({_style(f) for f in families} - {"mono"}) >= 3:
        yield Finding("FONT_CONFLICT_SLIDE_WARNING", ", ".join(sorted(families)), "slide", page)
    for group, names in cards.items():
        if len(names) >= 2:
            yield Finding("FONT_CONFLICT_SLIDE_WARNING", ", ".join(sorted(names)), group, page)


def template_fonts(ranked, heading, fallback, cjk=False):
    """Prefer observed body faces with a CJK glyph when the source contains Han."""
    candidates = list(dict.fromkeys([*ranked, fallback]))
    warnings = [f"{name}: display-only, avoid body and mono" for name in candidates if display(name)]
    safe = [name for name in candidates if not display(name) and not _MONO.search(name)]
    if cjk:
        import uharfbuzz as hb
        supported = set()
        for path, index, aliases, _ in font_faces() if os.name == "nt" else ():
            matches = set(safe).intersection(aliases)
            if matches:
                face = hb.Face(hb.Blob.from_file_path(str(path)), index)
                if hb.Font(face).get_nominal_glyph(ord("中")):
                    supported.update(matches)
        safe = [name for name in safe if name in supported or
                (name.casefold() not in _catalog() and _CJK.search(name))]
    body = next((f for f in safe if f != heading), safe[0] if safe else
                ("Microsoft YaHei" if cjk else "Segoe UI"))
    mono = next((f for f in ranked if _MONO.search(f) and not display(f)), "Consolas")
    return dict(heading=heading, body=body, mono=mono), warnings


RISK_REPLY = "明知风险仍强制使用，同意大纲"


def risk_sample(request):
    """A local, script-free comparison for the Gate 1 display archive."""
    from html import escape
    if not re.search(r"英文|英语|正文|全部|命令|代码|body|all english|mono", request, re.I):
        return None
    match = re.search(r"Ragnorth(?: ExtLt)?|Wagon Extra Light|Aa之云体|"
                      r"[A-Za-z]+(?: [A-Za-z]+){0,2} (?:Display|Script|Thin|Light|ExtLt)", request, re.I)
    if not match:
        return None
    family = escape(match[0], quote=True)
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1100 230">',
           '<rect width="1100" height="230" fill="white"/>']
    for y, font, mono in [(45, family, family), (150, "Segoe UI", "Cascadia Mono")]:
        svg.append(f'<text x="24" y="{y}" font-family="Segoe UI" font-size="20">{font} / {mono}</text>')
        svg.append(f'<text x="24" y="{y+48}" font-family="{font}" font-size="35">UTC　ANTIGRAVITY　Teamwork</text>')
        svg.append(f'<text x="710" y="{y+48}" font-family="{mono}" font-size="35">/run-workflow</text>')
    return "".join(svg) + "</svg>"
