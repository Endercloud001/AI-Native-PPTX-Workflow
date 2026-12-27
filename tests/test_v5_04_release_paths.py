"""The snapshot adds two directories to paths that fit in the live project."""
import hashlib
import os

from scripts.migration_transaction import _copy_tree, _inventory


def test_long_content_addressed_images_survive_copy_and_retirement(tmp_path):
    deck = tmp_path / "live"
    name = "img_012345678abc_" + "e" * 64 + ".png"
    relative = "04_slides/assets/" + name
    (deck / "04_slides/assets").mkdir(parents=True)
    (deck / relative).write_bytes(b"normalized image")
    original = _inventory(deck)
    assert original[relative] == hashlib.sha256(b"normalized image").hexdigest()
    depth = max(56, 275 - len(str(tmp_path / ".slot-migration" / "revoked" / relative)))
    batch = tmp_path / ("验" * depth) / ".slot-migration" / ("a" * 32)
    batch.mkdir(parents=True)
    revoked = batch / "revoked"
    assert os.name != "nt" or len(str(revoked / relative)) > 260
    deck.rename(revoked)
    assert _inventory(revoked) == original
    _copy_tree(revoked, batch / "before", original)
    assert _inventory(batch / "before") == original
