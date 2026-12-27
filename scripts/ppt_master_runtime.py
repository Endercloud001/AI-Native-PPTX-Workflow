"""Runtime bridge to the trimmed vendored hugohe3/ppt-master core library."""

from __future__ import annotations

import html
import os
import re
import shutil
import sys
import tempfile
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

REPO_ROOT = Path(__file__).resolve().parent.parent
PPT_MASTER_SCRIPTS_DIR = REPO_ROOT / "third_party" / "ppt_master" / "scripts"
_WIN_SAFE_PARENT_MAX_LEN = 120


def ensure_ppt_master_on_path() -> Path:
    """Ensure third_party/ppt_master/scripts is importable and return its Path."""
    scripts_dir = PPT_MASTER_SCRIPTS_DIR
    if not scripts_dir.is_dir():
        raise FileNotFoundError(
            f"Vendored ppt-master scripts directory not found: {scripts_dir}"
        )
    scripts_str = str(scripts_dir)
    if scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)
    return scripts_dir


def _pick_short_stage_base() -> Path:
    """Choose a short writable staging parent outside watched repo trees."""
    candidates: list[Path] = []
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "Temp" / "pptw")
    candidates.append(Path(tempfile.gettempdir()) / "pptw")
    for candidate in sorted(candidates, key=lambda p: len(str(p))):
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            return candidate
        except OSError:
            continue
    return Path(tempfile.gettempdir())


