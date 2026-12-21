"""Runtime bridge to the trimmed vendored hugohe3/ppt-master core library."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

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
    verbose: bool = False,
    **kwargs: Any,
) -> Path:
    """Convert one or more SVG files into a native editable DrawingML .pptx."""
    ensure_ppt_master_on_path()
    from svg_to_pptx import create_pptx_with_native_svg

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
                verbose=verbose,
                **kwargs,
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
        verbose=verbose,
        **kwargs,
    )
    return resolved_output
