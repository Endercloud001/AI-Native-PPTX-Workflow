"""Read-only recovery advice. Never replace user approvals or review decisions."""
import argparse
import json
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.project_io import local, read
from scripts.contract_versions import project_conflicts
from scripts.render_evidence import FinalRender
from scripts.release_evidence import ReleaseInspection
from scripts.validate import _validate_qa
from scripts.svg_media import reuse_inline_media


@reuse_inline_media()
def inspect_delivery(deck):
    deck = Path(deck).resolve()
    result = {"next_step": "gate1", "blockers": [], "history": "06_output/review/issue_history.json"}
    try:
        if conflicts := list(project_conflicts(deck)):
            raise ValueError(" | ".join(message for _, message in conflicts))
        release = ReleaseInspection(deck, "render")
        if release.gate1_error is not None:
            raise ValueError(release.gate1_error)
        if release.gate2_error is not None:
            result["next_step"] = "gate1" if "Gate 1" in release.gate2_error else "gate2"
            raise ValueError(release.gate2_error)
        result["next_step"] = "build"
        if release.errors:
            result["blockers"] = release.errors
            return result
        from scripts.issue_ledger import load_ledger

        archive = deck / "06_output/review"
        build = release.build["build_id"]
        rejected = local(archive / "rejected" / (build + ".json"))
        if rejected.exists():
            result["blockers"].extend(read(rejected)["open_red_lines"])
        _, history = load_ledger(deck)
        for key, issue in history["unresolved"].items():
            if issue["severity"] == "P0" and issue["build_id"] == build:
                result["blockers"].append(f"slide {issue['slide_number']}: {key} {issue['description']}")
        if result["blockers"]:
            return result
        result["next_step"] = "render"
        report = read(deck / "05_qa/qa_report.json")
        rendered = FinalRender(release, report)
        result["next_step"] = "review"
        result["blockers"] = [e.message for e in _validate_qa(deck, rendered=rendered)]
        if not result["blockers"]:
            result["next_step"] = "deliver"
    except (KeyError, OSError, ValueError, TypeError, IndexError) as exc:
        result["blockers"].append(str(exc))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deck", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = inspect_delivery(args.deck)
    print(json.dumps(result, ensure_ascii=False) if args.json else
          "\n".join([result["next_step"], *result["blockers"], result["history"]]))
    return 0 if args.deck.is_dir() else 1


if __name__ == "__main__":
    raise SystemExit(main())
