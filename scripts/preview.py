"""Rebuild changed V6 pages for editing. Never publish a render or review decision."""
import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import shutil
import sys
import tempfile
from xml.etree.ElementTree import ParseError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import contract_versions as versions, page_export
from scripts.outline_approval import gate1_record
from scripts.ppt_master_runtime import get_installed_windows_fonts
from scripts.project_io import atomic, digest, file_digest, local, read
from scripts.project_lock import exclusive
from scripts.render_evidence import current_build
from scripts.slide_inputs import slide_inputs
from scripts.slide_selection import parse_slide_selection


def _inputs(deck, slides, renderer):
    from scripts.build_pptx import require_preview_access
    versions.require_current(deck)
    spec = read(deck / "03_spec.json")
    gate = gate1_record(deck, read(deck / "02_outline.json"))
    plans = spec["slides"]
    numbers = parse_slide_selection(spec["pilot_slides"] if slides is None else slides)
    if max(numbers) > len(plans):
        raise ValueError("Preview slide outside the approved plan")
    require_preview_access(deck, spec, set(numbers))
    shared = digest(dict(version=1, renderer=renderer, gate=gate,
                         fonts=sorted(get_installed_windows_fonts()),
                         spec={k: v for k, v in spec.items() if k != "slides"}))
    result = {}
    for n in numbers:
        page = plans[n-1]
        if page["slide_number"] != n:
            raise ValueError("Unexpected slide order")
        result[n] = digest([shared, page, slide_inputs(deck, [page])])
    return result


def _cache(path):
    try:
        rows = read(path)
    except (FileNotFoundError, json.JSONDecodeError, UnicodeError):
        return {}
    return rows if isinstance(rows, dict) else {}


def preview(deck, *, slides=None, renderer="auto", refresh=False, wps_export=None):
    """Return only the requested originals, reusing verified PNG bytes by page number."""
    deck = Path(deck).resolve()
    if not deck.is_dir() or renderer not in ("auto", *page_export.ENGINES):
        raise ValueError("Expected a project directory and a supported renderer")
    versions.check_migration(deck)
    if versions.project_version(deck, default=None) != versions.CANDIDATE:
        raise ValueError("Incremental preview requires V6. Use build_pptx.py --slides for older projects.")
    versions.require_writable(versions.CANDIDATE)
    out = local(deck / "06_output/preview")
    with exclusive(out / "preview.lock"):
        keys = _inputs(deck, slides, renderer)
        index = local(out / "index.json")
        rows = _cache(index)
        paths = {n: local(out / f"slide_{n:02d}.png") for n in keys}
        dirty, reused = [], []
        for n, key in keys.items():
            row = rows.get(str(n))
            if (refresh or not isinstance(row, dict) or set(row) != {"input", "renderer", "png_sha256"}
                    or row["input"] != key
                    or row.get("renderer") not in page_export.ENGINES.values()
                    or not paths[n].is_file() or file_digest(paths[n]) != row.get("png_sha256")):
                dirty.append(n)
            else:
                reused.append(n)
        if dirty:
            from scripts.build_pptx import build_deck
            build = build_deck(deck, slides=dirty, backup=False)
            package = Path(build["pptx_path"])
            record = current_build(deck, package)
            if (not record or record["purpose"] != "preview" or record["pages"] != dirty
                    or record["build_id"] != build["build_id"]):
                raise ValueError("Preview build superseded")
            with tempfile.TemporaryDirectory(dir=out, ignore_cleanup_errors=True) as tmp:
                root = Path(tmp)
                copy = root / "input.pptx"
                shutil.copyfile(package, copy)
                if file_digest(copy) != record["pptx_sha256"]:
                    raise ValueError("Preview package changed during copy")
                engine, images, pages = page_export.export_pages(
                    copy, root, dirty, renderer, 1920, 1080, 120, wps_export=wps_export)
                if keys != _inputs(deck, slides, renderer):
                    raise ValueError("Preview inputs changed during export")
                if any(file_digest(paths[n]) != rows[str(n)]["png_sha256"] for n in reused):
                    raise ValueError("Preview images changed during export")
                for page, image in zip(pages, images, strict=True):
                    n = page["slide_number"]
                    image.replace(paths[n])
                    rows[str(n)] = dict(input=keys[n], renderer=page_export.ENGINES[engine],
                                        png_sha256=page["png_sha256"])
                atomic(index, rows)
        return dict(purpose="preview", rebuilt=dirty, reused=reused,
                    pages=[dict(slide_number=n, path=str(paths[n]), **rows[str(n)]) for n in keys])


def main():
    from scripts.build_pptx import BuildError
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deck", type=Path)
    parser.add_argument("--slides", help="Original numbers, e.g. 1,4-6. Defaults to pilot_slides.")
    parser.add_argument("--renderer", choices=("auto", *page_export.ENGINES), default="auto")
    parser.add_argument("--refresh", action="store_true", help="Force export after host or font updates.")
    parser.add_argument("--session", action="store_true",
                        help="With --renderer wps, read next or quit on stdin after each preview.")
    args = parser.parse_args()
    session = vars(args).pop("session")
    if session and args.renderer != "wps":
        parser.error("--session requires --renderer wps")
    try:
        with page_export.wps_session() if session else nullcontext() as export:
            while True:
                result = preview(**vars(args), wps_export=export)
                print(json.dumps(result, ensure_ascii=False), flush=True)
                if not session:
                    return
                command = sys.stdin.readline()
                if not command or command.strip() == "quit":
                    return
                if command.strip() != "next":
                    parser.error("Expected next or quit")
                args.refresh = False
    except (BuildError, OSError, ValueError, KeyError, TypeError, RuntimeError, ParseError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
