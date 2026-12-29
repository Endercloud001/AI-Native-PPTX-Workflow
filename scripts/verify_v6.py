"""Run the complete pytest suite in disjoint local shards; keep COM tests together."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import os
import subprocess
import sys
import time
from secrets import token_hex
from contextlib import nullcontext

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))
from scripts.project_lock import exclusive
DESKTOP_TESTS = {f"tests/test_{name}.py" for name in (
    "v7_steps_host", "build_pptx", "render_qa", "e2e_workflow", "v6_defaults", "v5_01_render",
    "v5_02_numeric", "v5_02_contrast", "v5_04_generated_main", "v5_04_migrate_slots",
)}

GROUPS = [
    "build_pptx render_qa v5_02_numeric e2e_workflow smoke_svg_to_pptx v6_defaults",
    "v5_01_build v5_01_gate1 v5_01_gate2 v5_01_source_audit",
    "v5_01_final v5_01_recovery v5_01_render v5_01_signoff",
    "v5_01_review v5_01_issue_history",
    "v5_02_claim_evidence v5_02_contrast v5_02_density v5_02_native_text",
    "v5_03_*", "v5_04_fetch* v5_04_generate* v5_04_media*",
    "v5_04_migrate* v5_04_publish* v5_04_refresh*",
    "v5_04_release* v5_04_source* v5_04_template* v5_04_upgrade*",
    "v5_05_handoff", "v5_05_composition v5_05_density* v5_05_motion*",
    "v6_coverage", "v6_story v6_pilot v6_template_comparison v6_release",
    "v6_critic* v6_events v6_history v6_read* v6_receipts v6_ready",
    "v7_steps_host",
    "validate clean ingest template_onboard", "fetch_media generate_assets",
]


def jobs():
    files = set(ROOT.glob("tests/test*.py"))
    groups = []
    for group in GROUPS:
        batch = sorted({p for key in group.split() for p in ROOT.glob(f"tests/test_{key}.py")})
        if not batch or not set(batch) <= files:
            raise ValueError(f"Empty or overlapping group: {group}")
        groups.append(batch)
        files.difference_update(batch)
    if files:
        groups.append(sorted(files))
    return [[path.relative_to(ROOT).as_posix() for path in batch] for batch in groups]


def new_run():
    # Registered historical tools still use MAX_PATH-limited Windows calls.
    cache = Path(os.environ.get("PPT_VERIFY_CACHE") or ROOT / ".cache").resolve()
    while True:
        root = cache / token_hex(3)
        try:
            root.mkdir(parents=True)
        except FileExistsError:
            continue
        return root


def run(index, batch, log=None):
    log = log or new_run()
    tmp = log / f"t{index}"
    tmp.mkdir(exist_ok=True, parents=True)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1",
               TEMP=str(tmp), TMP=str(tmp), TMPDIR=str(tmp), LOCALAPPDATA=str(tmp))
    env.pop("V6_TEST_HOST", None)
    cmd = [sys.executable, "-m", "pytest", "-q", "-ra", "--tb=short", *batch,
           "--basetemp", str(log / str(index)), "-o", f"cache_dir={tmp / 'pytest'}",
           "--junitxml", str(log / f"{index}.xml")]
    # Only one WPS/PowerPoint integration group may own the desktop at a time.
    desktop = exclusive(Path.home() / ".cache/ppt-workflow/desktop.lock",
                        operation=f"desktop batch {index}", timeout=1800)
    with desktop if DESKTOP_TESTS.intersection(batch) else nullcontext():
        started = time.monotonic()
        with (log/f"{index}.log").open("w", encoding="utf8") as output:
            result = subprocess.run(cmd, cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT)
    record = dict(batch=index, command=cmd[1:], status=result.returncode, seconds=round(time.monotonic()-started, 2))
    (log/f"{index}.json").write_text(json.dumps(record), encoding="utf8")
    print(index, result.returncode, record["seconds"], flush=True)
    return result.returncode


if __name__ == "__main__":
    log = new_run()
    print(log, flush=True)
    batches = jobs()
    requested = list(map(int, sys.argv[1:])) or list(range(len(batches)))
    if len(set(requested)) != len(requested) or any(i not in range(len(batches)) for i in requested):
        raise ValueError("Expected distinct valid batch numbers")
    with ThreadPoolExecutor(max_workers=14) as pool:
        codes = list(pool.map(run, requested, [batches[n] for n in requested], [log] * len(requested)))
    sys.exit(int(any(codes)))
