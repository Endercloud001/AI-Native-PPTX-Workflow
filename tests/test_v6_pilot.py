"""Three-page and reusable full-lifecycle harness. All upstream identities are test-only."""
import json
import os
from pathlib import Path
from pptx import Presentation
from PIL import Image, ImageDraw
import pytest

from scripts import approvals as a, render_qa, template_comparison as tc, template_skeleton, validate
from scripts.build_pptx import build_deck, BuildError
from scripts.recover_delivery import inspect_delivery
from test_v6_skeleton import make_skeleton_toc, plain_page, upstream, outline, spec
from test_v6_build import approve
from test_v6_release import review


def export(source, pages, width, height, timeout):
    for n, _ in enumerate(Presentation(source).slides, 1):
        image = Image.new("RGB", (width, height), "white")
        ImageDraw.Draw(image).rectangle((15, 15, 35*n, 45), fill="navy")
        image.save(pages / f"slide_{n:02d}.png")


def reference(deck, sources, targets):
    for source, target in zip(sources, targets, strict=True):
        assert source.is_file()
        image = Image.new("RGB", (320, 180), "white")
        ImageDraw.Draw(image).line((0,90,320,90), "navy", 2)
        image.save(target)
    return ["fixture"] * len(sources)


def compare(deck, report, packet, event, send):
    binding = tc.open_comparison(deck, report)
    rows = [dict(duty_id=p["duty_id"], slide_number=p["slide_number"],
                 features=[dict(feature=f, result="pass", location=f"自制对照页 {p['slide_number']}",
                                observation=f"隔离夹具按指定位置保留 {f}") for f in p["required_features"]])
            for p in binding["pairs"]]
    key = "cmp"+report["render_id"]
    send(deck, "comparison", key, binding, json.dumps(dict(comparisons=rows)), actor="viewer")
    tc.receive_comparison(deck, report, key)


def cycle(deck, upstream, monkeypatch, finish, *, compare_func=compare, live=False):
    if not live:
        monkeypatch.setattr("scripts.page_export.render_libreoffice", export)
        monkeypatch.setattr("scripts.comparison_evidence.render_originals", reference)
    from scripts.native_delivery import inspect_package
    renderer = "auto" if live else "libreoffice"
    for pilot in (True, False):
        if not pilot:
            finish(deck)
        result = build_deck(deck, pilot=pilot)
        package = Path(result["pptx_path"])
        assert result["is_native_editable"] and result["notes_written"]
        audit = inspect_package(deck, package, result["slides_built"])
        assert len(audit["pages"]) == result["slide_count"]
        report = render_qa.render_qa(package, renderer=renderer, width=1280, height=720)
        review(deck, report, upstream, finalize=not pilot, compare=compare_func)
        if pilot:
            approve(deck, upstream, 2, "pilot-approved")
    op, sp = deck / "02_outline.json", deck / "03_spec.json"
    for args in (["outline", op], ["spec", sp, "--outline", op, "--check-templates"],
                 ["svg", deck/"04_slides", "--spec", sp], ["qa", deck]):
        assert validate.main([*map(str, args), "--json"]) == 0
    assert inspect_delivery(deck)["next_step"] == "deliver"
    a.atomic(deck / "engineering.json", dict(audit, renderer=report["renderer"], production=False))
    return package


def test_three_pages(tmp_path, outline, spec, upstream, capsys, monkeypatch):
    (tmp_path / "01_sources").mkdir(exist_ok=True)
    (tmp_path / "01_sources/KEY_FACTS_ANCHOR.md").write_text("四章试点，隔离输入", encoding="utf8")
    deck = make_skeleton_toc(tmp_path, outline, spec, upstream, capsys)
    template_skeleton.generate(deck, 2)
    plain_page(deck, 1)
    with pytest.raises(BuildError):
        build_deck(deck, slides="01-03")
    package = cycle(deck, upstream, monkeypatch, lambda d: plain_page(d, 3),
                    live=os.getenv("V6_TEST_HOST") == "1")
    from scripts.native_delivery import inspect_package
    original = package.read_bytes()
    assert a.read(deck/"engineering.json")["pages"][1]["fonts"] == ["Microsoft YaHei"]
    assert not any(p["timing"] for p in a.read(deck/"engineering.json")["pages"])
    assert len(a.read(deck/"engineering.json")["pages"][1]["toc"]["text"]) == 9
    doc = Presentation(package)
    doc.slides[1].notes_slide.notes_text_frame.text = "replacement"
    doc.save(package)
    with pytest.raises(ValueError, match="notes"):
        inspect_package(deck, package, [1,2,3])
    assert validate.validate_qa(deck) and inspect_delivery(deck)["next_step"] != "deliver"
    package.write_bytes(original)
    assert not validate.validate_qa(deck)
