"""Project-scoped revision inventory, immutable versions and offline evidence bundles."""
import argparse
import json
import hashlib
from pathlib import Path
import re
import sys
import tempfile
from xml.etree.ElementTree import ParseError
from zipfile import ZipFile, BadZipFile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.contract_checks import library_root
from scripts.contract_versions import require_current
from scripts.project_io import atomic, digest, file_digest, local, now, read, write_asset_bytes
from scripts.project_lock import commit_lock
from scripts.slide_inputs import slide_inputs

REVIEW = "06_output/review"
STORE = REVIEW + "/versions"
PACKAGE = "06_output/deck.pptx"
QA = "05_qa/qa_report.json"
SAFE = {".md", ".txt", ".json", ".svg", ".png", ".webp", ".jpg", ".jpeg", ".gif",
        ".pdf", ".pptx", ".docx", ".xlsx", ".csv", ".html", ".htm", ".wdp"}
PRIVATE = re.compile(r"(^|[._-])(private|secret|credentials?|tokens?|passwords?|sessions?|api_key)([._-]|$)", re.I)


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}", value):
        raise ValueError("Invalid evidence identifier")
    return value


def _inside(root, name):
    if (not name or "\\" in name or ":" in name or Path(name).is_absolute()
            or any(p in {"", ".", ".."} or p.rstrip(". ") != p or Path(p).is_reserved()
                   for p in name.split("/"))):
        raise ValueError(f"Invalid artifact path {name!r}")
    return local(root / name)


def _walk(folder):
    for path in local(folder).iterdir():
        local(path)
        if path.is_dir():
            yield from _walk(path)
        elif path.is_file():
            yield path


def _eligible(path):
    return (path.suffix.lower() in SAFE and not PRIVATE.search(path.name)
            and not path.name.startswith(("~$", "."))) or path.name == ".workflow.json"


def _describe(path):
    return dict(size=path.stat().st_size, sha256=file_digest(path))


def _sensitive(path, deck):
    if any(PRIVATE.search(p) or p.startswith(".") for p in path.relative_to(deck).parts):
        return True
    return path.suffix.lower() in {".md", ".txt", ".json", ".csv", ".html", ".htm"} and bool(
        re.search(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?i:bearer\s+[A-Za-z0-9._-]{16,}|"
                  rb"(?:password|api[_-]?key|access_token)[\"']?\s*[:=]\s*[\"']?[^\s\"']{6,})",
                  path.read_bytes()))


def _sources(deck, excluded):
    """Mount only template libraries actually selected by this project."""
    for name in (".workflow.json", "02_outline.json", "03_spec.json"):
        if local(deck / name).is_file():
            yield name, deck / name
    for name in ("00_raw", "01_sources", "04_slides", "05_qa", "06_output"):
        base = local(deck / name)
        if not base.is_dir():
            continue
        for child in base.iterdir():
            if child.name.startswith(".") or (name == "06_output" and child.name != "review"
                                               and child.suffix.lower() != ".pptx"):
                continue
            paths = _walk(child) if local(child).is_dir() else (child,)
            for path in paths:
                name_in_project = path.relative_to(deck).as_posix()
                if _eligible(path) and not _sensitive(path, deck):
                    yield name_in_project, path
                elif name_in_project.startswith(("00_raw/", "01_sources/", "04_slides/")):
                    excluded.append(name_in_project)


def _templates(deck, outline, spec, gaps):
    from scripts.template_duties import verify_source
    from scripts.template_layout import _template
    root = library_root(deck)
    selected = set()
    for duty in outline.get("visual_strategy", {}).get("template_duties", []):
        try:
            selected.add(verify_source(deck, duty).parent.parent)
        except (OSError, ValueError, KeyError) as exc:
            gaps.append(f"template: {exc}")
    name = spec.get("theme", {}).get("template_dir")
    if name and any(s.get("element_refs") or (s.get("template_layout_ref") and not s.get("duty_refs"))
                    for s in spec.get("slides", [])):
        try:
            selected.add(_template(root, name))
        except ValueError as exc:
            gaps.append(str(exc))
    if root == deck / "01_sources/templates":
        return
    for directory in selected:
        for path in _walk(directory):
            if _eligible(path) and (path.parent.name in {"assets", "layouts", "elements"}
                                    or path.name in {"catalog.md", "brand.json", "elements_index.json"}):
                yield "01_sources/templates/" + path.relative_to(root).as_posix(), path


def _input(deck, name, gaps):
    path = _inside(deck, name)
    try:
        value = read(path)
        if not isinstance(value, dict):
            raise ValueError("expected object")
        return value
    except (OSError, ValueError) as exc:
        gaps.append(f"{name}: {exc}")
        return {}


