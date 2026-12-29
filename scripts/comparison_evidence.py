"""Verify original pages, first-pass evidence and second-pass results on replay."""
from contextlib import contextmanager
import json
import re
from pathlib import Path
import shutil
import tempfile

from PIL import Image

from scripts import critic_observations as observations, trusted_events
from scripts.project_io import atomic, digest, file_digest, local, read, timestamp, write_asset_bytes
from scripts.template_duties import duties, require_pilot, verify_source


def render_original(deck, source_path, target_png):
    """Render a single reference with its installed native host."""
    return render_originals(deck, [source_path], [target_png])[0]


def _converted(sources, folder):
    """Try each same-canvas batch, falling back to the same single-page recipe on both paths."""
    from lxml import etree
    from scripts.ppt_master_runtime import convert_svgs_to_native_pptx
    from scripts.template_layout import standalone_svg
    from scripts.reference_clip import prepare_clips

    groups = {}
    for i, source in enumerate(sources):
        root = standalone_svg(source)
        prepare_clips(root)
        for el in root.iter():
            if el.get("transform") == "translate(0 0) scale(1)":
                del el.attrib["transform"]
            if el.get("clip-path"):
                parent = el.getparent()
                if parent is not None and parent is not root and etree.QName(parent).localname == "svg":
                    parent.set("data-pptx-crop", "1")
        svg = folder / f"original_{i:04d}.svg"
        svg.write_bytes(etree.tostring(root, encoding="utf-8"))
        canvas = tuple(root.get(attr) for attr in ("viewBox", "width", "height"))
        groups.setdefault(canvas, []).append((i, svg))

    def convert(group):
        out = folder / f"group-{group[0][0]}-{len(group)}"
        out.mkdir()
        try:
            package = convert_svgs_to_native_pptx([svg for _, svg in group], out / "input.pptx")
        except (ImportError, OSError):
            raise
        except Exception as exc:
            if len(group) == 1:
                raise ValueError(f"REFERENCE_CONVERSION {sources[group[0][0]]}: {exc}") from exc
            for row in group:
                yield from convert([row])
        else:
            yield package, out, [i for i, _ in group]

    for group in groups.values():
        yield from convert(group)


def probe_originals(sources):
    """Perform the actual native conversion without starting an Office host."""
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            return [indices for _, _, indices in _converted(sources, Path(folder))]
    except FileNotFoundError as exc:
        raise ValueError(f"REFERENCE_MISSING: {exc}") from exc
    except (ImportError, OSError) as exc:
        raise ValueError(f"REFERENCE_ENVIRONMENT: {exc}") from exc


def _export(package, out, mappings):
    """Always export the complete presentation. Only then select the mapped original positions."""
    from pptx import Presentation
    from scripts.page_export import ENGINES, export_pages

    count = len(Presentation(package).slides)
    engine, paths, records = export_pages(package, out, range(1, count + 1),
                                         "auto", 1920, 1080, 120 * count)
    for n, target in mappings:
        if not 1 <= n <= count or records[n-1]["slide_number"] != n:
            raise ValueError("Missing original page mapping")
        shutil.copyfile(paths[n-1], target)
        if file_digest(target) != records[n-1]["png_sha256"]:
            raise ValueError("Original page changed during export")
    return ENGINES[engine]


def render_originals(deck, sources, targets):
    """Batch only compatible canvases, preserving source order and actual renderer per image."""
    if len(sources) != len(targets):
        raise ValueError("Original count differs from target count")
    temp = local(deck / ".tmp")
    temp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temp, ignore_cleanup_errors=True) as folder:
        renderers = [None] * len(sources)
        for package, out, indices in _converted(sources, Path(folder)):
            engine = _export(package, out, [(n, targets[i]) for n, i in enumerate(indices, 1)])
            for i in indices:
                renderers[i] = engine
        return renderers


