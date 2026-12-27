"""T11–T13/T23. Selection precedes SVG authoring even for manual layouts."""
import json
from pathlib import Path

import pytest

from test_build_pptx import make_spec, write_spec, write_svg
from test_e2e_workflow import _run_cli
from test_v5_01_gate1 import cli as approval
from test_validate import write


STEPS = {
    "upper": [("context", "背景事实"), ("divide", "拆分任务"), ("authorize", "人工授权"),
              ("invoke", "外部调用"), ("verify", "核对结果")],
    "lower": [("context", "背景事实"), ("divide", "拆分任务"), ("draft", "撰写文本"), ("verify", "核对结果")],
}
EXAMPLE = ["收到一张新工单", "只读标题和状态", "草稿不得外发", "首次调用外部工具",
           "仍须人工授权", "缺授权时停止调用", "验收以调用日志为准"]


def project(deck, dual=False):
    sources = deck / "01_sources"
    sources.mkdir(parents=True)
    write(sources / "manifest.json", {"sources": [{"id": "S01", "filename": "S01_demo.md"}]})
    write(sources / "S01_demo.md", "调用外部工具仍须人工授权")
    write(sources / "KEY_FACTS_ANCHOR.md", "K01 | 仍须人工授权 | [S01]")
    design = make_spec(3, pilot_slides=[2], pilot_approved_by_user=False)
    outline = dict(schema_version="1.1", project_slug=design["project_slug"], topic="流程验收",
                   audience="项目组", scenario="live_talk", language="zh-CN", target_slide_count=3,
                   narrative_arc="比较两种交付任务", approved_by_user=False, slides=[])
    claim = dict(claim_id="K01", source_id="S01", locator="调用外部工具仍须人工授权",
                 statement="仍须人工授权", numbers=[], limitations=["仍须人工授权"], time_range="", unit="")
    for page in design["slides"]:
        n = page["slide_number"]
        if n == 2:
            page["action_title"] = "拆成可验收的任务"
            page["blocks"][0].update(content={"text": "仍须人工授权"}, evidence=[claim])
            if dual:
                page["layout_pattern"] = "dual_flow"
                page["blocks"] = [
                    {"block_id": f"{flow}-{key}", "kind": "text_card",
                     "content": {"flow": flow, "step_id": key, "text": text, "keep_together": [text]}}
                    for flow, steps in STEPS.items() for key, text in steps]
                page["blocks"].append({"block_id": "case", "kind": "text_card",
                                       "content": {"role": "acceptance_example", "lines": EXAMPLE},
                                       "evidence": [claim]})
        else:
            page["template_layout_ref"] = ""
            page["layout_decision"] = dict(mode="manual", layout_id=page["layout_pattern"], reason="按封面留白排版")
        outline["slides"].append(dict(
            slide_number=n, section="演示", action_title=page["action_title"], density="low",
            page_type=("cover", "content", "ending")[n-1], source_refs=["S01"] if n == 2 else [],
            key_points=["仍须人工授权" if n == 2 else page["action_title"]],
            required_claims=[claim] if n == 2 else []))
        if n != 2:
            page["blocks"][0]["content"] = {"text": page["action_title"]}
    write(deck / "02_outline.json", outline)
    write_spec(deck, design)
    token = approval(deck, "show-1")["snapshot"]
    approval(deck, "approve-1", "--snapshot", token, "--reply", "同意")
    return design


def decide(deck, *args, ok=True):
    run = _run_cli("layout_decision.py", deck, "--slide", "2", *args, "--json")
    assert run.returncode == (0 if ok else 1), (run.stdout, run.stderr)
    return json.loads(run.stdout)


def test_handoff_waits_for_selection_and_manual_fallback_keeps_gate_one(tmp_path):
    project(tmp_path)
    assert "LAYOUT_DECISION" in decide(tmp_path, "--handoff", ok=False)["error"]
    result = decide(tmp_path, "--manual", "wide", "--reason", "自动试排误判，改用宽列")
    assert result["status"] == "selected"
    packet = decide(tmp_path, "--handoff")
    assert packet["layout_decision"]["layout_id"] == "wide" and packet["template_layout_ref"] == ""
    assert packet["required_claims"][0]["limitations"] == ["仍须人工授权"]
    assert "candidates" not in packet and "rejected" not in packet
    write(tmp_path / "01_sources/S01_demo.md", "口径已经改变")
    assert "Gate 1" in decide(tmp_path, "--handoff", ok=False)["error"]


