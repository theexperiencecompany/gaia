#!/usr/bin/env python3
"""baselines.py — the ratchet baselines, which only ever shrink.

A ratchet baseline records the violations that predate a gate. Every one of
them documents the same contract: fixing an entry deletes its line, and adding
one is a founder's decision, not an author's. Nothing enforced the second half,
so a baseline could grow inside any PR that also touched the code (the brief
stack added api-shape-twins lines that way). This script is that half.

Subcommands:
    growth [--base REV]
        Fail when this change adds an entry to a ratchet baseline, or loosens a
        bound one records, unless the comment block directly above the entry
        (or above the run of entries it opens) carries an approval written in
        this same change:

            # growth approved by <github-login> on YYYY-MM-DD: <reason>

        The baselines: every scripts/ci/baselines/*.txt, tools/lints/*_baseline.txt
        and apps/api/tests/meta/*_baseline.txt, and every module-level *ALLOWLIST*
        literal in tools/lints/*.py. An entry is a non-blank, non-comment line (a
        deferred-until= field is not part of it, since renewing a deferral is the
        documented process). Two entry shapes carry a bound rather than a fact:
        squirrel's `score:<category>=<n>` is a floor (lowering it loosens), and an
        allowlist dict's int value is a ceiling (raising it loosens). A baseline
        file or allowlist that did not exist at the base is a new gate's seed and
        is not growth.

Env contract: GAIA_PR_BASE or GITHUB_BASE_REF (through `changes.sh base-rev`,
which falls back to master locally); --base overrides it. Needs the base
commit in the clone (fetch-depth: 0 on CI). Exit: 0 nothing grew unapproved,
1 an entry grew without an approval, 2 usage.
"""

from __future__ import annotations

import argparse
import ast
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date
import os
from pathlib import Path
import re
import subprocess
import sys

