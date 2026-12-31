"""Architecture invariants for V7.2: clean DAG, read-only vendored engine, 3-way SKILL.md, slim budgets."""
from __future__ import annotations

import ast
import importlib
from pathlib import Path
import subprocess

from scripts.ppt_master_runtime import REPO_ROOT

FORBIDDEN_HARNESS_TOKENS = (
    "invoke_subagent",
    "run_command",
    "create_goal",
    "mcp__",
    "AskUserQuestion",
    "TodoWrite",
)


def _script_files() -> list[Path]:
    return sorted(p for p in (REPO_ROOT / "scripts").glob("*.py") if p.is_file())


def test_zero_circular_imports() -> None:
    files = _script_files()
    names = {p.stem for p in files}
    graph: dict[str, set[str]] = {n: set() for n in names}

    for path in files:
        mod = path.stem
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("scripts."):
                        target = alias.name.split(".")[1]
                        if target in names and target != mod:
                            graph[mod].add(target)
            elif isinstance(node, ast.ImportFrom):
                if node.module and node.module.startswith("scripts."):
                    target = node.module.split(".")[1]
                    if target in names and target != mod:
                        graph[mod].add(target)
                elif node.module == "scripts" or node.level == 1:
                    for alias in node.names:
                        if alias.name in names and alias.name != mod:
                            graph[mod].add(alias.name)

    state: dict[str, int] = {}
    cycle: list[str] = []

    def dfs(node: str, stack: list[str]) -> bool:
        state[node] = 1
        for nxt in sorted(graph[node]):
            if state.get(nxt) == 1:
                cycle.extend(stack[stack.index(nxt) :] + [nxt])
                return True
            if state.get(nxt, 0) == 0 and dfs(nxt, stack + [nxt]):
                return True
        state[node] = 2
        return False

    for node in sorted(names):
        if state.get(node, 0) == 0:
            assert not dfs(node, [node]), f"Circular import detected: {' -> '.join(cycle)}"

    for path in files:
        if path.stem != "__init__":
            importlib.import_module(f"scripts.{path.stem}")


def test_third_party_ppt_master_untouched() -> None:
    diff = subprocess.run(
        ["git", "diff", "v7.1-legacy", "--", "third_party/ppt_master"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert diff.stdout.strip() == "", f"third_party/ppt_master was modified:\n{diff.stdout}"
    status = subprocess.run(
        ["git", "status", "--porcelain", "--", "third_party/ppt_master"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert status.stdout.strip() == "", f"Untracked/dirty files in third_party/ppt_master:\n{status.stdout}"


def test_three_way_skill_md_identical_and_compact() -> None:
    canonical = REPO_ROOT / "skills" / "ppt-workflow" / "SKILL.md"
    mirrors = [
        REPO_ROOT / ".agents" / "skills" / "ppt-workflow" / "SKILL.md",
        REPO_ROOT / ".claude" / "skills" / "ppt-workflow" / "SKILL.md",
    ]
    raw = canonical.read_bytes()
    text = raw.decode("utf-8")
    lines = text.splitlines()
    assert len(lines) <= 120, f"SKILL.md has {len(lines)} lines (> 120)"
    for mirror in mirrors:
        assert mirror.read_bytes() == raw, f"Mirror out of sync: {mirror}"
    for token in FORBIDDEN_HARNESS_TOKENS:
        assert token not in text, f"Forbidden harness-specific token {token!r} in SKILL.md"


def test_v72_slimming_budgets() -> None:
    scripts = _script_files()
    total_lines = sum(len(p.read_text(encoding="utf-8").splitlines()) for p in scripts)
    assert len(scripts) <= 16, f"Too many script files: {len(scripts)} > 16"
    assert total_lines <= 9500, f"Too many script lines: {total_lines} > 9500"

    contract_files = [p for p in (REPO_ROOT / "contracts").rglob("*") if p.is_file()]
    assert len(contract_files) == 1 and contract_files[0].name == "spec.schema.json"

    ref_files = [p for p in (REPO_ROOT / "references").glob("*.md") if p.is_file()]
    assert len(ref_files) <= 6, f"Too many reference docs: {len(ref_files)} > 6"