def _mapped(deck, originals, folder):
    from scripts.template_duties import reference_package
    by_package, result = {}, {}
    for key, (_, _, duty) in originals.items():
        ref = duty.get("reference_export")
        if ref:
            by_package.setdefault(ref["pptx_sha256"], []).append((key, duty))
    for sha, rows in by_package.items():
        out = folder / sha
        out.mkdir()
        package = out / "source.pptx"
        shutil.copyfile(reference_package(deck, rows[0][1]), package)
        if file_digest(package) != sha:
            raise ValueError("Original PPTX changed before export")
        engine = _export(package, out, [(d["reference_export"]["original_page"], folder / (k + ".png"))
                                         for k, d in rows])
        for key, _ in rows:
            result[key] = engine
    return result


def _sources(deck, bound):
    verified, originals, requests = {}, {}, []
    for i, (duty, n) in enumerate(bound):
        key = digest([duty["source"], duty.get("reference_export")])
        check = key, "calibration" in duty, duty.get("calibration")
        if check not in verified:
            verified[check] = verify_source(deck, duty)
        originals.setdefault(key, (i, verified[check], duty))
        requests.append((key, duty, n))
    return originals, requests


def probe_duties(deck, outline):
    """Gate 1 checks every promised source, including adapted and deferred duties."""
    from scripts.template_layout import directory_kind, standalone_svg

    originals, _ = _sources(deck, [(d, None) for d in duties(outline)])
    for duty in duties(outline):
        if (duty["role"] == "structure" and duty.get("calibration")
                and any(outline["slides"][n-1]["page_type"] == "toc" for n in duty["target_slides"])):
            directory_kind(standalone_svg(verify_source(deck, duty)), read(deck / duty["calibration"]))
    if not originals:
        return
    try:
        paths = [path for _, path, duty in originals.values() if "reference_export" not in duty]
        if paths:
            probe_originals(paths)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            _mapped(deck, originals, Path(folder))
    except (RuntimeError, SyntaxError, ImportError) as exc:
        raise ValueError(f"REFERENCE_EXPORT: {exc}") from exc


def _plan(deck, report):
    path = local(deck / "02_outline.json")
    if not path.exists():
        return None
    outline = read(path)
    numbers = [p["slide_number"] for p in report["pages"]]
    if report["purpose"] == "pilot":
        require_pilot(outline, numbers)
    bound = [(d, n) for d in duties(outline) for n in numbers if n in d["target_slides"]]
    if not bound:
        return None
    if not re.fullmatch("[a-zA-Z0-9_-]+", report["render_id"]):
        raise ValueError("Invalid render ID")
    directory = local(observations.root(deck) / "references" / report["render_id"])
    originals, requests = _sources(deck, bound)
    return directory, originals, requests, outline.get("schema_version") == "1.3"


def _creating(deck, report):
    return not any(row["packet"]["render_id"] == report["render_id"] for row in observations._history(deck))


def _png(path):
    try:
        with Image.open(local(path)) as image:
            if image.format != "PNG" or image.width * 9 != image.height * 16:
                raise ValueError("Malformed original PNG")
            image.verify()
        return file_digest(path)
    except (OSError, SyntaxError) as exc:
        raise ValueError("Unreadable original PNG") from exc


@contextmanager
def prepare_references(deck, report):
    """Stage host work outside the critic lock. No official index is changed here."""
    plan = _plan(deck, report)
    if not plan or not _creating(deck, report):
        yield False
        return
    with _stage(deck, plan) as staged:
        yield staged


@contextmanager
def _stage(deck, plan):
    directory, originals, requests, _ = plan
    temp = local(deck / ".tmp")
    temp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temp, ignore_cleanup_errors=True) as folder:
        folder = Path(folder)
        keys = [key for key, (_, _, d) in originals.items() if "reference_export" not in d]
        engines = _mapped(deck, originals, folder)
        if keys:
            results = render_originals(deck, [originals[k][1] for k in keys], [folder / (k+".png") for k in keys])
            engines.update(zip(keys, results, strict=True))
        yield directory, requests, {k: (folder / (k+".png"), _png(folder / (k+".png")), engines[k])
                                    for k in originals}


