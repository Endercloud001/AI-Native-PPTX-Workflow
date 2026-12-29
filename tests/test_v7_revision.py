"""Exercise real release decisions with synthetic approvals and no desktop host."""
from hashlib import sha256
import re

import pytest

from scripts.project_io import atomic, read
from scripts.recover_delivery import inspect_delivery
from test_v6_release import candidate, released, upstream
from v7_replay import replay


def requests(texts):
    return [dict(id=i, verbatim_text=text, category="layout", target_slides=[1],
                 acceptance_check=f"Compare panel {i} with the brief", design_conflict_note="")
            for i, text in enumerate(texts, 1)]


def test_revision_cannot_disappear_or_change(released):
    deck, report = released
    folder = deck / "revision_01"
    folder.mkdir()
    assert inspect_delivery(deck)["next_step"] != "deliver"
    from scripts.revision_directives import initialize
    path = initialize(folder, requests(["Keep caption", "Move arrow", "Leave space"]))
    original = read(path)
    assert all(row["status"] == "pending" for row in original)
    for row in original:
        row.update(status="verified", evidence=dict(render_id=report["render_id"],
                   observation=f"Checked panel {row['id']} against the brief"))
    atomic(path, original)
    assert inspect_delivery(deck)["next_step"] == "deliver"
    for rows in [original[:-1], original[1:], [original[0]] * 3,
                 [original[0], dict(original[1], verbatim_text="Move caption"), original[2]],
                 [original[0], dict(original[1], acceptance_check="Ignore arrow"), original[2]]]:
        atomic(path, rows)
        assert inspect_delivery(deck)["next_step"] != "deliver"
    with pytest.raises(ValueError):
        initialize(folder, requests(["Replacement"]))
    path.unlink()
    assert inspect_delivery(deck)["next_step"] != "deliver"


def test_replay_user_requests(released, tmp_path, upstream, request):
    from scripts.project_io import digest
    from scripts.revision_directives import initialize
    deck, report = released
    with replay(tmp_path) as rounds:
        if "T2" in rounds:
            source = rounds["T2"].parents[1] / "docs/V6.9-T1-T2-真实生产测试复盘.md"
            section = source.read_text(encoding="utf8").split("### 1.2 ")[1].split("\n### ")[0]
            pairs = re.findall(r"^\| \*\*(\d+)\.\*\* (.*?) \|", section, re.M)
            assert [int(n) for n, _ in pairs] == list(range(1, 10))
            texts = [t for _, t in pairs]
            assert sha256("\n".join(texts).encode()).hexdigest() == (
                "f055dbf93f7415122194deb1ac3be78d66f737db5bb800f1633c45852f244da4")
        else:
            texts = [f"Move panel {n}" for n in range(1, 10)]
        source_rows = requests(texts)
        path = initialize(deck / "revision_01", source_rows)
        request.addfinalizer(lambda: path.unlink(missing_ok=True))
        rows = read(path)
        assert [row["verbatim_text"] for row in rows] == texts
        for row in rows[:-1]:
            row.update(status="verified", evidence=dict(render_id=report["render_id"],
                       observation=f"Fixture comparison {row['id']}"))
        for change in [None, {}, dict(status="verified"), dict(status="user_waived"),
                       dict(status="verified", evidence=dict(render_id="old", observation="Checked")),
                       dict(status="verified", evidence=dict(render_id=report["render_id"], observation=" ")),
                       dict(status="user_waived", evidence=dict(event_id="absent")),
                       dict(verbatim_text="Only change one caption", status="verified", evidence=rows[0]["evidence"])]:
            atomic(path, rows[:-1] if change is None else [*rows[:-1], dict(rows[-1], **change)])
            result = inspect_delivery(deck)
            assert result["next_step"] == "review" and result["blockers"]
        rows[-1].update(status="user_waived", evidence=dict(event_id="waive"))
        atomic(path, rows)
        binding = dict(revision="revision_01", id=9, directive_sha256=digest(source_rows[-1]))
        upstream(deck, "revision_waiver", "waive", binding, "I waive request 9", actor="user")
        assert inspect_delivery(deck)["next_step"] == "deliver"


def test_local_waiver_requires_explicit_bound_reply(tmp_path):
    from scripts import revision_directives as revisions
    policy = dict(schema_version="1.3", evidence_mode="local")
    for name in (".workflow.json", "02_outline.json"):
        atomic(tmp_path / name, policy)
    folder = tmp_path / "revision_02"
    path = revisions.initialize(folder, requests(["Move footer"]))
    with pytest.raises(ValueError):
        revisions.waive(folder, 1, reply="Do not waive request 1")
    assert read(path)[0]["status"] == "pending"
    revisions.waive(folder, 1, reply="同意豁免第1条")
    revisions.check_revisions(tmp_path, {})
    event = read(path)[0]["evidence"]["event_id"]
    (tmp_path / "06_output/review/local" / (event + ".json")).unlink()
    with pytest.raises(ValueError):
        revisions.check_revisions(tmp_path, {})


def test_pass_alone_is_not_a_verification(tmp_path):
    from scripts import revision_directives as revisions
    path = revisions.initialize(tmp_path / "revision_03", requests(["Keep labels"]))
    rows = read(path)
    rows[0].update(status="verified", evidence=dict(render_id="current", observation="passed"))
    atomic(path, rows)
    with pytest.raises(ValueError, match="#1"):
        revisions.check_revisions(tmp_path, dict(render_id="current", pages=[dict(slide_number=1)]))


@pytest.mark.parametrize("change", ["new", "ledger", "receipt", "missing", "removed"])
def test_delivery_rejects_late_revision_change(released, monkeypatch, change):
    from scripts import recover_delivery, revision_directives as revisions
    deck, report = released
    folder = deck / "revision_01"
    ledger = revisions.initialize(folder, requests(["Align caption"]))
    receipt = deck / "06_output/review/revisions/revision_01.json"
    pending = read(ledger)
    atomic(ledger, [dict(pending[0], status="verified", evidence=dict(
        render_id=report["render_id"], observation="Caption aligned to the left panel"))])

    def race(deck, report):
        revisions.check_revisions(deck, report)
        if change == "new":
            revisions.initialize(deck / "revision_02", requests(["Change caption"]))
        elif change == "ledger":
            atomic(ledger, pending)
        elif change == "receipt":
            atomic(receipt, [])
        else:
            ledger.unlink()
            if change == "removed":
                folder.rmdir()
                receipt.unlink()

    monkeypatch.setattr(recover_delivery, "check_revisions", race)
    assert inspect_delivery(deck)["next_step"] != "deliver"


def test_resume_only_matching_interrupted_initialization(tmp_path, monkeypatch):
    from scripts import revision_directives as revisions
    folder = tmp_path / "revision_01"
    rows = requests(["Align caption"])

    def interrupt(path, data):
        if path.name == revisions.LEDGER:
            raise OSError("interrupted")
        atomic(path, data)

    with monkeypatch.context() as patch:
        patch.setattr(revisions, "atomic", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            revisions.initialize(folder, rows)
    with pytest.raises(ValueError):
        revisions.initialize(folder, requests(["Move caption"]))
    ledger = revisions.initialize(folder, rows)
    assert read(ledger) == [dict(rows[0], status="pending")]
    with pytest.raises(ValueError):
        revisions.initialize(folder, rows)
