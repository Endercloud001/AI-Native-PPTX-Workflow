"""Exercise both authentic activation histories in disposable, local repositories."""
import json
import subprocess
import sys
from pathlib import Path

import pytest
from test_v5_03_migrate import legacy, _snapshot
from test_v5_03_migrate_transaction import project, LEGACY
from test_v5_04_migrate_slots import original, deck, TOOL, MEDIA

ROOT = Path(__file__).resolve().parents[1]


def test_baseline_guards():
    from scripts.history import registration, checklist
    from scripts.release_registry import require_release, MigrationClosed
    from scripts.upgrade_registry import require_upgrade
    for version, guard in (("1.1", require_release), ("1.2", require_upgrade)):
        assert registration(version)["tool"].startswith("4390cf5" if version == "1.1" else "39cd373")
        assert checklist(version).read_bytes()
        with pytest.raises(ValueError, match="checklist_sha256"):
            checklist(version, ROOT / "AGENTS.md")
        with pytest.raises(MigrationClosed):
            guard()
    with pytest.raises(ValueError):
        registration("1.0")


@pytest.mark.parametrize("version", ["1.1", "1.2"])
def test_registered_crash_and_rollback(tmp_path, version, request):
    from scripts.history import registration
    info = registration(version)
    root = tmp_path / "history"
    root.mkdir()

    def git(*args):
        return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)

    git("init", "-q")
    objects = subprocess.check_output(["git", "rev-parse", "--path-format=absolute", "--git-path", "objects"],
                                      cwd=ROOT, encoding="utf8")
    (root / ".git/objects/info/alternates").write_text(objects.strip(), encoding="utf8")
    git("update-ref", "HEAD", info["activation"])
    git("read-tree", "HEAD")
    git("checkout-index", "--prefix=./", *git("ls-files", "scripts", "contracts", "third_party",
        "requirements.txt", "references", "skills", ".agents", ".claude").stdout.decode().splitlines())
    first = version == "1.1"
    target = request.getfixturevalue("project" if first else "deck")
    script = "migrate_deck" if first else "migrate_slots"
    fault = target / ("03_spec.json" if first else MEDIA)
    code = """
import sys
from pathlib import Path
from scripts import SCRIPT as migration
dest = Path(sys.argv.pop(1))
old = Path.replace
def replace(self, path):
    if Path(path) == dest:
        raise InterruptedError('fixture crash')
    return old(self, path)
Path.replace = replace
sys.exit(migration.main())
""".replace("SCRIPT", script)

    def run(*args, crash=False, status=0):
        proc = subprocess.run([sys.executable, "-c", code, str(fault) if crash else "-", target,
                               *args, "--json"], cwd=root, capture_output=True, encoding="utf8")
        assert proc.returncode == status, (proc.stdout, proc.stderr)
        return json.loads(proc.stdout)

    before = _snapshot(target)
    flags = ("--inputs", "inputs.json" if first else "proof.json")
    assert run(*flags)["status"] == "preview" and before == _snapshot(target)
    assert "fixture crash" in str(run("--apply", *flags, crash=True, status=1))
    applied = run("--recover")
    assert applied["status"] == "applied"
    assert run("--rollback", applied["batch_id"], "--tool-version", LEGACY if first else TOOL)["status"] == "rolled_back"
    assert json.loads((target / "02_outline.json").read_bytes())["schema_version"] == ("1.0" if first else "1.1")
    baseline = _snapshot(target)
    for name in ("scripts/validate.py", f"contracts/v{version}/release.json"):
        path = root / name
        saved = path.read_bytes()
        path.write_bytes(saved + b"\n")
        assert run("--recover", status=2)["status"] == "closed"
        assert _snapshot(target) == baseline
        path.write_bytes(saved)
    (root / ".git").rename(root / "absent")
    git("init", "-q")
    assert run("--recover", status=2)["status"] == "closed"
    assert _snapshot(target) == baseline
