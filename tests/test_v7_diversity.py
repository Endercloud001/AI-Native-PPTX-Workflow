import json
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree as ET

from v7_replay import replay


def cli(script, *args):
    return subprocess.check_output([sys.executable, "-B", f"scripts/{script}.py", *args], encoding="utf-8")


def test_catalog_search_and_embed():
    for query, name in [("security hook shield", "shield"), ("外联", "plug"), ("终端", "terminal")]:
        hit, = json.loads(cli("icon_catalog", "search", query, "--limit", "1", "--json"))
        assert Path(hit["path"]).samefile(f"templates/icons/chunk-filled/{name}.svg")
        group = ET.fromstring(cli("icon_catalog", "embed", hit["path"], "--size", "40", "--color", "#ABCDEF"))
        assert group.get("data-icon") == f"chunk-filled/{name}"
        assert group.get("transform") == "scale(2.5)"
        assert len(group) and all(node.get("fill") == "#ABCDEF" for node in group)
    index = json.loads(Path("templates/icons/index.json").read_text(encoding="utf-8"))
    assert len(index) == 641
    assert {Path(i["path"]) for i in index} == set(Path("templates/icons/chunk-filled").glob("*.svg"))
    assert all(i["category"] and i["en"].isascii() and not i["zh"].isascii() for i in index)


def slide(path, body):
    path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">{body}</svg>', encoding="utf-8")


def warnings(path):
    return json.loads(cli("validate", "svg", path, "--json")).get("warnings", [])


def test_same_page_icon_warning_ignores_brand(tmp_path):
    icon = cli("icon_catalog", "embed", "templates/icons/chunk-filled/plug.svg")
    slide(tmp_path / "a.svg", icon + f'<g data-brand-mark="true">{icon}</g>')
    slide(tmp_path / "b.svg", icon + f'<g transform="translate(200 0)">{icon}</g>')
    hits = [w for w in warnings(tmp_path) if w["code"] == "DUPLICATE_ICON_IN_SLIDE_WARNING"]
    assert [Path(w["file"]).name for w in hits] == ["b.svg"]
    assert "chunk-filled/plug" in hits[0]["message"]


def test_replay_shells_and_stars(tmp_path):
    with replay(tmp_path) as rounds:
        for label, root in rounds.items():
            # Font errors block the historical decks. Diversity diagnostics must survive that exit.
            result = subprocess.run([sys.executable, "-B", "scripts/validate.py", "svg",
                                     root / "04_slides", "--json"], capture_output=True, encoding="utf8")
            assert result.returncode == (0 if label == "CI" else 1), result.stderr
            report = json.loads(result.stdout)
            assert {e["code"] for e in report["errors"]} <= {
                "DISPLAY_FONT_IN_BODY_ERROR", "FAUX_BOLD_ON_LIGHT_FONT_ERROR"}
            hits = report["warnings"]
            shells = {tuple(Path(f).stem for f in w["files"]) for w in hits
                      if w["code"] == "IDENTICAL_SLIDE_SHELL_WARNING"}
            if label == "CI":
                assert not shells
                continue
            assert {("slide_05", "slide_17"), ("slide_14", "slide_16")} <= shells
            stars, = [w for w in hits if w.get("motif") == "four-point-star"]
            assert stars["count"] == 14
            assert {Path(k).stem: v for k, v in stars["occurrences"].items()} == {
                "slide_05": 3, "slide_14": 4, "slide_16": 4, "slide_17": 3}

            chains = [w for w in hits if w.get("motif") == "circle-arrow-chain"]
            if label == "T1":
                chain, = chains
                assert {Path(k).stem: v for k, v in chain["occurrences"].items()} == {
                    "slide_03": 1, "slide_11": 3, "slide_12": 2, "slide_13": 2}
            else:
                assert not chains


def test_normalized_reuse_and_brand_exclusion(tmp_path):
    for i, name in enumerate(["north", "south", "east"], 1):
        wave = f'<path d="M{i} 100 c{3*i} {8*i} {10*i} {-2*i} {18*i} 0"/>'
        slide(tmp_path / f"{name}.svg", wave)
    hit, = warnings(tmp_path)
    assert hit["code"] == "REUSED_VECTOR_COMBINATION_ERROR" and hit["count"] == 3
    for f in tmp_path.glob("*.svg"):
        slide(f, f'<g data-brand-mark="true">{wave * 6}</g>')
    assert warnings(tmp_path) == []


def test_group_topology_and_shell_threshold(tmp_path):
    for i in range(1, 4):
        body = (f'<circle cx="{i}" cy="10" r="{i}"/>'
                f'<rect x="{5*i}" y="10" width="{2*i}" height="{3*i}"/>')
        slide(tmp_path / f"diagram{i}.svg", f'<g transform="translate(40 20)">{body}</g>')
    hit, = warnings(tmp_path)
    assert hit["motif"] == "group" and hit["count"] == 3
    for i in range(1, 4):
        body = "".join(f'<rect x="{20*x}" y="10" width="8" height="12"/>' for x in range(7))
        if i == 2:
            body += '<circle cx="10" cy="50" r="5"/>'
        slide(tmp_path / f"diagram{i}.svg", f'<g transform="translate({400 if i == 3 else 0} 0)">{body}</g>')
    shells = [w for w in warnings(tmp_path) if w["code"] == "IDENTICAL_SLIDE_SHELL_WARNING"]
    assert [w["similarity"] for w in shells] == [0.875]



def test_gate_one_long_talk_media_advice(tmp_path):
    from scripts.validate import collect_outline_warnings
    from jsonschema import Draft202012Validator

    outline = tmp_path / "02_outline.json"
    schema = json.loads(Path("contracts/v1.3/outline.schema.json").read_text(encoding="utf-8"))
    for count in (5, 6):
        strategy = {"icon_count": count}
        outline.write_text(json.dumps({"target_slide_count": 10, "scenario": "live_talk",
                                       "visual_strategy": strategy}), encoding="utf-8")
        advice, = collect_outline_warnings(outline)
        assert advice["code"] == "ZERO_MEDIA_WARNING"
        assert ("icon_catalog.py search" in advice["message"]) == (count < 6)
        Draft202012Validator(schema["properties"]["visual_strategy"]).validate(strategy)



def test_unrelated_names_and_six_occurrence_threshold(tmp_path):
    path = tmp_path / "unlabelled.svg"
    triangle = '<path d="M0 0 L5 5 L10 0 Z"/>'
    for n in (5, 6):
        slide(path, "".join(f'<g transform="translate({i*20} 0)">{triangle}</g>' for i in range(n)))
        assert [w["count"] for w in warnings(path) if w.get("motif") == "path"] == ([] if n == 5 else [6])
