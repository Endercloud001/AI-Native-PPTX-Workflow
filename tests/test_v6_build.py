import pytest
from types import SimpleNamespace
from scripts import approvals as a
from scripts.build_pptx import build_deck as build_pptx, BuildError
from test_v5_01_build import project
from test_v6_events import upstream


def approve(deck, send, number, identity):
    shown = a.present(deck, SimpleNamespace(action=f"show-{number}"), number)
    send(deck, "decision", identity, shown["binding"], "通过大纲" if number == 1 else "通过样页")
    return a.submit(deck, SimpleNamespace(snapshot=shown["snapshot"], event=identity), number)


@pytest.fixture
def candidate(tmp_path, upstream):
    deck, spec = project(tmp_path)
    for name in ["02_outline.json", "03_spec.json"]:
        path = deck / name
        a.atomic(path, dict(a.read(path), schema_version="1.3"))
    (deck / "01_sources").mkdir()
    (deck / "01_sources/KEY_FACTS_ANCHOR.md").write_text("Synthetic fixture", encoding="utf8")
    approve(deck, upstream, 1, "first")
    return deck


def test_scope(candidate):
    deck = candidate
    target = deck / "06_output/deck.pptx"
    target.write_bytes(b"old delivery")
    for args in [dict(slides="3,1-2"), dict(slides="03"), dict(slides="1,1,3"),
                 dict(slides="1", output=target.parent / "../06_output/DECK.pptx"),
                 dict(allow_unapproved=True)]:
        with pytest.raises(BuildError):
            build_pptx(deck, **args)
        assert target.read_bytes() == b"old delivery"
    assert build_pptx(deck, pilot=True)["slides_built"] == [1, 2]
    assert build_pptx(deck, slides="1,1,2")["purpose"] == "preview"
    sp = deck / "03_spec.json"
    a.atomic(sp, dict(a.read(sp), pilot_slides=[1, 2, 3]))
    with pytest.raises(BuildError):
        build_pptx(deck, pilot=True)
    assert target.read_bytes() == b"old delivery"


def test_stale_gate(candidate):
    path = candidate / "02_outline.json"
    data = a.read(path)
    data["slides"][2]["key_points"] = ["other"]
    a.atomic(path, data)
    with pytest.raises(BuildError):
        build_pptx(candidate, pilot=True)
