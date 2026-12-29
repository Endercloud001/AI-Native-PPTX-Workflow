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
from scripts.revision_directives import check_revisions, revision_heads
from scripts.validate import _validate_qa
from scripts.svg_media import reuse_inline_media


def _guide(deck, result, report, build=None):
    if report.get("schema_version") != "1.3":
        return
    from scripts import critic_packets as cp
    from scripts.critic_observations import history
    from scripts.critic_findings import _unorganized
    from scripts.comparison_evidence import _path
    rows = cp._history(deck)
    if not rows or rows[-1]["packet"]["render_id"] != report["render_id"]:
        result["recovery_guide"] = {"next_action": "dispatch"}
        return
    packet = rows[-1]["packet"]
    guide = dict(packet_id=packet["packet_id"], render_id=report["render_id"])
    result["recovery_guide"] = guide
    try:
        cp._current_dispatch(deck, report, build)
    except (OSError, ValueError):
        guide.update(next_action="verify_dispatch", detail="Retry only the original dispatch if pointers are missing")
        return
    summary = cp.evidence_summary(deck, packet["packet_id"])
    result["evidence_summary"] = summary
    pending = list(_unorganized(deck, history(deck)))
    if pending:
        guide.update(pending[0]["recovery_guide"])
        guide["pending_ids"] = sorted({f["issue_id"] for item in pending for f in item["findings"]})
    elif summary.get("blocker"):
        guide.update(next_action="reassign", reason=summary["blocker"])
    elif not rows[-1].get("observation_sha256"):
        guide.update(next_action="receive_observation")
    elif summary["comparison"]["provenance"] == "pending":
        opened = _path(deck, packet, "opened.json")
        if opened.exists():
            guide.update(next_action="receive_comparison", opened_at=read(opened)["opened_at"],
                         missing="comparison receipt")
        else:
            guide.update(next_action="open_comparison")
    elif report.get("review", {}).get("packet_id") != packet["packet_id"]:
        guide.update(next_action="record_review")
    elif report.get("purpose") == "pilot":
        guide.update(next_action="check_gate2_approval")
    else:
        result.pop("recovery_guide")


def inspect_delivery(deck):
    from scripts.score_commit import heads
    deck = Path(deck).resolve()
    try:
        for _ in range(2):
            before = heads(deck)
            revisions = revision_heads(deck)
            result = _inspect_delivery(deck)
            stable = result["blockers"] or heads(deck) == before
            if result["next_step"] == "deliver" and revisions != revision_heads(deck):
                raise ValueError("Revision evidence changed during inspection")
            if stable:
                return result
        raise ValueError("Conflicting delivery evidence changed during inspection")
    except (ValueError, OSError) as exc:
        return dict(next_step="review", blockers=[str(exc)], history="06_output/review/issue_history.json")


@reuse_inline_media()
def _inspect_delivery(deck):
    deck = Path(deck).resolve()
    result = {"next_step": "gate1", "blockers": [], "history": "06_output/review/issue_history.json"}
    try:
        if conflicts := list(project_conflicts(deck)):
            raise ValueError(" | ".join(message for _, message in conflicts))
        if local(deck / "06_output/review/score-intent.json").exists():
            result.update(next_step="review", recovery_guide={"next_action": "retry_same_score"})
            raise ValueError("Pending score-intent.json. Retry the original score request")
        release = ReleaseInspection(deck, "render")
        if release.gate1_error is not None:
            raise ValueError(release.gate1_error)
        if release.gate2_error is not None:
            result["next_step"] = "gate1" if "Gate 1" in release.gate2_error else "gate2"
            qa = local(deck / "05_qa/qa_report.json")
            if result["next_step"] == "gate2" and qa.exists():
                report = read(qa)
                if report.get("purpose") == "pilot":
                    try:
                        from scripts.render_evidence import check_render
                        pilot = check_render(deck, report, purposes=("pilot",))
                        _guide(deck, result, report, pilot)
                    except (KeyError, ValueError, OSError) as exc:
                        result["blockers"].append(str(exc))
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
        _guide(deck, result, report, release.build)
        result["blockers"] = [e.message for e in _validate_qa(deck, rendered=rendered)]
        if not result["blockers"]:
            check_revisions(deck, report)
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
