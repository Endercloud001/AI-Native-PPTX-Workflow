"""T18. Template evidence must come from the declaration's original slide."""

import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
from PIL import Image

from scripts.contract_versions import CURRENT


ROOT = Path(__file__).resolve().parents[1]
BRAND = "合成 旧库"
CANVAS = {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"}


def _svg(content, size="1280 720"):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size}" '
            f'xmlns:xlink="http://www.w3.org/1999/xlink">{content}</svg>')


@pytest.fixture
def project(tmp_path):
    deck = tmp_path / "原页审计"
    (deck / "04_slides" / "assets").mkdir(parents=True)
    template = tmp_path / "templates" / BRAND
    for folder in ("elements", "assets", "layouts"):
        (template / folder).mkdir(parents=True)
    for name in "abcd":
        (template / f"elements/{name}.svg").write_text(
            _svg(f'<rect width="20" height="30" id="{name}"/>'), encoding="utf-8")
    return deck, template


def _page(deck, number, refs, body, size="1280 720"):
    filename = f"slide_{number:02}.svg"
    (deck / "04_slides" / filename).write_text(_svg(body, size), encoding="utf-8")
    return {"slide_number": number, "output_svg": filename, "layout_pattern": "grid",
            "action_title": "逐页查标记", "blocks": [{"block_id": "photo", "kind": "kpi", "content": {}}],
            "element_refs": [f"elements/{name}.svg" for name in refs]}


def _spec(deck, pages):
    palette = dict.fromkeys(["bg_primary", "bg_surface", "text_primary", "text_secondary",
                             "accent_primary"], "#123abc")
    theme = {"source_type": "user_template", "template_dir": BRAND, "name": BRAND,
             "fonts": {"heading": "Arial", "body": "Arial", "mono": "Consolas"}, "palette": palette}
    spec = {"schema_version": CURRENT, "project_slug": "example", "pilot_slides": [1, 2],
            "theme": theme, "canvas": CANVAS, "slides": pages}
    path = deck / "03_spec.json"
    path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    return path


def _run(*args, status=0):
    run = subprocess.run([sys.executable, "-X", "utf8", *args, "--json"], cwd=ROOT,
                         capture_output=True, encoding="utf-8")
    assert run.returncode == status, run.stdout + run.stderr
    assert "Traceback" not in run.stderr
    return json.loads(run.stdout)


def _audit(deck, pages, status=0):
    _spec(deck, pages)
    return _run("scripts/template_audit.py", deck, "--templates-root", deck.parent / "templates",
                status=status)


def test_static_svg_warning_is_per_declaration_even_when_other_pages_have_the_marker(project):
    deck, _ = project
    path = _spec(deck, [
        _page(deck, 1, "a", f'<g data-template-ref="{BRAND}/a"/>'),
        _page(deck, 7, "ab", f'<g data-template-ref="other/a"/><g data-template-ref="{BRAND}/b"/>'),
        _page(deck, 9, "", ""),
    ])
    report = _run("scripts/validate.py", "svg", deck / "04_slides", "--spec", path)
    warning, = [w for w in report["warnings"] if w["code"] == "UNUSED_TEMPLATE_REF_WARNING"]
    assert warning["slide_number"] == 7 and warning["path"] == "$.slides[1].element_refs[0]"
    assert "elements/a.svg" in warning["message"] and warning["file"] == str(path)
    one = _run("scripts/validate.py", "svg", deck / "04_slides/slide_01.svg", "--spec", path)
    assert not any(w["code"] == "UNUSED_TEMPLATE_REF_WARNING" for w in one["warnings"])


@pytest.mark.parametrize("slides", [
    1,
    [{"slide_number": 1, "element_refs": ["elements/a.svg"], "output_svg": []}],
    [{"slide_number": 1, "element_refs": 1}],
])
def test_best_effort_static_diagnostics_skip_malformed_specs(project, slides):
    from scripts.validate import collect_svg_static_warnings

    deck, _ = project
    _page(deck, 1, "", "")
    assert collect_svg_static_warnings(deck / "04_slides", spec=_spec(deck, slides)) == []


