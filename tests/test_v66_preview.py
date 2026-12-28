"""Real native partial builds, diagnostic exports and authenticated preview scopes."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image
import pytest

from scripts import build_pptx, render_qa, plan_validation
from scripts.preview import preview
from scripts.project_io import atomic, file_digest, read
from test_v6_build import candidate, upstream
from test_v6_pilot import export
from test_v6_release import released


@pytest.fixture
def pages(candidate, monkeypatch):
    monkeypatch.setattr("scripts.page_export.render_libreoffice", export)
    return candidate


def run(deck, **kwargs):
    return preview(deck, renderer="libreoffice", **kwargs)


def test_incremental_and_isolation(pages):
    deck = pages
    pilot = build_pptx.build_deck(deck, pilot=True)
    report = render_qa.render_qa(pilot["pptx_path"], renderer="libreoffice")
    out = deck / "06_output"
    files = [out / "pilot.pptx", out / "review/renders/current.json",
             out / "review/builds/latest-pilot.json", *(deck / "05_qa").rglob("*.*")]
    before = {p: file_digest(p) for p in files}
    assert run(deck)["rebuilt"] == [1, 2]
    assert run(deck)["rebuilt"] == []
    svg = deck / "04_slides/slide_02.svg"
    original = svg.read_bytes()
    svg.write_bytes(original.replace(b'y="240"', b'y="245"'))
    result = run(deck)
    assert result["rebuilt"] == [2] and result["reused"] == [1]
    assert Path(result["pages"][1]["path"]).name == "slide_02.png"
    assert build_pptx.inspect_pptx(out / "preview.pptx")["slide_count"] == 1
    assert before == {p: file_digest(p) for p in files}
    with pytest.raises(ValueError, match="inputs changed"):
        render_qa.render_evidence.check_render(deck, report)
    svg.write_bytes(original)
    assert render_qa.render_evidence.check_render(deck, report)["build_id"] == pilot["build_id"]
    with pytest.raises(build_pptx.BuildError, match="Gate 2"):
        run(deck, slides="3")
    (out / "review/gate1/current.json").unlink()
    with pytest.raises((ValueError, OSError)):
        run(deck, slides="1")


def test_invalidations(pages):
    deck = pages
    svg = deck / "04_slides/slide_01.svg"
    asset = svg.parent / "mark.png"
    Image.new("RGB", (20, 20), "red").save(asset)
    svg.write_text(svg.read_text("utf8").replace("</svg>",
        '<image x="900" y="480" width="20" height="20" href="mark.png"/></svg>'), "utf8")
    result = run(deck)
    Image.new("RGB", (20, 20), "navy").save(asset)
    assert run(deck)["rebuilt"] == [1]
    Path(result["pages"][1]["path"]).write_bytes(b"truncated")
    assert run(deck)["rebuilt"] == [2]
    sp = deck / "03_spec.json"
    spec = read(sp)
    spec["slides"][0]["speaker_notes"] = "changed page one"
    atomic(sp, spec)
    assert run(deck)["rebuilt"] == [1]
    spec["theme"]["name"] = "shared"
    atomic(sp, spec)
    assert run(deck)["rebuilt"] == [1, 2]
    assert run(deck, slides="2", refresh=True)["rebuilt"] == [2]
    assert run(deck)["reused"] == [1, 2]
    (deck / "06_output/preview/index.json").write_bytes(b"{")
    assert run(deck)["rebuilt"] == [1, 2]


def test_interrupted_export_and_concurrent_refresh(pages, monkeypatch):
    deck = pages
    index = deck / "06_output/preview/index.json"
    def changed(*args):
        export(*args)
        with (deck / "04_slides/slide_02.svg").open("ab") as file:
            file.write(b" ")
    with monkeypatch.context() as m:
        m.setattr("scripts.page_export.render_libreoffice", changed)
        with pytest.raises(ValueError, match="inputs changed"):
            run(deck)
    assert not index.exists()
    with ThreadPoolExecutor(max_workers=3) as workers:
        results = list(workers.map(run, [deck] * 3))
    assert sorted(r["rebuilt"] for r in results) == [[], [], [1, 2]]
    assert not (deck / "05_qa/qa_report.json").exists()
    assert not (deck / "06_output/review/renders/current.json").exists()


def test_checked_spec_consumed_once(pages, monkeypatch):
    calls = []
    original = plan_validation.load_spec
    def watch(*args, **kwargs):
        calls.append(kwargs["check_templates"])
        return original(*args, **kwargs)
    monkeypatch.setattr(plan_validation, "load_spec", watch)
    build_pptx.build_deck(pages, pilot=True, check_templates=True)
    assert calls == [True]


def test_sealed_final_survives_nonpilot_preview(released, monkeypatch):
    from scripts.recover_delivery import inspect_delivery
    deck, report = released
    monkeypatch.setattr("scripts.page_export.render_libreoffice", export)
    out = deck / "06_output"
    receipt = out / "review/reviews" / (report["render_id"] + ".json")
    files = [receipt, out / "deck.pptx", out / "review/builds/current-final.json",
             out / "review/renders/current.json", deck / "05_qa/qa_report.json"]
    before = [file_digest(path) for path in files]
    assert run(deck, slides="3,1")["rebuilt"] == [1, 3]
    assert run(deck, slides="3")["reused"] == [3]
    assert before == [file_digest(path) for path in files]
    assert inspect_delivery(deck)["next_step"] == "deliver"
    gate = out / "review/gate2/current.json"
    gate.write_bytes(b"{}")
    with pytest.raises(build_pptx.BuildError, match="Gate 2"):
        run(deck, slides="3")
