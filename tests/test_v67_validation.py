"""Exercise V6.7 validation through existing authoring entry points."""
from unittest.mock import Mock

import pytest

from scripts import media_evidence, media_slots, svg_validation, template_duties, validate
from scripts.project_io import atomic, read
from test_v6_events import upstream, outline, spec
from test_v6_template_measure import fit, select, toc


def test_live_selection_rechecks_sources_and_media_once_per_read(toc, capsys, monkeypatch):
    fit(toc, capsys)
    select(toc, capsys)
    source = Mock(wraps=template_duties.check_outline)
    media = Mock(wraps=media_evidence.check_media)
    monkeypatch.setattr(template_duties, "check_outline", source)
    monkeypatch.setattr(media_evidence, "check_media", media)
    path = toc / "03_spec.json"
    assert not validate.validate_spec(path)
    assert (source.call_count, media.call_count) == (1, 1)
    # Reopening a staged plan must use the real measurement inputs on disk.
    draft = path.with_name("draft.json")
    draft.write_bytes(path.read_bytes())
    assert not validate.validate_spec(draft)
    assert (source.call_count, media.call_count) == (3, 3)
    # A prior successful read never exempts a changed calibration.
    calibration = toc / "01_sources/toc.json"
    calibration.write_bytes(calibration.read_bytes() + b" ")
    assert "GATE1" in {issue.code for issue in validate.validate_spec(path)}


def test_occlusion_and_card_warnings_measure_each_rect_once(tmp_path, monkeypatch):
    svg = tmp_path / "slide_01.svg"
    lines = [f'<text x="42" y="{40 + i * 20}" font-size="16">Cell {i}</text>' for i in range(24)]
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                   '<rect x="20" y="20" width="250" height="520" fill="#ffffff"/>'
                   + "".join(lines) + '<rect x="30" y="30" width="220" height="15" fill="#222222"/>'
                   '</svg>', encoding="utf8")
    rect = Mock(wraps=svg_validation._rect_box)
    monkeypatch.setattr(svg_validation, "_rect_box", rect)
    warnings = validate.collect_svg_static_warnings(svg)
    assert [w["code"] for w in warnings] == ["FM-02"]
    assert "Cell 0" in warnings[0]["message"]
    assert rect.call_count == 2


@pytest.mark.parametrize("failure", [OSError, KeyboardInterrupt])
def test_media_failure_restores_live_slot_and_original_files(tmp_path, failure):
    path = tmp_path / "03_spec.json"
    svg = tmp_path / "04_slides/slide_01.svg"
    svg.parent.mkdir()
    svg.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"><g data-pending-image-slot="main"/></svg>')
    slot = dict(slot_id="main", acquisition_mode="ai_generate", prompt="original")
    spec = dict(schema_version="1.3", slides=[dict(slide_number=1, output_svg=svg.name, image_slots=[slot])])
    atomic(path, spec)
    before = path.read_bytes(), svg.read_bytes()
    row = dict(slide_number=1, slot_id="main", source_type="local", relative_path="04_slides/assets/new.png",
               cache_key="1" * 64, raw_sha256="2" * 64, final_sha256="3" * 64)

    def fail_after_write(path, data):
        atomic(path, data)
        assert b"new.png" in svg.read_bytes()
        raise failure

    with pytest.raises(failure):
        media_slots.publish_records(tmp_path, spec, "media", [row], update_spec=True, write_spec=fail_after_write)
    assert (path.read_bytes(), svg.read_bytes()) == before
    assert not list((svg.parent / "assets").glob("*_manifest.json"))
    assert spec == read(path)
    assert slot is spec["slides"][0]["image_slots"][0] and slot["prompt"] == "original"


def test_late_media_workers_cannot_revert_a_committed_slot(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from copy import deepcopy
    from threading import Barrier

    path = tmp_path / "03_spec.json"
    spec = dict(schema_version="1.3", slides=[
        dict(slide_number=1, output_svg="slide_01.svg", image_slots=[dict(slot_id="main")])])
    atomic(path, spec)
    start = Barrier(3)

    def publish(n):
        row = dict(slide_number=1, slot_id="main", source_type="local",
                   relative_path=f"04_slides/assets/{n}.png", cache_key=str(n),
                   raw_sha256="2" * 64, final_sha256="3" * 64)
        snapshot = deepcopy(spec)
        start.wait(timeout=10)
        try:
            media_slots.publish_records(tmp_path, snapshot, "media", [row], update_spec=True, write_spec=atomic)
        except ValueError as exc:
            assert "changed" in str(exc)
            return None
        return row["relative_path"]

    with ThreadPoolExecutor(max_workers=3) as workers:
        results = list(workers.map(publish, range(3)))
    assert results.count(None) == 2
    winner = next(r for r in results if r)
    assert read(path)["slides"][0]["image_slots"][0]["resolved_asset_path"] == winner
    assert media_slots.records(tmp_path, "media")[0]["relative_path"] == winner


def test_legacy_imports_refer_to_the_same_implementations():
    from scripts import (approvals, layout_fit, native_runs, native_text, outline_approval,
                         page_export, pilot_approval, plan_validation, render_qa, template_layout)
    assert approvals.gate1_record is outline_approval.gate1_record
    assert approvals.gate2_record is pilot_approval.gate2_record
    assert validate.load_spec is plan_validation.load_spec
    assert validate.validate_svg is svg_validation.validate_svg
    assert layout_fit.rank_layouts is template_layout.rank_layouts
    assert native_text.iter_native_runs is native_runs.iter_native_runs
    assert render_qa.export_pages is page_export.export_pages
    assert media_slots.check_media is media_evidence.check_media


def test_redirected_path_stays_blocked(tmp_path, monkeypatch):
    from pathlib import Path
    from scripts.project_io import local
    path = tmp_path / "input"
    monkeypatch.setattr(Path, "resolve", lambda self: tmp_path / "another")
    with pytest.raises(ValueError, match="Redirected"):
        local(path)
