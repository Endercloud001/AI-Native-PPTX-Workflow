import json
from pathlib import Path

import jsonschema
import pytest

from scripts.validate import collect_spec_warnings
from v7_replay import replay


def test_archetype_budget_and_series(tmp_path):
    schema = json.loads(Path("contracts/v1.3/spec.schema.json").read_text("utf8"))
    spec = json.loads(Path("tests/fixtures/v7/spec.json").read_text("utf8"))
    for slide in spec["slides"]:
        slide.update(layout_archetype="interactive_scenario_grid", series_id="poll")
    jsonschema.validate(spec, schema)
    path = tmp_path / "03_spec.json"
    path.write_text(json.dumps(spec), "utf8")
    codes = {w["code"] for w in collect_spec_warnings(path)}
    assert "LAYOUT_CAP" in codes and "LAYOUT_ADJACENT" not in codes
    spec["slides"][0]["layout_archetype"] = "unknown"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(spec, schema)


def test_replay(tmp_path):
    with replay(tmp_path) as rounds:
        for label, root in rounds.items():
            rows = collect_spec_warnings(root / "03_spec.json", outline=root / "02_outline.json",
                                         templates_root=rounds.get("T2", root).parents[1] / "templates")
            if label == "CI":
                assert not any(r["code"] == "LAYOUT_SHARE" for r in rows)
                continue
            from scripts.contrast import audit_contrast
            from scripts.native_text import audit_native_text
            slides = json.loads((root / "03_spec.json").read_bytes())["slides"]
            pages = [(s["slide_number"], root / "04_slides" / s["output_svg"]) for s in slides]
            package = root / "06_output/deck.pptx"
            audit = audit_contrast(package, pages, audit_native_text(package, pages))
            assert not audit["errors"] and audit["manual_review"]
            assert all(r["classification"] == "sampling_uncertain" for r in audit["manual_review"])
            print(label, len(audit["checks"]), "resolved,", len(audit["manual_review"]), "pending")
            if label == "T2":
                share, = [r for r in rows if r["code"] == "LAYOUT_SHARE"]
                assert share["pages"] == [3, 7, 9, 12, 13] and share["total"] == 13
                assert [12, 13] in [r["pages"] for r in rows if r["code"] == "LAYOUT_ADJACENT"]
                caps = {r["archetype"]: r["pages"] for r in rows if r["code"] == "LAYOUT_CAP"}
                assert caps["interactive_scenario_grid"] == [14, 16]
                assert caps["three_column_badges"] == [5, 17]
                assert [r["unused"] for r in rows if r["code"] == "LAYOUT_UNUSED"] == [
                    ["03", "04", "06", "11"]]


def test_auto_calibrate_and_probe(tmp_path):
    from shutil import copyfile
    from scripts.comparison_evidence import probe_originals
    from scripts.template_onboard import main
    from scripts.template_layout import verify_calibration

    with replay(tmp_path) as rounds:
        library = tmp_path / "templates"
        name = "sample" if "CI" in rounds else "出苍白海"
        folder = library / name
        (folder / "layouts").mkdir(parents=True)
        if "CI" in rounds:
            (folder / "brand.json").write_text(json.dumps({
                "template_name": name, "canvas": {"width_px": 1280, "height_px": 720}}), "utf8")
            (folder / "layouts/layout_sample.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                '<text x="30" y="80" font-size="36">Title</text>'
                '<rect x="100" y="200" width="400" height="300"/>'
                '<rect x="620" y="200" width="400" height="300"/></svg>', "utf8")
            ids = ["sample"]
        else:
            source = rounds["T2"].parents[1] / "templates" / name
            copyfile(source / "brand.json", folder / "brand.json")
            ids = ["03", "04", "06", "11"]
            for key in ids:
                ref = f"layouts/layout_{key}.svg"
                copyfile(source / ref, folder / ref)
            assert probe_originals([folder / "layouts/layout_11.svg"]) == [[0]]
        for key in ids:
            out = tmp_path / f"{key}-cal.json"
            assert main(["auto-calibrate", key, "--template", name, "--templates-root", str(library),
                         "--output", str(out), "--json"]) == 0
            draft = verify_calibration(library, json.loads(out.read_text("utf8")))
            assert draft["source"]["layout_id"] == key
            assert len(draft["layout"]["slots"]) >= 2
            if key == "sample":
                assert draft["layout"]["slots"][1]["rect"] == [620, 200, 400, 300]


def test_entropy_threshold_and_declared_badge_pattern(tmp_path):
    path = tmp_path / "03_spec.json"
    kinds = ["bento_asymmetric", "curved_timeline", "branching_flow", "layered_architecture"]

    def warnings(slides):
        path.write_text(json.dumps({"schema_version": "1.3", "slides": slides}), "utf8")
        return [w for w in collect_spec_warnings(path) if w["code"].startswith("LAYOUT_")]

    four = [dict(layout_archetype=k) for k in kinds] * 3
    row, = warnings(four)
    assert row["code"] == "LAYOUT_ENTROPY" and row["entropy_bits"] == 2
    assert warnings([dict(layout_archetype=k) for k in kinds + ["hero_metric_spotlight"]] * 2) == []
    badges = warnings([dict(layout_pattern="three_column_badges")] * 2)
    assert any(w["code"] == "LAYOUT_CAP" for w in badges)


def test_unused_template_needs_each_reason(tmp_path):
    from scripts.validate import collect_outline_warnings

    folder = tmp_path / "01_sources/templates/t/layouts"
    folder.mkdir(parents=True)
    for key in ["a", "b", "c"]:
        (folder / f"layout_{key}.svg").touch()
    path = tmp_path / "02_outline.json"
    strategy = dict(template_duties=[dict(source=dict(template_id="t", layout_id="a"), target_slides=[1])])

    def missing():
        path.write_text(json.dumps(dict(schema_version="1.3", slides=[dict(page_type="content")],
                                        visual_strategy=strategy)), "utf8")
        return [r["missing"] for r in collect_outline_warnings(path) if r["code"] == "LAYOUT_UNUSED"]

    assert missing() == [["b", "c"]]
    strategy["discarded_layouts"] = [dict(template_id="t", layout_id="b", reason="no diagram")]
    assert missing() == [["c"]]
    strategy["discarded_layouts"].append(dict(template_id="t", layout_id="c", reason="no timeline"))
    assert missing() == []
