"""Gate 1 approval applies only to the presented version."""
import json
from copy import deepcopy

import pytest
from scripts import validate
from test_validate import outline, spec, write
from test_e2e_workflow import _run_cli


def cli(deck, action, *args, ok=True):
    r = _run_cli("approvals.py", action, deck, *args)
    assert (r.returncode == 0) == ok, (r.stdout, r.stderr)
    return json.loads(r.stdout)


@pytest.fixture
def project(tmp_path, outline, spec):
    sources = tmp_path / "01_sources"
    sources.mkdir()
    write(sources / "manifest.json", {"sources": [{"id":"S01", "filename":"S01_test.md"}]})
    write(sources / "S01_test.md", "已完成 50%")
    write(sources / "KEY_FACTS_ANCHOR.md", "K01 | 已完成 50% | [S01]")
    outline["approved_by_user"] = False
    slide = outline["slides"][1]
    slide["required_claims"] = [dict(claim_id="K01", source_id="S01", locator="已完成 50%",
        numbers=["50%"], statement="已完成 50%", unit="%", time_range="首周",
        limitations=["仍须人工授权"])]
    op = write(tmp_path / "02_outline.json", outline)
    for page in spec["slides"]:
        page.update(template_layout_ref="", layout_decision={
            "mode": "manual", "layout_id": "grid", "reason": "采用已核对的固定几何"})
    block = spec["slides"][1]["blocks"][0]
    block["evidence"] = deepcopy(slide["required_claims"])
    block["content"] = {"points": ["首周 已完成 50%，仍须人工授权"]}
    sp = write(tmp_path / "03_spec.json", spec)
    return tmp_path, op, sp, outline


def test_v5_01_approve_only_shown_snapshot(project):
    deck, op, sp, data = project
    data["approved_by_user"] = True
    write(op, data)
    assert validate.validate_spec(sp, outline=op)
    assert validate.validate_spec(sp)
    data["approved_by_user"] = False
    write(op, data)
    cli(deck, "approve-1", "--reply", "同意", "--snapshot", "missing", ok=False)
    shown = cli(deck, "show-1")
    assert shown["outline"] == data
    assert not json.loads(op.read_text("utf8"))["approved_by_user"]
    token = shown["snapshot"]
    for reply in ["拒绝", "同意，但先修改", "not approved", ""]:
        cli(deck, "approve-1", "--reply", reply, "--snapshot", token, ok=False)
    changed = deepcopy(data)
    changed["slides"][1]["action_title"] = "换了标题就应重新确认"
    write(op, changed)
    cli(deck, "approve-1", "--reply", "同意", "--snapshot", token, ok=False)
    write(op, dict(reversed(list(data.items()))))
    approved = cli(deck, "approve-1", "--snapshot", token, "--reply", "确认通过")
    assert approved["reply"] == "确认通过" and approved["approved_at"]
    assert validate.validate_spec(sp, outline=op) == []
    data["approved_by_user"] = True
    for field in ["action_title", "key_points", "required_claims", "time_range", "unit", "limitations",
                  "source", "page_order", "split"]:
        changed = deepcopy(data)
        slide = changed["slides"][1]
        source = deck / "01_sources/S01_test.md"
        if field == "source":
            write(source, "已完成 51%")
        elif field == "page_order":
            changed["slides"].reverse()
        elif field == "split":
            changed["slides"].append(slide)
        elif field == "required_claims":
            slide[field] = []
        elif field in slide:
            slide[field] = ["New fact"] if field == "key_points" else "New title"
        else:
            slide["required_claims"][0][field] = ["New limit"] if field == "limitations" else "changed"
        write(op, changed)
        failures = validate.validate_spec(sp, outline=op)
        assert any(e.code == "GATE1" for e in failures), field
        write(source, "已完成 50%")
    write(op, data)
    assert not validate.validate_spec(sp, outline=op)
    cli(deck, "show-1")
    assert validate.validate_spec(sp, outline=op)
    cli(deck, "approve-1", "--snapshot", token, "--reply", "同意", ok=False)


def test_v5_01_gate1_rejects_damaged_archive(project):
    deck, op, sp, data = project
    shown = cli(deck, "show-1")
    token = shown["snapshot"]
    cli(deck, "approve-1", "--snapshot", token, "--reply", "同意")
    approval = deck / "06_output/review/gate1" / token / "approval.json"
    record = json.loads(approval.read_text("utf8"))
    at = json.loads(approval.with_name("shown.json").read_text("utf8"))["shown_at"]
    for field, invalid in [("approved_at", at), ("approved_at", at.replace("+00:00", "+08:00")),
                           ("approved_at", "tomorrow"), ("reply", "否"), ("digest", "bad")]:
        write(approval, {**record, field: invalid})
        assert any(e.code == "GATE1" for e in validate.validate_spec(sp)), field
    write(approval, record)
    approval.with_name("shown.json").unlink()
    assert any(e.code == "GATE1" for e in validate.validate_spec(sp))


def test_v5_01_missing_outline_does_not_reset_project(project):
    deck, op, sp, data = project
    cli(deck, "show-1")
    op.unlink()
    assert any(e.code == "GATE1" for e in validate.validate_spec(sp))


def test_v5_01_reject_redirected_approval_archive(project):
    deck, op, sp, data = project
    destination = deck / "other"
    destination.mkdir()
    try:
        (deck / "06_output").symlink_to(destination, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks unavailable")
    cli(deck, "show-1", ok=False)
    assert not list(destination.iterdir())
