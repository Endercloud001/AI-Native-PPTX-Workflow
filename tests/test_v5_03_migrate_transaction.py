"""T22/T23. Only these isolated temporary projects use a simulated release record."""
import json
from pathlib import Path
import shutil

import pytest
from PIL import Image

from scripts import migrate_deck
from test_v5_03_migrate import legacy, _inputs, _snapshot, _write
from test_v5_03_release_registry import candidate, acceptance, git, migrate, register


LEGACY = "8c08936eebcc9860e7bf0c8a60214e7d494a9db1"


@pytest.fixture
def project(legacy):
    info = _inputs()
    info["pages"].extend([{"slide_number": 1}, {"slide_number": 3}])
    for page in info["pages"]:
        page["layout_decision"] = {"mode": "manual", "layout_id": "summary", "reason": "逐项展示条件"}
    _write(legacy / "inputs.json", info)
    source = legacy / "01_sources"
    _write(source / "manifest.json", {"sources": [{"id": "S01", "filename": "S01_demo.md"}]})
    (source / "S01_demo.md").write_text("进度 50%", encoding="utf-8")
    (source / "KEY_FACTS_ANCHOR.md").write_text("K01 | 进度 50% | [S01]", encoding="utf-8")
    path = legacy / "03_spec.json"
    spec = json.loads(path.read_bytes())
    for page in spec["slides"]:
        page["blocks"][0]["content"] = {"points": ["进度 50%", "首周", "仅含一组"]}
    _write(path, spec)
    pages = legacy / "05_qa/pages"
    pages.mkdir()
    with Image.new("RGB", (1280, 720), "navy") as image:
        for page in range(1, 4):
            image.save(pages / f"slide_{page:02d}.png")
        image.save(legacy / "05_qa/contact_sheet.png")
    return legacy


def test_production_cli_cannot_enable_writes_before_the_live_release(project, candidate):
    for args in (["--apply", "--inputs", "inputs.json"], ["--recover"],
                 ["--rollback", "0" * 32, "--tool-version", LEGACY]):
        migrate(candidate, project, *args)


@pytest.fixture(scope="module")
def registered(candidate, tmp_path_factory):
    root = shutil.copytree(candidate, tmp_path_factory.mktemp("release") / "checkout")
    record = acceptance(root)
    register(root, record)
    # Unrelated commits after activation need not change the tested tool revision.
    (root / "notes.md").write_bytes(b"later documentation")
    git(root, "add", "notes.md")
    git(root, "commit", "-qm", "Unrelated change")
    return root, record["tool_revision"]


def test_registered_checkout_upgrades_only_on_explicit_apply_and_rolls_back(project, registered):
    root, revision = registered
    original = _snapshot(project)
    assert migrate(root, project, "--inputs", "inputs.json", status=0)["status"] == "preview"
    assert _snapshot(project) == original
    applied = migrate(root, project, "--apply", "--inputs", "inputs.json", status=0)
    assert applied["status"] == "applied"
    batch = project / ".migration" / applied["batch_id"]
    assert json.loads((batch / "manifest.json").read_bytes())["tools"] == {"1.0": LEGACY, "1.1": revision}
    assert not json.loads((project / "02_outline.json").read_bytes())["approved_by_user"]
    assert not json.loads((project / "03_spec.json").read_bytes())["pilot_approved_by_user"]
    assert json.loads((project / "05_qa/qa_report.json").read_bytes())["status"] == "pending_visual_review"
    restored = migrate(root, project, "--rollback", batch.name, "--tool-version", LEGACY, status=0)
    assert restored["status"] == "rolled_back"
    assert json.loads((project / "02_outline.json").read_bytes())["schema_version"] == "1.0"
    assert json.loads((project / "05_qa/qa_report.json").read_bytes())["status"] == "pending_visual_review"


def test_same_release_rolls_back_across_checkout_endings_without_relaxing_archive_integrity(project, registered):
    root, _ = registered
    result = migrate(root, project, "--apply", "--inputs", "inputs.json", status=0)
    batch = project / ".migration" / result["batch_id"]
    other = shutil.copytree(root, project.parent / "another-checkout")
    args = ("--rollback", batch.name, "--tool-version", LEGACY)
    for path in (other / "contracts").glob("v*/*.schema.json"):
        data = path.read_bytes()
        path.write_bytes(data.replace(b"\r\n", b"\n") if b"\r\n" in data else data.replace(b"\n", b"\r\n"))
    schema = batch / "schemas/1.0/spec.schema.json"
    original = schema.read_bytes()
    schema.write_bytes((other / "contracts/v1.0/spec.schema.json").read_bytes())
    assert schema.read_bytes() != original
    before = _snapshot(project)
    assert migrate(other, project, *args, status=1)["status"] == "blocked"
    assert before == _snapshot(project)
    schema.write_bytes(original)
    assert migrate(other, project, *args, status=0)["status"] == "rolled_back"