from lib.github import GitHub, GitHubError, ci_event
from lib.org_approval import (
    APPROVE_COMMAND,
    IgnoreEscape,
    find_new_ignores,
    resolve_pr_numbers,
    verify_prs_org_approved,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CHANGES_SCRIPT = REPO_ROOT / "scripts" / "ci" / "changes.sh"

LINE_BASELINE_GLOBS = (
    "scripts/ci/baselines/*.txt",
    "tools/lints/*_baseline.txt",
    "apps/api/tests/meta/*_baseline.txt",
)
ALLOWLIST_MODULE_GLOB = "tools/lints/*.py"
WORKFLOW_GLOB = ".github/workflows/*.yml"
# Speed, timeout, and memory ceiling dicts whose values may only tighten without founder approval.
SPEED_BUDGET_TARGETS: tuple[tuple[str, str, bool, bool], ...] = (
    # (repo-relative path, variable name, new_key_is_growth, removed_key_is_growth)
    # Adding a new key to BUDGET_SECONDS tightens monitoring; raising or removing an existing one loosens it.
    ("scripts/ci/lib/ci_speed.py", "BUDGET_SECONDS", False, True),
    # Adding a new job to LONGER loosens the 20-minute ceiling, so both new keys and raised values are growth.
    ("scripts/ci/tests/test_workflow_time_limits.py", "LONGER", True, False),
    # Adding a new key to MEMORY_BUDGETS tightens monitoring; raising or removing an existing one loosens it.
    ("scripts/ci/lib/memory_budgets.py", "MEMORY_BUDGETS", False, True),
    # Adding a route or metric to web_perf_budgets tightens monitoring; raising or removing one loosens it.
    ("scripts/ci/lib/web_perf_budgets.py", "WEB_JS_BUDGETS_KB", False, True),
    ("scripts/ci/lib/web_perf_budgets.py", "WEB_CSS_BUDGETS_KB", False, True),
    ("scripts/ci/lib/web_perf_budgets.py", "WEB_RUNTIME_BUDGETS", False, True),
    ("scripts/ci/lib/web_perf_budgets.py", "WEB_DEV_BUDGETS", False, True),
)
# Ban lists whose entries may only grow without founder approval (removing a banned dependency loosens the gate).
BANLIST_TARGETS: tuple[tuple[str, str], ...] = (
    ("scripts/ci/lib/web_perf_budgets.py", "WEB_FORBIDDEN_LANDING_SOURCES"),
    ("scripts/ci/lib/web_perf_budgets.py", "WEB_FORBIDDEN_APP_SOURCES"),
    ("scripts/ci/lib/web_perf_budgets.py", "WEB_FORBIDDEN_CHAT_SOURCES"),
    ("scripts/ci/lib/web_perf_budgets.py", "WEB_FORBIDDEN_LANDING_CSS"),
)
ALLOWLIST_NAME_MARKER = "ALLOWLIST"
DEFERRAL_PREFIX = "deferred-until="
SCORE_FLOOR = re.compile(r"^(?P<key>score:[^=]+)=(?P<score>\d+)$")
YAML_KEY_LINE = re.compile(r"^(?P<indent> *)(?P<key>[A-Za-z0-9_-]+):\s*(?P<rest>.*)$")
YAML_INT = re.compile(r"^(?P<minutes>\d+)\s*(?:#.*)?$")
APPROVAL = re.compile(
    r"^#:?\s*growth approved by (?P<approver>[A-Za-z0-9-]+) on (?P<date>\d{4}-\d{2}-\d{2}): (?P<reason>\S.*)$"
)
APPROVAL_FORMAT = "# growth approved by <github-login> on YYYY-MM-DD: <reason>"


@dataclass(frozen=True)
class Entry:
    """One baseline entry; slack grows as the entry loosens (0 for a plain fact)."""

    key: str
    line: int
    slack: int | float
    shown: str


@dataclass(frozen=True)
class Growth:
    path: str
    entry: Entry
    was: Entry | None
    removed: bool = False

    def message(self) -> str:
        if self.removed and self.was is not None:
            return f"baseline budget removed `{self.was.shown}`"
        if self.was is None:
            return f"new baseline entry `{self.entry.shown}`"
        return f"baseline bound loosened: `{self.was.shown}` -> `{self.entry.shown}`"


def _is_entry_line(text: str) -> bool:
    stripped = text.strip()
    return bool(stripped) and not stripped.startswith("#")


def _line_entry(text: str, line: int) -> Entry:
    fields = [field for field in text.strip().split("\t") if not field.startswith(DEFERRAL_PREFIX)]
    key = "\t".join(fields)
    floor = SCORE_FLOOR.match(key)
    if floor:
        return Entry(floor["key"], line, -int(floor["score"]), key)
    return Entry(key, line, 0, key)


def line_entries(source: str) -> list[Entry]:
    """Read a line baseline: one entry per non-blank, non-comment line."""
    return [
        _line_entry(text, number)
        for number, text in enumerate(source.splitlines(), start=1)
        if _is_entry_line(text)
    ]


def _literal(node: ast.expr, path: str) -> object:
    try:
        return ast.literal_eval(node)
    except ValueError as err:
        raise SystemExit(
            f"baselines.py: {path}:{node.lineno} is not a literal ({err}); "
            "an allowlist must be one so its growth can be read"
        ) from err


def _allowlist_values(tree: ast.Module) -> Iterator[tuple[str, ast.expr]]:
    for statement in tree.body:
        target: ast.expr | None = None
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target = statement.targets[0]
        elif isinstance(statement, ast.AnnAssign):
            target = statement.target
        value = statement.value if isinstance(statement, ast.Assign | ast.AnnAssign) else None
        if (
            not isinstance(target, ast.Name)
            or ALLOWLIST_NAME_MARKER not in target.id
            or value is None
        ):
            continue
        if isinstance(value, ast.Call) and len(value.args) == 1 and not value.keywords:
            value = value.args[0]
        yield target.id, value


def allowlist_entries(source: str, path: str) -> dict[str, list[Entry]]:
    """Read every module-level *ALLOWLIST* literal, by name; a dict's int value is a ceiling."""
    allowlists: dict[str, list[Entry]] = {}
    for name, value in _allowlist_values(ast.parse(source, filename=path)):
        entries: list[Entry] = []
        if isinstance(value, ast.Dict):
            for key_node, value_node in zip(value.keys, value.values, strict=True):
                if key_node is None:
                    raise SystemExit(
                        f"baselines.py: {path}:{value.lineno} {name} unpacks a mapping"
                    )
                key = repr(_literal(key_node, path))
                bound = _literal(value_node, path)
                if isinstance(bound, int) and not isinstance(bound, bool):
                    entries.append(
                        Entry(f"{name}[{key}]", key_node.lineno, bound, f"{key}: {bound}")
                    )
                else:
                    shown = f"{key}: {bound!r}"
                    entries.append(Entry(f"{name}[{shown}]", key_node.lineno, 0, shown))
        elif isinstance(value, ast.Set | ast.List | ast.Tuple):
            for element in value.elts:
                shown = repr(_literal(element, path))
                entries.append(Entry(f"{name}[{shown}]", element.lineno, 0, shown))
        else:
            raise SystemExit(
                f"baselines.py: {path}:{value.lineno} {name} is not a set, list, tuple or dict"
            )
        allowlists[name] = entries
    return allowlists


def _approvals_above(lines: list[str], index: int, base_comments: set[str]) -> bool:
    """Whether the comment block ending at lines[index] holds an approval new to this change."""
    while index >= 0 and lines[index].strip().startswith("#"):
        comment = lines[index].strip()
        match = APPROVAL.match(comment)
        if match and comment not in base_comments:
            try:
                date.fromisoformat(match["date"])
            except ValueError as err:
                raise SystemExit(
                    f"baselines.py: approval {comment!r} has no valid date ({err})"
                ) from err
            return True
        index -= 1
    return False


def approved(
    lines: list[str], entry: Entry, base_comments: set[str], *, skip_entry_run: bool
) -> bool:
    """Whether an approval sits above the entry, or above the run of entry lines it belongs to."""
    index = entry.line - 2
    if skip_entry_run:
        while index >= 0 and _is_entry_line(lines[index]):
            index -= 1
    return _approvals_above(lines, index, base_comments)


def _numeric_expr(node: ast.expr, path: str) -> float:
    """Evaluate a numeric literal or simple product (e.g. `10.5 * 60`) without losing precision."""
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, int | float)
        and not isinstance(node.value, bool)
    ):
        return float(node.value)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
        return _numeric_expr(node.left, path) * _numeric_expr(node.right, path)
    raise SystemExit(
        f"baselines.py: {path}:{node.lineno} budget value must be a number or `a * b` expression"
    )