def test_only_current_fitting_candidate_can_be_handed_off(tmp_path):
    design = project(tmp_path)
    page = design["slides"][1]
    rows = [
        {"layout_id": "wide", "template_layout_ref": "layouts/wide.svg",
         "assignments": {"A": "main-card"}, "reason": "一行放下"},
        {"layout_id": "table", "assignments": {"B": "main-card"}, "reason": "使用表头"},
    ]
    report = write(tmp_path / "fit.json", {
        "status": "candidates", "candidates": rows,
        "rejected": [{"layout_id": "narrow", "overflow_lines": 1, "conflict_blocks": ["main-card"]}]})
    original = (tmp_path / "03_spec.json").read_bytes()
    failure = decide(tmp_path, "--select", "narrow", "--report", report, "--reason", "试排", ok=False)
    assert "REFLOW" in failure["error"] and "main-card" in failure["error"]
    assert (tmp_path / "03_spec.json").read_bytes() == original
    decide(tmp_path, "--select", "wide", "--report", report, "--reason", "保留完整限定")
    packet = decide(tmp_path, "--handoff")
    assert packet["layout_decision"]["assignments"] == {"A": "main-card"}
    assert packet["template_layout_ref"] == "layouts/wide.svg"
    assert packet["blocks"] == page["blocks"]
    assert "narrow" not in json.dumps(packet) and "table" not in json.dumps(packet)
    saved = json.loads((tmp_path / "03_spec.json").read_bytes())
    saved["theme"]["fonts"]["body"] = "UnknownTypeface"
    write_spec(tmp_path, saved)
    assert "STALE" in decide(tmp_path, "--handoff", ok=False)["error"]
    saved["theme"] = design["theme"]
    saved["slides"][1]["blocks"][0]["content"]["detail"] = "补入十行新说明"
    write_spec(tmp_path, saved)
    assert "STALE" in decide(tmp_path, "--handoff", ok=False)["error"]


def dual_svg():
    positions = dict(context=200, divide=318, authorize=436, invoke=554, draft=672, verify=790)
    art = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" font-family="Microsoft YaHei">',
        '<rect width="1280" height="720" fill="#FAF9F4"/>',
        '<text x="60" y="51" font-size="18" fill="#00665E">验收设计　 /　 双流程对照</text>',
        '<text x="60" y="118" font-size="49" font-weight="700" data-text-role="title" fill="#142C3A">拆成可验收的任务</text>',
        '<path d="M60 151H1220" stroke="#1A3947" stroke-width="2"/>',
        '<rect x="878" y="191" width="342" height="414" fill="#152F40"/>',
        '<text x="906" y="240" font-size="25" font-weight="700" fill="#FFFFFF">验收实例　 /　 工单摘要</text>',
        '<path d="M906 264H1192" stroke="#607881" stroke-width="1"/>',
    ]
    for key in ("context", "divide", "verify"):
        art.append(f'<rect x="{positions[key]-51}" y="204" width="102" height="328" fill="#E1EEEA"/>')
    for flow, y, label, color in [("upper", 280, "工具流", "#00665E"), ("lower", 435, "撰稿流", "#9B3D1B")]:
        art.append(f'<text x="60" y="{y+7}" font-size="21" fill="{color}" font-weight="700">{label}</text>')
        art.append(f'<path d="M200 {y}H790" stroke="{color}" stroke-width="2"/>')
        for key, text in STEPS[flow]:
            x = positions[key]
            art.append(f'<circle cx="{x}" cy="{y}" r="9" fill="{color}"/>')
            art.append(f'<text x="{x}" y="{y+47}" text-anchor="middle" font-size="20" '
                       f'fill="#142C3A" data-block-id="{flow}-{key}">{text}</text>')
    for i, line in enumerate(EXAMPLE):
        y = 305 + i * 43
        color = "#FFD490" if i == 4 else "#FFFFFF"
        art.append(f'<text x="906" y="{y}" font-size="16" fill="#B9D9D7">0{i+1}</text>')
        art.append(f'<text x="950" y="{y}" font-size="21" fill="{color}" data-block-id="case">{line}</text>')
    art.extend(['<rect x="60" y="584" width="16" height="16" fill="#78AAA2"/>',
                '<text x="89" y="599" font-size="17" fill="#35515B">浅色列标出两条流程共有的步骤</text>',
                '<path d="M60 640H1220" stroke="#A2B5B4" stroke-width="1"/>',
                '<text x="60" y="681" font-size="16" fill="#38545D" data-text-role="source">授权条件见工单处理要求 [S01]</text>',
                '<text x="1180" y="681" font-size="16" fill="#38545D" data-text-role="page_number">02</text></svg>'])
    return "".join(art)