@pytest.fixture
def released(monkeypatch, capsys, registered):
    from scripts import release_registry
    monkeypatch.setattr(release_registry, "ROOT", registered[0])

    def invoke(deck, *flags, status=0):
        result = migrate_deck.main([str(deck), *flags, "--json"])
        output = capsys.readouterr()
        assert result == status, output.out + output.err
        return json.loads(output.out)

    return invoke


@pytest.mark.parametrize("fault", ["required_claims", "build_purpose", "layout_decision",
                                   "missing_scope", "source_changed", "stale_selection"])
def test_preflight_preserves_every_byte_on_unverified_inputs(project, released, fault):
    info = json.loads((project / "inputs.json").read_bytes())
    if fault == "build_purpose":
        del info[fault]
    elif fault in ("required_claims", "layout_decision"):
        del info["pages"][0][fault]
    elif fault == "missing_scope":
        path = project / "03_spec.json"
        spec = json.loads(path.read_bytes())
        spec["slides"][1]["blocks"][0]["content"] = {"text": "进度 50%"}
        _write(path, spec)
    elif fault == "source_changed":
        (project / "01_sources/S01_demo.md").write_text("进度 51%", encoding="utf-8")
    else:
        info["pages"][0]["layout_decision"]["mode"] = "selected"
    _write(project / "inputs.json", info)
    before = _snapshot(project)
    result = released(project, "--inputs", "inputs.json", "--apply", status=1)
    assert result["errors"] and not result["can_sign_off"]
    assert _snapshot(project) == before


def test_explicit_application_archives_originals_resets_both_gates_and_is_idempotent(project, released, registered):
    from scripts.validate import validate_spec, validate_qa

    before = _snapshot(project)
    preview = released(project, "--inputs", "inputs.json")
    assert preview["status"] == "preview" and _snapshot(project) == before
    applied = released(project, "--apply", "--inputs", "inputs.json")
    assert applied["status"] == "applied" and not applied["can_sign_off"]
    batch = project / ".migration" / applied["batch_id"]
    assert _snapshot(batch / "before") == {k: v for k, v in before.items() if k != "inputs.json"}
    manifest = json.loads((batch / "manifest.json").read_bytes())
    assert manifest["plan"]["contracts"] == preview["contracts"]
    assert manifest["tools"] == {"1.0": LEGACY, "1.1": registered[1]}
    for version in ("1.0", "1.1"):
        assert len(list((batch / "schemas" / version).glob("*.schema.json"))) == 3
    outline = json.loads((project / "02_outline.json").read_bytes())
    spec = json.loads((project / "03_spec.json").read_bytes())
    report = json.loads((project / "05_qa/qa_report.json").read_bytes())
    assert {d["schema_version"] for d in (outline, spec, report)} == {"1.1"}
    assert not outline["approved_by_user"] and not spec["pilot_approved_by_user"]
    assert report["status"] == "pending_visual_review" and report["purpose"] == "preview"
    assert not report.get("render_id") and not report.get("reviewed_at")
    assert {e.code for e in validate_spec(project / "03_spec.json")} == {"OUTLINE_UNAPPROVED"}
    assert validate_qa(project)
    current = _snapshot(project)
    repeat = released(project, "--apply", "--inputs", "inputs.json")
    assert repeat["status"] == "current" and repeat["batch_id"] == applied["batch_id"]
    assert _snapshot(project) == current


def interrupt_at(monkeypatch, destination):
    """A hard interruption at the filesystem boundary, after the prior replacement."""
    original = Path.replace

    def replace(path, target):
        if Path(target) == destination:
            raise InterruptedError("simulated power loss")
        return original(path, target)

    monkeypatch.setattr(Path, "replace", replace)


