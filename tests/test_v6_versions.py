import pytest
from PIL import Image
from scripts import contract_versions as cv, render_qa, validate
from test_render_qa import fake_export
from test_v5_04_media_slots import sample, save, read, acquire, call
from test_validate import outline


def candidate(root):
    deck = sample(root)
    path = deck / "03_spec.json"
    save(path, dict(read(path), schema_version="1.3"))
    return deck


def test_slots_and_freeze(tmp_path, monkeypatch):
    deck = candidate(tmp_path)
    path = deck / "03_spec.json"
    assert not validate.validate_spec(path)
    src = tmp_path / "source.png"
    Image.new("RGB", (900, 550), "navy").save(src)
    for number in [1, 2]:
        acquire(deck, src, number)
    for name in ["media", "assets"]:
        assert read(deck / f"04_slides/assets/{name}_manifest.json")["schema_version"] == "1.3"
    package = deck / "06_output/probe.pptx"
    package.parent.mkdir(exist_ok=True)
    from pptx import Presentation
    prs = Presentation()
    for _ in range(2):
        prs.slides.add_slide(prs.slide_layouts[6])
    prs.save(package)
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    render_qa.render_qa(package, out_dir=deck / "05_qa", renderer="libreoffice")
    report = deck / "05_qa/qa_report.json"
    assert read(report)["schema_version"] == "1.3"
    assert not validate.validate_qa(deck, allow_pending=True)
    monkeypatch.setenv("PPT_DISABLE_13_WRITES", "1")
    before = path.read_bytes(), report.read_bytes()
    acquire(deck, src, ok=False)
    with pytest.raises(ValueError):
        render_qa.render_qa(package, out_dir=deck / "05_qa", renderer="libreoffice")
    assert not validate.validate_spec(path)
    assert before == (path.read_bytes(), report.read_bytes())


@pytest.mark.parametrize("version", [None, "1.4", "1.2", "1.1"])
def test_conflicts(tmp_path, version, outline):
    deck = candidate(tmp_path)
    path = deck / "02_outline.json"
    data = dict(outline, schema_version="1.3")
    save(path, data)
    assert not validate.validate_outline(path)
    save(path, dict(data, schema_version=version))
    with pytest.raises(ValueError):
        cv.require_current(deck)
    assert validate.validate_spec(deck / "03_spec.json")
    if version not in ("1.1", "1.2"):
        with pytest.raises(ValueError):
            cv.schema_dir(version)


def test_candidate_creation_requires_explicit_source(tmp_path, outline, monkeypatch):
    from test_e2e_workflow import _run_cli
    deck = tmp_path / "new"
    source = tmp_path / "draft.json"
    save(source, dict(outline, schema_version="1.3", approved_by_user=False))
    args = ("contract_versions.py", "init", deck, "--outline", source)
    monkeypatch.setenv("PPT_DISABLE_13_WRITES", "1")
    assert _run_cli(*args).returncode != 0 and not deck.exists()
    monkeypatch.delenv("PPT_DISABLE_13_WRITES")
    assert _run_cli(*args).returncode == 0
    target = deck / "02_outline.json"
    before = target.read_bytes()
    assert _run_cli(*args).returncode != 0 and before == target.read_bytes()
    save(source, outline)
    assert _run_cli("contract_versions.py", "init", tmp_path / "other", "--outline", source).returncode != 0