def test_dual_flow_distinguishes_common_steps_and_protected_phrases(tmp_path):
    from scripts.layout_decision import check_layout_svg

    project(tmp_path, dual=True)
    decide(tmp_path, "--manual", "dual_flow", "--reason", "两行共用三个节点，独有动作各自单列")
    page = json.loads((tmp_path / "03_spec.json").read_bytes())["slides"][1]
    markup = dual_svg()
    svg = write_svg(tmp_path, 2, markup)
    assert not check_layout_svg(page, svg)
    for fault, block in [
        (markup.replace('x="672" y="482"', 'x="554" y="482"'), "lower-draft"),
        (markup.replace('x="554" y="327"', 'x="436" y="327"'), "upper-invoke"),
        (markup.replace('x="318" y="482"', 'x="360" y="482"'), "lower-divide"),
        (markup.replace(">背景事实</text>", ">背景事<tspan x=\"200\" dy=\"25\">实</tspan></text>", 1), "upper-context"),
        (markup.replace('x="950"', 'x="220"'), "case"),
    ]:
        errors = check_layout_svg(page, write_svg(tmp_path, 2, fault))
        assert any("slide 2" in e and block in e for e in errors), block


@pytest.mark.parametrize("wrong", ["legacy", "title"])
def test_manual_mode_never_rewrites_old_or_unapproved_design_inputs(tmp_path, wrong):
    design = project(tmp_path)
    if wrong == "legacy":
        design["schema_version"] = "1.0"
    else:
        design["slides"][1]["action_title"] = "换掉已批准的行动式标题"
    write_spec(tmp_path, design)
    before = (tmp_path / "03_spec.json").read_bytes()
    decide(tmp_path, "--manual", "wide", "--reason", "人工核对", ok=False)
    assert before == (tmp_path / "03_spec.json").read_bytes()


def test_split_requires_failed_reflow_and_retires_the_prior_approval_without_changing_text(tmp_path):
    design = project(tmp_path)
    report = write(tmp_path / "fit.json", {
        "status": "reflow", "candidates": [], "rejected": [
            {"layout_id": "narrow", "overflow_lines": 1, "conflict_blocks": ["main-card"]}]})
    args = ("--split", "--report", report, "--reason", "保留授权条件需拆页")
    assert "REFLOW" in decide(tmp_path, *args, ok=False)["error"]
    outline = tmp_path / "02_outline.json"
    approved = json.loads(outline.read_bytes())
    assert approved["approved_by_user"]
    response = decide(tmp_path, *args, "--reflow-note", "去冗余、改宽列和共用表头、移除装饰后仍超一行")
    assert response["status"] == "gate1_required"
    assert json.loads(outline.read_bytes()) == {**approved, "approved_by_user": False}
    assert json.loads((tmp_path / "03_spec.json").read_bytes())["slides"][1]["blocks"] == design["slides"][1]["blocks"]
    write(outline, approved)
    assert "Gate 1" in decide(tmp_path, "--manual", "wide", "--reason", "修订", ok=False)["error"]


def test_first_decision_must_precede_authoring_even_when_other_pages_are_ready(tmp_path):
    project(tmp_path)
    write_svg(tmp_path, 1)
    failure = decide(tmp_path, "--manual", "wide", "--reason", "补写说明", ok=False)
    assert "before" in failure["error"] and "SVG" in failure["error"]