@pytest.mark.parametrize("fault", ["none", "tamper_stage", "edit_live", "other_batch"])
def test_recovery_reuses_only_the_current_batch_and_unedited_project(project, released, monkeypatch, fault):
    from scripts.validate import validate_qa

    with monkeypatch.context() as interrupted:
        interrupt_at(interrupted, project / "03_spec.json")
        report = released(project, "--apply", "--inputs", "inputs.json", status=1)
        assert "simulated" in report["errors"][0]
    assert json.loads((project / "02_outline.json").read_bytes())["schema_version"] == "1.1"
    assert json.loads((project / "03_spec.json").read_bytes())["schema_version"] == "1.0"
    assert released(project, status=1)["status"] == "conflict"
    assert validate_qa(project)
    pointer = project / ".migration/current.json"
    state = json.loads(pointer.read_bytes())
    batch = pointer.parent / state["batch_id"]
    if fault == "none":
        report = released(project, "--recover")
        assert report["status"] == "applied" and report["batch_id"] == batch.name
        assert released(project)["status"] == "current"
    else:
        if fault == "tamper_stage":
            (batch / "stage/03_spec.json").write_text("{}", encoding="utf-8")
        elif fault == "edit_live":
            (project / "03_spec.json").write_text("{}", encoding="utf-8")
        else:
            _write(pointer, {**state, "batch_id": "../elsewhere"})
        before = _snapshot(project)
        assert released(project, "--recover", status=1)["errors"]
        assert before == _snapshot(project)


@pytest.mark.parametrize("interrupted", [False, True])
def test_rollback_retires_current_output_first_and_restores_one_legacy_snapshot(
        project, released, monkeypatch, interrupted):
    from scripts.validate import validate_qa

    svg = project / "04_slides/slide_02.svg"
    svg.parent.mkdir()
    svg.write_bytes(b"old diagram")
    package = project / "06_output/deck.pptx"
    old_package = package.read_bytes()
    old_qa = (project / "05_qa/qa_report.json").read_bytes()
    result = released(project, "--apply", "--inputs", "inputs.json")
    batch = project / ".migration" / result["batch_id"]
    package.write_bytes(b"new deck")
    current = project / "06_output/review/renders/current.json"
    _write(current, {"render_id": "batch-11"})
    svg.write_bytes(b"new diagram")
    (project / "01_sources/S01_demo.md").write_text("new source", encoding="utf-8")
    args = ("--rollback", batch.name, "--tool-version", LEGACY)
    if interrupted:
        with monkeypatch.context() as broken:
            interrupt_at(broken, project / "05_qa")
            released(project, *args, status=1)
        assert not current.exists()
        assert (batch / "revoked/06_output/review/renders/current.json").exists()
        result = released(project, "--recover")
    else:
        result = released(project, *args)
    assert result["status"] == "rolled_back" and not result["can_sign_off"]
    assert not current.exists() and (batch / "revoked/06_output/deck.pptx").read_bytes() == b"new deck"
    assert package.read_bytes() == old_package and svg.read_bytes() == b"old diagram"
    assert (project / "01_sources/S01_demo.md").read_text(encoding="utf-8") == "进度 50%"
    assert (batch / "before/05_qa/qa_report.json").read_bytes() == old_qa
    for filename, field, pending in [("02_outline.json", "approved_by_user", False),
                                      ("03_spec.json", "pilot_approved_by_user", False),
                                      ("05_qa/qa_report.json", "status", "pending_visual_review")]:
        doc = json.loads((project / filename).read_bytes())
        assert doc["schema_version"] == "1.0" and doc[field] == pending
    assert validate_qa(project)
    after = _snapshot(project)
    assert released(project, *args)["status"] == "rolled_back"
    assert after == _snapshot(project)


@pytest.mark.parametrize("fault", ["tool", "batch", "contract", "archived_qa", "mixed_live"])
def test_rollback_rejects_wrong_revision_or_mixed_batches_before_writing(project, released, fault):
    result = released(project, "--apply", "--inputs", "inputs.json")
    batch = project / ".migration" / result["batch_id"]
    if fault == "contract":
        (batch / "schemas/1.0/spec.schema.json").write_text("{}", encoding="utf-8")
    elif fault == "archived_qa":
        (batch / "before/05_qa/qa_report.json").write_text("{}", encoding="utf-8")
    elif fault == "mixed_live":
        (project / "02_outline.json").write_bytes((batch / "before/02_outline.json").read_bytes())
    before = _snapshot(project)
    released(project, "--rollback", "b"*32 if fault == "batch" else batch.name,
             "--tool-version", "c"*40 if fault == "tool" else LEGACY, status=1)
    assert _snapshot(project) == before


