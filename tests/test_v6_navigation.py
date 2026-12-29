"""Issue #55. Navigation is measured from documents and real --help, not source."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
import re
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
ENTRY = Path("skills/ppt-workflow/SKILL.md")
MIRRORS = [ENTRY, ".agents" / ENTRY, ".claude" / ENTRY]
TOPICS = {
    "references/layout-decision.md": ("layout_decision.py", "--handoff", "--slide"),
    "references/issue-history.md": ("render_qa.py", "--record-review", "--render-id", "--review-file"),
    "references/workflow-commands.md": ("review_packet.py", "--critic", "--isolation", "--author"),
    "references/history-v6.md": ("history.py", "1.1", "1.2"),
    "references/template-preselection.md": ("template_onboard.py preselect", "--calibration"),
    "references/fetch-slots.md": ("fetch_media.py", "--slot-id", "--role"),
    "references/generate-slots.md": ("generate_assets.py", "--slot-id", "--role"),
    "references/candidate-v6.md": ("contract_versions.py init", "1.3", "--outline"),
    "references/trusted-events.md": ("approvals.py approve-1", "--snapshot", "--reply", "--event"),
    "references/critic-dispatch.md": ("review_packet.py", "--can-view", "--observe-file"),
    "references/template-comparison.md": ("--comparison-binding", "--compare-file"),
    "references/typography-pairing.md": ("--font-request", "font_risk.sample"),
    "references/diagram-patterns.md": ("icon_catalog.py search", "icon_catalog.py embed"),
    "references/design-review-checklist.md": ("FM-09", "FM-12"),
}
COMMAND = re.compile(r"scripts[\\/]([\w-]+\.py)([^`\n]*)")
OPTION = re.compile(r"--[\w-]+")


def read_document(path):
    assert (ROOT / path).is_file(), f"Broken link {path}"
    return (ROOT / path).read_text(encoding="utf-8")


def navigation(copies):
    assert len(copies) == 3 and len(set(copies)) == 1, "Mirror drift"
    entry = copies[0].decode("utf-8")
    assert len(entry.splitlines()) <= 160
    assert "制作一份 PPT" in entry
    assert entry.index("references/template-preselection.md") < entry.index("contract_versions.py init")
    assert entry.index("contract_versions.py init") < entry.index("approvals.py show-1")
    for gate in (1, 2):
        assert f"approvals.py approve-{gate} $d --snapshot <id> --reply" in entry
    for gate in (1, 2):
        show, record = f"approvals.py show-{gate}", f"approvals.py approve-{gate}"
        assert show in entry and record in entry and entry.index(show) < entry.index(record)
        between = entry.split(show, 1)[1].split(record, 1)[0]
        assert f"GATE {gate}" in between
        assert "WAIT for explicit user approval" in between, f"Missing pause {gate}"
        assert "end your turn immediately" in between.lower(), f"Missing stop {gate}"
    links = re.findall(r"(?:references|contracts)/[\w./-]+\.(?:md|json)", entry)
    docs = {path: read_document(path) for path in links}
    for topic, tokens in TOPICS.items():
        assert topic in docs, f"Unreachable {topic}"
        assert all(token in docs[topic] for token in tokens), f"Incomplete {topic}"
    for required in ("review_packet.py", "recover_delivery.py", "--for-review",
                     "Independent Critic", "contact_sheet.png", "pages/", "deck.pptx"):
        assert required in entry
    return entry, docs


@lru_cache(None)
def help_options(command):
    script, *args = command.split()
    result = subprocess.run([sys.executable, "-X", "utf8", f"scripts/{script}", *args, "--help"],
                            cwd=ROOT, capture_output=True, encoding="utf8", timeout=60)
    assert result.returncode == 0, (command, result.stderr)
    return set(OPTION.findall(result.stdout))


def command_options(text):
    commands = {}
    for script, tail in COMMAND.findall(text):
        if script == "run_logged.py" and tail.strip():
            commands.setdefault(script, set())
            _, wrapped, tail = tail.split(maxsplit=2)
            script = wrapped + ".py"
        head = tail.strip().split(maxsplit=1)
        command = script
        if head and script in {"approvals.py", "template_onboard.py", "validate.py", "icon_catalog.py"}:
            if re.fullmatch(r"[a-z][\w-]*", head[0]):
                command += " " + head[0]
        commands.setdefault(command, set()).update(OPTION.findall(tail))
    return commands


def check_command(item):
    command, flags = item
    unknown = flags.difference(help_options(command))
    assert not unknown, f"{command} has unknown flags {sorted(unknown)}"


def test_documented_routes_reach_real_cli_help():
    entry, docs = navigation([(ROOT / path).read_bytes() for path in MIRRORS])
    text = "\n".join([entry, *(docs[path] for path in TOPICS)])
    commands = command_options(text)
    for command, flags in {
        "ingest.py": {"--deck"},
        "validate.py outline": {"--sources-dir"},
        "validate.py spec": {"--outline", "--check-templates"},
        "validate.py svg": {"--spec", "--asset-root"},
        "validate.py qa": {"--for-review"},
        "layout_decision.py": {"--slide", "--handoff"},
        "contract_versions.py": {"--outline"},
        "approvals.py approve-1": {"--snapshot", "--reply", "--event"},
        "approvals.py approve-2": {"--snapshot", "--reply", "--event"},
        "template_onboard.py preselect": {"--calibration"},
        "fetch_media.py": {"--slot-id", "--role"},
        "generate_assets.py": {"--slot-id", "--role"},
        "template_onboard.py search": {"--image-hash"},
        "template_onboard.py extract-element": {"--copy-assets-to", "--asset-href-prefix", "--embed-images"},
        "template_onboard.py refresh-brand": {"--json"},
        "build_pptx.py": {"--pilot", "--auto-repair"},
        "review_packet.py": {"--author", "--critic", "--coordinator", "--isolation", "--can-view",
                             "--observe-file", "--inspect", "--comparison-binding", "--compare-file"},
        "render_qa.py": {"--record-review", "--render-id", "--review-file", "--status", "--capture-steps"},
        "template_onboard.py auto-calibrate": {"--template", "--output"},
        "approvals.py show-1": {"--font-request"},
        "icon_catalog.py search": {"--limit"},
        "icon_catalog.py embed": {"--color", "--size"},
        "recover_delivery.py": {"--json"},
        "history.py": set(),
    }.items():
        assert command in commands and flags <= commands[command], (command, flags)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(check_command, commands.items()))
    with pytest.raises(AssertionError, match="unknown flags"):
        check_command(("render_qa.py", {"--render-identifier"}))


@pytest.mark.parametrize("change,reason", [
    ("drift", "Mirror drift"), ("link", "Broken link"), ("gate1", "Missing pause 1"),
    ("gate2", "Missing pause 2"),
])
def test_navigation_rejects_damage_without_editing_skill(change, reason):
    data = (ROOT / ENTRY).read_bytes()
    copies = [data] * 3
    if change == "drift":
        copies[2] += b"\n"
    elif change == "link":
        copies = [data.replace(b"references/layout-decision.md", b"references/missing-route.md")] * 3
    else:
        before, marker, after = data.partition(f"approvals.py show-{change[-1]}".encode())
        copies = [before + marker + after.replace(b"WAIT for explicit user approval", b"", 1)] * 3
    with pytest.raises(AssertionError, match=reason):
        navigation(copies)


def test_registered_render_and_revision_routes():
    entry = read_document(ENTRY)
    assert "revision_directives.json" in entry
    assert "05_qa/<render_id>/" in entry
    pilot, final = entry.split("## Stage 3")[1].split("## Stage 5")
    for stage in (pilot, final):
        before_review = stage.split("Pre-Gate Critic Pass")[0]
        assert "choreography" in before_review and "--capture-steps" in before_review
    assert "allsteps" in pilot.split("GATE 2 — MANDATORY PAUSE")[1]


def test_cold_start_baseline_and_current_routes():
    baseline = subprocess.check_output(["git", "show", f"2337fa4:{ENTRY.as_posix()}"], cwd=ROOT)
    assert (len(baseline), len(baseline.splitlines())) == (14206, 143)
    current = (ROOT / ENTRY).read_bytes().replace(b"\r\n", b"\n")
    assert len(current) < len(baseline) and len(current.splitlines()) < len(baseline.splitlines())
    routes = ("ingest.py", "layout_decision.py", "review_packet.py", "render_qa.py",
              "recover_delivery.py", "history.py")
    for doc, expected in ((baseline, 2), (current, 6)):
        lines = doc.decode().splitlines()
        first = [next((n for n, line in enumerate(lines, 1)
                       if any(script == route for script, _ in COMMAND.findall(line))), None)
                 for route in routes]
        print(len(doc), len(lines), dict(zip(routes, first)))
        assert sum(n is not None for n in first) == expected
