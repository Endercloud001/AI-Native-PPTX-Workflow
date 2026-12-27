"""Bind original pages before dispatch and reveal them after the independent first pass."""
from itertools import combinations
import json
from pathlib import Path
import shutil
import tempfile

from PIL import Image

from scripts import critic_packets as cp, trusted_events
from scripts.approvals import atomic, digest, local, now, read, timestamp
from scripts.contract_versions import require_current
from scripts.critic_observations import _inspect, _unique_keys, concrete
from scripts.release_evidence import file_digest
from scripts.template_duties import duties, verify_source


def select_pilot(outline, selected=None):
    """Minimize missing required duties, then page count, then original numbers."""
    pages = sorted(s["slide_number"] for s in outline["slides"])
    targets = {d["duty_id"]: set(d["target_slides"]) for d in duties(outline) if d["required"]}
    if selected is not None:
        if not 2 <= len(selected) <= 3 or len(set(selected)) != len(selected) or set(selected) - set(pages):
            raise ValueError("Use 2–3 distinct approved original pages for the pilot")
        options = [tuple(sorted(selected))]
    else:
        options = (group for count in (2, 3) for group in combinations(pages, count))
    best = None
    for group in options:
        hits = {k: sorted(nums.intersection(group)) for k, nums in targets.items()}
        missing = sorted(k for k, hit in hits.items() if not hit)
        if best is None or len(missing) < len(best["missing"]):
            best = dict(pilot_slides=list(group), covered={k: v for k, v in hits.items() if v}, missing=missing)
        if not missing:
            break
    if best is None:
        raise ValueError("A pilot needs two original pages")
    best["next_step"] = ("reselect_or_reapprove_gate1" if best["missing"] else "prepare_pilot")
    return best


def render_original(deck, source_path, target_png):
    """Convert the verified original page, including its local assets, before host export."""
    from lxml import etree
    from scripts.ppt_master_runtime import convert_svgs_to_native_pptx
    from scripts.render_qa import render_qa
    from scripts.template_skeleton import _original
    temp = local(deck / ".tmp")
    temp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temp, ignore_cleanup_errors=True) as folder:
        original = Path(folder) / "original.svg"
        original.write_bytes(etree.tostring(_original(source_path), encoding="utf-8"))
        package = convert_svgs_to_native_pptx([original], original.with_suffix(".pptx"))
        out = Path(folder) / "reference"
        report = render_qa(package, out_dir=out)
        page, = report["pages"]
        shutil.copyfile(out / page["png_path"], target_png)
        if file_digest(target_png) != page["png_sha256"]:
            raise ValueError("Original page changed during export")
        return report["renderer"]


def _index(deck, report, *, prepare=False):
    path = local(deck / "02_outline.json")
    if not path.exists():
        return []
    outline = read(path)
    numbers = [p["slide_number"] for p in report["pages"]]
    if report["purpose"] == "pilot":
        result = select_pilot(outline, numbers)
        if result["missing"]:
            raise ValueError(f"Missing pilot duties {result['missing']}. Reselect pages or revisit Gate 1.")
    bound = [(d, n) for d in duties(outline) for n in numbers if n in d["target_slides"]]
    if not bound:
        return []
    directory = local(cp.root(deck) / "references" / report["render_id"])
    index = local(directory / "index.json")
    # An unsigned file left in the cache cannot choose the reference image.
    creating = prepare and not any(row["packet"]["render_id"] == report["render_id"]
                                   for row in cp._history(deck))
    if creating:
        directory.mkdir(parents=True, exist_ok=True)
    if not creating and not index.exists():
        raise ValueError("Missing original page binding. Prepare --binding before dispatch.")
    saved = [] if creating else read(index)
    if not creating and (not isinstance(saved, list) or len(saved) != len(bound)):
        raise ValueError("Incomplete original page binding")
    cached, pairs = {}, []
    for i, (duty, n) in enumerate(bound):
        source = duty["source"]
        source_path = verify_source(deck, duty)
        key = digest(source)
        if key not in cached:
            target = local(directory / f"{i+1:02d}.png")
            renderer = render_original(deck, source_path, target) if creating else saved[i]["renderer"]
            try:
                with Image.open(target) as image:
                    if image.format != "PNG" or image.width * 9 != image.height * 16:
                        raise ValueError("Malformed original PNG")
                    image.verify()
            except (OSError, SyntaxError) as exc:
                raise ValueError("Unreadable original PNG") from exc
            cached[key] = dict(original_png=target.relative_to(deck).as_posix(),
                               original_sha256=file_digest(target), renderer=renderer)
        page = next(p for p in report["pages"] if p["slide_number"] == n)
        pairs.append(dict(**cached[key], source=source, slide_number=n, target_sha256=page["png_sha256"],
                          duty_id=duty["duty_id"], required=duty["required"],
                          required_features=duty["required_features"]))
    if creating:
        atomic(index, pairs)
    elif saved != pairs:
        raise ValueError("Changed original page binding or screenshot")
    return pairs


def reference_digest(deck, report, *, prepare=False):
    pairs = _index(deck, report, prepare=prepare)
    return digest(pairs) if pairs else None


def _binding(deck, packet):
    first = cp._receipt(deck, packet)
    if not first or _inspect(deck, packet, first)["errors"]:
        raise ValueError("Complete and archive the first independent observation before comparison")
    dispatch = next((r for r in cp._history(deck) if r["packet"] == packet), None)
    if not dispatch or dispatch.get("observation_sha256") != digest(first):
        raise ValueError("Missing committed first observation")
    pairs = _index(deck, dict(render_id=packet["render_id"], purpose=packet["purpose"],
                             pages=packet["page_facts"]))
    if not pairs or packet.get("reference_sha256") != digest(pairs):
        raise ValueError("Missing or changed original comparison references")
    return dict(**cp.observation_binding(packet), first_sha256=digest(first), pairs=pairs)


