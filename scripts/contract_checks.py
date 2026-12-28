"""JSON Schema diagnostics, supported canvases and project-relative file checks."""
from dataclasses import dataclass
import json
from pathlib import Path

from scripts import contract_versions as versions
from scripts.project_io import digest

CANVASES = ((1280, 720), (1920, 1080))


def style_digest(spec):
    return digest({"canvas": spec["canvas"], "theme": spec["theme"]})


@dataclass(frozen=True)
class Issue:
    file: Path
    path: str
    code: str
    message: str
    slide_number: int | None = None


def _reject_constant(value):
    raise ValueError(f"Invalid JSON number {value}")


def _load(path, errors, kind=None):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        errors.append(Issue(path, "$", "JSON_PARSE", str(exc)))
        return
    if kind:
        from jsonschema import Draft202012Validator

        version = data.get("schema_version") if isinstance(data, dict) else None
        try:
            directory = versions.schema_dir(version)
        except ValueError as exc:
            errors.append(Issue(path, "$.schema_version", "SCHEMA_const" if version else "SCHEMA_required", str(exc)))
            return
        if kind in ("outline", "spec") and path.name in versions.FILES and version in versions.MULTI and not any(part in (".migration", ".slot-migration") for part in path.parts):
            try:
                for other, message in versions.project_conflicts(path.parent, expected=version, exclude=path):
                    errors.append(Issue(other, "$.schema_version", "VERSION_MISMATCH", message))
            except (ValueError, OSError) as exc:
                errors.append(Issue(path, "$", "VERSION_MISMATCH", str(exc)))
        if isinstance(data, dict) and data.get("schema_version") == "1.0":
            errors.append(Issue(path, "$.schema_version", "LEGACY_READ_ONLY",
                                "Version 1.0 is read-only. Matching tools: 8c08936. "
                                "Preview with migrate_deck.py. Writes require the registered 1.1 tools."))
        schema = directory / f"{kind}.schema.json"
        validator = Draft202012Validator(json.loads(schema.read_text(encoding="utf-8")))
        for error in validator.iter_errors(data):
            field = error.json_path
            if error.validator == "required":
                field += "." + error.message.split("'")[1]
            parts = list(error.absolute_path)
            page = parts[1] + 1 if len(parts) >= 2 and parts[0] in {"slides", "pages"} else None
            errors.append(Issue(path, field, "SCHEMA_" + error.validator, error.message, page))
    return data


def _inside(root, name):
    try:
        candidate = (root / name).resolve()
        if candidate.is_relative_to(root) and candidate != root:
            return candidate
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def library_root(deck):
    """An isolated project may supply an entire library. Never mix two roots by ID."""
    local = deck / "01_sources/templates"
    if local.exists() or local.is_symlink():
        if local.resolve() != local.absolute() or not local.is_dir():
            raise ValueError("Redirected or invalid project template library")
        return local
    return Path(__file__).resolve().parents[1] / "templates"


def check_template_refs(path, spec, templates_root):
    """Resolve template_dir under templates_root and all files under template_dir."""
    candidate = spec.get("schema_version") == versions.CANDIDATE
    if candidate and any(s.get("duty_refs") for s in spec["slides"]):
        # Duty-owned paths are validated against each approved original below.
        # Historical string declarations still belong to the one theme directory.
        if not spec["theme"].get("template_dir") and not any(
            s.get("element_refs") or (s.get("template_layout_ref") and not s.get("duty_refs"))
            for s in spec["slides"]
        ):
            return []
        try:
            templates_root = library_root(path.parent)
        except ValueError as exc:
            return [Issue(path, "$.theme.template_dir", "TEMPLATE_DIR", str(exc))]
    root = Path(templates_root).resolve()
    name = spec["theme"].get("template_dir", "").strip()
    if name.lower().startswith(("templates/", "templates\\")):
        return [Issue(path, "$.theme.template_dir", "TEMPLATE_DIR",
                      "template_dir must be only the directory name relative to templates/ "
                      f"(e.g. '拉特兰数理风'), not a path starting with 'templates/': {name!r}")]
    directory = _inside(root, name)
    if not directory or not directory.is_dir():
        return [Issue(path, "$.theme.template_dir", "TEMPLATE_DIR",
                      f"Expected a template directory under {root}, got {name!r}")]
    errors = []
    for filename in ("brand.json", "catalog.md"):
        entry = _inside(directory, filename)
        if not entry or not entry.is_file():
            errors.append(Issue(path, "$.theme.template_dir", "TEMPLATE_METADATA",
                                f"Missing {filename} under {directory}"))
    for i, slide in enumerate(spec["slides"]):
        ref = slide.get("template_layout_ref")
        if ref and not (candidate and slide.get("duty_refs")):
            layout = _inside(directory, ref)
            if not layout or not layout.is_file():
                errors.append(Issue(path, f"$.slides[{i}].template_layout_ref", "LAYOUT_REF",
                                    f"Missing template layout {ref!r} under {directory}", i + 1))
        for j, ref in enumerate(slide.get("element_refs", [])):
            element = _inside(directory, ref)
            if not element or not element.is_file():
                errors.append(Issue(path, f"$.slides[{i}].element_refs[{j}]", "ELEMENT_REF",
                                    f"Missing template file {ref!r} under {directory}", i + 1))
    return errors


def optional_plan(spec):
    if isinstance(spec, dict):
        return spec
    if isinstance(spec, (str, Path)):
        try:
            loaded = json.loads(Path(spec).read_text(encoding="utf-8-sig"))
            return loaded if isinstance(loaded, dict) else None
        except (OSError, ValueError, RecursionError):
            return None
    return None


def is_structural_slide(slide):
    layout = str(slide.get("layout_pattern") or "").strip().lower()
    page_type = str(slide.get("page_type") or "").strip().lower()
    return layout in versions.STRUCTURAL or layout == "hero_cover" or page_type in versions.STRUCTURAL
