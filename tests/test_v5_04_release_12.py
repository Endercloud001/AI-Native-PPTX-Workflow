"""#46. Only temporary Git repositories receive synthetic acceptance records."""
import json
import shutil
import subprocess
import sys

import pytest

from scripts import release_registry, upgrade_registry
from test_v5_03_migrate import ROOT, _snapshot, _write
from test_v5_03_release_registry import RECORD, acceptance, git, register
from test_v5_04_migrate_slots import ASSETS, INPUTS, MEDIA, command, deck, original, read


RELEASE = "contracts/v1.2/release.json"
CHECKS = ("relocation", "source_revision", "main_slot", "mixed_media", "slot_refresh",
          "template_audit", "paired_publication", "recovery", "rollback", "batch_04",
          "full_suite", "gate_1", "gate_2", "pilot_review", "final_review",
          "final_validation", "wrong_package", "stale_review", "small_body")


@pytest.fixture(scope="module")
def tools(tmp_path_factory):
    root = tmp_path_factory.mktemp("candidate-12")
    # Build history from schemas and tools only, independent of either live registration.
    for path in [ROOT / ".gitignore", *(ROOT / "contracts").rglob("*.schema.json"),
                 *(ROOT / "scripts").glob("*.py")]:
        destination = root / path.relative_to(ROOT)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
    git(root, "init", "-q")
    git(root, "add", ".gitignore", "contracts")
    git(root, "commit", "-qm", "Temporary baseline")
    register(root, acceptance(root))
    git(root, "add", "scripts")
    git(root, "commit", "-qm", "Test candidate 1.2")
    return root


@pytest.fixture
def checkout(tools, tmp_path):
    root = shutil.copytree(tools, tmp_path / "release")
    record = dict(schema_version="1.2", status="passed", tool_revision=git(root, "rev-parse", "HEAD"),
                  previous_tool_revision=read(root / RECORD)["tool_revision"], verification={
                      key: dict(status="passed", evidence=f"Temporary fixture for {key}") for key in CHECKS})
    return root, record


def activate(root, record):
    _write(root / RELEASE, record)
    git(root, "add", RELEASE)
    git(root, "commit", "-qm", "Synthetic acceptance 1.2")


def invoke(root, deck, *args, code=0):
    before = _snapshot(deck)
    result = subprocess.run([sys.executable, "-X", "utf8", "scripts/migrate_slots.py",
                             str(deck), *args, "--json"], cwd=root, capture_output=True, encoding="utf-8")
    assert result.returncode == code, (result.stdout, result.stderr)
    data = json.loads(result.stdout)
    assert not data["can_sign_off"]
    if code:
        assert _snapshot(deck) == before
    if code == 2:
        assert data["status"] == "closed" and data["read_only"] and "#46" in data["errors"][0]
    return data


def test_registered_pair_can_upgrade_and_rollback_without_reusing_approvals(checkout, deck):
    root, record = checkout
    previous = (root / RECORD).read_bytes()
    activate(root, record)
    applied = invoke(root, deck, "--apply", *INPUTS)
    assert applied["status"] == "applied"
    batch = deck / ".slot-migration" / applied["batch_id"]
    revision = record["previous_tool_revision"]
    assert read(batch / "manifest.json")["tools"] == {"1.1": revision, "1.2": record["tool_revision"]}
    assert invoke(root, deck, "--recover")["status"] == "current"
    assert invoke(root, deck, "--rollback", batch.name, "--tool-version", revision)["status"] == "rolled_back"
    assert read(deck / "05_qa/qa_report.json")["status"] == "pending_visual_review"
    assert not read(deck / "02_outline.json")["approved_by_user"]
    assert not read(deck / "03_spec.json")["pilot_approved_by_user"]
    assert (root / RECORD).read_bytes() == previous


def test_unregistered_12_cannot_write_any_project_state(checkout, deck):
    root, _ = checkout
    assert not (root / RELEASE).exists()
    for args in [("--apply", *INPUTS), ("--recover",), ("--rollback", "a" * 32)]:
        closed = invoke(root, deck, *args, code=2)
        assert "release.json" in str(closed["errors"])


def test_incomplete_or_contradictory_evidence_closes_production_writes(checkout, deck):
    root, record = checkout
    del record["verification"]["batch_04"]
    record["verification"]["wrong_package"]["status"] = "failed"
    record["verification"]["gate_2"]["evidence"] = " "
    activate(root, record)
    result = invoke(root, deck, "--apply", *INPUTS, code=2)
    assert all(key in str(result["errors"]) for key in ("batch_04", "wrong_package", "gate_2"))


@pytest.mark.parametrize("fault", ["missing_11", "other_11", "revision", "uncommitted", "edited",
                                   "new_tool", "dirty_tool", "missing_schema", "changed_schema"])
def test_reject_inconsistent_release_history(checkout, fault, monkeypatch):
    root, record = checkout
    monkeypatch.setattr(release_registry, "ROOT", root)
    if fault == "other_11":
        record["previous_tool_revision"] = "a" * 40
    if fault == "revision":
        record["tool_revision"] = "b" * 40
    if fault == "uncommitted":
        _write(root / RELEASE, record)
    else:
        activate(root, record)
    if fault == "missing_11":
        (root / RECORD).unlink()
    if fault == "edited":
        record["verification"]["gate_1"]["evidence"] += " changed"
        activate(root, record)
    if fault == "new_tool":
        (root / "scripts/unknown.py").write_bytes(b"# new")
    if fault == "dirty_tool":
        (root / "scripts/validate.py").write_bytes(b"# dirty")
    if fault == "missing_schema":
        (root / "contracts/v1.2/outline.schema.json").unlink()
    if fault == "changed_schema":
        (root / "contracts/v1.2/spec.schema.json").write_bytes(b"{}")
    with pytest.raises(release_registry.MigrationClosed, match="#46"):
        upgrade_registry.require_upgrade()


def test_current_requires_all_five_files_and_finished_recovery(deck, command):
    command("--apply", *INPUTS)
    for name in ("02_outline.json", "03_spec.json", "05_qa/qa_report.json", MEDIA, ASSETS):
        path = deck / name
        original = path.read_bytes()
        path.unlink()
        assert name in str(command(status=1)["errors"])
        path.write_bytes(original)
    for name in ("06_output/.pilot.pptx.publish.json", "06_output/internal/.preview.pptx.publish.json",
                 ".migration/current.json"):
        _write(deck / name, {"phase": "applying"})
        before = _snapshot(deck)
        for flags in ((), ("--apply",), ("--recover",)):
            assert "recover" in str(command(*flags, status=1)["errors"]).lower()
        assert before == _snapshot(deck)
        (deck / name).unlink()
    assert command()["status"] == "current"
