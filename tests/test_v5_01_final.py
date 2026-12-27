"""T03. A new final attempt supersedes every older deliverable even on failure."""
import json
from pathlib import Path

import pytest
from scripts import render_qa
from test_v5_01_gate2 import reviewed, approve_pilot
from test_v5_01_build import build


def test_current_final_tracks_inputs_and_supersedes_failure(reviewed):
    from test_render_qa import fake_export
    deck = reviewed
    approve_pilot(deck)
    result = build(deck)
    assert result["purpose"] == "final" and result["slides_built"] == [1, 2, 3]
    package = Path(result["pptx_path"])
    original = package.read_bytes()
    build(deck, "--allow-unapproved", ok=False)
    assert package.read_bytes() == original
    from scripts.render_evidence import current_build
    assert current_build(deck, package)["build_id"] == result["build_id"]
    svg = deck / "04_slides/slide_03.svg"
    markup = svg.read_bytes()
    svg.write_bytes(markup + b"\n")
    with pytest.raises(ValueError, match="inputs"):
        render_qa.render_qa(deck, renderer="libreoffice")
    rebuilt = build(deck)
    assert rebuilt["build_id"] != result["build_id"]
    package.write_bytes(original+b"changed")
    with pytest.raises(ValueError, match="package"):
        render_qa.render_qa(deck, renderer="libreoffice")
    build(deck)
    before = package.read_bytes()
    svg.write_bytes(b"<svg/>")
    build(deck, ok=False)
    svg.write_bytes(markup + b"\n")
    assert package.read_bytes() == before
    with pytest.raises(ValueError, match="incomplete|failed"):
        render_qa.render_qa(deck, renderer="libreoffice")
    build(deck)
    spec = deck / "03_spec.json"
    original = spec.read_bytes()
    spec.write_bytes(b"{")
    build(deck, ok=False)
    spec.write_bytes(original)
    with pytest.raises(ValueError, match="incomplete|failed"):
        render_qa.render_qa(deck, renderer="libreoffice")


def test_final_lost_archive_or_bare_booleans_block_build(reviewed):
    deck = reviewed
    token = approve_pilot(deck)
    (deck / "06_output/review/gate2" / token / "pilot.pptx").unlink()
    assert "Gate 2" in str(build(deck, ok=False)["errors"])
    assert not (deck / "06_output/deck.pptx").exists()


def test_v5_01_report_all_independent_release_blockers(reviewed):
    from scripts.release_evidence import check_release

    deck = reviewed
    token = approve_pilot(deck)
    package = Path(build(deck)["pptx_path"])
    package.unlink()
    root = deck / "06_output/review"
    (root / "builds/current-final.json").unlink()
    (root / "gate2" / token / "pilot.pptx").unlink()
    third = deck / "04_slides/slide_03.svg"
    third.write_bytes(third.read_bytes() + b"\n")
    errors = " ".join(check_release(deck, "render"))
    for expected in ("Gate 2", "current-final", "deck.pptx", "inputs"):
        assert expected in errors, errors


@pytest.mark.parametrize("role", ["source", "page_number"])
def test_v5_02_approved_point_cannot_use_folio_size(reviewed, role):
    approve_pilot(reviewed)
    path = reviewed / "04_slides/slide_03.svg"
    text = path.read_text("utf8").replace('font-size="24"', f'font-size="12" data-text-role="{role}"')
    path.write_text(text, encoding="utf8")
    errors = build(reviewed, ok=False)["errors"]
    assert "FM-01" in str(errors) and "slide 3" in str(errors)


def test_v5_01_concurrent_replacement_cannot_become_current(reviewed, monkeypatch):
    from scripts import build_pptx
    from scripts.release_evidence import check_release
    from pptx import Presentation

    approve_pilot(reviewed)
    alternate = Path(build(reviewed, "--slides", "1-3")["pptx_path"])
    wrong = Presentation(alternate)
    wrong.slides[-1].shapes[-1].text = "Wrong plan"
    wrong.save(alternate)
    replace = build_pptx.os.replace
    def swap(src, dst):
        replace(src, dst)
        if Path(dst) == reviewed / "06_output/deck.pptx":
            Path(dst).write_bytes(alternate.read_bytes())
    monkeypatch.setattr(build_pptx.os, "replace", swap)
    with pytest.raises(build_pptx.BuildError, match="publication"):
        build_pptx.build_deck(reviewed)
    assert check_release(reviewed, "render")
