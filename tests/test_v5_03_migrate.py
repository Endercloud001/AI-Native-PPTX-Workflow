"""T22. Inspect legacy projects via the public CLI, checking every input byte."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from test_build_pptx import make_spec


ROOT = Path(__file__).resolve().parents[1]


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def legacy(tmp_path):
    deck = tmp_path / "历史 项目"
    spec = make_spec(3, pilot_approved_by_user=True)
    spec["schema_version"] = "1.0"
    outline = dict(schema_version="1.0", project_slug=spec["project_slug"], topic="流程验证",
                   audience="研发团队", scenario="live_talk", language="zh-CN",
                   target_slide_count=3, narrative_arc="问题与判断", approved_by_user=True,
                   slides=[dict(slide_number=i, page_type=kind, section="评估",
                                action_title=spec["slides"][i - 1]["action_title"],
                                density="low", key_points=["进度 50%"],
                                source_refs=["S01"] if i == 2 else [])
                           for i, kind in enumerate(("cover", "content", "ending"), 1)])
    report = dict(schema_version="1.0", pptx_path="../06_output/deck.pptx",
                  renderer="powerpoint_com", fallback_warning=None,
                  rendered_at="2026-03-12T00:00:00Z", slide_count=3,
                  pages=[dict(slide_number=i, png_path=f"pages/slide_{i:02}.png",
                              width=1280, height=720, non_blank=True, issues=[]) for i in (1, 2, 3)],
                  contact_sheet_path="contact_sheet.png", p0_count=0, p1_count=0,
                  status="passed", checklist_ref="references/failure-modes-checklist.md")
    _write(deck / "02_outline.json", outline)
    _write(deck / "03_spec.json", spec)
    _write(deck / "05_qa/qa_report.json", report)
    (deck / "06_output").mkdir()
    (deck / "06_output/deck.pptx").write_bytes(b"opaque historical file")
    return deck


def _snapshot(deck):
    return {p.relative_to(deck).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            if p.is_file() else None for p in deck.rglob("*")}


def _preview(deck, *args, status=0, machine=True):
    before = _snapshot(deck)
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "scripts/migrate_deck.py", str(deck),
         *args, *(["--json"] if machine else [])], cwd=ROOT, capture_output=True, encoding="utf-8"
    )
    assert _snapshot(deck) == before
    assert result.returncode == status, (result.stdout, result.stderr)
    assert "Traceback" not in result.stderr
    return json.loads(result.stdout) if machine else result.stdout + result.stderr


def test_default_preview_lists_three_versions_field_changes_and_approval_resets(legacy):
    result = _preview(legacy)
    assert result["read_only"] and not result["can_apply"] and not result["can_sign_off"]
    assert result["reapprove"] == ["gate1", "gate2"]
    assert set(result["contracts"]) == {"outline", "spec", "qa_report"}
    for kind, field, old, new in [
        ("outline", "$.approved_by_user", True, False),
        ("spec", "$.pilot_approved_by_user", True, False),
        ("qa_report", "$.status", "passed", "pending_visual_review"),
    ]:
        row = result["contracts"][kind]
        assert row["current_version"] == "1.0" and row["target_version"] == "1.1"
        assert any(c["path"] == field and c["before"] == old and c["after"] == new
                   for c in row["changes"])
    assert result["contracts"]["qa_report"]["action"] == "archive_and_rerender"
    assert result["build_purpose"] is None  # A three-page deck.pptx does not identify its purpose.
    assert result["status"] == "needs_input"
    assert {"$.slides[1].required_claims", "$.purpose"} <= {m["path"] for m in result["missing"]}


def test_mixed_versions_report_each_contract_and_deny_signoff(legacy):
    path = legacy / "03_spec.json"
    _write(path, {**json.loads(path.read_bytes()), "schema_version": "1.1"})
    report = _preview(legacy, status=1)
    assert report["status"] == "conflict" and not report["can_sign_off"]
    assert report["contracts"]["spec"]["current_version"] == "1.1"
    assert report["contracts"]["qa_report"]["current_version"] == "1.0"
    assert any("VERSION_MISMATCH" in e and "03_spec.json" in e for e in report["errors"])


@pytest.mark.parametrize("bad", ["unknown_field", "malformed", "missing", "unsupported_version"])
def test_invalid_legacy_inputs_do_not_get_silently_normalized(legacy, bad):
    path = legacy / "02_outline.json"
    data = json.loads(path.read_bytes())
    if bad == "unknown_field":
        _write(path, {**data, "guessed_claims": []})
    elif bad == "malformed":
        path.write_text("{broken", encoding="utf-8")
    elif bad == "missing":
        path.unlink()
    else:
        _write(path, {**data, "schema_version": "0.9"})
    report = _preview(legacy, status=1)
    assert report["read_only"] and not report["can_apply"] and not report["can_sign_off"]
    assert any("02_outline.json" in e for e in report["errors"])
    assert report["contracts"]["qa_report"]["current_version"] == "1.0"


def test_redirected_contract_is_refused_before_reading(legacy):
    path = legacy / "05_qa/qa_report.json"
    other = legacy.parent / "unrelated.json"
    other.write_bytes(path.read_bytes())
    path.unlink()
    try:
        path.symlink_to(other)
    except OSError:
        pytest.skip("File symlinks unavailable")
    report = _preview(legacy, status=1)
    assert any("05_qa/qa_report.json" in e and "PATH" in e for e in report["errors"])


def _inputs():
    claim = {"claim_id": "K01", "source_id": "S01", "locator": "进度 50%",
             "statement": "进度 50%", "numbers": ["50%"], "unit": "%",
             "time_range": "首周", "limitations": ["仅含一组"]}
    return {"build_purpose": "preview", "pages": [
        {"slide_number": 2, "required_claims": [claim],
         "blocks": [{"block_id": "main-card", "evidence": [dict(claim)]}]},
    ]}


@pytest.mark.parametrize("removed", ["required_claims", "build_purpose", None])
def test_inputs_are_page_specific_and_cannot_be_derived_from_filenames(legacy, removed):
    inputs = _inputs()
    if removed == "required_claims":
        del inputs["pages"][0][removed]
    elif removed == "build_purpose":
        del inputs[removed]
    _write(legacy / "补充.json", inputs)
    report = _preview(legacy, "--inputs", "补充.json")
    missing = {m["path"]: m for m in report["missing"]}
    assert report["build_purpose"] == inputs.get("build_purpose")
    assert ("$.purpose" in missing) == (removed == "build_purpose")
    field = "$.slides[1].required_claims"
    assert (field in missing) == (removed == "required_claims")
    if removed == "required_claims":
        assert missing[field]["slide_number"] == 2
        assert all(c["path"] != field for c in report["contracts"]["outline"]["changes"])
    else:
        changes = {c["path"]: c for c in report["contracts"]["outline"]["changes"]}
        assert changes[field]["after"] == inputs["pages"][0]["required_claims"]
        spec = {c["path"]: c for c in report["contracts"]["spec"]["changes"]}
        assert spec["$.slides[1].blocks[0].evidence"]["after"][0]["claim_id"] == "K01"
    assert not report["can_apply"] and not report["can_sign_off"]


def test_preview_distinguishes_generated_evidence_from_missing_user_inputs(legacy):
    report = _preview(legacy)
    qa = report["contracts"]["qa_report"]
    assert {"$.render_id", "$.build_id", "$.pages[].png_sha256", "$.approval_basis",
            "$.page_reviews"} <= set(qa["new_fields"])
    assert not any("sha256" in row["path"] for row in report["missing"])
    assert "$.slides[].required_claims" in report["contracts"]["outline"]["new_fields"]
    fields = {row["path"] for row in report["missing"]}
    assert "$.slides[1].layout_decision" in fields
    assert "$.slides[1].blocks[].evidence" in fields


@pytest.mark.parametrize("fault", [
    "build_purpose", "slide_number", "duplicate", "block_id", "claim_id", "source_id",
    "limitations", "layout_decision", "forged_gate", "pages",
])
def test_rejects_invalid_or_unbound_supplement_fields(legacy, fault):
    data = _inputs()
    page = data["pages"][0]
    if fault == "build_purpose":
        data[fault] = "diagnostic"
    elif fault == "slide_number":
        page[fault] = 19
    elif fault == "duplicate":
        data["pages"].append(page)
    elif fault == "block_id":
        page["blocks"][0][fault] = "not-on-this-page"
    elif fault == "claim_id":
        page["blocks"][0]["evidence"][0][fault] = "K02"
    elif fault == "source_id":
        page["required_claims"][0][fault] = "S99"
    elif fault == "limitations":
        del page["required_claims"][0][fault]
    elif fault == "layout_decision":
        page[fault] = {}
    elif fault == "forged_gate":
        data[fault] = True
    else:
        data["pages"] = [None]
    _write(legacy / "supplement.json", data)
    report = _preview(legacy, "--inputs", "supplement.json", status=1)
    assert any(fault in e for e in report["errors"])
    assert report["status"] == "invalid" and not report["can_apply"]


def test_external_inputs_and_apply_are_rejected_without_project_writes(legacy):
    _write(legacy.parent / "outside.json", _inputs())
    result = _preview(legacy, "--inputs", "../outside.json", status=1)
    assert any("PATH" in err for err in result["errors"])
    assert "--apply" in _preview(legacy, "--apply", status=2, machine=False)


def test_already_current_project_gets_no_migration_or_approval_changes(legacy):
    for file in ["02_outline.json", "03_spec.json", "05_qa/qa_report.json"]:
        path = legacy / file
        data = json.loads(path.read_bytes())
        data["schema_version"] = "1.1"
        if file.endswith("qa_report.json"):
            data["status"] = "pending_visual_review"
        _write(path, data)
    report = _preview(legacy)
    assert report["status"] == "current" and not report["can_sign_off"]
    assert not report["reapprove"] and not report["missing"]
    assert all(not c["changes"] for c in report["contracts"].values())


def test_complete_preview_never_applies_or_carries_over_approvals(legacy):
    inputs = _inputs()
    inputs["pages"].extend([{"slide_number": 1}, {"slide_number": 3}])
    for page in inputs["pages"]:
        page["layout_decision"] = {"mode": "manual", "layout_id": "single_column",
                                   "reason": "单列呈现结论与限制"}
    _write(legacy / "known.json", inputs)
    report = _preview(legacy, "--inputs", "known.json")
    assert report["status"] == "preview" and not report["missing"]
    assert not report["can_apply"] and not report["can_sign_off"]
    assert report["reapprove"] == ["gate1", "gate2"]
    assert report == _preview(legacy, "--inputs", "known.json")


def test_default_text_output_identifies_original_page_and_history(legacy):
    message = _preview(legacy, machine=False)
    for phrase in ("只读", "02_outline.json", "03_spec.json", "05_qa/qa_report.json",
                   "1.0", "1.1", "门 1", "门 2", "归档", "原页 2", "required_claims", "purpose"):
        assert phrase in message


@pytest.mark.parametrize("fault", ["unit", "limitations", "duplicate"])
def test_linked_evidence_cannot_change_or_drop_a_claim_field(legacy, fault):
    info = _inputs()
    evidence = info["pages"][0]["blocks"][0]["evidence"]
    if fault == "unit":
        evidence[0]["unit"] = "天"
    elif fault == "limitations":
        del evidence[0]["limitations"]
    else:
        evidence.append(dict(evidence[0]))
    _write(legacy / "bad-links.json", info)
    report = _preview(legacy, "--inputs", "bad-links.json", status=1)
    assert any(fault in error for error in report["errors"])


def test_a_duplicate_legacy_block_cannot_receive_a_second_copy_of_the_evidence(legacy):
    spec = legacy / "03_spec.json"
    data = json.loads(spec.read_bytes())
    blocks = data["slides"][1]["blocks"]
    blocks.append(dict(blocks[0]))
    _write(spec, data)
    _write(legacy / "inputs.json", _inputs())
    result = _preview(legacy, "--inputs", "inputs.json", status=1)
    assert any("slide 2" in e and "block_id" in e and "main-card" in e for e in result["errors"])
    assert not any("evidence" in c["path"] for c in result["contracts"]["spec"]["changes"])


def test_layout_decision_cannot_import_approval_flags(legacy):
    data = _inputs()
    data["pages"][0]["layout_decision"] = {"reason": "对齐同维度", "approved_by_user": True}
    _write(legacy / "inputs.json", data)
    result = _preview(legacy, "--inputs", "inputs.json", status=1)
    assert any("layout_decision" in e and "approved_by_user" in e for e in result["errors"])
