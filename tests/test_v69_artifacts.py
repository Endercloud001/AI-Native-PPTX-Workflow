"""R11–13. Only disposable fixture projects, never real approvals."""
import json
from pathlib import Path
import pytest

from scripts import project_artifacts as pa
from scripts.project_io import atomic, read, file_digest
from test_v6_release import released, candidate, upstream


def test_missing_revision_is_exportable_as_interrupted_run(tmp_path):
    deck = tmp_path / "project"
    deck.mkdir()
    pa.begin(deck, "r5")
    folder = deck / "06_output/review/comparisons/key"
    atomic(folder / "opened.json", {"render_id": "r5"})
    (deck / "00_raw").mkdir()
    (deck / "00_raw/secret.key").write_text("never ship")
    (deck/"00_raw/private.md").write_text("sensitive")
    (deck/"00_raw/raw.txt").write_text("api_key = abcdefgh")
    assert pa.inventory(deck, "revision")["evidence_gaps"]
    out = tmp_path / "bundle"
    result = pa.export(deck, "retro", "r5", out)
    assert result["bundle_integrity"] and result["run_status"] != "passed"
    assert "receipt" in str(result["evidence_gaps"])
    assert not (out/"00_raw").exists()
    original = result["manifest_sha256"]
    assert pa.verify(out, original)["bundle_integrity"]
    manifest = read(out / "manifest.json")
    name = next(iter(manifest["files"]))
    data = (out / name).read_bytes()
    (out / name).write_bytes(b"bad")
    with pytest.raises(ValueError):
        pa.verify(out)
    (out / name).write_bytes(data)
    (out / name).unlink()
    del manifest["files"][name]
    atomic(out / "manifest.json", manifest)
    with pytest.raises(ValueError):
        pa.verify(out, original)
    for target in (deck / "export", out):
        with pytest.raises(ValueError):
            pa.export(deck, "retro", "r5", target)


def test_sealed_copy_is_independent_and_edit_preserved(released, tmp_path):
    deck, report = released
    root = deck / "06_output"
    pkg = root / "deck.pptx"
    version = pa.version(deck, report["render_id"])
    saved = version["files"]["06_output/deck.pptx"]["sha256"]
    assert saved == file_digest(pkg)
    pa.capture_round(deck, "score")
    from pptx import Presentation
    copy = tmp_path / "outside.pptx"
    doc = Presentation(pkg)
    doc.slides[1].notes_slide.notes_text_frame.text = "Edited note"
    doc.save(copy)
    changed = pa.preserve_edit(deck, copy)
    assert "ppt/notesSlides/notesSlide2.xml" in changed["changed_parts"]
    assert file_digest(copy) == changed["sha256"] and file_digest(pkg) == saved
    pkg.write_bytes(pkg.read_bytes()+b"edited")
    with pytest.raises(ValueError, match="manual"):
        pa.capture_round(deck, "before_build")
    assert file_digest(pa.blob(deck, saved)) == saved
    assert pa.blob(deck, file_digest(pkg)).read_bytes() == pkg.read_bytes()
    assert pa.inventory(deck,"revision")["manual_edit"]
    pa.blob(deck, saved).write_bytes(b"changed")
    with pytest.raises(ValueError):
        pa.version(deck,report["render_id"])


def test_impact_includes_all_references(tmp_path):
    d = tmp_path / "deck"
    slides = d / "04_slides"
    slides.mkdir(parents=True)
    (slides / "a.png").write_bytes(b"first")
    pages = []
    for n in [1,2,3]:
        pages.append(dict(slide_number=n, output_svg=f"{n}.svg"))
        (slides / f"{n}.svg").write_text('<svg><image href="a.png"/></svg>')
    atomic(d / "03_spec.json", dict(slides=pages, pilot_slides=[1,2]))
    before = pa.inventory(d, "revision")
    (slides / "a.png").write_bytes(b"second")
    after = pa.inventory(d, "revision")
    result = pa.impact(before, after)
    assert result["pages"] == [1,2,3] and result["next_step"] == "gate2"
    atomic(d / "02_outline.json", {"topic":"changed"})
    assert pa.impact(before, pa.inventory(d,"revision"))["next_step"] == "gate1"