# ---------------------------------------------------------------------------
# Installed-font discovery and CJK OOXML font binding
# ---------------------------------------------------------------------------
_FONT_REGISTRY_KEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
_FONT_FILE_SUFFIXES = frozenset({".ttf", ".otf", ".ttc", ".otc", ".fon"})
_CJK_CHAR_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]")
_CJK_FAMILY_RE = re.compile(
    r"^(?:noto (?:sans|serif) (?:cjk |mono cjk )?(?:sc|tc|hk|jp|kr|cjk)\b"
    r"|source han\b|pingfang\b|harmonyos sans (?:sc|tc)\b|lxgw\b|microsoft yahei\b"
    r"|microsoft jhenghei\b|simhei\b|simsun\b|nsimsun\b|kaiti\b|fangsong\b|dengxian\b"
    r"|heiti\b|songti\b|stheiti\b|stsong\b|stkaiti\b|stfangsong\b|stxihei\b|fz[a-z]+"
    r"|wenquanyi\b|alibaba puhuiti\b|misans\b|oppo sans\b|hiragino\b|yu gothic\b"
    r"|yu mincho\b|meiryo\b|ms (?:p?gothic|p?mincho)\b|malgun gothic\b|zcool\b|smiley sans\b"
    r"|pmingliu\b|mingliu\b|dfkai-sb\b|youyuan\b|lisu\b|stxingkai\b)",
    re.IGNORECASE,
)
_GENERIC_FAMILIES = frozenset(
    {"serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "-apple-system",
     "blinkmacsystemfont", "ui-serif", "ui-sans-serif", "ui-monospace", "inherit", "initial"}
)
_FONT_FAMILY_ATTR_RE = re.compile(r"""font-family\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)
_FONT_FAMILY_CSS_RE = re.compile(r"font-family\s*:\s*([^;}\"]+)", re.IGNORECASE)
_RUN_FONT_PAIR_RE = re.compile(
    r'(<a:latin\b[^>]*?\btypeface=")([^"]*)("[^>]*?/>\s*<a:ea\b[^>]*?\btypeface=")([^"]*)(")'
)
_SLIDE_PART_RE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")


def get_installed_windows_fonts() -> set[str]:
    """Return casefolded installed Windows font names (empty set elsewhere)."""
    if os.name != "nt":
        return set()
    installed: set[str] = set()
    directories = [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        directories.append(Path(local_app_data) / "Microsoft" / "Windows" / "Fonts")
    for directory in directories:
        try:
            for entry in directory.iterdir():
                if entry.suffix.lower() in _FONT_FILE_SUFFIXES:
                    installed.add(entry.stem.casefold())
        except OSError:
            continue
    try:
        import winreg

        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, _FONT_REGISTRY_KEY) as key:
                    for index in range(winreg.QueryInfoKey(key)[1]):
                        label = winreg.EnumValue(key, index)[0]
                        label = re.sub(r"\s*\((?:TrueType|OpenType|All res|VGA res)[^)]*\)\s*$", "", label)
                        installed.update(
                            part.strip().casefold() for part in label.split(" & ") if part.strip()
                        )
            except OSError:
                continue
    except Exception:  # pragma: no cover - registry unavailable
        pass
    return installed


def font_is_installed(name: str, installed: Iterable[str] | None) -> bool:
    """Exact (casefold) or family-prefix match followed by a space/hyphen boundary."""
    wanted = " ".join(str(name).split()).casefold()
    if not wanted or not installed:
        return False
    compact = wanted.replace(" ", "")
    for raw in installed:
        candidate = " ".join(str(raw).split()).casefold()
        if candidate == wanted:
            return True
        if candidate.startswith(wanted) and candidate[len(wanted)] in " -":
            return True
        squashed = candidate.replace(" ", "")
        if squashed == compact or (
            squashed.startswith(compact) and squashed[len(compact)] == "-"
        ):
            return True
    return False


def _split_font_stack(stack: str) -> list[str]:
    return [item.strip().strip("'\"").strip() for item in str(stack).split(",") if item.strip()]


def is_cjk_font_family(name: str) -> bool:
    """True for CJK-character family names and well-known English CJK families."""
    cleaned = str(name).strip().strip("'\"").strip()
    if not cleaned or cleaned.casefold() in _GENERIC_FAMILIES:
        return False
    return bool(_CJK_CHAR_RE.search(cleaned) or _CJK_FAMILY_RE.match(cleaned))


def _intended_cjk_family(stack: str) -> str | None:
    for item in _split_font_stack(stack):
        if is_cjk_font_family(item):
            return item
    return None


def _drawingml_fonts(stack: str, language: str | None) -> tuple[str, str]:
    from svg_to_pptx.drawingml.utils import parse_font_family

    fonts = parse_font_family(stack, language)
    return fonts["latin"], fonts["ea"]


def build_theme_font_spec(
    spec_fonts: Mapping[str, str] | None,
    *,
    installed_fonts: Iterable[str] | None = None,
) -> Any:
    """Build a ThemeFontSpec binding installed intended CJK faces, else ``None``."""
    if not spec_fonts or not isinstance(spec_fonts, Mapping):
        return None
    heading = spec_fonts.get("heading") or spec_fonts.get("body")
    body = spec_fonts.get("body") or spec_fonts.get("heading")
    if not heading or not body:
        return None
    if installed_fonts is None:
        installed_fonts = get_installed_windows_fonts()
    ensure_ppt_master_on_path()
    from svg_to_pptx.drawingml.theme_fonts import ThemeFontFace, ThemeFontSpec

    def resolve(stack: str) -> tuple[str, str, str | None]:
        latin, ea = _drawingml_fonts(stack, None)
        intended = _intended_cjk_family(stack)
        if (
            intended
            and intended != ea
            and is_cjk_font_family(intended)
            and font_is_installed(intended, installed_fonts)
        ):
            return latin, ea, intended
        return latin, ea, None

    resolved = [resolve(str(heading)), resolve(str(body))]
    if not any(item[2] for item in resolved):
        return None
    rebinds = {(latin, ea): intended for latin, ea, intended in resolved if intended}
    faces = []
    for latin, ea, intended in resolved:
        # A face sharing the degraded (latin, ea) pair with a rebound face adopts the
        # rebound CJK face, otherwise its runs would still resolve to +mn/+mj tokens
        # carrying the degraded fallback.
        target = intended or rebinds.get((latin, ea)) or ea
        faces.append(ThemeFontFace(latin=latin, ea=target, cs=latin))
    return ThemeFontSpec(
        major=faces[0],
        minor=faces[1],
        major_family=str(heading),
        minor_family=str(body),
    )


def _stacks_from_svg(svg_path: Path) -> list[str]:
    try:
        text = Path(svg_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    stacks: list[str] = []
    for match in _FONT_FAMILY_ATTR_RE.finditer(text):
        stacks.append(html.unescape(match.group(1) or match.group(2) or ""))
    for match in _FONT_FAMILY_CSS_RE.finditer(text):
        stacks.append(html.unescape(match.group(1)))
    return [stack.strip() for stack in stacks if stack.strip()]


def _binding_map(stacks: Iterable[str], installed: Iterable[str]) -> dict[tuple[str, str], str]:
    """Map degraded (latin, ea) pairs to the single intended installed CJK family."""
    chosen: dict[tuple[str, str], str | None] = {}
    for stack in stacks:
        intended = _intended_cjk_family(stack)
        for language in (None, "zh-CN"):
            try:
                key = _drawingml_fonts(stack, language)
            except Exception:
                continue
            if intended is None:
                chosen.setdefault(key, None)
            elif chosen.get(key) in (None, intended):
                chosen[key] = intended
            else:
                chosen[key] = ""  # ambiguous between two CJK families
    result: dict[tuple[str, str], str] = {}
    for (latin, ea), intended in chosen.items():
        if (
            intended
            and intended != ea
            and is_cjk_font_family(intended)
            and font_is_installed(intended, installed)
        ):
            result[(latin, ea)] = intended
    return result


def _rewrite_slide_fonts(xml: str, mapping: Mapping[tuple[str, str], str]) -> tuple[str, int]:
    count = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal count
        latin = html.unescape(match.group(2))
        ea = html.unescape(match.group(4))
        target = mapping.get((latin, ea))
        if not target or target == ea or not is_cjk_font_family(target):
            return match.group(0)
        count += 1
        escaped = html.escape(target, quote=True)
        return f"{match.group(1)}{match.group(2)}{match.group(3)}{escaped}{match.group(5)}"

    return _RUN_FONT_PAIR_RE.sub(replace, xml), count


def fix_cjk_font_bindings(
    pptx_path: Path | str,
    spec_fonts: Mapping[str, str] | None = None,
    installed_fonts: Iterable[str] | None = None,
    *,
    svg_files: Sequence[Path | str] | None = None,
) -> dict[str, Any]:
    """Restore intended CJK ``<a:ea>`` faces degraded by vendored fallback tables.

    Only installed CJK families are written; Latin faces never reach ``<a:ea>`` and
    ``<a:latin>`` is left untouched.
    """
    ensure_ppt_master_on_path()
    path = Path(pptx_path)
    report: dict[str, Any] = {"runs_rewritten": 0, "slides_changed": []}
    if installed_fonts is None:
        installed_fonts = get_installed_windows_fonts()
    installed = {str(name) for name in installed_fonts}
    if not installed:
        return report

    spec_stacks = [
        str(value) for value in (spec_fonts or {}).values() if isinstance(value, str) and value
    ]
    svg_paths = [Path(item) for item in (svg_files or [])]
    svg_stacks = [_stacks_from_svg(item) for item in svg_paths]
    global_map = _binding_map([*spec_stacks, *(s for group in svg_stacks for s in group)], installed)
    if not global_map:
        return report

    with zipfile.ZipFile(path) as source:
        slide_parts = sorted(
            (int(m.group(1)), info.filename)
            for info in source.infolist()
            if (m := _SLIDE_PART_RE.match(info.filename))
        )
        per_slide = len(slide_parts) == len(svg_paths) and bool(svg_paths)
        slide_maps: dict[str, dict[tuple[str, str], str]] = {}
        for index, (_number, name) in enumerate(slide_parts):
            if per_slide:
                slide_maps[name] = _binding_map([*spec_stacks, *svg_stacks[index]], installed)
            else:
                slide_maps[name] = global_map
        updated: dict[str, bytes] = {}
        for _number, name in slide_parts:
            mapping = slide_maps[name]
            if not mapping:
                continue
            original = source.read(name).decode("utf-8")
            rewritten, changed = _rewrite_slide_fonts(original, mapping)
            if changed:
                updated[name] = rewritten.encode("utf-8")
                report["runs_rewritten"] += changed
                report["slides_changed"].append(name)
        if not updated:
            return report
        temp_path = path.with_name(f".{path.name}.cjkfix-{os.getpid()}.tmp")
        try:
            with zipfile.ZipFile(temp_path, "w") as target:
                for info in source.infolist():
                    data = updated.get(info.filename, None)
                    if data is None:
                        data = source.read(info.filename)
                    target.writestr(info, data, compress_type=info.compress_type)
        except BaseException:
            temp_path.unlink(missing_ok=True)
            raise
    try:
        if __package__:
            from .publish_pair import replace_with_retry
        else:
            from publish_pair import replace_with_retry
        replace_with_retry(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)
    return report


def validate_svg_project_gradients(svg_path: Path | str) -> list[str]:
    """Run both native converter gradient checks without modifying the source."""
    ensure_ppt_master_on_path()
    from svg_to_pptx.drawingml.paths import project_gradient_geometry_errors
    from svg_to_pptx.drawingml.utils import project_gradient_errors

    root = ET.parse(svg_path).getroot()
    return project_gradient_errors(root) + project_gradient_geometry_errors(root)


def validate_animation_package(
    pptx_path: Path | str,
    *,
    require_supported_effects: bool = False,
    skip_slide_numbers: set[int] | None = None,
    check_sound_payloads: bool = True,
) -> None:
    """Validate PPTX slide animation timing via vendored ``pptx_animations``."""
    ensure_ppt_master_on_path()
    from pptx_animations import validate_pptx_animation_package

    validate_pptx_animation_package(
        Path(pptx_path),
        require_supported_effects=require_supported_effects,
        skip_slide_numbers=skip_slide_numbers,
        check_sound_payloads=check_sound_payloads,
    )


def convert_svgs_to_native_pptx(
    svg_files: list[Path],
    output_path: Path,
    *,
    resource_root: Path | None = None,
    notes: dict[str, str] | None = None,
    use_native_shapes: bool = True,
    use_compat_mode: bool = True,
    pptx_structure: str = "flat",
    transition: str | None = None,
    transition_duration: float = 0.5,
    animation: str | None = None,
    animation_trigger: str = "after-previous",
    animation_config: dict[str, Any] | None = None,
    verbose: bool = False,
    spec_fonts: Mapping[str, str] | None = None,
    installed_fonts: Iterable[str] | None = None,
    **kwargs: Any,
) -> Path:
    """Convert one or more SVG files into a native editable DrawingML .pptx.

    ``spec_fonts`` (``03_spec.json`` ``theme.fonts``) enables CJK font rebinding:
    intended installed CJK faces replace the vendored fallback ``<a:ea>`` faces.
    """
    ensure_ppt_master_on_path()
    from svg_to_pptx import create_pptx_with_native_svg

    if spec_fonts is not None and installed_fonts is None:
        installed_fonts = get_installed_windows_fonts()
    if spec_fonts is not None and "theme_font_spec" not in kwargs:
        theme_font_spec = build_theme_font_spec(spec_fonts, installed_fonts=installed_fonts)
        if theme_font_spec is not None:
            kwargs["theme_font_spec"] = theme_font_spec

    resolved_svgs = [Path(p).resolve() for p in svg_files]
    if not resolved_svgs:
        raise ValueError("svg_files must contain at least one SVG file")

    resolved_output = Path(output_path).resolve()
    resolved_output.parent.mkdir(parents=True, exist_ok=True)
    root = Path(resource_root).resolve() if resource_root else resolved_svgs[0].parent

    # On Windows, builder.py unpacks OOXML inside output_path.parent/.pptx-build-<pid>-<uuid>/
    # which can exceed the 260-char MAX_PATH limit when output_path is deeply nested.
    if os.name == "nt" and len(str(resolved_output.parent)) > _WIN_SAFE_PARENT_MAX_LEN:
        stage_dir = Path(tempfile.mkdtemp(prefix="s_", dir=str(_pick_short_stage_base())))
        stage_out = stage_dir / "out.pptx"
        try:
            create_pptx_with_native_svg(
                svg_files=resolved_svgs,
                output_path=stage_out,
                resource_root=root,
                notes=notes,
                enable_notes=bool(notes),
                use_native_shapes=use_native_shapes,
                use_compat_mode=use_compat_mode,
                pptx_structure=pptx_structure,
                transition=transition,
                transition_duration=transition_duration,
                animation=animation,
                animation_trigger=animation_trigger,
                animation_config=animation_config,
                verbose=verbose,
                **kwargs,
            )
            if spec_fonts is not None:
                fix_cjk_font_bindings(
                    stage_out, spec_fonts, installed_fonts, svg_files=resolved_svgs
                )
            shutil.copyfile(stage_out, resolved_output)
        finally:
            shutil.rmtree(stage_dir, ignore_errors=True)
        return resolved_output

    create_pptx_with_native_svg(
        svg_files=resolved_svgs,
        output_path=resolved_output,
        resource_root=root,
        notes=notes,
        enable_notes=bool(notes),
        use_native_shapes=use_native_shapes,
        use_compat_mode=use_compat_mode,
        pptx_structure=pptx_structure,
        transition=transition,
        transition_duration=transition_duration,
        animation=animation,
        animation_trigger=animation_trigger,
        animation_config=animation_config,
        verbose=verbose,
        **kwargs,
    )
    if spec_fonts is not None:
        fix_cjk_font_bindings(
            resolved_output, spec_fonts, installed_fonts, svg_files=resolved_svgs
        )
    return resolved_output