def _blob(directory, sha):
    if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError("Invalid original PNG digest")
    return local(directory.parent / "blobs" / (sha + ".png"))


def _index(deck, report, *, prepare=False, prepared=None):
    plan = _plan(deck, report)
    if not plan:
        if prepared:
            raise ValueError("Changed reference duties during preparation")
        return []
    directory, originals, requests, blobs = plan
    creating = prepare and _creating(deck, report)
    if creating and prepared is None:
        with _stage(deck, plan) as staged:
            return _publish_index(deck, report, plan, staged)
    if creating and not prepared:
        raise ValueError("Missing staged original references")
    return _publish_index(deck, report, plan, prepared if creating else None)


def _publish_index(deck, report, plan, prepared):
    directory, originals, requests, blobs = plan
    index = local(directory / "index.json")
    if prepared:
        if prepared[:2] != (directory, requests):
            raise ValueError("Changed reference duties during preparation")
    else:
        if not index.exists():
            raise ValueError("Missing original page binding. Prepare --binding before dispatch.")
        saved = read(index)
        if not isinstance(saved, list) or len(saved) != len(requests):
            raise ValueError("Incomplete original page binding")
    images = {}
    for key, (i, _, _) in originals.items():
        legacy = local(directory / f"{i+1:02d}.png")
        if prepared:
            staged, sha, renderer = prepared[2][key]
            target = _blob(directory, sha) if blobs else legacy
            if not blobs or not target.exists():
                if file_digest(staged) != sha:
                    raise ValueError("Changed staged original")
                write_asset_bytes(target, staged.read_bytes())
        else:
            row = saved[i]
            sha, renderer = row["original_sha256"], row["renderer"]
            target = (legacy if row["original_png"] == legacy.relative_to(deck).as_posix()
                      else _blob(directory, sha))
        if _png(target) != sha:
            raise ValueError("Changed original page binding or screenshot")
        images[key] = dict(original_png=target.relative_to(deck).as_posix(), original_sha256=sha, renderer=renderer)
    pages = {p["slide_number"]: p for p in report["pages"]}
    pairs = [dict(**images[key], source=duty["source"], slide_number=n, target_sha256=pages[n]["png_sha256"],
                  duty_id=duty["duty_id"], required=duty["required"], required_features=duty["required_features"],
                  **({"reference_export": duty["reference_export"]} if "reference_export" in duty else {}))
             for key, duty, n in requests]
    if prepared:
        atomic(index, pairs)
    elif saved != pairs:
        raise ValueError("Changed original page binding or screenshot")
    return pairs


def reference_digest(deck, report, *, prepare=False, prepared=None):
    pairs = _index(deck, report, prepare=prepare, prepared=prepared)
    return digest(pairs) if pairs else None


def _binding(deck, packet):
    first = observations._receipt(deck, packet)
    if not first or observations._inspect(deck, packet, first)["errors"]:
        raise ValueError("Complete and archive the first independent observation before comparison")
    dispatch = next((r for r in observations._history(deck) if r["packet"] == packet), None)
    if not dispatch or dispatch.get("observation_sha256") != digest(first):
        raise ValueError("Missing committed first observation")
    pairs = _index(deck, dict(render_id=packet["render_id"], purpose=packet["purpose"],
                             pages=packet["page_facts"]))
    if not pairs or packet.get("reference_sha256") != digest(pairs):
        raise ValueError("Missing or changed original comparison references")
    return dict(**observations.observation_binding(packet), first_sha256=digest(first), pairs=pairs)


def _path(deck, packet, name):
    return local(observations.root(deck) / "comparisons" / packet["packet_id"] / name)


