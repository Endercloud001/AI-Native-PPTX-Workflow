import json

import pytest

from scripts import dedupe_elements as dedupe


@pytest.fixture
def library(tmp_path):
    inbox = tmp_path / "_inbox"
    inbox.mkdir()
    paths = []
    for name in ("a", "b", "c"):
        directory = tmp_path / name
        (directory / "elements").mkdir(parents=True)
        (inbox / f"{name}.pptx").touch()
        (directory / "brand.json").write_text(json.dumps({"source_file": f"{name}.pptx"}))
        p = directory / "elements" / "decor_01_01.svg"
        p.write_text(f'<svg><image x="{int(name=="c")}" href="data:image/png;base64,YWJj"/></svg>')
        paths.append(p)
    return tmp_path, paths


def test_round_trip(library):
    root, (a, b, c) = library
    original = [p.read_bytes() for p in (a, b, c)]
    assert dedupe.run(root)["files_after"] == 3
    assert not (root / "_index").exists()
    report = dedupe.run(root, "apply", expected=3)
    assert report["files_after"] == 2
    assert report["unique_images"] == 1
    assert a.samefile(b) and not a.samefile(c)
    assert dedupe.run(root, "apply")["files_before"] == 2
    index = json.loads((root / "_index/elements.json").read_text(encoding="utf-8"))
    assert len(next(iter(index["image_to_elements"].values()))) == 2
    assert dedupe.run(root, "detach")["files_after"] == 3
    assert not a.samefile(b)
    assert original == [p.read_bytes() for p in (a, b, c)]


def test_fail_closed(library):
    root, (a, b, c) = library
    with pytest.raises(ValueError, match="Expected"):
        dedupe.run(root, "apply", expected=4)
    c.write_text('<svg><image href="other.png"/></svg>')
    with pytest.raises(ValueError, match="External"):
        dedupe.run(root, "apply")
    assert not a.samefile(b)


def test_interrupted_replace(library, monkeypatch):
    root, (a, b, c) = library
    def fail(*args):
        raise PermissionError()
    with monkeypatch.context() as patch:
        patch.setattr(dedupe.os, "replace", fail)
        with pytest.raises(PermissionError):
            dedupe.run(root, "apply")
    assert not a.samefile(b)
    assert dedupe.run(root, "apply")["files_after"] == 2
