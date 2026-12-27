"""T19. Native motion is advisory. Timing math never proves a live rehearsal."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import zipfile

from lxml import etree

from test_build_pptx import build_fixture_cli, make_deck, write_spec, write_svg
from test_v5_01_build import build, project


ROOT = Path(__file__).resolve().parents[1]


def _save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _native(tmp_path, first, transitions):
    """Build a real native subset with the original numbers from the retrospective."""
    end = first + len(transitions) - 1
    numbers = list(range(first, end + 1))
    deck, spec = make_deck(tmp_path, slide_count=end, create_slides=numbers)
    for n, transition in zip(numbers, transitions):
        spec["slides"][n - 1]["transition"] = transition
    write_spec(deck, spec)
    result = build_fixture_cli(deck, "--slides", f"{first}-{end}", "--no-backup", "--json")
    report = json.loads(result.stdout)
    assert report["is_native_editable"] and report["slides_built"] == numbers
    outline = {"schema_version": spec["schema_version"],
               "slides": [{"slide_number": n, "section": "第一章", "page_type": "content"}
                          for n in range(1, end + 1)]}
    _save(deck / "02_outline.json", outline)
    return deck, Path(report["pptx_path"]), outline


def _audit(deck, pptx, *args, status=0):
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "scripts/motion_audit.py", deck, "--pptx", pptx,
         *args, "--json"], cwd=ROOT, capture_output=True, encoding="utf-8")
    assert result.returncode == status, result.stdout + result.stderr
    return json.loads(result.stdout)


def test_d14_18_four_changes_warning_uses_original_pages_and_one_reveal(tmp_path):
    transitions = ["wipe", "fade", "uncover", "reveal", "fade"]
    deck, pptx, _ = _native(tmp_path, 14, transitions)
    report = _audit(deck, pptx, "--slides", "14-18")
    assert [row["transition"] for row in report["pages"]] == transitions
    assert report["transition_count"] == 5
    assert report["warnings"] == [
        {"code": "FREQUENT_TRANSITION_WARNING", "pages": [14, 15, 16, 17, 18], "changes": 4}]
    assert report["playback"] == {"status": "not_supplied"}


def _edit_slide(pptx, position, edit):
    # Change one slide's motion, preserving all package relationships.
    target = f"ppt/slides/slide{position}.xml"
    with zipfile.ZipFile(pptx) as source:
        parts = {name: source.read(name) for name in source.namelist()}
    root = etree.fromstring(parts[target])
    edit(root)
    parts[target] = etree.tostring(root, encoding="utf-8", xml_declaration=True)
    with zipfile.ZipFile(pptx, "w", zipfile.ZIP_DEFLATED) as out:
        for name, data in parts.items():
            out.writestr(name, data)


def test_c10_15_windows_stop_at_chapter_or_divider_and_ignore_fallback(tmp_path):
    seq = ["fade", "reveal", "fade", "wipe", "push", "wipe"]
    deck, pptx, outline = _native(tmp_path, 10, seq)
    before = _audit(deck, pptx, "--slides", "10-15")
    assert [w["pages"] for w in before["warnings"]] == [[10, 11, 12, 13, 14], [11, 12, 13, 14, 15]]
    assert before["transition_count"] == 6
    assert [p["planned_transition"] for p in before["pages"]] == seq

    def without_fallback(root):
        alternate = root.find("{*}AlternateContent")
        alternate.remove(alternate.find("{*}Fallback"))

    _edit_slide(pptx, 2, without_fallback)
    after = _audit(deck, pptx, "--slides", "10-15")
    assert after["pages"] == before["pages"]
    assert after["warnings"] == before["warnings"]
    assert after["transition_count"] == 6
    for page in outline["slides"][12:]:
        page["section"] = "第二章"
    _save(deck / "02_outline.json", outline)
    assert _audit(deck, pptx, "--slides", "10-15")["warnings"] == []
    for page in outline["slides"]:
        page["section"] = "同一章"
    outline["slides"][11]["page_type"] = "section_divider"
    _save(deck / "02_outline.json", outline)
    assert _audit(deck, pptx, "--slides", "10-15")["warnings"] == []


def test_a08_10_opposite_native_push_pull_are_not_a_spec_guess(tmp_path):
    deck, pptx, outline = _native(tmp_path, 8, ["fade"] * 3)
    assert _audit(deck, pptx, "--slides", "8-10")["warnings"] == []

    def replace(root, kind, direction):
        effect = root.find("{*}transition")[0]
        effect.tag = f"{{{root.nsmap['p']}}}{kind}"
        effect.set("dir", direction)

    _edit_slide(pptx, 1, lambda root: replace(root, "push", "l"))
    _edit_slide(pptx, 2, lambda root: replace(root, "pull", "r"))
    _edit_slide(pptx, 3, lambda root: replace(root, "push", "r"))
    report = _audit(deck, pptx, "--slides", "8-10")
    assert [p["planned_transition"] for p in report["pages"]] == ["fade"] * 3
    assert [p["direction"] for p in report["pages"]] == ["l", "r", "r"]
    assert report["warnings"] == [
        {"code": "DIRECTION_REVERSAL_WARNING", "pages": [8, 9], "directions": ["l", "r"]}]
    # The converter encodes leftwards pull by omitting dir, unlike push.
    _edit_slide(pptx, 3, lambda root: replace(root, "pull", "l"))
    _edit_slide(pptx, 3, lambda root: root.find("{*}transition")[0].attrib.pop("dir"))
    repeated = _audit(deck, pptx, "--slides", "8-10")
    assert [w["pages"] for w in repeated["warnings"]] == [[8, 9], [9, 10]]
    outline["slides"][7]["section"] = "章末"
    outline["slides"][9]["section"] = "下一章"
    _save(deck / "02_outline.json", outline)
    assert _audit(deck, pptx, "--slides", "8-10")["warnings"] == []


def test_five_auto_groups_warn_four_and_click_do_not(tmp_path):
    deck, spec = make_deck(tmp_path, slide_count=10, create_slides=[])
    spec["motion"] = {"default_animation": "entrance_fade", "animation_trigger": "after-previous"}
    for n in (8, 9, 10):
        groups = "".join(
            f'<g id="card-{i}"><rect x="40" y="{80*i}" width="260" height="60" fill="#F8FAFC"/>'
            f'<text x="60" y="{80*i+40}" font-size="30" fill="#0F172A">Answer {i}</text></g>'
            for i in range(1, 6))
        write_svg(deck, n, f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                  f'{groups}</svg>')
        triggers = ["after-previous"] * 4 + ["with-previous" if n == 8 else "on-click"]
        if n == 10:
            triggers = ["on-click"] * 5
        spec["slides"][n - 1]["group_animations"] = {
            f"card-{i}": {"effect": "entrance_fly", "trigger": trigger}
            for i, trigger in enumerate(triggers, 1)}
    # One additional SVG group inherits the global animation without a declaration.
    del spec["slides"][7]["group_animations"]["card-1"]
    write_spec(deck, spec)
    result = build_fixture_cli(deck, "--slides", "8-10", "--no-backup", "--json")
    built = json.loads(result.stdout)
    pptx = Path(built["pptx_path"])
    _save(deck / "02_outline.json", {"schema_version": spec["schema_version"], "slides": [
        {"slide_number": n, "section": "A", "page_type": "comparison"} for n in range(1, 11)]})
    report = _audit(deck, pptx, "--slides", "8-10")
    assert [p["planned_automatic_entrances"] for p in report["pages"]] == [4, 4, 0]
    assert [p["automatic_entrances"] for p in report["pages"]] == [5, 4, 0]
    assert built["motion_audit"]["warnings"] == report["warnings"]
    assert report["warnings"] == [
        {"code": "EXCESSIVE_AUTO_ENTRANCE_WARNING", "pages": [8], "groups": 5}]

    def duplicate_timing(root):
        mc = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
        timing = root.find("{*}timing")
        alternate = etree.Element(mc + "AlternateContent")
        root.replace(timing, alternate)
        etree.SubElement(alternate, mc + "Choice", Requires="p").append(timing)
        etree.SubElement(alternate, mc + "Fallback").append(deepcopy(timing))

    _edit_slide(pptx, 2, duplicate_timing)
    paired = _audit(deck, pptx, "--slides", "8-10")
    assert paired["pages"] == report["pages"]
    assert paired["warnings"] == report["warnings"]


def _timing_fixture(pptx):
    # Synthetic parser inputs only. No test ever claims a real host session.
    return {"kind": "host_playback", "host": "WPS", "method": "Synthetic format and math test",
            "pptx_sha256": hashlib.sha256(pptx.read_bytes()).hexdigest(),
            "observations": [{"slide_number": n, "answer": "42", "explanation": "口述答案",
                              "answer_ms": ms, "explanation_ms": 1000}
                             for n, ms in [(8, 420), (9, 1000), (10, 1570)]]}


def test_observation_math_is_separate_from_native_warnings_and_signoff(tmp_path):
    deck, pptx, _ = _native(tmp_path, 8, ["fade"] * 3)
    record = deck / "测时.json"
    timings = _timing_fixture(pptx)
    _save(record, timings)
    before = {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()}
    report = _audit(deck, pptx, "--slides", "8-10", "--playback", record)
    assert report["warnings"] == []
    assert report["pptx_sha256"] == timings["pptx_sha256"]
    playback = report["playback"]
    assert playback["status"] == "reported_not_verified"
    assert [(x["slide_number"], x["answer_ms"], x["explanation_ms"], x["early"], x["delta_ms"])
            for x in playback["observations"]] == [
                (8, 420, 1000, True, -580), (9, 1000, 1000, False, 0), (10, 1570, 1000, False, 570)]
    assert {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()} == before


def test_invalid_or_simulated_records_never_return_a_timing_verdict(tmp_path):
    deck, pptx, _ = _native(tmp_path, 8, ["fade"] * 3)
    record = deck / "playback.json"
    for change, field in [
        ({"kind": "simulation"}, "kind"), ({"kind": "thumbnail"}, "kind"),
        ({"simulated": True}, "simulated"), ({"host": "PNG"}, "host"),
        ({"pptx_sha256": "0" * 64}, "pptx_sha256"), ({"method": ""}, "method"),
        ({"observations": []}, "observations"), ({"slide_number": 1}, "slide_number"),
        ({"answer_ms": True}, "answer_ms"), ({"explanation_ms": -1}, "explanation_ms"),
        ({"answer": " "}, "answer"), ({"explanation": None}, "explanation")]:
        timings = _timing_fixture(pptx)
        target = timings["observations"][0] if field in timings["observations"][0] else timings
        target.update(change)
        _save(record, timings)
        result = _audit(deck, pptx, "--slides", "8-10", "--playback", record, status=1)
        assert field in str(result["errors"]) and "playback" not in result


def test_bound_preview_recovers_original_pages_and_rejects_stale_or_false_maps(tmp_path):
    deck, spec = project(tmp_path, n=7)
    for page, transition in zip(spec["slides"], ["fade", "push", "cover", "fade", "wipe", "push", "wipe"]):
        page["transition"] = transition
    write_spec(deck, spec)
    built = build(deck, "--slides", "1-3,5-7")
    pptx = Path(built["pptx_path"])
    report = _audit(deck, pptx)
    assert [row["slide_number"] for row in report["pages"]] == [1, 2, 3, 5, 6, 7]
    assert report["warnings"] == []  # skipped p4 breaks an otherwise alternating run
    assert report["build_id"] == built["build_id"]
    assert "--slides" in str(_audit(deck, pptx, "--slides", "1-6", status=1)["errors"])
    pptx.write_bytes(pptx.read_bytes() + b"changed")
    assert "package" in str(_audit(deck, pptx, status=1)["errors"]).lower()


def test_foreign_inputs_and_ambiguous_page_metadata_are_rejected(tmp_path):
    deck, pptx, outline = _native(tmp_path, 8, ["none", "fade", "none"])
    assert "--slides" in str(_audit(deck, pptx, status=1)["errors"])
    valid = _audit(deck, pptx, "--slides", "8-10")
    assert valid["transition_count"] == 1
    outside = tmp_path / "foreign.pptx"
    outside.write_bytes(pptx.read_bytes())
    assert "outside" in str(_audit(deck, outside, "--slides", "8-10", status=1)["errors"]).lower()
    timings = tmp_path / "foreign.json"
    _save(timings, _timing_fixture(pptx))
    assert "outside" in str(_audit(
        deck, pptx, "--slides", "8-10", "--playback", timings, status=1)["errors"]).lower()
    for bad, field in [({"section": " "}, "section"), ({"page_type": "typo"}, "page_type"),
                       ({"slide_number": 8}, "slide_number")]:
        original = outline["slides"][8]
        outline["slides"][8] = {**original, **bad}
        _save(deck / "02_outline.json", outline)
        assert field in str(_audit(deck, pptx, "--slides", "8-10", status=1)["errors"])
        outline["slides"][8] = original
    outline["schema_version"] = "1.2"
    _save(deck / "02_outline.json", outline)
    assert "1.2" in str(_audit(deck, pptx, "--slides", "8-10", status=1)["errors"])
    for name in ("02_outline.json", "03_spec.json"):
        path = deck / name
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["schema_version"]
        _save(path, data)
    errors = str(_audit(deck, pptx, "--slides", "8-10", status=1)["errors"])
    assert "02_outline.json" in errors and "03_spec.json" in errors


def test_validate_spec_advises_on_planned_groups_and_same_chapter_windows(tmp_path):
    deck, spec = project(tmp_path, n=7)
    spec["motion"] = {"default_transition": "wipe", "animation_trigger": "after-previous"}
    for slide, family in zip(spec["slides"][3:], ["fade", "uncover", "reveal", "fade"]):
        slide["transition"] = family
    groups = {f"card-{i}": {"effect": "entrance_fly"} for i in range(1, 7)}
    groups["card-5"]["trigger"] = "with-previous"
    groups["card-6"]["trigger"] = "on-click"
    groups["card-7"] = {"effect": "none"}
    spec["slides"][4]["group_animations"] = groups
    write_spec(deck, spec)

    def run():
        result = subprocess.run([sys.executable, "-X", "utf8", "scripts/validate.py", "spec",
                                 deck / "03_spec.json", "--outline", deck / "02_outline.json",
                                 "--allow-unapproved", "--json"], cwd=ROOT, capture_output=True,
                                encoding="utf-8")
        assert result.returncode == 0, result.stdout + result.stderr
        report = json.loads(result.stdout)
        assert report["ok"] and report["errors"] == []
        return [w for w in report["warnings"] if w.get("evidence") == "plan"]

    warnings = run()
    assert [(w["code"], w["pages"]) for w in warnings] == [
        ("EXCESSIVE_AUTO_ENTRANCE_WARNING", [5]),
        ("FREQUENT_TRANSITION_WARNING", [3, 4, 5, 6, 7])]
    assert warnings[0]["groups"] == 5 and warnings[1]["changes"] == 4
    path = deck / "02_outline.json"
    outline = json.loads(path.read_text(encoding="utf-8"))
    for page in outline["slides"][5:]:
        page["section"] = "B"
    _save(path, outline)
    groups["card-5"]["trigger"] = "on-click"
    write_spec(deck, spec)
    assert run() == []


def test_build_reports_actual_motion_from_staged_package_before_publication(tmp_path):
    deck, spec = project(tmp_path, n=7)
    seq = ["wipe", "fade", "uncover", "reveal", "fade"]
    for slide, family in zip(spec["slides"][2:], seq):
        slide["transition"] = family
    write_spec(deck, spec)
    result = build(deck, "--slides", "3-7")
    evidence = result["motion_audit"]
    assert evidence["transition_count"] == result["transitions_applied"] == 5
    assert [(r["planned_transition"], r["transition"]) for r in evidence["pages"]] == [
        (name, name) for name in seq]
    assert evidence["warnings"] == [
        {"code": "FREQUENT_TRANSITION_WARNING", "pages": [3, 4, 5, 6, 7], "changes": 4}]
    saved = _audit(deck, Path(result["pptx_path"]))
    assert evidence["pages"] == saved["pages"] and evidence["warnings"] == saved["warnings"]
    static = build(deck, "--slides", "3-7", "--no-motion")
    assert static["transitions_applied"] == 0 and not static.get("motion_audit", {}).get("warnings")
