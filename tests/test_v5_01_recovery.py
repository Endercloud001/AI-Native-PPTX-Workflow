"""T06. Restore delivery from evidence which survived scoped cleanup."""
import json
import shutil

import pytest

from scripts import clean, validate
from test_v5_01_gate2 import reviewed
from test_v5_01_signoff import final, sign
from test_v5_01_build import build
from test_e2e_workflow import _run_cli


def test_v5_01_scoped_cleanup_requires_a_fresh_review(final, tmp_path):
    root = tmp_path / "workspace"
    deck = root / "decks/demo-deck"
    deck.parent.mkdir(parents=True)
    final.rename(deck)
    original = sign(deck)
    assert validate.validate_qa(deck) == []
    old = tmp_path / "qa-save"
    shutil.copytree(deck / "05_qa", old)
    args = {"root": root, "deck": deck.name, "include_backups": True}
    preview = clean.run_clean(**args)
    archived = deck / "06_output/review"
    keep = {p: p.read_bytes() for p in archived.rglob("*") if p.is_file()
            and p != archived / "renders/current.json"}
    applied = clean.run_clean(**args, apply=True)
    assert [i["path"] for i in preview["items"]] == [i["path"] for i in applied["items"]]
    assert preview["invalidated_renders"] == applied["invalidated_renders"] == [
        "decks/demo-deck/06_output/review/renders/current.json"]
    assert all(p.read_bytes() == value for p, value in keep.items())
    assert not (deck / "05_qa").exists()
    shutil.copytree(old, deck / "05_qa")
    assert validate.validate_qa(deck)
    shutil.rmtree(deck / "05_qa")
    restored = sign(deck)
    assert restored["build_id"] == original["build_id"] and restored["render_id"] != original["render_id"]
    assert not validate.validate_qa(deck)


def test_v5_01_recovery_chooses_the_first_missing_gate(final):
    deck = final
    def next_step():
        result = _run_cli("recover_delivery.py", deck, "--json")
        assert result.returncode == 0, result.stdout
        return json.loads(result.stdout)["next_step"]
    assert next_step() == "render"
    sign(deck)
    assert next_step() == "deliver"
    (deck / "05_qa/contact_sheet.png").unlink()
    assert next_step() == "render"
    source = deck / "04_slides/slide_03.svg"
    source.write_bytes(source.read_bytes() + b"\n")
    assert next_step() == "build"
    build(deck)
    assert next_step() == "render"
    package = deck / "06_output/deck.pptx"
    package.write_bytes(b"foreign")
    assert next_step() == "build"
    package.unlink()
    assert next_step() == "build"
    gate = deck / "06_output/review/gate2"
    (gate / json.loads((gate / "current.json").read_bytes())["snapshot"] / "pilot.pptx").unlink()
    assert next_step() == "gate2"
    outline = deck / "02_outline.json"
    data = json.loads(outline.read_bytes())
    data["slides"][0]["action_title"] = "换成了新的主张"
    outline.write_text(json.dumps(data), encoding="utf8")
    assert next_step() == "gate1"


def test_v5_01_clean_does_not_reset_red_lines_or_gate1_changes(final):
    from scripts.recover_delivery import inspect_delivery

    sign(final, red=True)
    shutil.rmtree(final / "05_qa")
    result = inspect_delivery(final)
    assert result["next_step"] == "build" and "slide 3" in str(result["blockers"])
    spec = final / "03_spec.json"
    data = json.loads(spec.read_bytes())
    data["slides"][2]["action_title"] = "擅改已批准的标题"
    spec.write_text(json.dumps(data), encoding="utf8")
    assert inspect_delivery(final)["next_step"] == "gate1"
