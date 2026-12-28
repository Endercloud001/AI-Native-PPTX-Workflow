"""Gate 1 source comparison using real ingestion and synthetic documents."""
import hashlib
import json
import subprocess
import sys

import pytest


def _project(tmp_path, source="已完成 50%", anchor="K01 | 已完成 50% | [S01]"):
    raw = tmp_path / "00_raw"
    raw.mkdir()
    (raw / "input.md").write_text("# 进度\n\n" + source, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "scripts/ingest.py", str(raw), "--deck", str(tmp_path)],
        capture_output=True, encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    folder = tmp_path / "01_sources"
    (folder / "KEY_FACTS_ANCHOR.md").write_text(anchor, encoding="utf-8")
    claim = {
        "claim_id": "K01", "statement": "已完成 50%", "source_id": "S01",
        "locator": "已完成 50%", "numbers": ["50%"], "unit": "%",
        "time_range": "", "limitations": [],
    }
    return {"slides": [{"slide_number": 7, "source_refs": ["S01"], "required_claims": [claim]}]}


def _audit(deck, outline):
    from scripts.source_audit import audit_sources
    return audit_sources(deck, outline)


def test_rehashes_actual_ingested_text_and_anchor_without_trusting_manifest(tmp_path):
    outline = _project(tmp_path)
    source = next((tmp_path / "01_sources").glob("S01_*.md"))
    anchor = tmp_path / "01_sources" / "KEY_FACTS_ANCHOR.md"
    first = _audit(tmp_path, outline)
    assert first["sources"] == {"S01": hashlib.sha256(source.read_bytes()).hexdigest()}
    assert first["anchor_sha256"] == hashlib.sha256(anchor.read_bytes()).hexdigest()
    assert first["errors"] == first["differences"] == []
    with source.open("a", encoding="utf-8") as stream:
        stream.write("本轮口径调整。\n")
    second = _audit(tmp_path, outline)
    assert second["sources"] != first["sources"]
    assert second["anchor_sha256"] == first["anchor_sha256"]


@pytest.mark.parametrize(("field", "value", "code"), [
    ("locator", "未完成 50%", "SOURCE_LOCATOR"),
    ("locator", "source_id: S01", "SOURCE_LOCATOR"),
    ("source_id", "S02", "CLAIM_SOURCE"),
    ("numbers", ["5%"], "CLAIM_NUMBER"),
    ("numbers", ["50%", "8"], "CLAIM_NUMBER"),
])
def test_claim_is_checked_against_its_page_source_and_exact_excerpt(tmp_path, field, value, code):
    outline = _project(tmp_path)
    outline["slides"][0]["required_claims"][0][field] = value
    errors = _audit(tmp_path, outline)["errors"]
    assert any(code in err and "slide 7" in err and "K01" in err for err in errors)


@pytest.mark.parametrize("anchor", [
    "", "K01 | 已完成 50% | [S02]", "K010 | 已完成 50% | [S01]",
    "K01 | 已完成 150% | [S01]\nK02 | 已完成 50% | [S01]",
])
def test_claim_cannot_borrow_a_number_or_source_from_another_anchor(tmp_path, anchor):
    errors = _audit(tmp_path, _project(tmp_path, anchor=anchor))["errors"]
    assert any("ANCHOR" in err and "K01" in err and "S01" in err for err in errors)


def test_equal_values_in_different_rows_need_distinct_selection_decisions(tmp_path):
    omitted = "| 乙组 | 已完成 50% |"
    outline = _project(tmp_path, "| 分组 | 进度 |\n| --- | --- |\n| 甲组 | 已完成 50% |\n" + omitted)
    outline["slides"][0]["required_claims"][0]["locator"] = "| 甲组 | 已完成 50% |"
    before = _audit(tmp_path, outline)
    assert any("SOURCE_DECISION" in err and "乙组" in err for err in before["errors"])
    row, = before["differences"]
    assert row["source_id"] == "S01" and row["locator"] == omitted
    assert row["missing_numbers"] == ["50%"] and not row["reason"]

    choice = {"source_id": "S01", "locator": omitted, "reason": "乙组是对照样本，另页讨论"}
    outline["source_decisions"] = [choice]
    after = _audit(tmp_path, outline)
    assert not after["errors"]
    resolved, = after["differences"]
    assert resolved["reason"] == choice["reason"] and resolved["locator"] == omitted


def test_partial_numeric_table_row_keeps_unselected_denominator_and_reported_value(tmp_path):
    row = "| 已完成 50% | 336 | 3,016 | 10.8% |"
    outline = _project(tmp_path, "| 进度 | 计数 | 样本量 | 通报 |\n|---|---|---|---|\n" + row)
    result = _audit(tmp_path, outline)
    delta, = result["differences"]
    assert delta["missing_numbers"] == ["336", "3016", "10.8%"]
    assert result["errors"] and "S01" in result["errors"][0]


def test_unmatched_prose_numbers_are_reported_but_locator_metadata_is_ignored(tmp_path):
    outline = _project(tmp_path, "## Page 12\n已完成 50%\n本周新增 8 人。见 https://example.org/2024")
    result = _audit(tmp_path, outline)
    row, = result["differences"]
    assert row["missing_numbers"] == ["8"] and row["locator"].startswith("本周新增")
    assert result["errors"]


