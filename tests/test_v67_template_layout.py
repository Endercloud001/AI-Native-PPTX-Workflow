"""Compare independent reads of template assets and the font used at two sizes."""
from collections import Counter
from pathlib import Path

from scripts.template_layout import calibrate
from test_v6_events import upstream, outline, spec
from test_v6_template_measure import fit, toc
from test_v6_template_preselect import REF, layout, library


def reads(monkeypatch, suffixes):
    opened = Counter()
    original = Path.open

    def observe(path, mode="r", *args, **kwargs):
        if mode == "rb" and path.suffix.lower() in suffixes:
            opened[path] += 1
        return original(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", observe)
    return opened


def test_repeated_media_references_are_hashed_once_per_original(tmp_path, monkeypatch):
    directory = library(tmp_path, "brand")
    source = directory / REF
    text = source.read_text(encoding="utf8").replace("</svg>", '<image href="../assets/logo.png"/></svg>')
    source.write_text(text, encoding="utf8")
    logo = directory / "assets/logo.png"
    opened = reads(monkeypatch, {".png"})
    before = calibrate(directory.parent, directory.name, layout())
    assert opened[logo] == 1
    with logo.open("ab") as stream:
        stream.write(b"changed")
    assert calibrate(directory.parent, directory.name, layout()) != before
    assert opened[logo] == 2


def test_title_and_body_share_one_font_digest_per_measurement(toc, capsys, monkeypatch):
    opened = reads(monkeypatch, {".ttc", ".ttf", ".otf"})
    first = fit(toc, capsys)["fonts"]
    assert first["body"]["sha256"] == first["title"]["sha256"]
    assert list(opened.values()) == [1]
    assert fit(toc, capsys)["fonts"] == first
    assert list(opened.values()) == [2]
