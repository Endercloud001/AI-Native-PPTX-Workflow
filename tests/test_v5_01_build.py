"""T01–T03. Production build CLI on an isolated project with synthetic replies."""
import json
from pathlib import Path

import pytest

from test_build_pptx import make_deck, write_spec, write_svg
from test_e2e_workflow import _run_cli
from test_v5_01_gate1 import cli


def project(folder, n=3, pilot=None):
    deck, spec = make_deck(folder, slide_count=n, pilot_slides=pilot or [1, 2],
                           pilot_approved_by_user=False)
    outline = dict(schema_version="1.1", project_slug=spec["project_slug"], topic="验收样本",
                   audience="测试团队", scenario="live_talk", language="zh-CN",
                   target_slide_count=n, narrative_arc="问题与判断", approved_by_user=False, slides=[])
    for i, page in enumerate(spec["slides"], 1):
        title, point = f"核验第 {i} 页的条件", f"保留第 {i} 项限制"
        page["action_title"] = title
        page.update(template_layout_ref="", layout_decision={
            "mode": "manual", "layout_id": page["layout_pattern"], "reason": "固定两行测试版式"})
        page["blocks"][0]["content"] = {"text": point}
        outline["slides"].append(dict(slide_number=i, section="A", page_type="content",
            action_title=title, key_points=[point], density="medium", source_refs=[],
            speaker_notes_hint="[NO_EXTERNAL_SOURCE] synthetic"))
        write_svg(deck, i, f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                  '<rect width="1280" height="720" fill="#fff"/>'
                  f'<text x="60" y="80" font-size="32" data-text-role="title">{title}</text>'
                  f'<text x="60" y="240" font-size="24" data-block-id="main-card">{point}</text></svg>')
    (deck / "02_outline.json").write_text(json.dumps(outline), encoding="utf8")
    write_spec(deck, spec)
    token = cli(deck, "show-1")["snapshot"]
    cli(deck, "approve-1", "--snapshot", token, "--reply", "同意")
    return deck, spec


def build(deck, *flags, ok=True):
    result = _run_cli("build_pptx.py", deck, *flags, "--json")
    assert (result.returncode == 0) == ok, (result.stdout, result.stderr)
    return json.loads(result.stdout)


def test_v5_01_production_build_roles_and_history(tmp_path):
    deck, spec = project(tmp_path)
    first = build(deck, "--pilot")
    assert first["purpose"] == "pilot" and first["slides_built"] == [1, 2]
    spec["pilot_slides"] = [1, 2, 3]
    write_spec(deck, spec)
    second = build(deck, "--pilot")
    preview = build(deck, "--slides", "3,1-2")
    assert second["purpose"] == "pilot" and preview["purpose"] == "preview"
    assert Path(preview["pptx_path"]).name == "preview.pptx"
    assert len({r["build_id"] for r in (first, second, preview)}) == 3
    root = deck / "06_output/review/builds"
    for r in (first, second, preview):
        entry = json.loads((root / (r["build_id"] + ".json")).read_text("utf8"))
        assert entry["status"] == "success" and entry["pages"] == r["slides_built"]
        assert entry["input_sha256"] and entry["pptx_sha256"]
    spec["pilot_approved_by_user"] = True
    write_spec(deck, spec)
    repeat = build(deck, "--pilot")
    def fingerprint(result):
        return json.loads((root / (result["build_id"] + ".json")).read_text("utf8"))["input_sha256"]
    assert fingerprint(second) == fingerprint(repeat)
    assert "Gate 2" in str(build(deck, ok=False)["errors"])
    (deck / "04_slides/slide_01.svg").write_text("<broken/>", encoding="utf8")
    build(deck, "--pilot", ok=False)
    failed = [json.loads(p.read_text("utf8")) for p in root.glob("*.json") if not p.name.startswith("latest-")]
    assert any(entry["status"] == "failed" and entry["input_sha256"] for entry in failed)


def test_v5_01_preview_never_writes_final_or_backup(tmp_path):
    deck, _ = project(tmp_path)
    out = deck / "06_output"
    originals = {out / "deck.pptx": b"main", out / "deck_svg_backup.pptx": b"backup"}
    for path, value in originals.items():
        path.write_bytes(value)
    for flags in [("--pilot",), ("--slides", "1-3")]:
        for name in ("DECK.PPTX", "deck_svg_BACKUP.pptx"):
            path = out / "../06_output" / name
            result = build(deck, *flags, "--output", path, ok=False)
            assert "reserved" in str(result["errors"])
            assert all(p.read_bytes() == v for p, v in originals.items())


@pytest.mark.parametrize("field", ["title", "block", "svg", "boolean", "negated", "defs", "hidden", "desc"])
def test_v5_01_build_rechecks_content(tmp_path, field):
    deck, spec = project(tmp_path)
    if field == "title":
        spec["slides"][2]["action_title"] = "换掉未入样的标题"
    if field == "block":
        spec["slides"][1]["blocks"][0]["content"]["text"] = "改了限制"
    if field == "svg":
        path = deck / "04_slides/slide_02.svg"
        path.write_text(path.read_text("utf8").replace("保留第", "删去第"), encoding="utf8")
    if field in ("hidden", "desc"):
        path = deck / "04_slides/slide_02.svg"
        point = spec["slides"][1]["blocks"][0]["content"]["text"]
        node = f'<tspan opacity="0">{point}</tspan>' if field == "hidden" else f'<desc>{point}</desc>'
        path.write_text(path.read_text("utf8").replace(point, node), encoding="utf8")
    if field in ("negated", "defs"):
        path = deck / "04_slides/slide_02.svg"
        point = spec["slides"][1]["blocks"][0]["content"]["text"]
        body = path.read_text("utf8").replace(point, "否认" + point if field == "negated" else "另一个主张")
        if field == "negated":
            spec["slides"][1]["blocks"][0]["content"]["text"] = "否认" + point
        else:
            body = body.replace("</svg>", f"<defs><text>{point}</text></defs></svg>")
        path.write_text(body, encoding="utf8")
    if field == "boolean":
        (deck / "06_output/review/gate1/current.json").unlink()
    write_spec(deck, spec)
    errors = build(deck, "--pilot", ok=False)["errors"]
    assert "Gate 1" in str(errors)
    assert not (deck / "06_output/pilot.pptx").exists()


def test_v5_01_fixture_override_never_registers_a_production_build(tmp_path):
    deck, _ = project(tmp_path)
    cli(deck, "show-1")
    build(deck, "--pilot", ok=False)
    result = build(deck, "--pilot", "--allow-unapproved")
    assert result["purpose"] == "fixture"
    assert not (deck / "06_output/review/builds" / (result["build_id"] + ".json")).exists()


def test_v5_03_unselected_layout_blocks_pilot(tmp_path):
    deck, spec = project(tmp_path)
    spec["slides"][0].pop("layout_decision", None)
    write_spec(deck, spec)
    assert "LAYOUT_DECISION" in str(build(deck, "--pilot", ok=False)["errors"])