def _opened(deck, packet, binding):
    path = _path(deck, packet, "opened.json")
    if not path.exists():
        raise ValueError("Missing comparison opening")
    opened = read(path)
    if (opened != dict(**binding, opened_at=opened["opened_at"])
            or timestamp(opened["opened_at"]) < timestamp(observations._receipt(deck, packet)["at"])):
        raise ValueError("Changed or premature comparison opening")
    return opened


def _verify(deck, packet, event_id):
    binding = _opened(deck, packet, _binding(deck, packet))
    event = trusted_events.verify(deck, "comparison", event_id, binding)
    if (event["actor"] != packet["critic"] or event.get("context") != packet["context"]
            or event.get("can_view") is not True or timestamp(event["at"]) <= timestamp(binding["opened_at"])):
        raise ValueError("Unrelated or premature comparison")
    body = json.loads(event["text"], object_pairs_hook=observations._unique_keys)
    rows = body.get("comparisons") if isinstance(body, dict) else None
    if not isinstance(rows, list) or len(rows) != len(binding["pairs"]):
        raise ValueError("Incomplete comparison")
    results = []
    for pair in binding["pairs"]:
        matches = [r for r in rows if isinstance(r, dict) and r.get("duty_id") == pair["duty_id"]
                   and type(r.get("slide_number")) is int and r["slide_number"] == pair["slide_number"]]
        if len(matches) != 1 or not isinstance(matches[0].get("features"), list):
            raise ValueError("Wrong duty or original page in comparison")
        features = matches[0]["features"]
        if (not all(isinstance(f, dict) and isinstance(f.get("feature"), str)
                    and f.get("result") in ("pass", "gap")
                    and observations.concrete(f.get("location"))
                    and observations.concrete(f.get("observation")) for f in features)
                or sorted(f["feature"] for f in features) != sorted(pair["required_features"])):
            raise ValueError("Missing comparison feature, location or observation")
        results.append(dict(**pair, features=features, playback=matches[0].get("playback"), compared_at=event["at"],
                            passed=all(f["result"] == "pass" for f in features)))
    return event, results


def comparison_results(deck, packet):
    if not packet.get("reference_sha256"):
        return []
    path = _path(deck, packet, "receipt.json")
    if not path.exists():
        raise ValueError("Missing comparison receipt")
    saved = read(path)
    event, rows = _verify(deck, packet, saved["id"])
    if event != saved:
        raise ValueError("Changed comparison receipt")
    return rows


def _pilot_evidence(deck, report, packet):
    assigned = [r["packet"] for r in observations._history(deck) if r["packet"]["render_id"] == report["render_id"]]
    if not assigned or assigned[-1] != packet or packet["purpose"] != "pilot":
        raise ValueError("Missing or revoked pilot assignment")
    observations.require_receipt(deck, packet, report["review"])
    rows = comparison_results(deck, packet)
    if any(row["required"] and not row["passed"] for row in rows):
        raise ValueError("Unfulfilled pilot comparison feature")
    sources = {"first.json": observations.root(deck) / "observations" / (packet["packet_id"] + ".json")}
    if rows:
        sources["comparison.json"] = _path(deck, packet, "receipt.json")
        sources["comparison-binding.json"] = _path(deck, packet, "opened.json")
    for i, row in enumerate(rows, 1):
        sources[f"originals/{i:02d}.png"] = deck / row["original_png"]
    return rows, sources


def archive_names(deck, archive):
    report, packet = read(archive / "qa_report.json"), read(archive / "packet.json")
    rows, sources = _pilot_evidence(deck, report, packet)
    for name, path in sources.items():
        if file_digest(archive / name) != file_digest(path):
            raise ValueError(f"Archived evidence changed: {name}")
    captured = read(archive / "rechecks.json")
    live = read(observations.root(deck) / "issue_history.json")
    for key in ("events", "scored"):
        if live[key][:len(captured[key])] != captured[key]:
            raise ValueError("Pilot recheck history changed")
    return {"rechecks.json", *sources, *(f"comparisons/{i+1:02d}.png" for i in range(len(rows)))}
