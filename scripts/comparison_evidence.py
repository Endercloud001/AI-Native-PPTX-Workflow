"""Verify original pages, first-pass evidence and second-pass results on replay."""
import json
from pathlib import Path
import shutil
import tempfile

from PIL import Image

from scripts import critic_observations as observations, trusted_events
from scripts.project_io import atomic, digest, file_digest, local, read, timestamp
from scripts.template_duties import duties, require_pilot, verify_source


def render_original(deck, source_path, target_png):
    """Render a single reference with its installed native host."""
    return render_originals(deck, [source_path], [target_png])[0]


def render_originals(deck, sources, targets):
    """Batch only compatible canvases, preserving source order and actual renderer per image."""
    from lxml import etree
    from scripts.page_export import ENGINES, export_pages
    from scripts.ppt_master_runtime import convert_svgs_to_native_pptx
    from scripts.template_onboard import original_svg

    temp = local(deck / ".tmp")
    temp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temp, ignore_cleanup_errors=True) as folder:
        groups = {}
        for i, (source, target) in enumerate(zip(sources, targets, strict=True)):
            root = original_svg(source)
            for el in root.iter():
                if el.get("transform") == "translate(0 0) scale(1)":
                    del el.attrib["transform"]
                if el.get("clip-path"):
                    parent = el.getparent()
                    if parent is not None and parent is not root and etree.QName(parent).localname == "svg":
                        parent.set("data-pptx-crop", "1")
            svg = Path(folder) / f"original_{i:04d}.svg"
            svg.write_bytes(etree.tostring(root, encoding="utf-8"))
            canvas = tuple(root.get(attr) for attr in ("viewBox", "width", "height"))
            groups.setdefault(canvas, []).append((i, svg, target))
        renderers = [None] * len(sources)
        for group in groups.values():
            out = Path(folder) / str(group[0][0])
            out.mkdir()
            package = convert_svgs_to_native_pptx([svg for _, svg, _ in group], out / "input.pptx")
            # Keep the former cumulative budget of 120 s per original page.
            engine, paths, records = export_pages(package, out, range(1, len(group) + 1),
                                                  "auto", 1920, 1080, 120 * len(group))
            for (i, _, target), path, record in zip(group, paths, records, strict=True):
                shutil.copyfile(path, target)
                if file_digest(target) != record["png_sha256"]:
                    raise ValueError("Original page changed during export")
                renderers[i] = ENGINES[engine]
        return renderers


def _index(deck, report, *, prepare=False):
    path = local(deck / "02_outline.json")
    if not path.exists():
        return []
    outline = read(path)
    numbers = [p["slide_number"] for p in report["pages"]]
    if report["purpose"] == "pilot":
        require_pilot(outline, numbers)
    bound = [(d, n) for d in duties(outline) for n in numbers if n in d["target_slides"]]
    if not bound:
        return []
    directory = local(observations.root(deck) / "references" / report["render_id"])
    index = local(directory / "index.json")
    # An unsigned file left in the cache cannot choose the reference image.
    creating = prepare and not any(row["packet"]["render_id"] == report["render_id"]
                                   for row in observations._history(deck))
    if creating:
        directory.mkdir(parents=True, exist_ok=True)
    if not creating and not index.exists():
        raise ValueError("Missing original page binding. Prepare --binding before dispatch.")
    saved = [] if creating else read(index)
    if not creating and (not isinstance(saved, list) or len(saved) != len(bound)):
        raise ValueError("Incomplete original page binding")
    # Verify each distinct source/calibration, even if several duties share the same PNG.
    verified, originals, requests = {}, {}, []
    for i, (duty, n) in enumerate(bound):
        key = digest(duty["source"])
        check = key, "calibration" in duty, duty.get("calibration")
        if check not in verified:
            verified[check] = verify_source(deck, duty)
        if key not in originals:
            originals[key] = (i, verified[check], local(directory / f"{i+1:02d}.png"))
        requests.append((key, duty, n))
    positions, paths, targets = zip(*originals.values())
    renderers = (render_originals(deck, paths, targets) if creating
                 else [saved[i]["renderer"] for i in positions])
    images = {}
    for key, target, renderer in zip(originals, targets, renderers, strict=True):
        try:
            with Image.open(target) as image:
                if image.format != "PNG" or image.width * 9 != image.height * 16:
                    raise ValueError("Malformed original PNG")
                image.verify()
        except (OSError, SyntaxError) as exc:
            raise ValueError("Unreadable original PNG") from exc
        images[key] = dict(original_png=target.relative_to(deck).as_posix(),
                           original_sha256=file_digest(target), renderer=renderer)
    pages = {p["slide_number"]: p for p in report["pages"]}
    pairs = [dict(**images[key], source=duty["source"], slide_number=n, target_sha256=pages[n]["png_sha256"],
                  duty_id=duty["duty_id"], required=duty["required"], required_features=duty["required_features"])
             for key, duty, n in requests]
    if creating:
        atomic(index, pairs)
    elif saved != pairs:
        raise ValueError("Changed original page binding or screenshot")
    return pairs


def reference_digest(deck, report, *, prepare=False):
    pairs = _index(deck, report, prepare=prepare)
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
