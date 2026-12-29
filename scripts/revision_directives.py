"""Pin numbered revision requests before editing and check them at delivery."""
import argparse
from pathlib import Path
import re
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import trusted_events
from scripts.critic_observations import concrete
from scripts.contract_versions import require_writable, project_version
from scripts.project_io import atomic, digest, file_digest, local, read
from scripts.project_lock import exclusive

ROUND = re.compile(r"revision_[0-9]+")
LEDGER = "revision_directives.json"
FIELDS = {"id", "verbatim_text", "category", "target_slides", "acceptance_check", "design_conflict_note"}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _pins(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a nonempty revision list")
    pins = []
    for i, row in enumerate(rows, 1):
        if (not isinstance(row, dict) or set(row) != FIELDS
                or type(row["id"]) is not int or row["id"] != i
                or not all(_text(row[k]) for k in ("verbatim_text", "category", "acceptance_check"))
                or not isinstance(row["design_conflict_note"], str)):
            raise ValueError(f"Invalid or missing revision #{i}")
        pages = row["target_slides"]
        if (not isinstance(pages, list) or any(type(n) is not int or n < 1 for n in pages)
                or len(set(pages)) != len(pages)):
            raise ValueError(f"Invalid target_slides for revision #{i}")
        pins.append(digest(row))
    return pins


def _archive(deck):
    return local(deck / "06_output/review/revisions")


def initialize(folder, rows):
    folder = local(Path(folder).absolute())
    if not ROUND.fullmatch(folder.name) or not folder.parent.is_dir():
        raise ValueError("Expected a revision_NN directory under the project")
    pins = _pins(rows)
    require_writable(project_version(folder.parent))
    archive = _archive(folder.parent)
    path = local(folder / LEDGER)
    receipt = local(archive / (folder.name + ".json"))
    with exclusive(archive / "init.lock"):
        if path.exists() or (receipt.exists() and read(receipt) != pins):
            raise ValueError("Revision already initialized")
        if not receipt.exists():
            atomic(receipt, pins)
        atomic(path, [dict(row, status="pending") for row in rows])
    return path


def _load(folder):
    rows = read(folder / LEDGER)
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError(f"Invalid {folder / LEDGER}")
    pins = read(_archive(folder.parent) / (folder.name + ".json"))
    actual = _pins([{k: v for k, v in row.items() if k not in ("status", "evidence")}
                    for row in rows])
    if actual != pins:
        raise ValueError(f"{folder.name}: changed or missing revision directives")
    return rows, pins


def _waiver(folder, number, pin, event_id, reply=None):
    binding = dict(revision=folder.name, id=number, directive_sha256=pin)
    accepted = (f"I waive request {number}", f"同意豁免第{number}条")
    if reply is not None:
        if event_id or reply.strip() not in accepted:
            raise ValueError("Expected explicit waiver of this request")
        event_id = trusted_events.record(folder.parent, "revision_waiver", binding, reply, actor="user")
    event = trusted_events.verify(folder.parent, "revision_waiver", event_id, binding)
    if event.get("actor") != "user" or event["text"].strip() not in accepted:
        raise ValueError(f"Missing user waiver for {folder.name} #{number}")
    return event_id


def waive(folder, number, *, event_id=None, reply=None):
    folder = local(Path(folder).absolute())
    require_writable(project_version(folder.parent))
    with exclusive(_archive(folder.parent) / "init.lock"):
        rows, pins = _load(folder)
        if not 1 <= number <= len(rows):
            raise ValueError("Unknown directive")
        event_id = _waiver(folder, number, pins[number-1], event_id, reply)
        rows[number-1].update(status="user_waived", evidence=dict(event_id=event_id))
        atomic(folder / LEDGER, rows)
    return folder / LEDGER


def _rounds(deck):
    archive = _archive(deck)
    names = {p.name for p in deck.iterdir() if ROUND.fullmatch(p.name)}
    names.update(p.stem for p in archive.glob("*.json"))
    return sorted(names)


def revision_heads(deck):
    """Bind the round set and both files, including partial initialization."""
    def head(path):
        try:
            return file_digest(path)
        except FileNotFoundError:
            return None

    return {name: (head(deck / name / LEDGER), head(_archive(deck) / (name + ".json")))
            for name in _rounds(deck)}


def check_revisions(deck, report):
    for name in _rounds(deck):
        rows, pins = _load(deck / name)
        for row, pin in zip(rows, pins, strict=True):
            label = f"{name} #{row['id']}"
            evidence = row.get("evidence")
            if row.get("status") == "verified" and isinstance(evidence, dict):
                if (evidence.get("render_id") == report["render_id"]
                        and concrete(evidence.get("observation"))
                        and set(row["target_slides"]) <= {p["slide_number"] for p in report["pages"]}):
                    continue
            if row.get("status") == "user_waived" and isinstance(evidence, dict):
                _waiver(deck / name, row["id"], pin, evidence.get("event_id"))
                continue
            raise ValueError(f"{label}: pending or missing current verification evidence")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("requests", type=Path, nargs="?")
    parser.add_argument("--waive", type=int)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--reply")
    source.add_argument("--event")
    args = parser.parse_args()
    try:
        if args.waive is not None and not args.requests:
            print(waive(args.folder, args.waive, event_id=args.event, reply=args.reply))
        elif args.requests and args.waive is None and not (args.reply or args.event):
            print(initialize(args.folder, read(args.requests)))
        else:
            parser.error("Supply requests.json or --waive ID with --reply or --event")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
