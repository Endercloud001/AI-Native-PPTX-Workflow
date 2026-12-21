"""Runtime bridge to the trimmed vendored hugohe3/ppt-master core library."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
PPT_MASTER_SCRIPTS_DIR = REPO_ROOT / "third_party" / "ppt_master" / "scripts"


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