def _inventory(deck, purpose):
    if purpose not in {"revision", "retro"}:
        raise ValueError("Unknown purpose")
    gaps, refs = [], {}
    outline = _input(deck, "02_outline.json", gaps)
    spec = _input(deck, "03_spec.json", gaps)
    excluded = []
    paths = dict(_sources(deck, excluded))
    paths.update(_templates(deck, outline, spec, gaps))
    for page in spec.get("slides", []):
        try:
            _inside(deck / "04_slides", page["output_svg"])
            for name in slide_inputs(deck, [page]):
                refs.setdefault("04_slides/" + name, []).append(page["slide_number"])
        except (ValueError, OSError, KeyError, ParseError) as exc:
            gaps.append(f"slide {page.get('slide_number')}: {exc}")
    if any(s.get("source_refs") for s in outline.get("slides", [])):
        manifest = _input(deck, "01_sources/manifest.json", gaps)
        for name in ["KEY_FACTS_ANCHOR.md", *(s["filename"] for s in manifest.get("sources", []))]:
            if "01_sources/" + name not in paths:
                gaps.append("01_sources/" + name)
    if purpose == "retro":
        for name in paths:
            if name.endswith("/opened.json") and name[:-11]+"receipt.json" not in paths:
                gaps.append(name + " missing comparison receipt.json")
    files = {name: _describe(path) for name, path in paths.items()}
    for name in refs:
        if name not in files:
            gaps.append("unavailable dependency: " + name)
    report = _input(deck, QA, gaps) if QA in paths else {}
    if purpose == "revision":
        gaps.extend("excluded input: " + name for name in excluded)
    if purpose == "retro":
        images = {row["sha256"] for row in files.values()}
        for name, path in paths.items():
            if name.startswith(REVIEW + "/packets/") and path.suffix == ".json":
                for page in _input(deck, name, gaps).get("page_facts", []):
                    sha = page.get("png_sha256")
                    if sha and sha not in images and not blob(deck, sha).is_file():
                        gaps.append(f"{name}: missing original page {page['slide_number']} {sha}")
    status = report.get("status", "incomplete")
    if REVIEW + "/score-intent.json" in paths:
        status = "interrupted_score"
    for duty in outline.get("visual_strategy", {}).get("template_duties", []):
        direct = duty.get("reference_export", {})
        for field in ("mapping", "pptx"):
            if direct.get(field) and direct[field] not in paths:
                gaps.append("missing reference: " + direct[field])
    manual = _edited(deck, files.get(PACKAGE, {}).get("sha256"))
    return dict(purpose=purpose, schema_version=outline.get("schema_version"),
                build_id=report.get("build_id"), render_id=report.get("render_id"),
                run_status=status, evidence_gaps=gaps,
                files=files, references=refs, pilot_slides=spec.get("pilot_slides", []),
                excluded=sorted(excluded), manual_edit=manual, original_signatures="not_verified"), paths


def inventory(deck, purpose="revision"):
    return _inventory(local(deck.absolute()), purpose)[0]


def impact(before, after):
    """Recommend the earliest affected step. Never replace the actual gate checks."""
    old, new = before["files"], after["files"]
    changed = sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))
    pages = sorted({n for item in (before, after) for k in changed
                    for n in item["references"].get(k, [])})
    if any(k.startswith(("00_raw/", "01_sources/", "02_outline.", ".workflow.")) for k in changed):
        step = "gate1"
    elif "03_spec.json" in changed or set(pages).intersection(after["pilot_slides"]):
        step = "gate2"
    else:
        step = "build" if pages else "recover"
    return dict(pages=pages, changed=changed, next_step=step, manual_edit=after["manual_edit"])


def blob(deck, sha):
    if not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError("Invalid blob digest")
    return local(deck / STORE / "objects" / sha)


def _save(deck, path, sha):
    dest = blob(deck, sha)
    if not dest.exists():
        write_asset_bytes(dest, local(path).read_bytes())
    if file_digest(dest) != sha:
        raise ValueError(f"Corrupt or changed original: {path}")


def version(deck, render_id):
    path = local(deck / STORE / (_id(render_id) + ".json"))
    record = read(path)
    if record["render_id"] != render_id or digest(record["files"]) != record["inventory_sha256"]:
        raise ValueError("Inconsistent version")
    for row in record["files"].values():
        if _describe(blob(deck, row["sha256"])) != row:
            raise ValueError("Corrupt version object")
    return record


def _edited(deck, sha):
    path = local(deck / REVIEW / "builds/current-final.json")
    if not sha or not path.exists():
        return False
    current = read(path)
    build = read(path.parent / (_id(current["build_id"]) + ".json"))
    return sha != build["pptx_sha256"]


