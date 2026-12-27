"""Read-only locator for the two original activation histories (never enable writes)."""
import hashlib
import json
from pathlib import Path

if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import release_registry as registry
from scripts.upgrade_registry import registered_versions

ACTIVATIONS = {"1.1": "4521d582041a4d376e4d0cebcd06997770133f63",
               "1.2": "760ac83ddea8f271458eaf3c77dc61dd763e6452"}
CHECKLIST = "references/failure-modes-checklist.md"
DIGESTS = {"7020bcde6b4f2a83ddb3b70867d04e0cbe441a381ee588b3a72ec9a410b1206e",
           "ca33c328888eaf3d05b8f324f936dc431b1ccd807f3afea17d66e4cfa2e66b34"}


def checklist(version, path=None):
    if version not in ("1.0", *ACTIVATIONS):
        raise ValueError("Unknown historical contract")
    path = path or registry.ROOT / CHECKLIST
    if path.resolve() != path or hashlib.sha256(path.read_bytes()).hexdigest() not in DIGESTS:
        raise ValueError("checklist_sha256 mismatch. Restore original checklist from activation history.")
    return path


def registration(version):
    if version not in ACTIVATIONS:
        raise ValueError("1.0 read-only. Use migrate_deck.py preview for 1.0.")
    revision = registry.registered_11() if version == "1.1" else registered_versions()[version]
    activation = ACTIVATIONS[version]
    registry._git("merge-base", "--is-ancestor", activation, "HEAD")
    record = f"contracts/v{version}/release.json"
    if registry._git("show", f"{activation}:{record}") != registry.release_bytes(registry.ROOT / record):
        raise ValueError("Restore the original activation record and full history")
    path = checklist(version)
    if registry._git("show", f"{revision}:{CHECKLIST}") != registry.release_bytes(path):
        raise ValueError("Wrong checklist for registered tools")
    return dict(tool=revision, activation=activation, checklist_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                restore="migrate_deck.py" if version == "1.1" else "migrate_slots.py")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", choices=["1.0", *ACTIVATIONS])
    version = parser.parse_args().version
    try:
        print(json.dumps({"read_only": True} if version == "1.0" else registration(version)))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