def _eval_str_expr(node: ast.expr, constants: dict[str, str]) -> str | None:
    """Resolve string literals, module string constants, and f-strings to their runtime value."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id in constants:
        return constants[node.id]
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for piece in node.values:
            if isinstance(piece, ast.Constant) and isinstance(piece.value, str):
                parts.append(piece.value)
            elif isinstance(piece, ast.FormattedValue) and piece.format_spec is None:
                inner = _eval_str_expr(piece.value, constants)
                if inner is None:
                    return None
                parts.append(repr(inner) if piece.conversion == ord("r") else inner)
            else:
                return None
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _eval_str_expr(node.left, constants)
        right = _eval_str_expr(node.right, constants)
        if left is not None and right is not None:
            return left + right
    return None


def _module_str_constants(tree: ast.Module) -> dict[str, str]:
    constants: dict[str, str] = {}
    for statement in tree.body:
        target: ast.expr | None = None
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target = statement.targets[0]
        elif isinstance(statement, ast.AnnAssign):
            target = statement.target
        value = statement.value if isinstance(statement, ast.Assign | ast.AnnAssign) else None
        if isinstance(target, ast.Name) and value is not None:
            resolved = _eval_str_expr(value, constants)
            if resolved is not None:
                constants[target.id] = resolved
    return constants


def _budget_key(node: ast.expr, source: str, constants: dict[str, str]) -> str:
    """Stable key identity for a budget dict entry (resolves constants and f-strings)."""
    resolved = _eval_str_expr(node, constants)
    if resolved is not None:
        return repr(resolved)
    try:
        return repr(ast.literal_eval(node))
    except ValueError:
        return ast.get_source_segment(source, node) or ast.dump(node)


def speed_budget_entries(source: str, path: str, var_name: str) -> dict[str, list[Entry]]:
    """Read a module-level speed/timeout ceiling dict (e.g. BUDGET_SECONDS, LONGER)."""
    tree = ast.parse(source, filename=path)
    constants = _module_str_constants(tree)
    for statement in tree.body:
        target: ast.expr | None = None
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target = statement.targets[0]
        elif isinstance(statement, ast.AnnAssign):
            target = statement.target
        value = statement.value if isinstance(statement, ast.Assign | ast.AnnAssign) else None
        if (
            not isinstance(target, ast.Name)
            or target.id != var_name
            or not isinstance(value, ast.Dict)
        ):
            continue
        entries: list[Entry] = []
        for key_node, val_node in zip(value.keys, value.values, strict=True):
            if key_node is None:
                continue
            key = _budget_key(key_node, source, constants)
            bound = _numeric_expr(val_node, path)
            shown_bound = int(bound) if bound.is_integer() else bound
            entries.append(
                Entry(f"{var_name}[{key}]", key_node.lineno, bound, f"{key}: {shown_bound}")
            )
        return {var_name: entries}
    return {}


def banlist_entries(source: str, path: str, var_name: str) -> dict[str, list[Entry]]:
    """Read a module-level sequence of banned entries (strings or `(label, pattern)` pairs)."""
    tree = ast.parse(source, filename=path)
    for statement in tree.body:
        target: ast.expr | None = None
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target = statement.targets[0]
        elif isinstance(statement, ast.AnnAssign):
            target = statement.target
        value = statement.value if isinstance(statement, ast.Assign | ast.AnnAssign) else None
        if (
            not isinstance(target, ast.Name)
            or target.id != var_name
            or not isinstance(value, ast.Tuple | ast.List | ast.Set)
        ):
            continue
        entries: list[Entry] = []
        for element in value.elts:
            lit = _literal(element, path)
            label = lit[0] if isinstance(lit, tuple) and lit else lit
            shown = repr(label)
            entries.append(Entry(f"{var_name}[{shown}]", element.lineno, 0, shown))
        return {var_name: entries}
    return {}


def _parse_yaml_key(raw: str) -> tuple[int, str, str] | None:
    stripped = raw.strip()
    if not stripped or stripped.startswith("#"):
        return None
    match = YAML_KEY_LINE.match(raw)
    if not match:
        return None
    return (
        len(raw) - len(raw.lstrip(" ")),
        str(match["key"]),
        str(match["rest"]).split("#", 1)[0].strip(),
    )


def _timeout_entry(job: str, line_no: int, rest: str) -> Entry | None:
    int_match = YAML_INT.match(rest)
    if not int_match:
        return None
    minutes = int(int_match["minutes"])
    return Entry(f"{job}.timeout-minutes", line_no, minutes, f"{job}: timeout-minutes={minutes}")


def workflow_timeout_entries(source: str, _path: str) -> dict[str, list[Entry]]:
    """Read every job's integer `timeout-minutes` in a GitHub Actions workflow, regardless of indentation."""
    entries: list[Entry] = []
    jobs_indent: int | None = None
    job_indent: int | None = None
    prop_indent: int | None = None
    current_job: str | None = None
    for line_no, raw in enumerate(source.splitlines(), start=1):
        parsed = _parse_yaml_key(raw)
        if parsed is None:
            continue
        indent, key, rest = parsed
        if jobs_indent is None:
            if key == "jobs" and not rest:
                jobs_indent = indent
            continue
        if indent <= jobs_indent:
            jobs_indent = job_indent = prop_indent = current_job = None
            continue
        if job_indent is None or indent <= job_indent:
            if not rest:
                job_indent, prop_indent, current_job = indent, None, key
            continue
        prop_indent = indent if prop_indent is None else prop_indent
        if current_job and indent == prop_indent and key == "timeout-minutes":
            if entry := _timeout_entry(current_job, line_no, rest):
                entries.append(entry)
    return {"timeouts": entries}