def _freeze(deck, report):
    rid = _id(report["render_id"])
    receipt = read(deck / REVIEW / "reviews" / (rid + ".json"))
    if not receipt.get("sealed") or receipt["sha256"] != digest(report):
        raise ValueError("Cannot archive unsealed QA")
    dest = local(deck / STORE / (rid + ".json"))
    if dest.exists():
        if version(deck, rid)["report_sha256"] != digest(report):
            raise ValueError("Changed sealed report")
        return
    data, paths = _inventory(deck, "revision")
    if data["files"][PACKAGE]["sha256"] != report["pptx_sha256"]:
        raise ValueError("Changed package before archival")
    # Approval archives and immutable event files already have durable owners.
    files = {k:v for k,v in data["files"].items() if not k.startswith(REVIEW + "/")}
    for name, row in files.items():
        _save(deck, paths[name], row["sha256"])
    atomic(dest, dict(render_id=rid, build_id=report["build_id"], report_sha256=digest(report),
                      files=files, inventory_sha256=digest(files), references=data["references"],
                      pilot_slides=data["pilot_slides"], approval_basis=report["approval_basis"]))
    atomic(dest.parent / "latest.json", {"render_id": rid})


def preserve_edit(deck, source):
    """Save a separate original, and identify changed OOXML parts without importing approvals."""
    require_current(deck)
    source = local(source.absolute())
    sha = file_digest(source)
    _save(deck, source, sha)
    latest = local(deck / STORE / "latest.json")
    result = dict(sha256=sha, source=source.name, changed_parts=None, needs_reconciliation=True)
    if latest.exists():
        previous = version(deck, read(latest)["render_id"])
        saved = previous["files"][PACKAGE]["sha256"]
        if saved == sha:
            return dict(result, needs_reconciliation=False, changed_parts=[])
        def parts(key):
            with ZipFile(blob(deck, key)) as doc:
                return {name: hashlib.sha256(doc.read(name)).hexdigest() for name in doc.namelist()}
        try:
            old, new = parts(saved), parts(sha)
            result["changed_parts"] = sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))
        except BadZipFile:
            result["error"] = "Unreadable package. Preserved bytes for recovery."
    atomic(deck / STORE / "manual" / (sha+".json"), result)
    return result


def capture_round(deck, stage):
    """Caller owns publication lock. Tests opt into round capture before the first operation."""
    if stage == "before_build":
        last = local(deck / STORE / "latest.json")
        if last.exists():
            version(deck, read(last)["render_id"])
        package = local(deck / PACKAGE)
        if package.exists() and _edited(deck, sha := file_digest(package)):
            preserve_edit(deck, package)
            raise ValueError(f"Preserved manual edits in {blob(deck,sha)}. Reconcile before rebuilding.")
    if stage == "score":
        report = read(deck / QA)
        if report.get("status") == "passed" and report.get("schema_version") == "1.3":
            _freeze(deck, report)
    active = local(deck / REVIEW / "runs/active.json")
    if active.exists():
        _checkpoint(deck, read(active)["run_id"], stage)


def check_cleanup(deck):
    """Allow explicit invalidating maintenance only after preserving active evidence."""
    if local(deck / REVIEW / "runs/active.json").exists():
        raise ValueError("Active test run. Finish evidence capture before cleaning.")
    latest = local(deck / STORE / "latest.json")
    if latest.exists():
        version(deck, read(latest)["render_id"])


def _run(deck, run_id):
    return local(deck / REVIEW / "runs" / _id(run_id))


def begin(deck, run_id):
    require_current(deck)
    with commit_lock(deck, "begin test"):
        root = _run(deck, run_id)
        active = local(root.parent / "active.json")
        if root.exists() or active.exists():
            raise ValueError("Run already exists or active")
        base = inventory(deck, "retro")
        atomic(root / "baseline.json", dict(start=now(), files=base["files"]))
        atomic(active, dict(run_id=run_id))


def _checkpoint(deck, run_id, stage):
    root = _run(deck, run_id)
    data, paths = _inventory(deck, "retro")
    files = {k:v for k,v in data["files"].items() if not k.startswith((STORE+"/", REVIEW+"/runs/"))}
    if stage == "score":
        files.pop(REVIEW + "/score-intent.json", None)
        data["run_status"] = read(deck / QA)["status"]
    baseline = read(root / "baseline.json")["files"]
    files = {k:v for k,v in files.items() if not k.startswith(REVIEW+"/") or baseline.get(k) != v}
    for name, row in files.items():
        _save(deck, paths[name], row["sha256"])
    record = dict(stage=stage, files=files, build_id=data["build_id"], render_id=data["render_id"],
                  run_status=data["run_status"], references=data["references"])
    atomic(root / (stage+"-"+digest(record)+".json"), record)