def test_49_declarations_and_18_same_page_markers_list_exactly_the_31_gaps(project):
    deck, template = project
    _images(deck, template)
    # As in the 18-page review, page one has four references and one marker.
    pages = [_page(deck, 1, "abcd", f'<g data-template-ref="{BRAND}/a"/>')]
    pages += [_page(deck, n, "abc", f'<g data-template-ref="{BRAND}/b"/>') for n in range(2, 13)]
    pages += [_page(deck, n, "ac", f'<g data-template-ref="{BRAND}/c"/>') for n in range(13, 19)]
    for n in (2, 8, 18):
        path = deck / "04_slides" / f"slide_{n:02}.svg"
        image = '<image href="assets/手工%20副本.png" width="100" height="50"/>'
        path.write_text(path.read_text(encoding="utf-8").replace("</svg>", image + "</svg>"),
                        encoding="utf-8")
    report = _audit(deck, pages)
    assert report["declared_count"] == 49 and report["marked_count"] == 18
    missing = report["missing_markers"]
    assert len(missing) == 31
    assert [(row["slide_number"], row["element_ref"]) for row in missing] == [
        (1, "elements/b.svg"), (1, "elements/c.svg"), (1, "elements/d.svg"),
        *((n, ref) for n in range(2, 13) for ref in ("elements/a.svg", "elements/c.svg")),
        *((n, "elements/a.svg") for n in range(13, 19)),
    ]
    assert missing[-1]["path"] == "$.slides[17].element_refs[0]"
    assert [r["slide_number"] for r in missing if r["asset_reused"]] == [2, 8, 18]
    check = _run("scripts/validate.py", "svg", deck / "04_slides", "--spec", deck / "03_spec.json")
    warnings = [w for w in check["warnings"] if w["code"] == "UNUSED_TEMPLATE_REF_WARNING"]
    assert [(w["slide_number"], w["path"]) for w in warnings] == [
        (r["slide_number"], r["path"]) for r in missing]
    assert not any((deck.parent / "templates" / BRAND / name).exists()
                   for name in ("elements_index.json", "layout_capacity.json"))


def _images(deck, template):
    original = template / "assets/source.png"
    Image.new("RGB", (5, 5), "red").save(original)
    copy = deck / "04_slides/assets/手工 副本.png"
    copy.write_bytes(original.read_bytes())
    Image.new("RGB", (5, 5), "blue").save(deck / "04_slides/assets/source.png")
    (template / "elements/a.svg").write_text(
        _svg('<image width="50" height="50" xlink:href="../assets/source.png"/>'), encoding="utf-8")
    return original.read_bytes()


def test_only_images_referenced_on_this_page_match_the_declared_element_bytes(project):
    deck, template = project
    raw = _images(deck, template)
    sha = hashlib.sha256(raw).hexdigest()
    inline = base64.b64encode(raw).decode("ascii")
    report = _audit(deck, [
        _page(deck, 14, "a", f'<image width="16" height="18" href="data:image/png;base64,{inline}"/>'),
        _page(deck, 7, "ab", '<image width="16" height="18" xlink:href="assets/手工%20副本.png"/>'),
        _page(deck, 11, "a", f'<g data-template-ref="{BRAND}/a"/>'
              '<image width="16" height="18" href="assets/source.png"/>'
              '<defs><image width="16" height="18" href="assets/手工%20副本.png"/></defs>'),
    ])
    copied, changed, embedded = report["pages"]
    assert [p["slide_number"] for p in report["pages"]] == [7, 11, 14]
    assert copied["image_sha256"] == embedded["image_sha256"] == [sha]
    assert [r["asset_reused"] for r in copied["declarations"]] == [True, False]
    assert embedded["declarations"][0]["matching_image_sha256"] == [sha]
    replaced, = changed["declarations"]
    assert replaced["marked"] and not replaced["asset_reused"]
    assert replaced["matching_image_sha256"] == []
    assert [(r["slide_number"], r["asset_reused"]) for r in report["missing_markers"]] == [
        (7, True), (7, False), (14, True)]


