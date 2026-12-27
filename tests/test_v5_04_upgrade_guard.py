"""The 1.2 development tools must prove the earlier release independently."""
import json
import shutil
import subprocess

import pytest

from scripts import release_registry as registry
from scripts.contract_versions import require_current
from test_v5_03_release_registry import git
from test_v5_01_gate2 import reviewed
from test_v5_01_signoff import final, sign
from test_v5_01_build import build


def test_11_registry_is_verified_without_accepting_unreleased_tools(tmp_path, monkeypatch):
    target = tmp_path / "release"
    subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout",
                    str(registry.ROOT), str(target)], check=True)
    git(target, "checkout", "HEAD", "--", "contracts")
    monkeypatch.setattr(registry, "ROOT", target)
    record = target / registry.RECORD
    data = json.loads(record.read_bytes())
    assert registry.registered_11() == data["tool_revision"]
    with pytest.raises(registry.MigrationClosed):
        registry.require_release()
    for kind in ("outline", "spec", "qa_report"):
        path = record.parent / f"{kind}.schema.json"
        original = path.read_bytes()
        path.write_bytes(original + b" ")
        with pytest.raises(registry.MigrationClosed, match=kind):
            registry.registered_11()
        path.write_bytes(original)
    active = target / "contracts/spec.schema.json"
    original = active.read_bytes()
    active.write_bytes(original + b" ")
    with pytest.raises(registry.MigrationClosed, match="spec"):
        registry.registered_11()
    active.write_bytes(original)
    original = record.read_bytes()
    record.unlink()
    with pytest.raises(registry.MigrationClosed, match="release.json"):
        registry.registered_11()
    record.write_bytes(original + b" ")
    with pytest.raises(registry.MigrationClosed):
        registry.registered_11()
    record.write_bytes(original)
    git(target, "rm", registry.RECORD)
    git(target, "commit", "-qm", "Remove registry")
    record.write_bytes(original)
    git(target, "add", registry.RECORD)
    git(target, "commit", "-qm", "Recreate registry")
    with pytest.raises(registry.MigrationClosed):
        registry.registered_11()


@pytest.mark.parametrize("phase", ["applying", "rolling_back", "invalid"])
def test_incomplete_upgrade_blocks_every_current_version_reader(tmp_path, phase):
    marker = tmp_path / ".slot-migration/current.json"
    marker.parent.mkdir()
    marker.write_text(json.dumps({"phase": phase}), encoding="utf-8")
    with pytest.raises(ValueError, match="slot-migration"):
        require_current(tmp_path)


def test_history_never_becomes_a_live_signed_project_and_build_cannot_modify_it(final):
    from scripts.validate import validate_qa

    assert sign(final)["status"] == "passed"
    assert not validate_qa(final)
    history = final.parent / "copy/.slot-migration" / ("f" * 32) / "before"
    shutil.copytree(final, history)
    before = {p: p.read_bytes() for p in history.rglob("*") if p.is_file()}
    assert validate_qa(history)
    assert "histor" in str(build(history, ok=False)).lower()
    assert before == {p: p.read_bytes() for p in history.rglob("*") if p.is_file()}
    state = final / ".slot-migration/current.json"
    state.parent.mkdir()
    state.write_text(json.dumps(dict(phase="active", batch_id="a"*32, manifest_sha256="1"*64)))
    assert validate_qa(final)


def test_current_projects_require_the_corresponding_migration_binding(tmp_path):
    import hashlib

    token = "b" * 32
    registry_dir = tmp_path / ".slot-migration"
    batch = registry_dir / token
    batch.mkdir(parents=True)
    snapshot = batch / "manifest.json"
    snapshot.write_bytes(b"{}")
    marker = registry_dir / "current.json"
    binding = tmp_path / "06_output/.slot-migration-active.json"
    binding.parent.mkdir()
    label = dict(batch_id=token, manifest_sha256=hashlib.sha256(snapshot.read_bytes()).hexdigest())
    contract = tmp_path / "02_outline.json"
    contract.write_text('{"schema_version":"1.2"}')
    marker.write_text(json.dumps(dict(phase="active", **label)))
    with pytest.raises(ValueError):
        require_current(tmp_path)
    binding.write_text(json.dumps(label))
    require_current(tmp_path)
    marker.unlink()
    with pytest.raises(ValueError):
        require_current(tmp_path)
    marker.write_text(json.dumps(dict(phase="rolled_back", **label)))
    binding.unlink()
    with pytest.raises(ValueError):
        require_current(tmp_path)
    contract.write_text('{"schema_version":"1.1"}')
    require_current(tmp_path)
    snapshot.write_bytes(b"tampered")
    with pytest.raises(ValueError):
        require_current(tmp_path)