def finish(deck, run_id):
    require_current(deck)
    with commit_lock(deck, "finish test"):
        active = _run(deck, run_id).parent / "active.json"
        if read(active)["run_id"] != run_id:
            raise ValueError("Different active run")
        _checkpoint(deck, run_id, "finish")
        active.unlink()


def _selection(deck, purpose, run_id):
    data, paths = _inventory(deck, purpose)
    if purpose == "retro":
        root = _run(deck, run_id)
        baseline = read(root / "baseline.json")["files"]
        prefix = root.relative_to(deck).as_posix() + "/"
        data["run_id"] = run_id
        data["capture_finished"] = any(root.glob("finish-*.json"))
        if QA in paths and baseline.get(QA) == data["files"][QA]:
            data["run_status"] = "baseline_only"
        # Existing project history remains referenced by digest, not attributed to this run.
        for name in list(paths):
            if ((name.startswith(REVIEW+"/runs/") and not name.startswith(prefix))
                    or name.startswith(STORE+"/")
                    or (name.startswith(REVIEW+"/") and baseline.get(name) == data["files"][name])):
                paths.pop(name)
                data["files"].pop(name)
        for index in root.glob("*.json"):
            if index.name == "baseline.json":
                continue
            for row in read(index)["files"].values():
                sha = row["sha256"]
                src = blob(deck, sha)
                key = src.relative_to(deck).as_posix()
                if not src.exists():
                    data["evidence_gaps"].append("missing historical object " + key)
                else:
                    paths[key], data["files"][key] = src, row
    else:
        for src in local(deck / STORE / "objects").glob("*"):
            name = src.relative_to(deck).as_posix()
            if file_digest(src) != src.name:
                raise ValueError("Corrupt archive " + name)
            paths[name], data["files"][name] = src, _describe(src)
    return data, paths


def verify(bundle, expected=None):
    bundle = local(bundle.absolute())
    target = local(bundle / "manifest.json")
    sha = file_digest(target)
    if expected and expected != sha:
        raise ValueError("Manifest changed since export")
    data = read(target)
    actual = {p.relative_to(bundle).as_posix() for p in _walk(bundle) if p != target}
    if actual != set(data["files"]) or len(actual) != len({n.casefold() for n in actual}):
        raise ValueError("Missing, duplicate or unlisted bundle entries")
    for name, row in data["files"].items():
        if _describe(_inside(bundle, name)) != row:
            raise ValueError("Damaged artifact: " + name)
    return dict(bundle_integrity=True, manifest_sha256=sha, file_count=len(actual),
                **{key: data[key] for key in ("run_status","original_signatures","evidence_gaps")})


def export(deck, purpose, run_id, out):
    deck, out = local(deck.absolute()), local(out.absolute())
    if out.is_relative_to(deck) or out.exists():
        raise ValueError("Choose a new destination outside the project")
    data, paths = _selection(deck, purpose, run_id)
    if set(data["files"]) != set(paths):
        raise ValueError("Incomplete export selection")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        stage = Path(folder) / "bundle"
        for name, path in paths.items():
            dest = _inside(stage, name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as stream:
                stream.write(local(path).read_bytes())
        atomic(stage / "manifest.json", data)
        result = verify(stage)
        if _selection(deck, purpose, run_id)[0] != data:
            raise ValueError("Project changed during export")
        if out.exists():
            raise ValueError("Destination appeared during export")
        stage.rename(out)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["begin","finish","inventory","export","verify","preserve-edit"])
    parser.add_argument("path", type=Path)
    parser.add_argument("--purpose", choices=["retro","revision"], default="revision")
    parser.add_argument("--run-id")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--pptx", type=Path)
    parser.add_argument("--expected-sha256")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        deck = local(args.path.absolute())
        if args.action == "preserve-edit":
            if not args.pptx:
                parser.error("preserve-edit requires --pptx")
            require_current(deck)
            with commit_lock(deck, "preserve edit"):
                result = preserve_edit(deck, args.pptx)
        elif args.action == "inventory":
            result = inventory(deck, args.purpose)
            latest = local(deck / STORE / "latest.json")
            if latest.exists():
                result["impact"] = impact(version(deck, read(latest)["render_id"]), result)
        elif args.action == "export":
            if not args.out:
                parser.error("export requires --out")
            result = export(deck, args.purpose, args.run_id, args.out)
        elif args.action == "verify":
            result = verify(deck, args.expected_sha256)
        else:
            (begin if args.action=="begin" else finish)(deck, _id(args.run_id))
            result = dict(run_id=args.run_id, action=args.action)
        print(json.dumps(result, ensure_ascii=False))
        return int(args.action == "inventory" and bool(result["evidence_gaps"]))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        print(json.dumps(dict(error=str(exc), bundle_integrity=False), ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
