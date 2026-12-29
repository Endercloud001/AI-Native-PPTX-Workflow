"""Publish and archive second-pass comparisons after the independent first pass."""
import shutil

from PIL import Image

from scripts import critic_packets as cp, trusted_events
from scripts.project_io import atomic, file_digest, local, now, read
from scripts.contract_versions import require_current
from scripts.template_duties import select_pilot
from scripts.comparison_evidence import (
    _binding, _opened, _path, _pilot_evidence, _verify, archive_names,
    comparison_results, reference_digest, render_original,
)


def open_comparison(deck, report):
    require_current(deck)
    with cp.exclusive(deck):
        packet = cp.current_packet(deck, report)
        if cp._quarantine(deck, packet).exists():
            raise ValueError("Disqualified first reading. Reassign to a fresh viewer.")
        binding = _binding(deck, packet)
        path = _path(deck, packet, "opened.json")
        if not path.exists():
            atomic(path, dict(**binding, opened_at=now()))
        return _opened(deck, packet, binding)


def receive_comparison(deck, report, event_id=None, *, reply_file=None, source=None):
    require_current(deck)
    original = None
    if source:
        if event_id or reply_file:
            raise ValueError("Only one independent source is allowed")
        prepared = cp.current_packet(deck, report)
        opening = _opened(deck, prepared, _binding(deck, prepared))
        original = cp._prepare_reply(deck, prepared, "comparison", source, opened_at=opening["opened_at"])
    with cp.exclusive(deck):
        packet = cp.current_packet(deck, report)
        path = _path(deck, packet, "receipt.json")
        if reply_file or source:
            binding = _opened(deck, packet, _binding(deck, packet))
            if source and (prepared != packet or binding != opening):
                raise ValueError("Comparison changed during host extraction")
            event_id = cp.local_reply(deck, packet, "comparison", binding, reply_file,
                                      read(path) if path.exists() else None, original=original)
        elif trusted_events.evidence_mode(deck) == "local":
            raise ValueError("Use --compare-file with the original independent comparison")
        event, rows = _verify(deck, packet, event_id)
        if path.exists() and read(path) != event:
            raise ValueError("Conflicting comparison. Reassign the review.")
        atomic(path, event)
        return rows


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
        index = next(j for j, p in enumerate(report["pages"], 1) if p["slide_number"] == n)
        pilot = archive / f"pages/slide_{index:02d}.png"
        name = f"comparisons/{i:02d}.png"
        target = local(archive / name)
        target.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(archive / f"originals/{i:02d}.png") as left, Image.open(pilot) as right:
            pair = Image.new("RGB", (1936, 540), "#24374C")
            for x, image in [(0, left), (976, right)]:
                pair.paste(image.convert("RGB").resize((960, 540), Image.Resampling.LANCZOS), (x, 0))
            pair.save(target)
        hashes[name] = file_digest(target)
        comparisons.append(dict(duty_id=row["duty_id"], slide_number=n, source=row["source"],
                                features=row["features"], path=str(target),
                                original=str(archive / f"originals/{i:02d}.png"), pilot=str(pilot)))
    return comparisons