@pytest.mark.parametrize("fault", ["duplicate", "outside", "anchor", "wrong_id", "missing_anchor"])
def test_manifest_cannot_redirect_evidence_or_substitute_the_anchor(tmp_path, fault):
    outline = _project(tmp_path)
    folder = tmp_path / "01_sources"
    manifest = folder / "manifest.json"
    data = json.loads(manifest.read_bytes())
    row = data["sources"][0]
    if fault == "duplicate":
        data["sources"].append(dict(row))
    elif fault == "outside":
        (tmp_path / "other.md").write_text("已完成 50%", encoding="utf-8")
        row["filename"] = "../other.md"
    elif fault == "anchor":
        row["filename"] = "KEY_FACTS_ANCHOR.md"
    elif fault == "wrong_id":
        path = folder / row["filename"]
        path.write_text(path.read_text(encoding="utf-8").replace("source_id: S01", "source_id: S02"),
                        encoding="utf-8")
    else:
        (folder / "KEY_FACTS_ANCHOR.md").unlink()
    manifest.write_text(json.dumps(data), encoding="utf-8")
    before = {p: p.read_bytes() for p in folder.iterdir()}
    report = _audit(tmp_path, outline)
    assert report["errors"] and "SOURCE_INPUT" in report["errors"][0]
    assert before == {p: p.read_bytes() for p in folder.iterdir()}


def test_uncited_structural_slide_needs_no_source_directory(tmp_path):
    data = {"slides": [{"slide_number": 1, "source_refs": []}]}
    assert not _audit(tmp_path, data)["errors"]


def test_unsupported_statement_or_extra_anchor_never_passes_a_matching_number(tmp_path):
    outline = _project(tmp_path, anchor="K01 | 已完成 50% | [S01]\nK02 | 已完成 93% | [S01]")
    outline["slides"][0]["required_claims"][0]["statement"] = "已完成 93%"
    result = _audit(tmp_path, outline)
    assert any("K01" in err and "93%" in err and "statement" in err for err in result["errors"])
    assert any("K02" in err and "93%" in err and "ANCHOR" in err for err in result["errors"])


def test_numeric_heading_requires_a_decision_but_pdf_page_numbers_do_not(tmp_path):
    outline = _project(tmp_path, "## Page 4\n已完成 50%\n## 实际增长 12%")
    result = _audit(tmp_path, outline)
    delta, = result["differences"]
    assert delta["locator"] == "## 实际增长 12%" and delta["missing_numbers"] == ["12%"]
    assert result["errors"]


def test_qualitative_table_rows_are_compared_individually_excluding_column_headers(tmp_path):
    row = "| 乙组 | 缺少对照 |"
    outline = _project(
        tmp_path, "| 分组 | 进度 |\n| :--- | ---: |\n| 甲组 | 已完成 50% |\n" + row
    )
    report = _audit(tmp_path, outline)
    delta, = report["differences"]
    assert delta["locator"] == row and delta["missing_numbers"] == []
    assert any("乙组" in err for err in report["errors"])
    outline["source_decisions"] = [{"source_id": "S01", "locator": row, "reason": "研究范围只有甲组"}]
    report = _audit(tmp_path, outline)
    assert not report["errors"] and report["differences"][0]["reason"] == "研究范围只有甲组"


@pytest.mark.parametrize("source", ["已完成 150%", "已完成 3,050%", "已完成 0.50%", "已完成 -50%"])
def test_decision_cannot_turn_a_partial_number_into_quoted_evidence(tmp_path, source):
    outline = _project(tmp_path, source)
    outline["slides"][0]["required_claims"][0]["locator"] = "50%"
    outline["source_decisions"] = [{"source_id": "S01", "locator": source, "reason": "不采用"}]
    assert any("SOURCE_LOCATOR" in err for err in _audit(tmp_path, outline)["errors"])


def test_extra_value_on_anchor_row_is_distinct_from_a_page_or_table_locator(tmp_path):
    outline = _project(tmp_path, anchor="| K01 | 已完成 50% | 首周 | [S01] p. 3, table 2 | 第二节 |")
    assert not _audit(tmp_path, outline)["errors"]
    (tmp_path / "01_sources/KEY_FACTS_ANCHOR.md").write_text(
        "| K01 | 已完成 50%，实际 93% | 首周 | [S01] p. 3, table 2 | 第二节 |", encoding="utf-8"
    )
    assert any("ANCHOR_MISMATCH" in err and "93%" in err for err in _audit(tmp_path, outline)["errors"])


@pytest.mark.parametrize(("column","source","ok"), [
    ("位置","[S01]",True), ("限制条件","[S01]",False),
    ("位置","[S02]",False), ("unclear","[S01]",False)])
def test_anchor_columns_are_scoped_to_each_table(tmp_path, column, source, ok):
    anchor = (f"| 来源 | ID | 事实 | {column} |\n|---|---|---|---|\n"
              f"| {source} | K01 | 已完成 50% \\| S01 | 第 12 节 |\n\n"
              "ID | Source | Fact | Locator\n---|---|---|---\nK02 | S01 | 进度 | 45")
    outline = _project(tmp_path, anchor=anchor)
    claims = outline["slides"][0]["required_claims"]
    claims.append(dict(claims[0], claim_id="K02", statement="进度", locator="进度", numbers=[]))
    errors = _audit(tmp_path, outline)["errors"]
    assert (not errors) == ok, errors
    if column == "unclear":
        assert "column 4" in str(errors)


def test_legacy_source_quotes_an_entire_table_row(tmp_path):
    anchor = "ID|Fact|Source and locator|Intended section\n---|---|---|---\nK01|已完成 50%|[S01] “|a|b|”|第 2 节"
    assert not _audit(tmp_path, _project(tmp_path, anchor=anchor))["errors"]
