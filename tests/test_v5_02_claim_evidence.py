"""T07/T09. Follow each approved claim to its own page, block and native object."""
from copy import deepcopy
import json

import pytest
from test_validate import outline, spec, write


def plan():
    figure = dict(claim_id="K01", source_id="S01", locator="首周 336 / 3,016，通报 10.8%",
                  statement="通报 10.8%", numbers=["336", "3,016", "10.8%"], unit="%",
                  time_range="首周", limitations=["原始口径待核"])
    limit = dict(claim_id="K02", source_id="S02", locator="首次调用外部工具，仍须人工授权",
                 statement="首次调用外部工具", numbers=[], unit="", time_range="",
                 limitations=["仍须人工授权"])
    outline = {"slides": [
        {"slide_number": 1, "required_claims": [figure]},
        {"slide_number": 7, "required_claims": [limit]},
    ]}
    spec = {"slides": [
        {"slide_number": 1, "output_svg": "slide_01.svg", "blocks": [{
            "block_id": "rate", "content": {"text": "首周 通报 10.8%，336 ÷ 3,016 ≈ 11.1%，计数与比例不符，原始口径待核"},
            "evidence": [{**deepcopy(figure), "numerator": 336, "denominator": 3016,
                          "reported_value": 10.8, "precision": 1, "task": "首周完成率",
                          "conflict_status": "unresolved"}]}]},
        {"slide_number": 7, "output_svg": "slide_07.svg", "blocks": [{
            "block_id": "permission", "content": {"text": limit["locator"]},
            "evidence": [deepcopy(limit)]}]},
    ]}
    return outline, spec


def test_unselected_page_still_needs_its_own_block_and_source():
    from scripts.claim_evidence import check_claim_plan

    outline, spec = plan()
    assert check_claim_plan(outline, spec) == []
    spec["slides"][0]["blocks"][0].pop("evidence")
    errors = check_claim_plan(outline, spec)
    assert any(all(value in message for value in ("slide 1", "K01", "S01", "rate"))
               for message in errors)


@pytest.mark.parametrize(("field", "replacement"), [
    ("source_id", "S03"), ("locator", "另一个版本"), ("numbers", ["336", "10.8%"]),
    ("unit", ""), ("time_range", ""), ("limitations", []), ("statement", "其他说法"),
    ("denominator", None), ("denominator", 0), ("denominator", 3360),
    ("numerator", 335), ("reported_value", 11.1), ("precision", 0),
])
def test_broken_basis_fails_at_its_claim_without_inventing_missing_counts(field, replacement):
    from scripts.claim_evidence import check_claim_plan

    outline, spec = plan()
    item = spec["slides"][0]["blocks"][0]["evidence"][0]
    if replacement is None:
        del item[field]
    else:
        item[field] = replacement
    before = deepcopy(item)
    errors = check_claim_plan(outline, spec)
    assert any(all(k in message for k in ("slide 1", "K01", "S01", "rate", field))
               for message in errors)
    assert before == item


@pytest.mark.parametrize("text", ["首周", "3,016", "原始口径待核", "通报 10.8%", "336"])
def test_metadata_and_notes_cannot_replace_planned_visible_text(text):
    from scripts.claim_evidence import check_claim_plan

    outline, spec = plan()
    page = spec["slides"][0]
    content = page["blocks"][0]["content"]
    page["speaker_notes"] = content["text"]
    content["text"] = content["text"].replace(text, "1336" if text == "336" else "")
    errors = check_claim_plan(outline, spec)
    assert any("slide 1 block rate claim K01 [S01]" in e and text in e for e in errors)


