"""mise eval:browser: the browser scenario matrix on the real model, judged on the real bot's chat.

The same scenarios the browser stack tier drives with scripted turns
(tests/integration/real/browser, marked browser_scenario) run here against the
model the environment names: DEV_DEFAULT_MODEL=custom with DEV_LLM_BASE_URL,
DEV_LLM_API_KEY and DEV_LLM_MODEL for the OpenCode lane, or the provider keys.
Each scenario's chat lands in --out as <scenario>.jsonl, and index.jsonl /
index.md list scenario, expected, actual, pass/fail, seconds and model cost.
It bills model calls and is not a CI gate. --list names the scenarios and
runs nothing.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess  # nosec B404 -- runs this repo's own scripts with a fixed argv
import sys

_API_ROOT = Path(__file__).resolve().parents[2]
_REPO_ROOT = _API_ROOT.parents[1]
_SCENARIOS = "tests/integration/real/browser"
_MARK = "browser_scenario"
#: Read by the browser tier's conftest: set, the stack calls real models and records here.
_EVAL_OUT = "BROWSER_EVAL_OUT"
#: One of these names a model the run can call.
_MODEL_KEYS = ("DEV_LLM_API_KEY", "OPENROUTER_API_KEY", "OPENAI_API_KEY")
_INDEX = "index.md"
_PYTEST = ["uv", "run", "--group", "backend", "--group", "dev", "pytest", "-c", "pytest.ini"]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mise eval:browser",
        description=(
            "Run the browser scenario matrix on the real model (from env: DEV_LLM_* for the "
            "OpenCode lane, or the provider keys), writing each scenario's chat and an index "
            "to --out. Needs the real services (run through test-services.sh), pnpm, "
            "CHROMIUM_BIN and OBSCURA_BIN, like mise test:python:browser."
        ),
    )
    parser.add_argument("--out", type=Path, help="directory for the transcripts and the index")
    parser.add_argument("--list", action="store_true", help="name the scenarios; run nothing")
    parser.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="NAME",
        help="run only the scenarios whose test name contains NAME (repeatable)",
    )
    return parser


def _collect() -> list[str]:
    """Return every scenario's pytest node id, collected with a fixed argv."""
    command = [*_PYTEST, "--collect-only", "-q", _SCENARIOS, "-m", _MARK]
    listing = subprocess.run(  # nosec B603
        command, cwd=_API_ROOT, check=True, capture_output=True, text=True
    ).stdout
    return [line for line in listing.splitlines() if "::" in line]


def chosen(node_ids: list[str], only: list[str]) -> list[str]:
    """Keep the node ids whose test name contains any of only; all of them when only is empty."""
    if not only:
        return node_ids
    return [node for node in node_ids if any(name in node.rsplit("::", 1)[-1] for name in only)]


def main() -> int:
    args = _parser().parse_args()
    scenarios = chosen(_collect(), args.only)
    if not scenarios:
        _parser().error(f"no scenario name contains any of {args.only}")
    if args.list:
        sys.stdout.write("".join(f"{node}\n" for node in scenarios))
        return 0
    if args.out is None:
        _parser().error("--out is required to run the scenarios")
    if not any(os.environ.get(key) for key in _MODEL_KEYS):
        sys.stderr.write(f"mise eval:browser: no model key in the environment ({_MODEL_KEYS})\n")
        return 2
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    command = [
        "bash",
        str(_REPO_ROOT / "scripts" / "ci" / "test-services.sh"),
        "exec",
        "--",
        "bash",
        str(_REPO_ROOT / "scripts" / "dev" / "test-one.sh"),
        "-m",
        _MARK,
        "-p",
        "no:randomly",
        *scenarios,
    ]
    env = {**os.environ, _EVAL_OUT: str(out)}
    code = subprocess.run(command, cwd=_API_ROOT, env=env, check=False).returncode  # nosec B603
    index = out / _INDEX
    if index.exists():
        sys.stdout.write(index.read_text())
    return code


if __name__ == "__main__":
    sys.exit(main())
