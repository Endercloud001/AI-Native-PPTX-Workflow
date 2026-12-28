"""#37. The only release records created here live inside pytest's temporary directory."""
import json
import os
import shutil
import subprocess
import sys

import pytest

from test_v5_03_migrate import ROOT, _snapshot, _write, legacy


RECORD = "contracts/v1.1/release.json"
CHECKS = ("batch_01", "batch_02", "batch_03", "full_suite", "gate_1", "gate_2",
          "pilot_review", "final_review", "final_validation", "native_edit", "manual_layout",
          "required_claim", "local_contrast", "fm_04", "density", "wrong_package",
          "stale_review", "small_body", "skill_mirrors")


def test_three_frozen_11_contracts_match_the_candidate():
    for kind in ("outline", "spec", "qa_report"):
        path = ROOT / "contracts" / f"{kind}.schema.json"
        frozen = path.parent / "v1.1" / path.name
        assert frozen.read_text(encoding="utf-8") == path.read_text(encoding="utf-8")
        assert json.loads(frozen.read_bytes())["properties"]["schema_version"]["const"] == "1.1"


def git(root, *args):
    # Always target the isolated repository, even when pytest runs from a Git hook.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    result = subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@invalid",
                             "-c", "commit.gpgSign=false", "-c", "core.hooksPath=NUL", *args],
                            cwd=root, env=env, capture_output=True, check=True)
    return result.stdout.decode().strip()


@pytest.fixture(scope="module")
def candidate(tmp_path_factory):
    root = tmp_path_factory.mktemp("candidate-11")
    files = set(git(ROOT, "ls-files", "scripts", "contracts", "requirements.txt", ".gitignore").splitlines())
    # Include new working-tree modules before their first commit, as in the 1.2 fixture.
    files.update(path.relative_to(ROOT).as_posix() for path in (ROOT / "scripts").glob("*.py"))
    files.update(f"contracts/v1.1/{kind}.schema.json" for kind in ("outline", "spec", "qa_report"))
    for file in files - {RECORD}:
        (root / file).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / file, root / file)
    git(root, "init", "-q")
    git(root, "config", "core.autocrlf", "true")
    git(root, "add", ".")
    git(root, "commit", "-qm", "Isolated test candidate")
    return root


def acceptance(root):
    return {"schema_version": "1.1", "tool_revision": git(root, "rev-parse", "HEAD"),
            "status": "passed", "verification": {
                name: {"status": "passed", "evidence": f"Synthetic fixture for {name}"}
                for name in CHECKS}}


def register(root, record):
    _write(root / RECORD, record)
    git(root, "add", RECORD)
    git(root, "commit", "-qm", "Isolated release fixture")


def migrate(root, project, *args, status=2):
    before = _snapshot(project)
    result = subprocess.run([sys.executable, "-X", "utf8", "scripts/migrate_deck.py",
                             str(project), "--json", *args], cwd=root, capture_output=True,
                            encoding="utf-8")
    assert result.returncode == status, (result.stdout, result.stderr)
    report = json.loads(result.stdout)
    if status == 2:
        assert _snapshot(project) == before
        assert report["status"] == "closed" and report["read_only"]
        assert not report["can_apply"] and not report["can_sign_off"]
        assert "#37" in report["errors"][0]
    return report


@pytest.mark.parametrize("missing", ["batch_01", "batch_02", "batch_03", "gate_2"])
def test_a_passed_heading_cannot_override_missing_acceptance(candidate, legacy, missing):
    root = shutil.copytree(candidate, legacy.parent / "release")
    record = acceptance(root)
    del record["verification"][missing]
    register(root, record)
    result = migrate(root, legacy, "--apply")
    assert missing in result["errors"][0]


@pytest.mark.parametrize("fault", ["failed_check", "empty_evidence", "pending_release", "duplicate_status"])
def test_incomplete_or_contradictory_acceptance_is_closed(candidate, legacy, fault):
    root = shutil.copytree(candidate, legacy.parent / "release")
    record = acceptance(root)
    if fault == "failed_check":
        record["verification"]["wrong_package"]["status"] = "failed"
    elif fault == "empty_evidence":
        record["verification"]["pilot_review"]["evidence"] = "  "
    elif fault == "pending_release":
        record["status"] = "pending"
    if fault == "duplicate_status":
        (root / RECORD).write_text('{"status":"failed",' + json.dumps(record)[1:], encoding="utf-8")
        git(root, "add", RECORD)
        git(root, "commit", "-qm", "Conflicting acceptance statuses")
    else:
        register(root, record)
    migrate(root, legacy, "--recover")


@pytest.mark.parametrize("fault", ["uncommitted", "mismatched_revision", "edited_tool",
                                   "altered_frozen", "altered_active", "missing_schema", "new_tool"])
def test_only_matching_committed_tools_and_schemas_can_write(candidate, legacy, fault):
    root = shutil.copytree(candidate, legacy.parent / "release")
    record = acceptance(root)
    if fault == "mismatched_revision":
        record["tool_revision"] = "1" * 40
    if fault == "uncommitted":
        _write(root / RECORD, record)
    else:
        register(root, record)
    if fault == "edited_tool":
        with (root / "scripts/validate.py").open("ab") as tool:
            tool.write(b"\n# local edit\n")
    if fault == "new_tool":
        (root / "scripts/unchecked.py").write_bytes(b"# unrecorded")
    if fault in ("altered_frozen", "altered_active"):
        folder = "contracts/v1.1" if fault == "altered_frozen" else "contracts"
        (root / folder / "outline.schema.json").write_bytes(b"{}")
    if fault == "missing_schema":
        (root / "contracts/v1.1/spec.schema.json").unlink()
    migrate(root, legacy, "--apply")
