#!/usr/bin/env python3
"""Staleness watchdog for per-file-ignores entries — RUF100, but for config.

Inline noqas clean themselves up: RUF100 fails the build the moment a
directive masks nothing. Config-file exemptions have no such watchdog — if a
framework contract disappears (a decorator stops requiring an argument, an
upstream ships types), the per-file-ignores entry just sits there masking
nothing, forever. This check closes that loop.

For every concrete entry in ``[tool.ruff.lint.per-file-ignores]`` it re-runs
the rule with ruff's ``--isolated`` mode (which drops pyproject.toml entirely,
so the exemption under test is not applied). Zero findings means the entry
masks nothing and must be deleted; removals always pass the why-check.

Pattern globs (``**/tests/**`` …) are skipped deliberately: they are category
policy ("tests may use asserts"), not per-file debt, and cannot be classified
by single-path reruns.

Requires ``uv`` (runs the ruff the lint group locks). Stdlib otherwise.

Usage::

    python3 tools/lints/check_ignore_staleness.py
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from _common import Violation, report_rule

RULE = "ignore-staleness"
WHY = (
    "a per-file-ignores entry that masks nothing is silent rot \u2014 inline noqas "
    "are policed by RUF100; config exemptions are policed here"
)
DOC = "tools/lints/README.md#suppression-hygiene"

_HERE = Path(__file__).resolve().parent
REPO_ROOT = _HERE.parents[1]
PYPROJECT = REPO_ROOT / "pyproject.toml"

# The ruff the root pyproject's lint group locks, as every other ruff runs.
_RUFF_UV = [
    "uv",
    "run",
    "--frozen",
    "--no-build",
    "--isolated",
    "--only-group",
    "lint",
    "ruff",
    "check",
    "--no-cache",
    "--output-format",
    "concise",
]


def _ruff_cmd() -> list[str]:
    """Use the sibling ruff binary when already running inside the lint group venv (skips 48x uv builds)."""
    if "UV_PROJECT" not in os.environ:
        sibling = Path(sys.executable).parent / "ruff"
        if sibling.is_file():
            return [str(sibling), "check", "--no-cache", "--output-format", "concise"]
    return _RUFF_UV


_RUFF = _ruff_cmd()
_KEY_RE = re.compile(r'^"([^"]+)"\s*=\s*\[([^\]]*)\]\s*(?:#.*?)?$')


@dataclass(frozen=True)
class Entry:
    glob: str
    rule: str


def concrete_entries() -> list[Entry]:
    """Every per-file-ignores entry on a literal file path (no wildcards)."""
    out: list[Entry] = []
    lines = PYPROJECT.read_text(encoding="utf-8").splitlines()
    start = next(
        i for i, ln in enumerate(lines) if ln.strip() == "[tool.ruff.lint.per-file-ignores]"
    )
    for i in range(start + 1, len(lines)):
        if lines[i].startswith("["):
            break
        m = _KEY_RE.match(lines[i].strip())
        if m and "*" not in m.group(1):
            for rule in m.group(2).split(","):
                rule = rule.strip().strip('"')
                if rule:
                    out.append(Entry(m.group(1), rule))
    return out


_FINDING_RE = re.compile(r"^\S+:\d+:\d+: [A-Z]+\d+")

# Ruff colourizes even into a pipe when FORCE_COLOR/CLICOLOR_FORCE is set, and
# agent runners and terminal wrappers set it globally. The ANSI codes land
# mid-token ("\x1b[1mpath\x1b[0m\x1b[36m:\x1b[0m618"), so _FINDING_RE stops
# matching and EVERY entry reads as "masks nothing" — a guardrail that tells you
# to delete live suppressions. Colour must be REMOVED from the environment, not
# set to "0": ruff treats the variable's presence as the switch, so FORCE_COLOR=0
# still colours. NO_COLOR alone does not win against it either.
_RUFF_ENV = {k: v for k, v in os.environ.items() if k not in {"FORCE_COLOR", "CLICOLOR_FORCE"}} | {
    "NO_COLOR": "1"
}


def fires(entry: Entry) -> bool:
    """Return True when the rule still fires somewhere in the file WITHOUT the exemption.

    Runs against a temp copy of pyproject.toml with only THIS entry stripped,
    so every other setting (line-length, target-version, select, sibling
    entries) stays exactly as configured — config-faithful, unlike --isolated,
    which drops the repo config wholesale and misjudges settings-dependent rules.
    """
    path = REPO_ROOT / entry.glob
    if not path.exists():
        return True  # vanished files are reported as live so humans look at them
    source = PYPROJECT.read_text(encoding="utf-8")
    pattern = re.compile(
        rf'^"{re.escape(entry.glob)}"\s*=\s*\[[^\]]*"{re.escape(entry.rule)}"[^\]]*\](?:\s*#.*)?$',
        re.MULTILINE,
    )
    stripped = pattern.sub("", source)
    if stripped == source:
        return True  # could not strip the entry — treat as live, never false-delete
    # Ruff treats a config file as pyproject-style ([tool.ruff] wrapped) ONLY
    # when it is literally named pyproject.toml — any other name must carry
    # bare settings. Name it right, then clean up the whole temp dir.
    tmpdir = tempfile.mkdtemp()
    tmp_path = Path(tmpdir) / "pyproject.toml"
    tmp_path.write_text(stripped, encoding="utf-8")
    try:
        r = subprocess.run(
            [*_RUFF, "--config", str(tmp_path), "--select", entry.rule, str(path)],
            capture_output=True,
            text=True,
            check=False,
            env=_RUFF_ENV,
        )  # nosec B603 -- argv is a constant list plus our own resolved paths; nothing user-controlled
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    # ruff exits 0 (clean) or 1 (findings); anything else is ruff itself
    # failing (uvx could not build its environment, bad config). Treating that
    # as "no findings" reported a live entry as stale on a runner whose uv
    # cache was root-owned. Fail loud instead.
    # concise output: one "path:line:col: RULE msg" line per finding. Success
    # also prints to stdout ("All checks passed!"), so match finding shapes only.
    found = any(_FINDING_RE.match(line) for line in r.stdout.splitlines())
    # uv exits 1 too when it cannot start ruff (no lockfile), so 1 without a finding is a failure.
    if r.returncode not in (0, 1) or (r.returncode == 1 and not found):
        raise RuntimeError(f"ruff failed (exit {r.returncode}) on {path}: {r.stderr.strip()}")
    return found


def main(argv: list[str]) -> int:
    del argv
    entries = concrete_entries()
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(zip(entries, ex.map(fires, entries)))

    stale = [e for e, live in results if not live]
    violations = [
        Violation(
            path=PYPROJECT,
            line=0,
            detail=f'"{e.glob}" = ["{e.rule}"] masks nothing anymore',
            fix="delete this entry — the rule no longer fires in the file",
        )
        for e in stale
    ]
    # locate real line numbers for clickable failures
    if stale:
        lines = PYPROJECT.read_text(encoding="utf-8").splitlines()
        located: list[Violation] = []
        for v in violations:
            needle = v.detail.split(" masks")[0].split(" =")[0]
            for i, ln in enumerate(lines):
                if ln.strip().startswith(needle):
                    located.append(Violation(v.path, i + 1, v.detail, v.fix))
                    break
            else:
                located.append(v)
        violations = located

    if violations:
        report_rule(RULE, WHY, DOC, violations)
        print(f"\n{len(violations)} stale escape hatch(es) — delete them.", file=sys.stderr)
        return 1

    print(f"{RULE}: OK — {len(entries)} per-file entr(ies), all still load-bearing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