def test_migration_requires_a_new_pilot_and_two_new_replies(project, released, monkeypatch):
    from scripts import render_qa
    from scripts.approvals import gate2_record
    from test_build_pptx import write_svg
    from test_render_qa import fake_export
    from test_v5_01_build import build
    from test_v5_01_gate1 import cli
    from test_v5_01_gate2 import approve_pilot
    from test_v5_01_review import packet_for, review_data

    # Exercise the real production CLI after migration. The renderer and human
    # responses are fixture-only, so this cannot authorize a production release.
    obsolete = project / "06_output/review/gate1/current.json"
    _write(obsolete, {"snapshot": "obsolete"})
    applied = released(project, "--apply", "--inputs", "inputs.json")
    assert not obsolete.exists()
    build(project, "--pilot", ok=False)
    shown = cli(project, "show-1")
    cli(project, "approve-1", "--snapshot", shown["snapshot"], "--reply", "同意")
    cli(project, "show-2", ok=False)
    spec = json.loads((project / "03_spec.json").read_bytes())
    for page in spec["slides"]:
        write_svg(project, page["slide_number"], f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">
            <rect width="1280" height="720" fill="#ffffff"/>
            <text x="80" y="80" font-size="32" data-text-role="title">{page['action_title']}</text>
            <g data-block-id="main-card" font-size="21">
              <text x="80" y="140">进度 50%</text>
              <text x="80" y="180">首周</text><text x="80" y="220">仅含一组</text>
            </g></svg>""")
    pilot = build(project, "--pilot")
    monkeypatch.setattr("scripts.page_export.render_libreoffice", fake_export)
    report = render_qa.render_qa(pilot["pptx_path"], renderer="libreoffice")
    assert report["status"] == "pending_visual_review"
    assert report["build_id"] == pilot["build_id"] and report["render_id"]
    assert not report.get("reviewed_at")
    submission = review_data(packet_for(project))
    submission["pages"][1]["anchors"] = [{
        "claim_id": "K01", "block_id": "main-card", "location": "原页 2 正文区",
        "visible": True, "evidence": "首周进度 50%，仅含一组"}]
    _write(project / "submission.json", submission)
    render_qa.record_visual_review(project, render_id=report["render_id"], review_file=project / "submission.json")
    second = approve_pilot(project)
    assert gate2_record(project)["snapshot"] == second
    assert json.loads((project / ".migration" / applied["batch_id"] / "before/05_qa/qa_report.json")
                      .read_bytes())["status"] == "passed"


def test_rolled_back_project_can_be_upgraded_again_without_reusing_a_past_batch(project, released):
    first = released(project, "--apply", "--inputs", "inputs.json")
    released(project, "--rollback", first["batch_id"], "--tool-version", LEGACY)
    history = project / ".migration" / first["batch_id"]
    before = _snapshot(history)
    assert released(project, "--recover")["status"] == "rolled_back"
    later = released(project, "--apply", "--inputs", "inputs.json")
    assert later["status"] == "applied" and later["batch_id"] != first["batch_id"]
    released(project, "--rollback", first["batch_id"], "--tool-version", LEGACY, status=1)
    assert _snapshot(history) == before


def test_programmatic_entry_also_requires_an_explicit_write_action(project, released):
    from scripts.migration_transaction import execute
    original = _snapshot(project)
    with pytest.raises(ValueError, match="explicit"):
        execute(project, inputs="inputs.json")
    assert _snapshot(project) == original


def test_rollback_retry_quarantines_partial_restore_before_recopying(project, released):
    applied = released(project, "--apply", "--inputs", "inputs.json")
    batch = project / ".migration" / applied["batch_id"]
    partial = batch / "restore/05_qa/.interrupted.tmp"
    partial.parent.mkdir(parents=True)
    partial.write_bytes(b"interrupted")
    result = released(project, "--rollback", batch.name, "--tool-version", LEGACY)
    assert result["status"] == "rolled_back"
    assert not (project / "05_qa" / partial.name).exists()
    saved, = batch.glob("abandoned-restore-*/05_qa/.interrupted.tmp")
    assert saved.read_bytes() == b"interrupted"


def test_concurrent_plans_cannot_both_publish_a_migration(project, released, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from scripts.migration_transaction import execute

    planned = Barrier(2, timeout=20)
    read_text = Path.read_text

    def synchronize(path, *args, **kwargs):
        result = read_text(path, *args, **kwargs)
        if path == project / "inputs.json":
            planned.wait()
        return result

    def apply():
        try:
            return execute(project, apply=True, inputs="inputs.json")["status"]
        except ValueError as exc:
            return str(exc)

    monkeypatch.setattr(Path, "read_text", synchronize)
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(apply) for _ in range(2)]
        outcomes = [task.result() for task in tasks]
    assert sorted(outcomes) == ["Migration batch changed during preparation", "applied"]
    root = project / ".migration"
    only, = [path for path in root.iterdir() if path.is_dir()]
    state = json.loads((root / "current.json").read_bytes())
    assert state["phase"] == "active" and state["batch_id"] == only.name
    assert released(project, "--recover")["status"] == "current"


def test_intervening_marker_edit_cannot_activate_a_different_batch(project, released, monkeypatch):
    marker = project / "06_output/.migration-active.json"
    replace = Path.replace

    def replace_then_edit(path, target):
        result = replace(path, target)
        if target == marker:
            marker.write_bytes(b"{}")
        return result

    monkeypatch.setattr(Path, "replace", replace_then_edit)
    assert released(project, "--apply", "--inputs", "inputs.json", status=1)["errors"]
    state = json.loads((project / ".migration/current.json").read_bytes())
    assert state["phase"] == "applying"
    assert released(project, "--recover", status=1)["errors"]


def test_null_journal_cannot_be_replaced_by_a_new_plan(project, released):
    _write(project / ".migration/current.json", None)
    before = _snapshot(project)
    assert released(project, "--apply", "--inputs", "inputs.json", status=1)["errors"]
    assert _snapshot(project) == before


@pytest.mark.parametrize("fault", ["count", "sequence", "sibling_png", "sibling_package",
                                   "missing_sheet", "blank", "issue_count", "passed_with_p0"])
def test_inconsistent_or_redirected_qa_cannot_reach_staging(project, released, fault):
    path = project / "05_qa/qa_report.json"
    doc = json.loads(path.read_bytes())
    if fault == "count":
        doc["slide_count"] = 99
    if fault == "sequence":
        doc["pages"][1]["slide_number"] = 1
    if fault == "sibling_png":
        doc["pages"][0]["png_path"] = "../../other_deck/05_qa/page.png"
    if fault == "sibling_package":
        doc["pptx_path"] = "../../other_deck/06_output/deck.pptx"
    if fault == "missing_sheet":
        (project / "05_qa/contact_sheet.png").unlink()
    if fault == "blank":
        doc["pages"][0]["non_blank"] = False
    if fault == "issue_count":
        doc["p1_count"] = 4
    if fault == "passed_with_p0":
        doc["p0_count"] = 1
        doc["pages"][0]["issues"] = [{"severity": "P0", "code": "FM-04", "description": "weak"}]
    _write(path, doc)
    before = _snapshot(project)
    result = released(project, "--apply", "--inputs", "inputs.json", status=1)
    assert "qa_report" in result["errors"][0]
    assert before == _snapshot(project)


def test_a_copied_migration_folder_does_not_own_another_project_with_the_same_slug(project, released):
    other = project.parent / "another-synthetic"
    shutil.copytree(project, other)
    (project / "06_output/deck.pptx").write_bytes(b"first")
    (other / "06_output/deck.pptx").write_bytes(b"second")
    first = released(project, "--apply", "--inputs", "inputs.json")
    released(other, "--apply", "--inputs", "inputs.json")
    shutil.copytree(project / ".migration", other / ".migration", dirs_exist_ok=True)
    before = _snapshot(other)
    result = released(other, "--rollback", first["batch_id"], "--tool-version", LEGACY, status=1)
    assert "batch" in result["errors"][0] and before == _snapshot(other)


@pytest.mark.parametrize("winerror,failures,attempts,ok", [(32, 2, 3, True), (32, 4, 3, False), (5, 1, 1, False)])
def test_v5_03_atomic_json_sharing_violation(tmp_path, monkeypatch, winerror, failures, attempts, ok):
    from scripts.approvals import atomic
    import os

    dest = tmp_path / "current.json"
    dest.write_bytes(b"{}")
    replace = os.replace
    calls = []

    def busy(source, target):
        assert target == dest
        calls.append(source)
        if len(calls) <= failures:
            error = PermissionError("sharing violation")
            error.winerror = winerror
            raise error
        return replace(source, target)

    monkeypatch.setattr(os, "replace", busy)
    if ok:
        atomic(dest, {"记录": "本轮"})
        assert json.loads(dest.read_bytes()) == {"记录": "本轮"}
    else:
        with pytest.raises(PermissionError):
            atomic(dest, {"记录": "本轮"})
        assert dest.read_bytes() == b"{}"
    assert len(calls) == attempts
    assert set(tmp_path.iterdir()) == {dest}
