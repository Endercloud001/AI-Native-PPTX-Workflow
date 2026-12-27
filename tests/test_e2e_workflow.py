"""End-to-end acceptance and contract tests for Issue 08 (SKILL.md, orca.yaml, full 5-stage pipeline)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import docx
import yaml
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt

from scripts.smoke_svg_to_pptx import inspect_native_pptx

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_cli(script_name: str, *args: str | Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, "-X", "utf8", str(REPO_ROOT / "scripts" / script_name), *(str(a) for a in args)]
    return subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_skill_md_progressive_disclosure_and_harness_agnostic() -> None:
    skill_path = REPO_ROOT / "skills" / "ppt-workflow" / "SKILL.md"
    assert skill_path.is_file(), "skills/ppt-workflow/SKILL.md must exist"
    text = skill_path.read_text(encoding="utf-8")
    lines = text.splitlines()

    # Progressive disclosure: keep entry skill concise and delegate deep rules to references/
    assert len(lines) <= 160, f"SKILL.md should stay concise (<=160 lines), got {len(lines)}"
    assert "GATE 1" in text and "02_outline.json" in text
    assert "GATE 2" in text and "03_spec.json" in text
    assert "WAIT for explicit user approval" in text

    # Every referenced progressive-disclosure doc must exist on disk
    for rel_ref in (
        "references/source-research-contract.md",
        "references/svg-authoring-guide.md",
        "references/orca-parallel-guide.md",
        "references/failure-modes-checklist.md",
    ):
        assert rel_ref in text, f"SKILL.md must link {rel_ref}"
        assert (REPO_ROOT / rel_ref).is_file(), f"Missing referenced file: {rel_ref}"

    # Must not hardcode single-Harness internal tool names
    for forbidden in ("invoke_subagent", "mcp__", "antigravity_", "codex_tool", "dsh_tool"):
        assert forbidden not in text, f"SKILL.md must stay Harness-agnostic; found {forbidden!r}"


def test_skill_md_dual_copy_sync_contract() -> None:
    """Keep canonical skills/, .agents/skills/, and .claude/skills/ SKILL.md byte-identical."""
    canonical_path = REPO_ROOT / "skills" / "ppt-workflow" / "SKILL.md"
    agents_path = REPO_ROOT / ".agents" / "skills" / "ppt-workflow" / "SKILL.md"
    claude_path = REPO_ROOT / ".claude" / "skills" / "ppt-workflow" / "SKILL.md"
    assert canonical_path.is_file(), "Missing canonical skills/ppt-workflow/SKILL.md"
    assert agents_path.is_file(), "Missing workspace .agents/skills/ppt-workflow/SKILL.md"
    assert claude_path.is_file(), "Missing workspace .claude/skills/ppt-workflow/SKILL.md"

    # read_text() normalizes CRLF, hiding drift between the three raw files.
    canonical_bytes = canonical_path.read_bytes()
    for mirror in (agents_path, claude_path):
        assert mirror.read_bytes() == canonical_bytes, f"{mirror} must be byte-identical to {canonical_path}"
    content = canonical_bytes.decode("utf-8")
    assert len(content.splitlines()) <= 160

    # Core CLI commands that must stay documented identically in all 3 copies
    required_cli_tokens = (
        "ingest.py",
        "validate.py outline",
        "template_onboard.py",
        "template_onboard.py search",
        "template_onboard.py extract-element",
        "template_onboard.py refresh-brand",
        "validate.py spec",
        "fetch_media.py",
        "generate_assets.py",
        "validate.py svg",
        "build_pptx.py",
        "--no-motion",
        "render_qa.py",
        "validate.py qa",
        "clean.py",
    )
    # 5 stage section headings in strict ascending order
    stage_numbers = (1, 2, 3, 4, 5)
    # Mandatory Gate 1 / Gate 2 / Stage 5, isolation, gate-pause, motion, static_warnings & template reuse
    required_gate_tokens = (
        "Single-Deck Isolation",
        "decks/<other>/",
        "Gate-Pause Discipline",
        "end your turn immediately",
        "GATE 1",
        "02_outline.json",
        "approved_by_user",
        "visual_strategy",
        "GATE 2",
        "03_spec.json",
        "pilot_approved_by_user",
        "WAIT for explicit user approval",
        "web_photo",
        "ai_generate",
        "default_transition",
        "default_animation",
        "animation_stagger",
        "group_animations",
        "data-template-ref",
        "elements_index.json",
        "el_<hash12>.svg",
        "img_<hash12>",
        "small_font_warnings",
        "--copy-assets-to",
        "--asset-href-prefix",
        "--embed-images",
        "--asset-root",
        "--image-hash",
        "static_warnings",
        "--record-review",
        "qa_report.json",
        "--allow-pending",
        "p0_count",
        "passed",
        "00_raw/",
        "Coordinator",
        "Researcher",
        "Art Director",
        "Slide Authors",
        "local_asset",
        "templates/_inbox/",
        "--apply",
        "references/source-research-contract.md",
        "references/svg-authoring-guide.md",
        "references/orca-parallel-guide.md",
        "references/failure-modes-checklist.md",
    )

    for token in required_cli_tokens + required_gate_tokens:
        assert token in content, f"SKILL.md missing contract token: {token}"
    for forbidden in ("invoke_subagent", "mcp__", "antigravity_", "codex_tool", "dsh_tool", "create_goal"):
        assert forbidden not in content, f"SKILL.md must not reference {forbidden!r}"

    sections = re.split(r"^#{2,3}\s+Stage\s+(\d+)\b", content, flags=re.MULTILINE)
    assert tuple(map(int, sections[1::2])) == stage_numbers
    stages = dict(zip(stage_numbers, sections[2::2], strict=True))
    assert r'ingest.py "decks\<slug>\00_raw" --deck "decks\<slug>"' in stages[1]
    assert "01_sources/KEY_FACTS_ANCHOR.md" in stages[1]
    assert r"06_output\pilot.pptx" in stages[3] and "--out-dir" in stages[3]
    for number in (3, 5):
        stage = stages[number]
        assert "Independent Critic" in stage and "fresh" in stage and "read-only" in stage
        assert stage.index("render_qa.py") < stage.index("Pre-Gate Critic Pass")
    assert stages[3].index("Pre-Gate Critic Pass") < stages[3].index("GATE 2 — MANDATORY PAUSE")
    assert stages[5].index("Pre-Gate Critic Pass") < stages[5].index("--record-review")


def test_orca_yaml_shares_venv_and_templates() -> None:
    orca_path = REPO_ROOT / "orca.yaml"
    assert orca_path.is_file(), "Root orca.yaml must exist"
    config = yaml.safe_load(orca_path.read_text(encoding="utf-8"))
    assert isinstance(config, dict)
    shared = config.get("worktreeSharedPaths", [])
    assert ".venv" in shared
    assert "templates" in shared
    assert ".cache" in shared


def test_full_five_stage_e2e_pipeline(tmp_path: Path) -> None:
    # Prepare local source docs (.md + .docx) and a user .pptx template
    inputs_dir = tmp_path / "inputs"
    inputs_dir.mkdir()
    (inputs_dir / "brief.md").write_text(
        "# 项目概述\n本地 AI Native PPTX 工作流支持多格式解析、两道门禁与原生可编辑导出。\n",
        encoding="utf-8",
    )
    doc = docx.Document()
    doc.add_heading("核心指标", level=1)
    doc.add_paragraph("原生矢量对象保留率 100%，全流程无阻塞降级。")
    doc.save(str(inputs_dir / "metrics.docx"))

    tpl_pptx = inputs_dir / "user_tpl.pptx"
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = RGBColor(0xF8, 0xFA, 0xFC)
    bar = slide.shapes.add_shape(1, Inches(0), Inches(0), Inches(13.333), Inches(0.15))
    bar.fill.solid()
    bar.fill.fore_color.rgb = RGBColor(0x1E, 0x3A, 0x8A)
    bar.line.fill.background()
    tb = slide.shapes.add_textbox(Inches(0.8), Inches(0.8), Inches(8), Inches(0.7))
    r = tb.text_frame.paragraphs[0].add_run()
    r.text = "参考模板标题"
    r.font.name = "Microsoft YaHei"
    r.font.size = Pt(28)
    r.font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)
    prs.save(str(tpl_pptx))

    deck_dir = tmp_path / "e2e-deck"
    templates_root = tmp_path / "templates"

    # Stage 1: Ingest local sources
    res = _run_cli("ingest.py", inputs_dir / "brief.md", inputs_dir / "metrics.docx", "--deck", deck_dir)
    assert res.returncode == 0, res.stderr
    assert (deck_dir / "01_sources" / "manifest.json").is_file()

    # Stage 3 prep: Onboard user template
    res = _run_cli(
        "template_onboard.py",
        tpl_pptx,
        "--name",
        "corp-sample",
        "--templates-root",
        templates_root,
    )
    assert res.returncode == 0, res.stderr
    brand = json.loads((templates_root / "corp-sample" / "brand.json").read_text(encoding="utf-8"))

    # Stage 2: Outline + Gate 1 validation
    outline = {
        "schema_version": "1.1",
        "project_slug": "e2e-deck",
        "topic": "端到端工作流自动验收",
        "audience": "研发团队",
        "scenario": "executive_review",
        "language": "zh-CN",
        "target_slide_count": 3,
        "narrative_arc": "封面 -> 核心方案 -> 验收结论",
        "approved_by_user": False,
        "slides": [
            {
                "slide_number": 1,
                "section": "封面",
                "page_type": "cover",
                "action_title": "本地原生 PPTX 工作流端到端实测",
                "key_points": ["原生可编辑 DrawingML 输出"],
                "density": "low",
                "visual_intent": "hero_image",
                "source_refs": ["S01"],
            },
            {
                "slide_number": 2,
                "section": "方案",
                "page_type": "content",
                "action_title": "确定性边界校验确保跨阶段零漂移",
                "key_points": ["资料吸收幂等编号，模板元素拆解复用，原生可编辑导出"],
                "density": "medium",
                "visual_intent": "diagram",
                "source_refs": ["S01"],
            },
            {
                "slide_number": 3,
                "section": "结论",
                "page_type": "summary",
                "action_title": "全流程达成 100% 原生矢量且零阻塞降级",
                "key_points": ["无 Key 自动降级纯矢量，真机出图无 P0 缺陷，原生矢量对象保留率 100%"],
                "density": "low",
                "visual_intent": "chart",
                "source_refs": ["S02"],
            },
        ],
    }
    anchor = deck_dir / "01_sources/KEY_FACTS_ANCHOR.md"
    anchor.write_text("K01 | 原生可编辑导出 | [S01]\nK02 | 原生矢量对象保留率 100% | [S02]\n", encoding="utf8")
    for slide, cid, excerpt, numbers in [
        (outline["slides"][1], "K01", "原生可编辑导出", []),
        (outline["slides"][2], "K02", "原生矢量对象保留率 100%", ["100%"]),
    ]:
        slide["required_claims"] = [dict(claim_id=cid, source_id=slide["source_refs"][0],
            statement=excerpt, locator=excerpt, numbers=numbers, unit="%" if numbers else "",
            time_range="", limitations=[])]
    outline_path = deck_dir / "02_outline.json"
    outline_path.write_text(json.dumps(outline, ensure_ascii=False, indent=2), encoding="utf-8")
    res = _run_cli("validate.py", "outline", outline_path, "--sources-dir", deck_dir / "01_sources")
    assert res.returncode == 0, res.stderr

    shown = _run_cli("approvals.py", "show-1", deck_dir)
    assert shown.returncode == 0, shown.stdout
    assert json.loads(shown.stdout)["status"] == "awaiting_user"
    approved = _run_cli("approvals.py", "approve-1", deck_dir, "--snapshot",
                        json.loads(shown.stdout)["snapshot"], "--reply", "批准大纲")
    assert approved.returncode == 0, approved.stdout

    # Stage 3: Spec referencing onboarded template + image_slot + Gate 2 validation
    element_files = sorted(p.relative_to(templates_root / "corp-sample").as_posix() for p in (templates_root / "corp-sample" / "elements").glob("*.svg"))
    assert element_files, "Expected extracted template elements"
    spec = {
        "schema_version": "1.1",
        "project_slug": "e2e-deck",
        "canvas": {"width_px": 1280, "height_px": 720, "aspect_ratio": "16:9"},
        "theme": {
            "source_type": "user_template",
            "name": "corp-sample",
            "template_dir": "corp-sample",
            "palette": brand["palette"],
            "fonts": brand["fonts"],
        },
        "pilot_slides": [1, 2],
        "pilot_approved_by_user": False,
        "slides": [
            {
                "slide_number": idx,
                "output_svg": f"slide_{idx:02d}.svg",
                "layout_pattern": "standard_card",
                "template_layout_ref": "layouts/layout_01.svg",
                "layout_decision": {"mode": "manual", "layout_id": "standard_card",
                                    "reason": "本地模板第一张样页可容纳一行标题和一行正文"},
                "element_refs": [element_files[0]],
                "action_title": slide_item["action_title"],
                "blocks": [{"block_id": "b1", "kind": "text_card",
                            "content": {"points": slide_item["key_points"]},
                            "evidence": slide_item.get("required_claims", [])}],
                **(
                    {
                        "image_slot": {
                            "prompt": "clean editorial geometric visual",
                            "aspect_ratio": "16:9",
                            "fallback_mode": "vector_only",
                        }
                    }
                    if idx == 1
                    else {}
                ),
                "speaker_notes": f"第 {idx} 页演讲者备注内容。",
            }
            for idx, slide_item in enumerate(outline["slides"], start=1)
        ],
    }
    spec_path = deck_dir / "03_spec.json"
    spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    res = _run_cli(
        "validate.py",
        "spec",
        spec_path,
        "--outline",
        outline_path,
        "--templates-root",
        templates_root,
        "--check-templates",
    )
    assert res.returncode == 0, res.stderr

    # Graceful image-gen fallback with clean env (no keys)
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not any(tok in k.upper() for tok in ("OPENAI_API_KEY", "GEMINI_API_KEY", "PPT_IMAGE_"))
    }
    res = _run_cli("generate_assets.py", deck_dir, "--update-spec", "--json", env=clean_env)
    assert res.returncode == 0, res.stderr
    asset_report = json.loads(res.stdout)
    assert asset_report["status"] == "degraded_to_vector_only"
    assert asset_report["fallback_mode"] == "vector_only"

    # Author pilot SVGs (slides 1 & 2) -> pilot build
    slides_dir = deck_dir / "04_slides"
    slides_dir.mkdir(parents=True, exist_ok=True)

    def write_slide_svg(idx: int, title: str, body: str) -> None:
        svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" width="1280" height="720">
  <rect x="0" y="0" width="1280" height="720" fill="{brand["palette"]["bg_primary"]}" />
  <rect x="0" y="0" width="1280" height="16" fill="{brand["palette"]["accent_primary"]}" />
  <text x="72" y="96" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="34" font-weight="700" fill="{brand["palette"]["text_primary"]}">{title}</text>
  <rect x="72" y="160" width="1136" height="440" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="2" />
  <text data-block-id="b1" x="112" y="240" font-family="Microsoft YaHei, Segoe UI, Arial" font-size="22" fill="#334155">{body}</text>
  <text x="72" y="676" font-family="Consolas, Arial" data-text-role="page_number" font-size="14" fill="#64748B">0{idx} / 03</text>
</svg>'''
        (slides_dir / f"slide_{idx:02d}.svg").write_text(svg, encoding="utf-8")

    write_slide_svg(1, "本地原生 PPTX 工作流端到端实测", "原生可编辑 DrawingML 输出")
    write_slide_svg(2, "确定性边界校验确保跨阶段零漂移", "资料吸收幂等编号，模板元素拆解复用，原生可编辑导出")

    res = _run_cli("build_pptx.py", deck_dir, "--pilot", "--templates-root", templates_root, "--json")
    assert res.returncode == 0, res.stderr
    pilot_report = json.loads(res.stdout)
    assert pilot_report["slide_count"] == 2
    assert pilot_report["is_native_editable"] is True
    landings = pilot_report["claim_evidence"]["landings"]
    assert [row["claim_id"] for row in landings] == ["K01", "K02"]
    assert landings[0]["objects"] and landings[1]["status"] == "planned"

    # Exercise both pauses on temporary fixtures. Only the desktop renderer is live.
    from test_v5_01_review import packet_for, review_data
    from test_v5_01_gate2 import approve_pilot
    pilot = _run_cli("render_qa.py", pilot_report["pptx_path"], "--renderer", "auto", "--json")
    assert pilot.returncode == 0, pilot.stderr
    review = review_data(packet_for(deck_dir))
    review["pages"][1]["anchors"] = [dict(claim_id="K01", block_id="b1", location="正文第一行",
                                        evidence="原生可编辑导出", visible=True)]
    review["planned_anchors"] = [dict(slide_number=3, claim_id="K02", block_id="b1",
                                       evidence="原生矢量对象保留率 100%")]
    path = deck_dir / "review.json"
    path.write_text(json.dumps(review), encoding="utf8")
    result = _run_cli("render_qa.py", deck_dir, "--record-review", "--render-id", review["render_id"],
                      "--review-file", path, "--json")
    assert result.returncode == 0, result.stderr
    approve_pilot(deck_dir)

    # Stage 4: Author remaining slide 3 -> validate all -> full native build
    write_slide_svg(3, "全流程达成 100% 原生矢量且零阻塞降级", "无 Key 自动降级纯矢量，真机出图无 P0 缺陷，原生矢量对象保留率 100%")
    res = _run_cli("validate.py", "svg", slides_dir)
    assert res.returncode == 0, res.stderr

    res = _run_cli("build_pptx.py", deck_dir, "--templates-root", templates_root, "--json")
    assert res.returncode == 0, res.stderr
    build_report = json.loads(res.stdout)
    assert build_report["slide_count"] == 3
    assert build_report["notes_written"] == 3
    assert build_report["is_native_editable"] is True

    deck_pptx = deck_dir / "06_output" / "deck.pptx"
    inspected = inspect_native_pptx(deck_pptx)
    assert inspected["slide_count"] == 3
    assert inspected["is_native_editable"] is True
    assert inspected["total_picture_shapes"] == 0

    # Stage 5: Real-host visual QA rendering (PowerPoint COM / WPS COM / LibreOffice)
    res = _run_cli("render_qa.py", deck_dir, "--renderer", "auto", "--json")
    assert res.returncode == 0, res.stderr
    qa_report = json.loads(res.stdout)
    assert qa_report["purpose"] == "final" and qa_report["build_id"] == build_report["build_id"]
    assert qa_report["schema_version"] == "1.1"
    assert qa_report["status"] == "pending_visual_review"
    result = _run_cli("validate.py", "qa", deck_dir, "--allow-pending", "--json")
    assert result.returncode == 0, result.stdout
    assert qa_report["slide_count"] == 3
    assert len(qa_report["pages"]) == 3
    assert all(p["non_blank"] is True and p["width"] == 1920 and p["height"] == 1080 for p in qa_report["pages"])
    contact_sheet = deck_dir / "05_qa" / qa_report["contact_sheet_path"]
    assert contact_sheet.is_file()
    with Image.open(contact_sheet) as img:
        assert img.width > 0 and img.height > 0


def test_v5_01_legacy_project_rejects_writes(tmp_path):
    deck = tmp_path / "decks" / "old"
    raw = deck / "00_raw"
    raw.mkdir(parents=True)
    (raw / "input.txt").write_text("Updated source", encoding="utf-8")
    (deck / "02_outline.json").write_text('{"schema_version":"1.0"}', encoding="utf-8")
    (deck / "03_spec.json").write_text('{"schema_version":"1.0","slides":[]}', encoding="utf-8")
    (deck / "05_qa").mkdir()
    (deck / "05_qa/qa_report.json").write_text('{"schema_version":"1.0"}', encoding="utf-8")
    before = {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()}
    for script, args in [("clean.py", ["--root", tmp_path, "--deck", "old", "--apply"]),
                         ("ingest.py", [raw, "--deck", deck]),
                         ("generate_assets.py", [deck, "--update-spec"]),
                         ("fetch_media.py", [deck, "--from-spec"])]:
        result = _run_cli(script, *args)
        assert result.returncode and "read-only" in result.stderr, result
        assert before == {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()}
