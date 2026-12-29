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


@pytest.mark.parametrize("rounds,count", [(9, 5), (4, 3)])
def test_blob_cache_only_coalesces_identical_bytes(tmp_path, monkeypatch, rounds, count):
    calls = []
    duties = [dict(source=dict(name=str(i)), duty_id=str(i), target_slides=[1],
                   required=True, required_features=["layout"]) for i in range(count)]
    atomic(tmp_path / "02_outline.json", dict(schema_version="1.3", visual_strategy=dict(template_duties=duties)))
    monkeypatch.setattr(evidence, "verify_source", lambda deck, d: deck / d["source"]["name"])

    def render(deck, sources, targets):
        calls.append(len(targets))
        for n, target in enumerate(targets):
            Image.new("RGB", (16, 9), (n, 1, 2)).save(target, compress_level=0)
        return ["fixture"] * len(targets)

    monkeypatch.setattr(evidence, "render_originals", render)
    root = tmp_path / "06_output/review/references"
    for index in range(rounds):
        report = dict(render_id=str(index), purpose="final", pages=[dict(slide_number=1, png_sha256="a")])
        checksum = evidence.reference_digest(tmp_path, report, prepare=True)
        assert evidence.reference_digest(tmp_path, report) == checksum
    assert calls == [count] * rounds
    blobs = list((root / "blobs").glob("*.png"))
    assert len(blobs) == count and len({p.stat().st_size for p in blobs}) == 1
    assert sum(len(read(p)) for p in root.glob("*/index.json")) == count * rounds
    path = root / str(index) / "index.json"
    rows = read(path)
    rows[0]["original_png"] = "../elsewhere.png"
    atomic(path, rows)
    with pytest.raises(ValueError):
        evidence.reference_digest(tmp_path, report)
    blobs[0].write_bytes(b"corrupt")
    with pytest.raises(ValueError):
        evidence.reference_digest(tmp_path, report, prepare=True)


@pytest.mark.parametrize("contours", [
    "M0 0 L0.25 0 L0.25 0.25 L0 0.25 Z M0.5 0.5 L1 0.5 L1 1 L0.5 1 Z",
    "M0 0 L1 0 L1 1 L0 1 Z M0.25 0.25 L0.25 0.75 L0.75 0.75 L0.75 0.25 Z",
])
def test_nested_crop_preserves_islands_and_holes_before_host(tmp_path, monkeypatch, contours):
    from io import BytesIO
    from zipfile import ZipFile
    path = tmp_path / "islands.svg"
    Image.new("RGB", (16, 16), "red").save(tmp_path / "logo.png")
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
        '<defs><clipPath id="clip1" clipPathUnits="userSpaceOnUse">'
        f'<path d="{contours}"/>'
        '</clipPath></defs><svg x="0" y="40" width="300" height="200" viewBox="0 0 0.95 1" '
        'preserveAspectRatio="none" overflow="hidden"><image clip-path="url(#clip1)" href="logo.png" '
        'x="0" y="0" width="1" height="1" preserveAspectRatio="none"/></svg></svg>', encoding="utf8")
    monkeypatch.setattr(page_export, "export_pages", lambda *_: pytest.fail("probe started Office"))
    assert evidence.probe_originals([path]) == [[0]]

    def inspect(package, out, mappings):
        with ZipFile(package) as archive:
            media, = [name for name in archive.namelist() if name.startswith("ppt/media/")]
            alpha = Image.open(BytesIO(archive.read(media))).getchannel("A")
            assert [alpha.getpixel(p) for p in [(1, 1), (6, 6), (12, 12)]] == [255, 0, 255]
        return "checked"

    monkeypatch.setattr(evidence, "_export", inspect)
    assert evidence.render_original(tmp_path, path, tmp_path / "target.png") == "checked"


def test_batch_fallback_matches_probe(tmp_path, monkeypatch):
    from scripts import ppt_master_runtime
    paths = [tmp_path / f"{i}.svg" for i in range(2)]
    for i, path in enumerate(paths):
        path.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                        f'<text x="50" y="80">{i}</text></svg>', encoding="utf8")
    calls = []
    converter = ppt_master_runtime.convert_svgs_to_native_pptx

    def fail_batch(sources, target):
        calls.append(len(sources))
        if len(sources) > 1:
            raise ValueError("simulated combination failure")
        return converter(sources, target)

    monkeypatch.setattr(ppt_master_runtime, "convert_svgs_to_native_pptx", fail_batch)
    assert evidence.probe_originals(paths) == [[0], [1]]
    monkeypatch.setattr(evidence, "_export", lambda package, out, mappings: "fixture")
    assert evidence.render_originals(tmp_path, paths, [tmp_path / f"{i}.png" for i in range(2)]) == ["fixture"] * 2
    assert calls == [2, 1, 1] * 2


def test_original_package_uses_mapped_middle_page_and_verified_revision(tmp_path, monkeypatch):
    from scripts.project_io import file_digest
    from scripts.template_duties import reference_package
    from test_v6_template_preselect import library, layout
    from scripts.template_layout import calibrate
    from shutil import move

    root = tmp_path / "01_sources"
    library(root, "样本")
    move(root / "库", root / "templates")
    source = calibrate(root / "templates", "样本", layout())["source"]
    package = root / "sample.pptx"
    doc = Presentation()
    doc.slide_width, doc.slide_height = 1280*9525, 720*9525
    for n in range(1, 4):
        slide = doc.slides.add_slide(doc.slide_layouts[6])
        slide.shapes.add_textbox(100, 100, 1000, 1000).text = str(n)
    doc.save(package)
    sha = file_digest(package)
    mapping = root / "mapping.json"
    atomic(mapping, dict(basis="Checked original page against import", source=source, original_page=2, pptx_sha256=sha))
    ref = dict(pptx="01_sources/sample.pptx", pptx_sha256=sha, mapping="01_sources/mapping.json",
               mapping_sha256=file_digest(mapping), original_page=2)
    duty = dict(source=source, target_slides=[1], duty_id="mapped", role="style", required=True,
                required_features=["shape"], reference_export=ref)
    report = dict(render_id="probe", purpose="final", pages=[dict(slide_number=1, png_sha256="t")])
    atomic(tmp_path / "02_outline.json", dict(schema_version="1.3", visual_strategy=dict(template_duties=[duty])))

    def host(engine, copy, pages, width, height, timeout):
        assert copy != package and file_digest(copy) == sha
        for i, slide in enumerate(Presentation(copy).slides, 1):
            image = Image.new("RGB", (width, height), "white")
            image.putpixel((0, 0), (int(slide.shapes[0].text), 0, 0))
            image.save(pages / f"slide_{i:02d}.png")

    monkeypatch.setattr(page_export, "render_com", host)
    pair, = evidence._index(tmp_path, report, prepare=True)
    assert pair["reference_export"] == ref
    with Image.open(tmp_path / pair["original_png"]) as image:
        assert image.getpixel((0, 0)) == (2, 0, 0)
    for wrong in [dict(ref, original_page=1), dict(ref, mapping="../mapping.json"), dict(ref, pptx_sha256="a"*64)]:
        with pytest.raises(ValueError):
            reference_package(tmp_path, dict(duty, reference_export=wrong))
    with pytest.raises(ValueError, match="mapping"):
        reference_package(tmp_path, dict(duty, source=dict(source, revision_sha256="0"*64)))