def package(tmp_path, *, size=16, marker='data-block-id="permission"', qualifier="仍须人工授权"):
    from scripts.native_text import audit_native_text
    from scripts.ppt_master_runtime import convert_svgs_to_native_pptx

    folder = tmp_path / "04_slides"
    folder.mkdir()
    svg = folder / "slide_07.svg"
    svg.write_text(f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">
    <rect width="1280" height="720" fill="#fff"/>
    <g {marker} fill="#102030" font-family="Microsoft YaHei">
      <text id="action" x="80" y="100" font-size="16">首次调用外部工具</text>
      <text id="limit" x="80" y="145" data-text-role="source" font-size="{size}">{qualifier}</text>
      <text id="credit" x="80" y="200" data-text-role="source" font-size="12">[S02]</text>
    </g></svg>""", encoding="utf-8")
    pptx = tmp_path / "pilot.pptx"
    convert_svgs_to_native_pptx([svg], pptx)
    return audit_native_text(pptx, [(7, svg)])


def test_actual_package_lands_on_original_page_and_other_claim_is_only_planned(tmp_path):
    from scripts.claim_evidence import audit_claims

    result = audit_claims(tmp_path, *plan(), [7], package(tmp_path))
    assert not result["errors"] and not result["manual_review"]
    planned, actual = result["landings"]
    assert (planned["status"], planned["slide_number"], planned["objects"]) == ("planned", 1, [])
    assert (actual["status"], actual["slide_number"], actual["block_id"]) == ("mapped", 7, "permission")
    assert actual["claim_id"] == "K02" and actual["source_id"] == "S02"
    assert {r["text"] for r in actual["objects"]} == {"首次调用外部工具", "仍须人工授权"}
    assert all(r["shape_id"] and r["run_index"] and r["font_pt"] == 12 for r in actual["objects"])


def test_qualifier_cannot_borrow_the_nine_point_source_exemption(tmp_path):
    from scripts.claim_evidence import audit_claims

    native = package(tmp_path, size=12)
    assert not native["errors"]  # Role-only analysis has no claim context.
    result = audit_claims(tmp_path, *plan(), [7], native)
    assert len(result["errors"]) == 1
    assert all(token in result["errors"][0] for token in
               ("FM-01", "slide 7", "permission", "K02", "S02", "仍须人工授权", "9 pt", "12 pt"))
    assert "[S02]" not in [r["text"] for r in result["landings"][1]["objects"]]


def test_missing_explicit_svg_marker_is_not_proof_even_if_native_text_matches(tmp_path):
    from scripts.claim_evidence import audit_claims

    result = audit_claims(tmp_path, *plan(), [7], package(tmp_path, marker=""))
    assert not result["errors"]
    assert result["landings"][1]["status"] == "manual_review"
    assert any(row["reason"] == "missing_svg_marker" and row["claim_id"] == "K02"
               and row["slide_number"] == 7 for row in result["manual_review"])


@pytest.mark.parametrize("fault", ["wrong_block", "notes", "hidden", "other_page"])
def test_missing_or_misplaced_qualifier_cannot_be_credited_to_the_page(tmp_path, fault):
    from scripts.claim_evidence import audit_claims

    outline, spec = plan()
    spec["slides"][1]["speaker_notes"] = "仍须人工授权"
    text = {"wrong_block": '<tspan data-block-id="other">仍须人工授权</tspan>',
            "notes": "请核实", "hidden": '<tspan opacity="0">仍须人工授权</tspan>'}
    native = package(tmp_path, qualifier=text.get(fault, "仍须人工授权"))
    if fault == "other_page":
        for run in native["runs"]:
            if "授权" in run["text"]:
                run["slide_number"] = 1
    result = audit_claims(tmp_path, outline, spec, [7], native)
    assert any(all(k in e for k in ("slide 7", "permission", "K02", "S02", "仍须人工授权"))
               for e in result["errors"])
    assert result["landings"][1]["status"] != "mapped"


def test_spec_accepts_structured_evidence_and_rejects_unknown_fields(tmp_path, spec):
    from scripts.validate import validate_spec

    _, sample = plan()
    block = spec["slides"][0]["blocks"][0]
    block["content"] = sample["slides"][0]["blocks"][0]["content"]
    block["evidence"] = sample["slides"][0]["blocks"][0]["evidence"]
    path = tmp_path / "03_spec.json"
    assert not validate_spec(write(path, spec))
    block["evidence"][0]["fake_field"] = 5
    assert any(error.code == "SCHEMA_additionalProperties" and "evidence" in error.path
               for error in validate_spec(write(path, spec)))


def test_pending_outline_still_gets_actionable_diagnostics_from_the_cli(tmp_path, outline, spec):
    from test_e2e_workflow import _run_cli

    outline["approved_by_user"] = False
    write(tmp_path / "02_outline.json", outline)
    run = _run_cli("validate.py", "spec", write(tmp_path / "03_spec.json", spec), "--json")
    assert run.returncode == 1 and not run.stderr
    assert any(e["code"] == "OUTLINE_UNAPPROVED" for e in json.loads(run.stdout)["errors"])


def test_approved_pilot_and_preview_trace_original_pages_and_refuse_disguised_small_print(tmp_path):
    from test_v5_01_build import project, build
    from test_v5_01_gate1 import cli

    deck, design = project(tmp_path, n=7, pilot=[7])
    source = deck / "01_sources"
    source.mkdir(exist_ok=True)
    outline_path = deck / "02_outline.json"
    approved = json.loads(outline_path.read_bytes())
    claims, mappings = plan()
    sources, anchor = [], []
    for page, mapping in zip(claims["slides"], mappings["slides"]):
        n = page["slide_number"]
        claim, = page["required_claims"]
        ref, locator = claim["source_id"], claim["locator"]
        sources.append({"id": ref, "filename": f"{ref}_raw.md"})
        write(source / f"{ref}_raw.md", locator)
        anchor.append(f"{claim['claim_id']} | {locator} | [{ref}]")
        approved["slides"][n-1].update(source_refs=[ref], required_claims=[claim])
        block = mapping["blocks"][0]
        design["slides"][n-1]["blocks"].append({**block, "kind": "text_card"})
        svg = deck / "04_slides" / mapping["output_svg"]
        text = block["content"]["text"]
        extra = (f'<text x="64" y="350" font-size="16" data-text-role="source" '
                 f'data-block-id="{block["block_id"]}">{text}</text>')
        write(svg, svg.read_text(encoding="utf-8").replace("</svg>", extra + "</svg>"))
    write(source / "manifest.json", {"sources": sources})
    write(source / "KEY_FACTS_ANCHOR.md", "\n".join(anchor))
    write(outline_path, approved)
    write(deck / "03_spec.json", design)
    shown = cli(deck, "show-1")
    cli(deck, "approve-1", "--snapshot", shown["snapshot"], "--reply", "同意")
    pilot = build(deck, "--pilot")["claim_evidence"]
    assert [(r["slide_number"], r["status"]) for r in pilot["landings"]] == [(1, "planned"), (7, "mapped")]
    preview = build(deck, "--slides", "7,1")["claim_evidence"]
    assert [(r["slide_number"], r["status"]) for r in preview["landings"]] == [(1, "mapped"), (7, "mapped")]
    write(svg, svg.read_text(encoding="utf-8").replace('font-size="16"', 'font-size="12"'))
    failure = build(deck, "--pilot", ok=False)
    assert any("FM-01" in err and "K02" in err and "slide 7" in err for err in failure["errors"])


def test_an_evidence_block_must_be_unique_on_its_original_page():
    from scripts.claim_evidence import check_claim_plan

    outline, spec = plan()
    spec["slides"][1]["blocks"].append({"block_id": "permission", "content": {"text": "其他说明"}})
    errors = check_claim_plan(outline, spec)
    assert any("slide 7" in e and "permission" in e and "duplicate" in e for e in errors)


def test_ambiguous_native_mapping_remains_manual_even_if_run_appears_to_match(tmp_path):
    from scripts.claim_evidence import audit_claims

    native = package(tmp_path)
    ambiguous = native["runs"][1]
    native["manual_review"].append({**ambiguous, "reason": "unmatched_native_text"})
    result = audit_claims(tmp_path, *plan(), [7], native)
    assert not result["errors"]
    assert result["landings"][1]["status"] == "manual_review"
    assert result["manual_review"][0]["reason"] == "unmatched_native_text"


def test_counts_cannot_replace_the_reported_percentage_or_erase_its_basis():
    from scripts.claim_evidence import check_claim_plan

    outline, design = plan()
    evidence = design["slides"][0]["blocks"][0]["evidence"][0]
    evidence.update(reported_value=336, precision=0)
    assert any("reported_value" in e for e in check_claim_plan(outline, design))
    for key in ("reported_value", "precision", "task", "conflict_status"):
        del evidence[key]
    errors = check_claim_plan(outline, design)
    for key in ("reported_value", "precision", "task", "conflict_status"):
        assert any(key in e for e in errors)


def test_date_separators_do_not_invent_a_ratio():
    from scripts.claim_evidence import check_claim_plan

    outline, design = plan()
    claim = outline["slides"][0]["required_claims"][0]
    claim.update(locator="2026/04/10, 10.8%", numbers=["10.8%"])
    design["slides"][0]["blocks"][0]["evidence"] = [deepcopy(claim)]
    assert not check_claim_plan(outline, design)


@pytest.mark.parametrize("container", ["text", "tspan"])
def test_separate_native_number_objects_are_not_one_large_integer(tmp_path, container):
    from scripts.claim_evidence import audit_claims
    from scripts.native_text import audit_native_text
    from scripts.ppt_master_runtime import convert_svgs_to_native_pptx

    folder = tmp_path / "04_slides"
    folder.mkdir()
    svg = folder / "slide_01.svg"
    texts = ["首周", "通报 10.8%", "336", "3,016", "原始口径待核"]
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                   '<g data-block-id="rate" font-size="16">' +
                   "".join(f'<text x="80" y="{i*44}">{t}</text>' for i, t in enumerate(texts, 1))
                   + '</g></svg>', encoding="utf-8")
    if container == "tspan":
        markup = svg.read_text("utf8").replace("<text ", "<tspan ").replace("</text>", "</tspan>")
        svg.write_text(markup.replace('<g data-block-id', '<text data-block-id').replace('</g>', '</text>'),
                       encoding="utf8")
    pptx = tmp_path / "preview.pptx"
    convert_svgs_to_native_pptx([svg], pptx)
    native = audit_native_text(pptx, [(1, svg)])
    result = audit_claims(tmp_path, *plan(), [1], native)
    assert not result["errors"] and not result["manual_review"]
    assert [r["text"] for r in result["landings"][0]["objects"]] == texts


@pytest.mark.parametrize("qualifier,ok", [
    ('<tspan x="80" y="145">仍须</tspan><tspan x="80" y="170">人工授权</tspan>', True),
    ('<tspan fill="none">仍须人工授权</tspan>', False),
    ('<tspan fill="none"><tspan fill="#111111">仍须人工授权</tspan></tspan>', True),
    ('<tspan fill="transparent">仍须人工授权</tspan>', False),
])
def test_v5_02_qualifier_wrap_and_paint(tmp_path, qualifier, ok):
    from scripts.claim_evidence import audit_claims

    result = audit_claims(tmp_path, *plan(), [7], package(tmp_path, qualifier=qualifier))
    assert bool(result["errors"]) != ok, result["errors"]


def test_v5_02_year_in_wrapped_limitation(tmp_path):
    from scripts.claim_evidence import audit_claims
    outline, spec = plan()
    block = spec["slides"][1]["blocks"][0]
    for item in [outline["slides"][1]["required_claims"][0], block["evidence"][0]]:
        item["limitations"] = ["2025仍须人工授权"]
    block["content"]["text"] = "首次调用外部工具，2025仍须人工授权"
    native = package(tmp_path, qualifier='<tspan x="80" y="145">2025</tspan><tspan x="80" y="170">仍须人工授权</tspan>')
    assert not audit_claims(tmp_path, outline, spec, [7], native)["errors"]