def _path(deck, packet, name):
    return local(cp.root(deck) / "comparisons" / packet["packet_id"] / name)


def open_comparison(deck, report):
    require_current(deck)
    with cp.exclusive(deck):
        packet = cp.current_packet(deck, report)
        binding = _binding(deck, packet)
        path = _path(deck, packet, "opened.json")
        if not path.exists():
            atomic(path, dict(**binding, opened_at=now()))
        return _opened(deck, packet, binding)


def _opened(deck, packet, binding):
    path = _path(deck, packet, "opened.json")
    if not path.exists():
        raise ValueError("Missing comparison opening")
    opened = read(path)
    if (opened != dict(**binding, opened_at=opened["opened_at"])
            or timestamp(opened["opened_at"]) < timestamp(cp._receipt(deck, packet)["at"])):
        raise ValueError("Changed or premature comparison opening")
    return opened


def _verify(deck, packet, event_id):
    binding = _opened(deck, packet, _binding(deck, packet))
    event = trusted_events.verify(deck, "comparison", event_id, binding)
    if (event["actor"] != packet["critic"] or event.get("context") != packet["context"]
            or event.get("can_view") is not True or timestamp(event["at"]) <= timestamp(binding["opened_at"])):
        raise ValueError("Unrelated or premature comparison")
    body = json.loads(event["text"], object_pairs_hook=_unique_keys)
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
                    and concrete(f.get("location")) and concrete(f.get("observation")) for f in features)
                or sorted(f["feature"] for f in features) != sorted(pair["required_features"])):
            raise ValueError("Missing comparison feature, location or observation")
        results.append(dict(**pair, features=features, playback=matches[0].get("playback"), compared_at=event["at"],
                            passed=all(f["result"] == "pass" for f in features)))
    return event, results


def receive_comparison(deck, report, event_id=None, *, reply_file=None):
    require_current(deck)
    with cp.exclusive(deck):
        packet = cp.current_packet(deck, report)
        path = _path(deck, packet, "receipt.json")
        if reply_file:
            binding = _opened(deck, packet, _binding(deck, packet))
            event_id = cp.local_reply(deck, packet, "comparison", binding, reply_file,
                                      read(path) if path.exists() else None)
        elif trusted_events.evidence_mode(deck) == "local":
            raise ValueError("Use --compare-file with the original independent comparison")
        event, rows = _verify(deck, packet, event_id)
        if path.exists() and read(path) != event:
            raise ValueError("Conflicting comparison. Reassign the review.")
        atomic(path, event)
        return rows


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
    assigned = [r["packet"] for r in cp._history(deck) if r["packet"]["render_id"] == report["render_id"]]
    if not assigned or assigned[-1] != packet or packet["purpose"] != "pilot":
        raise ValueError("Missing or revoked pilot assignment")
    cp.require_receipt(deck, packet, report["review"])
    rows = comparison_results(deck, packet)
    if any(row["required"] and not row["passed"] for row in rows):
        raise ValueError("Unfulfilled pilot comparison feature")
    sources = {"first.json": cp.root(deck) / "observations" / (packet["packet_id"] + ".json")}
    if rows:
        sources["comparison.json"] = _path(deck, packet, "receipt.json")
        sources["comparison-binding.json"] = _path(deck, packet, "opened.json")
    for i, row in enumerate(rows, 1):
        sources[f"originals/{i:02d}.png"] = deck / row["original_png"]
    return rows, sources


def archive_pilot(deck, archive, report, hashes):
    """Provide the original and approved pilot side by side, retaining both full images."""
    packet = read(archive / "packet.json")
    rows, sources = _pilot_evidence(deck, report, packet)
    for name, source in sources.items():
        target = local(archive / name)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local(source), target)
        hashes[name] = file_digest(target)
    ledger = cp.root(deck) / "issue_history.json"
    atomic(archive / "rechecks.json", read(ledger))
    hashes["rechecks.json"] = file_digest(archive / "rechecks.json")
    comparisons = []
    for i, row in enumerate(rows, 1):
        n = row["slide_number"]
        page = next(p for p in report["pages"] if p["slide_number"] == n)
        name = f"comparisons/{i:02d}.png"
        target = local(archive / name)
        target.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(archive / f"originals/{i:02d}.png") as left, Image.open(archive / page["png_path"]) as right:
            pair = Image.new("RGB", (1936, 540), "#24374C")
            for x, image in [(0, left), (976, right)]:
                pair.paste(image.convert("RGB").resize((960, 540), Image.Resampling.LANCZOS), (x, 0))
            pair.save(target)
        hashes[name] = file_digest(target)
        comparisons.append(dict(duty_id=row["duty_id"], slide_number=n, source=row["source"],
                                features=row["features"], path=str(target),
                                original=str(archive / f"originals/{i:02d}.png"), pilot=str(archive / page["png_path"])))
    return comparisons


def archive_names(deck, archive):
    report, packet = read(archive / "qa_report.json"), read(archive / "packet.json")
    rows, sources = _pilot_evidence(deck, report, packet)
    for name, path in sources.items():
        if file_digest(archive / name) != file_digest(path):
            raise ValueError(f"Archived evidence changed: {name}")
    captured = read(archive / "rechecks.json")
    live = read(cp.root(deck) / "issue_history.json")
    for key in ("events", "scored"):
        if live[key][:len(captured[key])] != captured[key]:
            raise ValueError("Pilot recheck history changed")
    return {"rechecks.json", *sources, *(f"comparisons/{i+1:02d}.png" for i in range(len(rows)))}
