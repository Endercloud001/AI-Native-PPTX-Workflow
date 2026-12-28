"""Recoverable publication of one coordinator score. Only the original request can resume."""
from hashlib import sha256
from pathlib import Path

from scripts.contract_versions import require_current
from scripts.project_io import atomic, digest, file_digest, json_bytes, local, read
from scripts.project_lock import commit_lock
from scripts.render_evidence import check_render
from scripts.review_packet import validate_review
from scripts.signoff import final_errors


def _sha(path):
    return file_digest(path) if local(path).exists() else None


def heads(deck):
    """Compare both ends of a read, including pointers and the actual current report."""
    root = deck / "06_output/review"
    return digest([_sha(root / name) for name in (
        "gate1/current.json", "gate2/current.json", "builds/latest-final.json",
        "builds/latest-pilot.json", "builds/current-final.json", "renders/current.json",
        "dispatches.json", "issue_history.json", "issue_history_head.json", "repairs.json",
        "score-intent.json",
    )] + [_sha(deck / name) for name in (
        "05_qa/qa_report.json", "06_output/.deck.pptx.publish.json", "02_outline.json",
        "03_spec.json", ".workflow.json",
    )])


def _targets(deck, report):
    root = deck / "06_output/review"
    paths = [root / "issue_history.json", root / "issue_history_head.json"]
    if report["open_red_lines"]:
        paths.append(root / "rejected" / (report["build_id"] + ".json"))
    if report["purpose"] == "final":
        from scripts.pilot_approval import gate2_record
        paths.extend((root / "repairs" / (gate2_record(deck)["snapshot"] + ".json"), root / "repairs.json"))
    paths.extend((deck / "05_qa/qa_report.json", root / "reviews" / (report["render_id"] + ".json")))
    return [path.relative_to(deck).as_posix() for path in paths]


def _receipt(report):
    return dict(sha256=digest(report), render_id=report["render_id"], sealed=report["status"] == "passed",
                build_id=report["build_id"], packet_id=report["review"]["packet_id"],
                pptx_sha256=report["pptx_sha256"])


class Score:
    """A score plan has no write effects until commit. The intent embeds all staged JSON."""

    def __init__(self, deck, review_file, render_id, requested):
        self.deck = deck
        self.root = deck / "06_output/review"
        self.intent = self.root / "score-intent.json"
        self.report_path = deck / "05_qa/qa_report.json"
        self.file = Path(review_file).absolute()
        if not local(self.file).is_relative_to(deck):
            raise ValueError("Review file outside project")
        self.request = dict(render_id=render_id, status=requested, project=str(deck),
                            review_sha256=file_digest(self.file))
        self.staged = {}

    def _check(self, report, *, ledger=None):
        require_current(self.deck)
        if (report["render_id"] != self.request["render_id"]
                or file_digest(self.file) != self.request["review_sha256"]):
            raise ValueError("Changed score request or stale render_id")
        supplied = read(self.file)
        expected = report["review"]
        if {**supplied, **({"evidence_summary": expected["evidence_summary"]}
                           if "evidence_summary" in expected else {})} != expected:
            raise ValueError("Changed coordinator review")
        if report["status"] == "passed":
            # final_errors replays both render evidence and the independent review.
            errors = final_errors(self.deck, report, verify_receipt=False, candidate=ledger)
            if errors:
                raise ValueError(" | ".join(errors))
        else:
            check_render(self.deck, report)
            if validate_review(self.deck, report, expected) != report["open_red_lines"]:
                raise ValueError("Changed review findings")

    def _current(self):
        report = read(self.report_path)
        rid = report["render_id"]
        if rid != self.request["render_id"]:
            raise ValueError("Stale render_id")
        receipt = local(self.root / "reviews" / (rid + ".json"))
        saved = read(receipt) if receipt.exists() else {}
        if report["status"] == "passed" or saved.get("sealed"):
            if (self.request["status"] != "passed" or report["status"] != "passed"
                    or saved != _receipt(report)):
                raise ValueError("Sealed report is immutable. Rebuild and render a revision.")
            self._check(report)
            return report

    def begin(self):
        with commit_lock(self.deck, "score", resume=True):
            if local(self.intent).exists():
                return self._finish()
            self.before = heads(self.deck)
            return self._current()

    def stage(self, path, value):
        self.staged[local(path).relative_to(self.deck).as_posix()] = value

    def commit(self, report):
        with commit_lock(self.deck, "score", resume=True):
            if local(self.intent).exists():
                return self._finish()
            if heads(self.deck) != self.before:
                if existing := self._current():
                    return existing
                if (read(self.report_path) == report and
                        read(self.root / "reviews" / (report["render_id"] + ".json")) == _receipt(report)):
                    self._check(report)
                    return report
                raise ValueError("Score inputs changed before publication. Retry the current request.")
            self.stage(self.report_path, report)
            self.stage(self.root / "reviews" / (report["render_id"] + ".json"), _receipt(report))
            names = _targets(self.deck, report)
            if set(names) != self.staged.keys():
                raise ValueError("Unexpected score targets")
            self._check(report, ledger=self.staged[names[0]])
            if heads(self.deck) != self.before:
                raise ValueError("Score inputs changed during verification")
            intent = dict(request=self.request, before={n: _sha(self.deck / n) for n in names},
                          after={n: sha256(json_bytes(self.staged[n])).hexdigest() for n in names},
                          bindings=self._binding(), staged=self.staged)
            atomic(self.intent, dict(intent, sha256=digest(intent)))
            return self._finish(checked=True)

    def _binding(self):
        return digest([_sha(self.root / n) for n in ("dispatches.json", "renders/current.json",
                      "gate1/current.json", "gate2/current.json", "builds/current-final.json")])

    def _finish(self, *, checked=False):
        intent = read(self.intent)
        if (intent.pop("sha256", None) != digest(intent) or intent["request"] != self.request
                or intent["bindings"] != self._binding()):
            raise ValueError("Conflicting or damaged score intent. Retry the original request.")
        staged = intent["staged"]
        report = staged["05_qa/qa_report.json"]
        if not checked:
            self._check(report, ledger=staged["06_output/review/issue_history.json"])
        names = _targets(self.deck, report)
        if (set(names) != staged.keys() or set(names) != intent["before"].keys()
                or intent["after"] != {n: sha256(json_bytes(staged[n])).hexdigest() for n in names}
                or staged[names[-1]] != _receipt(report)
                or staged[names[1]] != {"sha256": digest(staged[names[0]])}):
            raise ValueError("Invalid score intent targets")
        pending = []
        for name in names:
            path = local(self.deck / name)
            current = _sha(path)
            if current == intent["after"][name]:
                continue
            if current == intent["before"][name]:
                pending.append((path, name))
            else:
                raise ValueError(f"Score conflict: changed target {name}")
        for path, name in pending:
            if _sha(path) != intent["before"][name]:
                raise ValueError(f"Score conflict: changed target {name}")
            atomic(path, staged[name])
        if any(_sha(self.deck / n) != intent["after"][n] for n in names):
            raise ValueError("Incomplete score publication")
        self._check(report)
        from scripts.project_artifacts import capture_round
        capture_round(self.deck, "score")
        self.intent.unlink()
        return report
