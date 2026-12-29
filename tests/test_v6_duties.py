"""#67. Observe the candidate's Gate 1 and validate CLI with isolated original pages."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from scripts import approvals as a, validate
from test_v6_events import project, spec, outline, upstream
from test_v6_template_preselect import library, layout
from test_validate import write


def test_changes_preserve_moves_and_stable_duty_ids():
    from scripts.template_duties import diff

    before = {"slides": [{"slide_number": 2, "action_title": "旧标题", "key_points": ["要改写", "要删除", "要移到备注"]}],
              "visual_strategy": {"template_duties": [{"duty_id": "nav", "target_slides": [2, 3]}]}}
    after = {"slides": [{"slide_number": 2, "action_title": "新标题", "key_points": ["已经改写"],
                        "speaker_notes_hint": "补充说明，要移到备注。", "prediction_answers": ["新答案"]}],
             "visual_strategy": {"template_duties": [{"duty_id": "nav", "target_slides": [2]}]}}
    changes = diff(before, after)
    assert changes["moved_to_notes"][0]["before"] == "要移到备注"
    assert any(row["after"] == "新答案" for row in changes["added"])
    assert any(row["before"] == "要删除" for row in changes["deleted"])
    assert any(row["before"] == "要改写" and row["after"] == "已经改写" for row in changes["rewritten"])
    assert changes["duties"][0]["duty_id"] == "nav"
    assert changes["duties"][0]["before"]["target_slides"] == [2, 3]
    assert not any(diff(after, after).values())


def setup_duties(deck, outline, spec, mode="template_fusion"):
    duty = prepare_duties(deck, outline, spec, mode)
    write(deck / "02_outline.json", outline)
    write(deck / "03_spec.json", spec)
    return duty


def prepare_duties(deck, outline, spec, mode):
    from scripts.template_preselect import calibrate

    sources = deck / "01_sources"
    sources.mkdir(exist_ok=True)
    library(sources, "试点")
    root = sources / "templates"
    shutil.copytree(sources / "库", root)
    report = calibrate(root, "试点", layout())
    write(sources / "toc.json", report)
    duty = dict(duty_id="toc", role="structure", reuse="original", required=True, source=report["source"],
                target_slides=[2], required_features=["四区顺序", "十字交点"], calibration="01_sources/toc.json")
    if mode == "visual_reference":
        duty.update(role="style", reuse="reference", required_features=["借鉴色彩"])
    outline.update(schema_version="1.3", visual_strategy={"template_mode": mode, "template_duties": [duty]})
    page = outline["slides"][1]
    page.update(key_points=["首周 已完成 50%，仍须人工授权"], must_show=["仍须人工授权"],
                speaker_notes_hint="停顿五秒再揭示结果", prediction_answers=["结果仍然有效"])
    spec.update(schema_version="1.3")
    page = spec["slides"][1]
    page["duty_refs"] = ["toc"]
    page["blocks"][0]["content"]["answer"] = "结果仍然有效"
    if mode != "visual_reference":
        page["template_layout_ref"] = report["source"]["template_layout_ref"]
        page["layout_decision"]["layout_id"] = "15"
    return duty


def display(deck, upstream, name, capsys):
    assert a.main(["show-1", str(deck)]) == 0
    shown = json.loads(capsys.readouterr().out)
    upstream(deck, "decision", name, shown["binding"], "同意")
    assert a.main(["approve-1", str(deck), "--snapshot", shown["snapshot"], "--event", name]) == 0
    capsys.readouterr()
    return shown


@pytest.mark.parametrize("mode", ["strict_template", "template_fusion", "visual_reference"])
def test_modes_reach_gate_and_reference_only_the_approved_ids(project, upstream, capsys, mode):
    deck, op, sp, data = project
    duty = setup_duties(deck, data, a.read(sp), mode)
    assert not validate.validate_outline(op)
    shown = display(deck, upstream, "decisionA", capsys)
    assert shown["changes"]["duties"][0]["after"] == duty
    assert shown["outline"]["slides"][1]["prediction_answers"] == ["结果仍然有效"]
    assert not validate.validate_spec(sp, outline=op)
    plan = a.read(sp)
    plan["slides"][1]["duty_refs"] = ["unknown"]
    write(sp, plan)
    assert any(e.code == "TEMPLATE_DUTY" for e in validate.validate_spec(sp, outline=op))


@pytest.mark.parametrize("fault", ["strict_adaptation", "strict_missing", "native_master", "style_as_structure",
                                   "missing_calibration", "duplicate", "duplicate_role", "absent_slide",
                                   "wrong_source", "missing_feature", "dropped_reason", "prediction_leak",
                                   "lost_fact", "outside", "source_swap"])
def test_unsatisfied_promises_never_presented(project, fault, capsys):
    deck, op, sp, data = project
    duty = setup_duties(deck, data, a.read(sp), "strict_template")
    strategy = data["visual_strategy"]
    if fault == "strict_adaptation":
        duty.update(reuse="adapted", reason="原件带旧字")
    elif fault == "strict_missing":
        strategy["template_duties"] = []
    elif fault == "native_master":
        strategy["require_native_master"] = True
    elif fault == "style_as_structure":
        strategy["template_mode"] = "visual_reference"
    elif fault == "missing_calibration":
        duty.pop("calibration")
    elif fault == "duplicate":
        strategy["template_duties"].append(duty)
    elif fault == "duplicate_role":
        strategy["template_duties"].append(dict(duty, duty_id="other"))
    elif fault == "absent_slide":
        duty["target_slides"] = [9]
    elif fault == "wrong_source":
        duty["source"]["revision_sha256"] = "a" * 64
    elif fault == "missing_feature":
        duty["required_features"] = []
    elif fault == "dropped_reason":
        strategy.update(template_mode="template_fusion", discarded_templates=[{"template_id": "丙", "reason": " "}])
    elif fault == "prediction_leak":
        data["slides"][1]["key_points"].append("提前公布结果仍然有效")
    elif fault == "lost_fact":
        data["slides"][1]["must_show"] = ["移入备注的条件"]
    elif fault == "outside":
        duty["calibration"] = "../toc.json"
    elif fault == "source_swap":
        source = deck / "01_sources/templates/试点/layouts/layout_15.svg"
        source.write_bytes(source.read_bytes() + b"\n")
    write(op, data)
    assert a.main(["show-1", str(deck)]) == 1
    errors = json.loads(capsys.readouterr().out)["errors"]
    assert errors and not (deck / "06_output/review/gate1/current.json").exists()


def test_discarded_suggestion_and_changes_are_bound_to_two_snapshots(project, upstream, capsys):
    deck, op, sp, data = project
    setup_duties(deck, data, a.read(sp))
    data["visual_strategy"]["discarded_templates"] = [{"template_id": "丙", "reason": "面板已烙字"}]
    data["slides"][1]["key_points"] += ["改写前", "删去本项", "放到讲稿"]
    write(op, data)
    first = display(deck, upstream, "eventA", capsys)
    data = a.read(op)
    data["slides"][1].update(key_points=[data["slides"][1]["key_points"][0], "改写后"],
                              speaker_notes_hint="放到讲稿", prediction_answers=["原答案改写", "补充答案"])
    data["visual_strategy"]["template_duties"][0]["required_features"].append("左上起读")
    write(op, data)
    assert any(e.code == "GATE1" for e in validate.validate_spec(sp))
    second = display(deck, upstream, "eventB", capsys)
    assert all(second["changes"].values())
    root = deck / "06_output/review/gate1"
    for shown in (first, second):
        record = a.read(root / shown["snapshot"] / "shown.json")
        assert a.digest(record) == shown["binding"]["sha256"]
        assert record["changes"] == shown["changes"]
    assert first["snapshot"] != second["snapshot"]


@pytest.mark.parametrize("fault", ["misplaced", "missing", "bad_ref", "wrong_title", "lost_visible",
                                   "notes_only", "lost_answer", "duplicate_registry"])
def test_spec_cannot_redeclare_duties_or_hide_content(project, upstream, capsys, fault):
    deck, op, sp, data = project
    duty = setup_duties(deck, data, a.read(sp))
    display(deck, upstream, "approved", capsys)
    plan = a.read(sp)
    page = plan["slides"][1]
    if fault == "misplaced":
        plan["slides"][0]["duty_refs"] = ["toc"]
    elif fault == "missing":
        del page["duty_refs"]
    elif fault == "bad_ref":
        page["template_layout_ref"] = "layouts/layout_99.svg"
    elif fault == "wrong_title":
        page["action_title"] = "改掉了批准标题"
    elif fault == "lost_visible":
        page["blocks"][0]["content"].pop("points")
    elif fault == "notes_only":
        page["blocks"][0]["content"].pop("points")
        page["speaker_notes"] = "首周 已完成 50%，仍须人工授权"
    elif fault == "lost_answer":
        page["blocks"][0]["content"].pop("answer")
    elif fault == "duplicate_registry":
        page["template_duties"] = [duty]
    write(sp, plan)
    assert validate.validate_spec(sp, outline=op)


def test_no_template_and_no_sources_folder_still_valid(tmp_path, outline, spec):
    op = write(tmp_path / "02_outline.json", dict(outline, schema_version="1.3"))
    sp = write(tmp_path / "03_spec.json", dict(spec, schema_version="1.3"))
    assert not validate.validate_outline(op)
    assert not validate.validate_spec(sp, outline=op, allow_unapproved=True)
    assert not (tmp_path / "01_sources").exists()


def test_public_outline_cli_reopens_an_uncalibrated_adaptation(project):
    deck, op, sp, data = project
    duty = setup_duties(deck, data, a.read(sp))
    duty.update(reuse="adapted", reason="图片带字，改用几何分隔")
    duty.pop("calibration")
    write(op, data)
    command = [sys.executable, "-X", "utf8", Path(validate.__file__), "outline", op, "--json"]
    proc = subprocess.run(command, cwd=deck, capture_output=True, encoding="utf-8")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["ok"]
    image = deck / "01_sources/templates/试点/assets/logo.png"
    image.write_bytes(image.read_bytes() + b"changed")
    proc = subprocess.run(command, cwd=deck, capture_output=True, encoding="utf-8")
    assert proc.returncode == 1
    assert json.loads(proc.stdout)["errors"][0]["code"] == "TEMPLATE_DUTY"


@pytest.mark.parametrize("swap", ["calibration", "original"])
def test_swapping_evidence_after_display_stops_approval(project, upstream, capsys, swap):
    deck, op, sp, data = project
    setup_duties(deck, data, a.read(sp), "strict_template")
    assert not a.main(["show-1", str(deck)])
    shown = json.loads(capsys.readouterr().out)
    upstream(deck, "decision", "eventSwap", shown["binding"], "同意")
    if swap == "calibration":
        path = deck / "01_sources/toc.json"
        geometry = a.read(path)
        geometry["layout"]["slots"][0]["baseline"] -= 1
        write(path, geometry)
    else:
        path = deck / "01_sources/templates/试点/layouts/layout_15.svg"
        path.write_bytes(path.read_bytes() + b" ")
    assert a.main(["approve-1", str(deck), "--snapshot", shown["snapshot"], "--event", "eventSwap"]) == 1
    assert not a.read(op)["approved_by_user"]


def test_risk_ranking_matches_exhaustive_and_preserves_manual_ties():
    from itertools import combinations
    import random
    from scripts.template_duties import select_pilot
    rng = random.Random(69)
    for n in range(3, 11):
        for _ in range(30):
            pages = list(range(1,n+1))
            risk = {i:rng.randrange(4) for i in pages}
            duties = [set(rng.sample(pages, rng.randint(1,n))) for _ in range(rng.randrange(7))]
            outline = {"slides":[dict(slide_number=i, density="high" if risk[i] else "low",
                                     page_type="content", required_claims=[{}]*risk[i]) for i in pages],
                       "visual_strategy":{"pilot_policy":"representative","template_duties":[
                           dict(duty_id=str(j), target_slides=list(t), required=True) for j,t in enumerate(duties)]}}
            def score(g):
                return (sum(bool(t.intersection(g)) for t in duties), sum(risk[i]>0 for i in g),
                        sum(risk[i] for i in g), -len(g))
            expected = max((g for k in range(2,min(n,4)) for g in combinations(pages,k)),key=score)
            assert select_pilot(outline)["pilot_slides"] == list(expected)
    outline = {"slides":[dict(slide_number=i) for i in range(1,10001)]}
    assert select_pilot(outline)["pilot_slides"] == [1,2]
    outline["slides"][-1].update(page_type="content",density="high")
    assert select_pilot(outline)["pilot_slides"] == [1,10000]
    assert select_pilot(outline,[1,2])["pilot_slides"] == [1,2]



def test_show_rejects_failed_probe_or_changed_input_before_display(project, capsys, monkeypatch):
    from scripts import comparison_evidence as ce
    deck, op, sp, data = project
    setup_duties(deck, data, a.read(sp), "strict_template")
    root = deck / "06_output/review/gate1"
    initial = {f: (root/f).read_bytes() if (root/f).exists() else None for f in ["current.json", "display.json"]}

    def fail(paths):
        assert len(paths) == 1
        raise ValueError("REFERENCE_CONVERSION fixture")

    def modify(paths):
        assert len(paths) == 1
        paths[0].write_bytes(paths[0].read_bytes() + b" ")

    for probe, message in [(fail, "REFERENCE_CONVERSION"), (modify, "STALE_CALIBRATION")]:
        monkeypatch.setattr(ce, "probe_originals", probe)
        assert a.main(["show-1", str(deck)]) == 1
        assert message in capsys.readouterr().out
        for f, previous in initial.items():
            assert ((root/f).read_bytes() if (root/f).exists() else None) == previous

def test_gate_displays_unused_layouts_and_tracks_reasons(project, capsys):
    deck, op, sp, data = project
    setup_duties(deck, data, a.read(sp))
    layouts = deck / "01_sources/templates/试点/layouts"
    for name in ("alpha", "beta"):
        (layouts / f"layout_{name}.svg").touch()
    assert a.main(["show-1", str(deck)]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["layout_warnings"][0]["missing"] == ["99", "alpha", "beta"]
    reasons = [dict(template_id="试点", layout_id=k, reason="No applicable content")
               for k in ("99", "alpha", "beta")]
    data["visual_strategy"]["discarded_layouts"] = reasons
    write(op, data)
    assert a.main(["show-1", str(deck)]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert not shown.get("layout_warnings")
    assert shown["changes"]["duties"] == [dict(field="discarded_layouts", before=None, after=reasons)]
