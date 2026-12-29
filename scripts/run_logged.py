"""Run a workflow JSON command and preserve raw streams before decoding.

Example: python scripts/run_logged.py LOG_DIR recover_delivery DECK --json
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


def run_json(command, directory):
    """One fresh directory per invocation. Never put command arguments in the log."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    stdout = directory / "stdout"
    with stdout.open("xb") as out, (directory / "stderr").open("xb") as err:
        code = subprocess.run(command, stdout=out, stderr=err,
                              env=dict(os.environ, PYTHONUTF8="1")).returncode
    (directory / "process.json").write_text(json.dumps({"exit_code": code}), encoding="utf8")
    result = json.loads(stdout.read_bytes())
    if not isinstance(result, (dict, list)):
        raise ValueError("Expected an object or array")
    return code, result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log_dir", type=Path)
    parser.add_argument("script", choices=sorted(p.stem for p in Path(__file__).parent.glob("*.py")
                                                 if p.stem != "run_logged"))
    parser.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    script = Path(__file__).with_name(args.script + ".py")
    try:
        code, value = run_json([sys.executable, "-B", str(script), *args.args], args.log_dir)
    except (OSError, ValueError) as exc:
        print(f"{args.log_dir}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(value, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