def grown(
    base: list[Entry],
    head: list[Entry],
    *,
    new_is_growth: bool = True,
    removed_is_growth: bool = False,
) -> Iterator[tuple[Entry, Entry | None, bool]]:
    """Yield each head entry that grew (or disappeared when removed_is_growth)."""
    before = {entry.key: entry for entry in base}
    after = {entry.key: entry for entry in head}
    for entry in head:
        was = before.get(entry.key)
        if was is None:
            if new_is_growth:
                yield entry, None, False
        elif entry.slack > was.slack:
            yield entry, was, False
    if removed_is_growth:
        anchor_line = head[0].line if head else 1
        for entry in base:
            if entry.key not in after:
                yield Entry(entry.key, anchor_line, entry.slack, entry.shown), entry, True


def _comments(source: str) -> set[str]:
    return {text.strip() for text in source.splitlines() if text.strip().startswith("#")}


def _git(root: Path, *args: str) -> str:
    return subprocess.run(  # nosec B603 B607 - fixed git argv, no shell
        ["git", *args], cwd=root, capture_output=True, text=True, check=True
    ).stdout


def resolve_base(root: Path, rev: str | None) -> str:
    """Return the commit to compare against: rev, else the merge-base with changes.sh base-rev."""
    if rev:
        return _git(root, "rev-parse", "--verify", f"{rev}^{{commit}}").strip()
    base_rev = subprocess.run(  # nosec B603 B607 - fixed repo script argv, no shell
        ["bash", str(CHANGES_SCRIPT), "base-rev"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return _git(root, "merge-base", base_rev, "HEAD").strip()


@dataclass(frozen=True)
class _CheckPolicy:
    read: Callable[[str, str], dict[str, list[Entry]]]
    skip_entry_run: bool
    new_is_growth: bool = True
    removed_is_growth: bool = False


def _growth_in(
    path: str,
    head_source: str,
    base_source: str,
    policy: _CheckPolicy,
    *,
    honor_comments: bool = True,
) -> list[Growth]:
    head_lines = head_source.splitlines()
    base_comments = _comments(base_source)
    base_groups = policy.read(base_source, path)
    found: list[Growth] = []
    for name, head_entries in policy.read(head_source, path).items():
        if name not in base_groups:
            continue
        for entry, was, removed in grown(
            base_groups[name],
            head_entries,
            new_is_growth=policy.new_is_growth,
            removed_is_growth=policy.removed_is_growth,
        ):
            if not honor_comments or not approved(
                head_lines, entry, base_comments, skip_entry_run=policy.skip_entry_run
            ):
                found.append(Growth(path, entry, was, removed=removed))
    return found


def _read_lines(source: str, _path: str) -> dict[str, list[Entry]]:
    return {"": line_entries(source)}


def find_growth(root: Path, base: str, *, honor_comments: bool = True) -> list[Growth]:
    """Return every baseline growth in the working tree against base.

    When honor_comments=True (default), entries with a newly written `# growth approved by ...`
    comment directly above them are omitted. Pass honor_comments=False to collect every baseline
    growth so CI can also verify a real GitHub org-member Approve review.
    """
    at_base = set(_git(root, "ls-tree", "-r", "--name-only", base).splitlines())
    found: list[Growth] = []
    kinds: list[tuple[tuple[str, ...], _CheckPolicy]] = [
        (LINE_BASELINE_GLOBS, _CheckPolicy(_read_lines, skip_entry_run=True, new_is_growth=True)),
        (
            (ALLOWLIST_MODULE_GLOB,),
            _CheckPolicy(allowlist_entries, skip_entry_run=False, new_is_growth=True),
        ),
        # Adding a timeout-minutes to a previously uncapped or new job tightens it; only raising one is growth.
        (
            (WORKFLOW_GLOB,),
            _CheckPolicy(workflow_timeout_entries, skip_entry_run=False, new_is_growth=False),
        ),
    ]
    for globs, policy in kinds:
        for pattern in globs:
            for file in sorted(root.glob(pattern)):
                path = file.relative_to(root).as_posix()
                if path not in at_base:
                    continue
                base_source = _git(root, "show", f"{base}:{path}")
                found += _growth_in(
                    path,
                    file.read_text(encoding="utf-8"),
                    base_source,
                    policy,
                    honor_comments=honor_comments,
                )
    for rel_path, var_name, new_is_growth, removed_is_growth in SPEED_BUDGET_TARGETS:
        file = root / rel_path
        if rel_path not in at_base or not file.is_file():
            continue
        base_source = _git(root, "show", f"{base}:{rel_path}")
        policy = _CheckPolicy(
            lambda src, p, vn=var_name: speed_budget_entries(src, p, vn),
            skip_entry_run=False,
            new_is_growth=new_is_growth,
            removed_is_growth=removed_is_growth,
        )
        found += _growth_in(
            rel_path,
            file.read_text(encoding="utf-8"),
            base_source,
            policy,
            honor_comments=honor_comments,
        )
    for rel_path, var_name in BANLIST_TARGETS:
        file = root / rel_path
        if rel_path not in at_base or not file.is_file():
            continue
        base_source = _git(root, "show", f"{base}:{rel_path}")
        policy = _CheckPolicy(
            lambda src, p, vn=var_name: banlist_entries(src, p, vn),
            skip_entry_run=False,
            new_is_growth=False,
            removed_is_growth=True,
        )
        found += _growth_in(
            rel_path,
            file.read_text(encoding="utf-8"),
            base_source,
            policy,
            honor_comments=honor_comments,
        )
    return found


def _org_review_required(explicit_flag: bool) -> bool:
    if explicit_flag:
        return True
    return os.environ.get("GITHUB_ACTIONS") == "true" and ci_event() in (
        "pull_request",
        "merge_group",
    )


def _check_org_approval(
    root: Path,
    base: str,
    all_growth: list[Growth],
    ignores: list[IgnoreEscape],
) -> int:
    repo = os.environ.get("GITHUB_REPOSITORY") or ""
    if not repo:
        print(
            "::error::baseline-growth: GITHUB_REPOSITORY is unset; cannot verify org-member PR approval"
        )
        return 1
    org = repo.split("/", 1)[0]
    affected_paths = [g.path for g in all_growth] + [esc.path for esc in ignores]
    try:
        gh = GitHub.from_env()
        pr_numbers = resolve_pr_numbers(root, base, affected_paths, gh, repo)
        ok, approvers, unapproved = verify_prs_org_approved(gh, repo, pr_numbers)
    except GitHubError as err:
        print(f"::error::baseline-growth: failed to verify GitHub org-member approval: {err}")
        return 1
    if ok:
        print(
            f"baseline-growth: {len(all_growth)} baseline growth(s) and {len(ignores)} new ignore(s) "
            f"approved by `{org}` org member(s): {', '.join(approvers)}"
        )
        return 0
    pr_hint = (
        f"PR(s) {', '.join(f'#{n}' for n in unapproved)}"
        if unapproved
        else "this PR (no PR number found)"
    )
    for growth in all_growth:
        print(
            f"::error file={growth.path},line={growth.entry.line}::{growth.message()} "
            f"-- requires an APPROVED GitHub review on {pr_hint} from a human member of `{org}`"
        )
    for esc in ignores:
        print(
            f"::error file={esc.path},line={esc.line}::{esc.message()} "
            f"-- fix the violation instead, or get an APPROVED GitHub review on {pr_hint} "
            f"from a human member of `{org}`"
        )
    print(
        f"baseline-growth: {len(all_growth)} baseline growth(s) and {len(ignores)} new ignore(s) "
        f"lack an APPROVED GitHub review from a human member of `{org}` on {pr_hint}. "
        f"A repository admin can instead comment `{APPROVE_COMMAND}` there, on their own PR too; "
        "then re-run this check"
    )
    return 1


def cmd_growth(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="baselines.py growth")
    parser.add_argument("--base", help="revision to compare against (default: the PR's merge-base)")
    parser.add_argument(
        "--require-org-approval",
        action="store_true",
        help="require a GitHub APPROVED review from a human org member for baseline growths and new ignores",
    )
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    base = resolve_base(args.root, args.base)
    unapproved_growth = find_growth(args.root, base, honor_comments=True)
    for growth in unapproved_growth:
        print(
            f"::error file={growth.path},line={growth.entry.line}::{growth.message()} "
            f"-- fix the violation instead; only on the founder's explicit approval, "
            f"write `{APPROVAL_FORMAT}` directly above it"
        )
    if unapproved_growth:
        print(
            f"baseline-growth: {len(unapproved_growth)} unapproved baseline growth(s) against {base[:12]}"
        )
        return 1

    all_growth = find_growth(args.root, base, honor_comments=False)
    ignores = find_new_ignores(args.root, base)
    if not all_growth and not ignores:
        print(f"baseline-growth: no baseline grew and no new ignores added against {base[:12]}")
        return 0

    if _org_review_required(args.require_org_approval):
        return _check_org_approval(args.root, base, all_growth, ignores)

    if ignores:
        for esc in ignores:
            print(
                f"baseline-growth: notice {esc.path}:{esc.line}: {esc.message()} "
                "(CI requires an APPROVED GitHub review from a human org member)"
            )
    if not all_growth:
        print(f"baseline-growth: no baseline grew against {base[:12]}")
    return 0


COMMANDS: dict[str, Callable[[list[str]], int]] = {"growth": cmd_growth}


def main(argv: list[str]) -> int:
    """Dispatch to a subcommand; exit 2 with the usage on an unknown one."""
    if not argv or argv[0] not in COMMANDS:
        print(f"usage: baselines.py {{{'|'.join(COMMANDS)}}} [args]", file=sys.stderr)
        return 2
    return COMMANDS[argv[0]](argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
