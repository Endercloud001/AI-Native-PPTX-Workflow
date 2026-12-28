"""Check all script imports, including function-local and direct CLI fallbacks."""
import ast
from pathlib import Path
from graphlib import TopologicalSorter

ROOT = Path(__file__).resolve().parents[1] / "scripts"


def edges(root):
    modules = {p.stem: p for p in root.glob("*.py")}
    for name, source in modules.items():
        tree = ast.parse(source.read_text("utf8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            base = getattr(node, "module", None)
            for item in ([base] if base and base != "scripts" else [n.name for n in node.names]):
                target = item.removeprefix("scripts.").split(".")[0]
                if target in modules:
                    yield name, target


def test_script_dependencies():
    imports = set(edges(ROOT))
    graph = TopologicalSorter()
    for src, dest in sorted(imports):
        graph.add(src, dest)
    graph.prepare()  # Includes local imports and CLI fallbacks. No exemptions.
    leaf_dependencies = {
        "project_io": set(), "svg_media": set(), "slide_selection": set(),
        "issue_ledger": {"project_io"}, "project_lock": {"project_io"},
        "slide_inputs": {"project_io"}, "page_export": {"project_io"},
        "native_runs": set(), "media_evidence": {"contract_versions", "project_io"},
        "contract_checks": {"contract_versions", "project_io"},
        "template_layout": {"contract_checks", "project_io", "svg_media", "typeset"},
        "critic_observations": {"issue_ledger", "project_io", "trusted_events"},
    }
    for src, dest in imports:
        if src in leaf_dependencies:
            assert dest in leaf_dependencies[src], (src, dest)
        assert dest not in {"approvals", "migrate_deck", "migrate_slots"}, (src, dest)
        if src in {"plan_validation", "pilot_approval", "outline_approval", "svg_validation"}:
            assert dest not in {"render_qa", "signoff", "validate", "review_packet"}, (src, dest)
        assert dest != "preview", "Production cannot read diagnostic preview state"
        if dest == "build_pptx":
            assert src == "preview", "Use slide_selection for original page numbers"


def test_canonical_implementations():
    owners = {
        "parse_slide_selection": "slide_selection",
        "select_pilot": "template_duties", "pilot_sizes": "template_duties",
        "require_pilot": "template_duties", "measure_duties": "template_duties",
        "file_digest": "project_io", "atomic": "project_io", "write_asset_bytes": "project_io",
        "replace_with_retry": "project_io",
        "verify_cached_generation": "media_evidence", "compute_cache_key": "media_evidence",
        "decode_inline_image": "svg_media", "slide_inputs": "slide_inputs",
        "gate1_record": "outline_approval", "gate2_record": "pilot_approval",
        "validate_outline": "plan_validation", "validate_spec": "plan_validation",
        "load_spec": "plan_validation", "check_layout_plan": "plan_validation",
        "check_template_refs": "contract_checks", "library_root": "contract_checks",
        "verify_source": "template_duties", "rank_layouts": "template_layout",
        "original_svg": "template_onboard", "render_originals": "comparison_evidence",
        "archive_names": "comparison_evidence", "validate_svg": "svg_validation",
        "iter_native_runs": "native_runs", "render_com": "page_export",
        "write_checked_spec": "media_slots", "style_digest": "contract_checks",
        "check_media": "media_evidence", "check_render": "render_evidence",
        "export_pages": "page_export", "load_ledger": "issue_ledger",
        "wps_session": "page_export", "viewer_brief": "critic_packets",
        "_apply_batch": "migration_transaction", "_run_migration": "migration_transaction",
        "_publish_rollback": "migration_transaction", "original_image_digests": "svg_media",
    }
    found = {name: [] for name in owners}
    for source in ROOT.glob("*.py"):
        for node in ast.parse(source.read_text("utf8")).body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in owners:
                found[node.name].append(source.stem)
    assert found == {name: [owner] for name, owner in owners.items()}


def test_only_preview_can_reuse_a_host():
    for path in ROOT.glob("*.py"):
        if path.stem in {"preview", "page_export"}:
            continue
        for node in ast.walk(ast.parse(path.read_text("utf8"))):
            if isinstance(node, ast.Call):
                assert all(k.arg != "wps_export" for k in node.keywords), path
            if isinstance(node, (ast.alias, ast.Attribute)):
                name = node.name if isinstance(node, ast.alias) else node.attr
                assert name not in {"wps_session", "_office_exports"}, path


if __name__ == "__main__":
    test_script_dependencies()
    test_canonical_implementations()
    test_only_preview_can_reuse_a_host()
