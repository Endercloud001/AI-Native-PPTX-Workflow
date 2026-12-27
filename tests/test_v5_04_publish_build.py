"""T15. An interrupted replacement must invalidate a previously signed final."""
import json
import os
import time
from pathlib import Path

import pytest

from scripts import build_pptx, validate
from scripts.publish_pair import recover_pair
from scripts.release_evidence import check_release
from test_v5_01_gate2 import reviewed
from test_v5_01_signoff import final, sign


@pytest.mark.parametrize("error,failures", [(32, 2), (32, 3), (5, 1)])
def test_cjk_rewrite_obeys_same_bounded_retry_and_cleans_temp(tmp_path, monkeypatch, error, failures):
    from scripts.ppt_master_runtime import fix_cjk_font_bindings
    from test_smoke_svg_to_pptx import _build_font_deck, _ea_pairs

    stack = "'Noto Serif SC', Georgia, serif"
    svg, package = _build_font_deck(tmp_path, stack)
    original = package.read_bytes()
    replace = os.replace
    attempts, waits = [], []

    def locked(source, target):
        if Path(target) == package:
            attempts.append(source)
            if len(attempts) <= failures:
                exc = PermissionError("busy")
                exc.winerror = error
                raise exc
        return replace(source, target)

    monkeypatch.setattr(os, "replace", locked)
    monkeypatch.setattr(time, "sleep", waits.append)
    args = (package, {"heading": stack}, {"noto serif sc medium", "georgia"})
    if failures == 2:
        fix_cjk_font_bindings(*args, svg_files=[svg])
        assert all(ea == "Noto Serif SC" for _, ea in _ea_pairs(package))
    else:
        with pytest.raises(PermissionError):
            fix_cjk_font_bindings(*args, svg_files=[svg])
        assert package.read_bytes() == original
    assert len(attempts) == (3 if error == 32 else 1)
    assert waits == ([0.1, 0.3] if error == 32 else [])
    assert not list(package.parent.glob("*.cjkfix-*.tmp"))


def test_failed_backup_and_interrupted_restore_cannot_reuse_signoff(final, monkeypatch):
    assert sign(final)["status"] == "passed"
    assert not validate.validate_qa(final)
    output = final / "06_output"
    primary, backup = output / "deck.pptx", output / "deck_svg_backup.pptx"
    old_pair = [path.read_bytes() for path in (primary, backup)]
    slide = final / "04_slides/slide_03.svg"
    original = slide.read_bytes()
    slide.write_bytes(original.replace(b'y="240"', b'y="260"'))
    replace = os.replace

    def interrupt(source, target):
        if Path(target) == backup:
            raise PermissionError("backup locked")
        if Path(target) == primary and Path(source).suffix == ".previous":
            raise PermissionError("restore locked")
        return replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupt)
        with pytest.raises(build_pptx.BuildError, match="backup locked.*restore locked"):
            build_pptx.build_deck(final)
    root = output / "review/builds"
    latest = json.loads((root / "latest-final.json").read_bytes())["build_id"]
    assert json.loads((root / f"{latest}.json").read_bytes())["status"] == "failed"
    for purpose in ("build", "render", "final"):
        assert "Unfinished publication" in str(check_release(final, purpose))
    recover_pair(primary)
    assert [path.read_bytes() for path in (primary, backup)] == old_pair
    slide.write_bytes(original)
    assert validate.validate_qa(final)
    assert not check_release(final, "build")
    assert check_release(final, "render")
    build_pptx.build_deck(final)
    assert not check_release(final, "render")
    assert validate.validate_qa(final)