def test_r11_layout_only_then_interrupt_score(tmp_path, upstream, monkeypatch):
    import os
    from scripts import render_qa, validate
    from test_v69_interruption import crash_score_process
    from scripts.build_pptx import build_deck
    from scripts.recover_delivery import inspect_delivery
    from test_v5_01_build import project
    from test_v6_release import approve, review
    from test_v6_pilot import export
    from pptx import Presentation

    deck, _ = project(tmp_path, n=17, pilot=[1,2,12])
    for name in ("02_outline.json", "03_spec.json"):
        atomic(deck/name, dict(read(deck/name), schema_version="1.3"))
    (deck/"01_sources").mkdir()
    (deck/"01_sources/KEY_FACTS_ANCHOR.md").write_text("synthetic")
    pa.begin(deck, "layout")
    approve(deck, upstream, 1, "first")
    live = os.environ.get("V6_TEST_HOST") == "1"
    if not live:
        monkeypatch.setattr("scripts.page_export.render_libreoffice", export)
    def produce(pilot):
        package = build_deck(deck, pilot=pilot)["pptx_path"]
        return render_qa.render_qa(package, renderer="wps" if live else "libreoffice",
                                   width=1280 if live else 320, height=720 if live else 180)
    review(deck, produce(True), upstream)
    approve(deck, upstream, 2, "second")
    first = review(deck, produce(False), upstream, finalize=True)
    assert inspect_delivery(deck)["next_step"] == "deliver"
    def position():
        return next(s.top for s in Presentation(deck/pa.PACKAGE).slides[9].shapes
                    if s.has_text_frame and s.text == "保留第 10 项限制")
    top = position()
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected repeat acquisition")
    for name in ("ingest.ingest_sources","ingest.fetch_url_source","fetch_media._download",
                 "generate_assets.generate_assets","template_layout.calibrate"):
        monkeypatch.setattr("scripts."+name, forbidden)
    previous = pa.version(deck, first["render_id"])
    target = deck/"04_slides/slide_10.svg"
    target.write_text(target.read_text("utf8").replace('y="240"', 'y="260"'), "utf8")
    assert pa.impact(previous, pa.inventory(deck))["pages"] == [10]
    assert inspect_delivery(deck)["next_step"] == "build"
    current = produce(False)
    assert abs(position()-top-20*9525) < 100
    if live:
        assert current["pages"][9]["png_sha256"] != first["pages"][9]["png_sha256"]
    with monkeypatch.context() as m:
        m.setattr(render_qa, "record_visual_review",
                  lambda *a, **kw: crash_score_process(deck, current["render_id"]))
        review(deck, current, upstream, finalize=True)
    assert inspect_delivery(deck)["next_step"] != "deliver"
    assert pa.version(deck, first["render_id"]) == previous
    out = tmp_path/"interrupted"
    exported = pa.export(deck, "retro", "layout", out)
    assert exported["bundle_integrity"] and exported["run_status"] == "interrupted_score"
    assert (out/pa.REVIEW/"score-intent.json").exists()
    args = dict(render_id=current["render_id"],review_file=deck/"coordinator.json",status="passed")
    resumed = render_qa.record_visual_review(deck,**args)
    ledger = deck/pa.REVIEW/"issue_history.json"
    state = ledger.read_bytes()
    assert render_qa.record_visual_review(deck,**args) == resumed
    assert state == ledger.read_bytes()
    assert first["approval_basis"] == resumed["approval_basis"]
    assert len(resumed["review"]["pages"]) == 17
    assert not validate.validate_qa(deck)
    assert inspect_delivery(deck)["next_step"] == "deliver"
    pa.finish(deck, "layout")
    complete = tmp_path / "complete"
    result = pa.export(deck,"retro","layout",complete)
    assert pa.verify(complete,result["manifest_sha256"])["run_status"] == "passed"