def _register_layout(template):
    slot = {"slot_id": "frame", "rect": [128, 72, 320, 180], "padding": [0] * 4,
            "baseline": 100, "max_lines": 2}
    layout = {"layout_id": "01", "template_layout_ref": "layouts/layout_01.svg",
              "reading_task": "identify_labels", "relation": "independent",
              "slots": [slot], "main_visual": [128, 72, 320, 180], "reserved": []}
    for name, data in (("brand", {"template_name": BRAND, "canvas": CANVAS}),
                       ("layout_capacity", {"canvas": CANVAS, "layouts": [layout]})):
        (template / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
    (template / "catalog.md").write_text("# 合成", encoding="utf-8")
    (template / "layouts/layout_01.svg").write_text(_svg(""), encoding="utf-8")


def test_copy_on_moved_layout_and_replacement_on_scaled_layout_are_independent(project):
    deck, template = project
    _images(deck, template)
    _register_layout(template)
    pages = [
        _page(deck, 1, "a", '<image data-block-id="photo" href="assets/手工%20副本.png" '
              'x="256" y="72" width="160" height="180"/>'),
        _page(deck, 7, "a", '<g transform="scale(1.5)"><image data-block-id="photo" '
              'href="assets/source.png" x="128" y="72" width="320" height="180"/></g>', "1920 1080"),
        _page(deck, 9, "a", f'<g data-template-ref="{BRAND}/a"/>'),
    ]
    for page in pages[:2]:
        page["template_layout_ref"] = "layouts/layout_01.svg"
        page["layout_decision"] = {"mode": "selected", "layout_id": "01",
                                   "reason": "按图框定位", "assignments": {"frame": "photo"}}
    moved, scaled, unmeasured = _audit(deck, pages)["pages"]
    assert [(p["declarations"][0]["marked"], p["declarations"][0]["asset_reused"],
             p["layout"]["matches"]) for p in (moved, scaled, unmeasured)] == [
        (False, True, False), (False, False, True), (True, False, None)]
    drift, = moved["layout"]["deviations"]
    assert drift["block_id"] == "photo" and drift["slot_id"] == "frame"
    assert drift["delta"] == pytest.approx({"x": 0.1, "width": -0.125, "area": -0.03125})
    assert scaled["layout"]["deviations"] == []


def test_stale_index_and_unused_copies_cannot_override_the_current_svg_or_image_bytes(project):
    deck, template = project
    raw = _images(deck, template)
    stale = hashlib.sha256(raw).hexdigest()
    (template / "elements_index.json").write_text(json.dumps({"elements": [
        {"element_path": "elements/a.svg", "image_hashes": [stale]}]}), encoding="utf-8")
    Image.new("RGB", (5, 5), "green").save(template / "assets/source.png")
    report = _audit(deck, [
        _page(deck, 9, "a", '<image href="assets/手工%20副本.png" width="5" height="5"/>'),
        _page(deck, 1, "aa", f'<g data-template-ref="{BRAND}/a"/>'),
    ])
    assert [(r["slide_number"], r["path"], r["asset_reused"]) for r in report["missing_markers"]] == [
        (1, "$.slides[1].element_refs[1]", False), (9, "$.slides[0].element_refs[0]", False)]
    assert report["pages"][0]["image_sha256"] == []


@pytest.mark.parametrize("bad_ref", ["../outside.png", "https://example.invalid/file.png",
                                    "assets/missing.png", "assets/%2e%2e/%2e%2e/outside.png"])
def test_broken_or_nonlocal_image_fails_with_the_original_slide_and_reference(project, bad_ref):
    deck, _ = project
    Image.new("RGB", (5, 5), "red").save(deck / "outside.png")
    page = _page(deck, 7, "a", f'<image href="{bad_ref}" width="25" height="25"/>')
    report = _audit(deck, [page], status=1)
    assert not report["ok"] and "slide 7" in report["error"]
    assert bad_ref in report["error"] and not report.get("pages")


@pytest.mark.parametrize("case", ["empty_inline", "corrupt_inline", "local", "template", "direct"])
def test_invalid_image_bytes_cannot_be_evidence_of_reuse(project, case):
    deck, template = project
    _images(deck, template)
    if case in ("empty_inline", "corrupt_inline"):
        payload = "" if case == "empty_inline" else "YWJj"
        href = "data:image/png;base64," + payload
        (template / "elements/a.svg").write_text(
            _svg(f'<image href="{href}" width="25" height="25"/>'), encoding="utf-8")
    else:
        href = "assets/source.png"
        if case == "local":
            (deck / "04_slides" / href).write_bytes(b"broken image")
        else:
            (template / href).write_bytes(b"broken image")
    page = _page(deck, 7, "a", f'<image href="{href}" width="25" height="25"/>')
    if case == "direct":
        page["element_refs"] = ["assets/source.png"]
    error = _audit(deck, [page], status=1)
    assert "slide 7" in error["error"] and "image" in error["error"]
    assert not error.get("pages")
