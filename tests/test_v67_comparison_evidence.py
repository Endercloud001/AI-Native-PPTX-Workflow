"""Real native packages, synthetic host pixels. No desktop required."""
import pytest
from PIL import Image
from pptx import Presentation

from scripts import comparison_evidence as evidence, page_export, template_comparison
from scripts.project_io import atomic, read


def test_batch_uses_one_host_per_canvas_and_keeps_original_order(tmp_path, monkeypatch):
    calls = []

    def export(engine, package, pages, width, height, timeout):
        slides = Presentation(package).slides
        assert timeout == 120 * len(slides)
        labels = [next(s.text for s in slide.shapes if s.has_text_frame and s.text)
                  for slide in slides]
        if labels == ["2"] and engine == "powerpoint":
            raise page_export.RendererUnavailable("fixture")
        calls.append(labels)
        for n, label in enumerate(labels, 1):
            with Image.new("RGB", (width, height), "white") as image:
                image.putpixel((2, 2), (int(label), 1, 1))
                image.save(pages / f"slide_{n:02d}.png")

    monkeypatch.setattr(page_export, "render_com", export)
    sources, targets = [], []
    for n, canvas in enumerate(("1280 720", "1600 900", "1280 720"), 1):
        source = tmp_path / f"{n}.svg"
        source.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {canvas}">'
                          f'<text x="30" y="60" font-size="24">{n}</text></svg>', encoding="utf8")
        sources.append(source)
        targets.append(source.with_suffix(".png"))
    assert evidence.render_originals(tmp_path, sources, targets) == ["powerpoint_com", "wps_com", "powerpoint_com"]
    assert calls == [["1", "3"], ["2"]]
    for n, png in enumerate(targets, 1):
        with Image.open(png) as image:
            assert image.getpixel((2, 2))[0] == n
    assert template_comparison.render_original(tmp_path, sources[0], targets[0]) == "powerpoint_com"
    assert not list((tmp_path / ".tmp").iterdir())


def test_shared_original_preserves_every_calibration_and_binding(tmp_path, monkeypatch):
    checks, calls = [], []
    pages = [dict(slide_number=i, png_sha256=f"target{i}") for i in range(1, 13)]
    report = dict(render_id="r", purpose="final", pages=pages)
    duties = [dict(source=dict(name=source), calibration=cal, duty_id=str(n), target_slides=slides,
                   required=True, required_features=["layout"])
              for n, (source, cal, slides) in enumerate([
                  ("a", "c1", list(range(1, 13))), ("a", "c2", [3]), ("b", "c3", [12])])]
    atomic(tmp_path / "02_outline.json", dict(visual_strategy=dict(template_duties=duties)))

    def verify(deck, duty):
        checks.append(duty["calibration"])
        return deck / duty["source"]["name"]

    def render(deck, sources, targets):
        calls.append([p.name for p in sources])
        for target in targets:
            with Image.new("RGB", (16, 9), "white") as image:
                image.save(target)
        return ["wps_com"] * len(sources)

    monkeypatch.setattr(evidence, "verify_source", verify)
    monkeypatch.setattr(evidence, "render_originals", render)
    expected = evidence.reference_digest(tmp_path, report, prepare=True)
    assert checks == ["c1", "c2", "c3"]
    index = tmp_path / "06_output/review/references/r/index.json"
    pairs = read(index)
    assert [p["original_png"].split("/")[-1] for p in pairs] == ["01.png"] * 13 + ["14.png"]
    assert evidence.reference_digest(tmp_path, report) == expected
    assert calls == [["a", "b"]]
    assert checks == ["c1", "c2", "c3"] * 2
    (tmp_path / pairs[-1]["original_png"]).write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="Unreadable"):
        evidence.reference_digest(tmp_path, report)


def test_incomplete_batch_cannot_publish_references(tmp_path, monkeypatch):
    source = tmp_path / "sample.svg"
    source.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                      '<rect x="2" y="2" width="20" height="10" fill="red"/></svg>', encoding="utf8")
    monkeypatch.setattr(page_export, "render_com", lambda *_: None)
    targets = [tmp_path / f"result-{i}.png" for i in range(2)]
    with pytest.raises(RuntimeError, match="exactly 2 pages"):
        evidence.render_originals(tmp_path, [source, source], targets)
    assert not any(p.exists() for p in targets)
    assert not list((tmp_path / ".tmp").iterdir())
