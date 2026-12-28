#!/usr/bin/env python3
"""Emit the mutation-check matrix: changed app modules + their test files.

Reference detection is AST-based because grep misses this codebase's two
common reference forms: `from app.x.endpoints import y` (submodule imported
from its package) and mock patch targets written as strings
(`"app.agents.tools.integrations.google_meet_tool"`). A module is "covered"
when any test file imports it, imports from it, or names it in a string
literal (patch target).

Input:  changed app module paths on stdin (one per line, repo-root-relative).
Output: [{"module": ..., "testfiles": [...], "changed_lines": [...], "mutants": N,
          "mutant_lines": [[line, n], ...]}, ...]
        Every test file referencing the module, not one — see with_unit_mirror.
        `mutants` estimates how many mutants mutmut will generate on the
        changed lines and `mutant_lines` how many start on each line;
        mutation.py plans its shards by the first and splits a module by the second.
Exit 1 with a ::error message when a changed module has no test file.
A module `exclusion` names (data migrations, modules with no function) is
skipped with a ::notice before any of that.
"""

from __future__ import annotations

import ast
from collections.abc import Sequence
from functools import cache
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tokenize

APP_DIR = Path("apps/api/app")
TESTS_DIR = Path("apps/api/tests")
# The repo has one base branch (CLAUDE.md); local runs diff against it so a
# local mutation run scopes exactly like the PR lane does.
LOCAL_BASE_BRANCH = "master"
NO_BASE_ERROR = (
    "::error::mutation gate: no base commit to diff against — cannot "
    "determine which lines this change owns (fetch origin/master)"
)
# The --scope answer for an excluded module; mutation.py reads it as "do not mutate".
EXCLUDED_SCOPE = "excluded"
# The nodes mutmut 3.7 rewrites, counted inside function bodies (it mutates
# nothing else). On PR #1799's 132 graded modules the count's rank correlation
# with the real mutant count was 0.92, at 1.04 real mutants per counted node.
MUTABLE_NODES = (
    ast.Assign,
    ast.AugAssign,
    ast.BinOp,
    ast.BoolOp,
    ast.Call,
    ast.Compare,
    ast.Constant,
    ast.Lambda,
    ast.Return,
    ast.Subscript,
    ast.UnaryOp,
    ast.keyword,
)
# One-shot data migrations and backfills, measured zero-value on #1853. Every other
# operator script (deleting a user, resetting a password) stays mutated.
# apps/api/scripts/ never reaches the lane (outside app/).
SCRIPTS_DIR = "app/scripts/"
MIGRATION_PREFIXES = ("migrate_", "backfill_")
# Alembic loads these by path, so no test imports them; the schema contract tests run every
# upgrade and downgrade on real Postgres. Founder-approved 2026-12-09.
SCHEMA_MIGRATIONS_DIR = "app/db/migrations/"
# A skill's templates are example programs the agent copies into its sandbox, not app logic.
# Founder-approved 2026-12-09.
SKILLS_DIR = "app/agents/skills/"
SKILL_TEMPLATES_PART = "templates"
ENUM_BASES = frozenset({"Enum", "StrEnum", "IntEnum", "Flag", "IntFlag"})
# A module-level value holding any of these is logic, and keeps its module in the lane.
LOGIC_NODES = (
    ast.Lambda,
    ast.IfExp,
    ast.BoolOp,
    ast.Compare,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
    ast.NamedExpr,
)


def _base_ref() -> str:
    """Return the branch this diff is scoped to: the PR's base on CI, master locally.

    GAIA_PR_BASE before GITHUB_BASE_REF, and the order is load-bearing rather
    than defensive. For a PR in a native GitHub stack the `pull_request` payload
    carries the STACK'S TRUNK in base.ref, not the PR's parent — measured
    2026-09-11, when #1175 (parent feat/first-steps-activation, a one-module
    diff) planned 119 modules against master. `changes.sh base` asks the API,
    which is the only source that names the parent, and the run hands that
    answer to every lane as GAIA_PR_BASE.
    """
    return (
        os.environ.get("GAIA_PR_BASE", "")
        or os.environ.get("GITHUB_BASE_REF", "")
        or LOCAL_BASE_BRANCH
    )


def _merge_base() -> str:
    """Return the merge-base commit between HEAD and the PR's base ref, or "" outside CI.

    The single source of truth both diff-against-base computations in this
    file use (line ranges below, and comment-only detection). Resolving the
    actual merge-base commit — not just ``origin/<base>``'s current tip —
    matters: if the base branch has moved since the PR branched, diffing
    against its tip would pull in unrelated changes landed on the base after
    the branch point and could misjudge a genuine PR change as comment-only
    (or vice versa).

    Outside CI, GITHUB_BASE_REF is unset and we fall back to the repo's single
    base branch. That fallback is load-bearing, not a convenience: an empty
    merge-base yields empty line ranges, and empty ranges classify EVERY
    survivor as out-of-scope, so the run reports "no survivors" and exits 0
    while CI fails the same module. A local gate that cannot fail is worse
    than no local gate, so local resolves a real base like CI does.

    Returns "" only when no base can be resolved at all (a clone with no
    origin and no local master). Callers must treat "" as "scope unknown" and
    refuse to run — never as "nothing changed".
    """
    base = _base_ref()
    for ref in (f"origin/{base}", base):
        try:
            return subprocess.check_output(
                ["git", "merge-base", ref, "HEAD"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
        except subprocess.CalledProcessError:
            continue
    # Either variable means "a PR run told us a base", and an unresolvable base
    # there is a hard error rather than the local fallback below.
    if os.environ.get("GAIA_PR_BASE") or os.environ.get("GITHUB_BASE_REF"):
        print(
            f"::error::mutation gate: could not resolve merge-base with origin/{base}",
            file=sys.stderr,
        )
        raise SystemExit(1)
    return ""


def _is_triple_quoted(source: str, node: ast.expr) -> bool:
    """Return True when every string literal in node's source segment is triple-quoted.

    mutmut's operator_string (mutmut/mutation/mutators.py) skips a SimpleString only
    when it is triple-quoted, so a single-quoted leading string IS mutated. Implicit
    concatenation is several SimpleStrings to mutmut but one Constant here, hence the
    tokenize walk rather than a check of the first quote alone.
    """
    segment = ast.get_source_segment(source, node)
    if segment is None:
        return False
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(segment).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return False
    literals = [token.string for token in tokens if token.type == tokenize.STRING]
    if not literals:
        return False
    return all(
        literal[len(literal) - len(literal.lstrip("rRbBuUfF")) :].startswith(('"""', "'''"))
        for literal in literals
    )


def _code_without_docs(source: str) -> str | None:
    """Return source's AST dump with triple-quoted docstrings removed, or None on a parse error.

    Comments never reach the AST, so two sources with equal dumps differ only in
    text that cannot produce a mutant. Only TRIPLE-quoted leading strings are
    dropped, matching exactly what mutmut refuses to mutate.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
                and _is_triple_quoted(source, body[0].value)
            ):
                del body[0]
    return ast.dump(tree)


def _is_comment_only_change(module_path: str, merge_base: str) -> bool:
    """Return True when ``module_path``'s diff against ``merge_base`` changes only comments or docstrings.

    Such a diff has zero mutants, so no test file is required. Compared by AST,
    not line prefix: deleting a trailing ``# noqa`` leaves a changed line that
    does not start with ``#``.
    """
    try:
        old_source = subprocess.check_output(
            ["git", "show", f"{merge_base}:{module_path}"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except subprocess.CalledProcessError:
        return False  # new file, or base lookup failed — not comment-only
    new_full_path = Path(module_path)
    if not new_full_path.exists():
        return False  # deleted file — not comment-only
    old_code = _code_without_docs(old_source)
    new_code = _code_without_docs(new_full_path.read_text())
    if old_code is None or new_code is None:
        return False  # unparseable on either side — don't guess, enforce normally
    return old_code == new_code


def _is_enum(node: ast.ClassDef) -> bool:
    """Return True for an undecorated-or-@unique Enum subclass holding only member assignments."""
    bases = {ast.unparse(base).rsplit(".", 1)[-1] for base in node.bases}
    return (
        bool(bases & ENUM_BASES)
        and all(
            ast.unparse(decorator) in ("unique", "enum.unique") for decorator in node.decorator_list
        )
        and all(
            isinstance(stmt, ast.Pass) or _is_docstring(stmt) or _is_plain_assignment(stmt)
            for stmt in node.body
        )
    )


def _is_plain_assignment(stmt: ast.stmt) -> bool:
    return isinstance(stmt, ast.Assign | ast.AnnAssign) and not any(
        isinstance(node, LOGIC_NODES) for node in ast.walk(stmt)
    )


def _is_docstring(stmt: ast.stmt) -> bool:
    return (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and isinstance(stmt.value.value, str)
    )


def _is_declaration(stmt: ast.stmt) -> bool:
    """Return True for an import, a docstring, an enum, or an assignment with no branching or function."""
    if isinstance(stmt, ast.Import | ast.ImportFrom) or _is_docstring(stmt):
        return True
    if isinstance(stmt, ast.ClassDef):
        return _is_enum(stmt)
    if isinstance(stmt, ast.If):
        # `if TYPE_CHECKING:` around imports is a declaration, not a branch.
        return (
            ast.unparse(stmt.test) in ("TYPE_CHECKING", "typing.TYPE_CHECKING")
            and not stmt.orelse
            and all(isinstance(inner, ast.Import | ast.ImportFrom) for inner in stmt.body)
        )
    return _is_plain_assignment(stmt)


def is_declarative(source: str) -> bool:
    """Return True when every top-level statement is a declaration: prompt text, constants, enums."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False
    return all(_is_declaration(stmt) for stmt in tree.body)


def exclusion(module_rel: str) -> str | None:
    """Return why the lane leaves this app module (app/...) unmutated, or None when it mutates it."""
    if module_rel.startswith(SCRIPTS_DIR) and Path(module_rel).name.startswith(MIGRATION_PREFIXES):
        return "a one-shot data migration or backfill"
    if module_rel.startswith(SCHEMA_MIGRATIONS_DIR):
        return "an Alembic schema migration, run by the schema contract tests"
    if module_rel.startswith(SKILLS_DIR) and SKILL_TEMPLATES_PART in Path(module_rel).parts:
        return "a skill template: example code the agent copies, not app logic"
    path = APP_DIR.parent / module_rel
    if path.is_file() and is_declarative(path.read_text(encoding="utf-8")):
        return "only prompt text, constants or enums: no function for mutmut to mutate"
    return None


def skips_excluded(module_rel: str) -> bool:
    """Print the lane's skip notice and return True when exclusion() leaves this module out."""
    reason = exclusion(module_rel)
    if reason:
        print(
            f"::notice::mutation gate: {module_rel} is outside the lane's scope ({reason}) — skipping",
            file=sys.stderr,
        )
    return reason is not None


@cache
def _module_refs(path: Path) -> frozenset[str]:
    """Every app.* dotted name a test file references.

    Memoized, and returning an immutable set so a shared cached value cannot be
    mutated by a caller. Every changed module used to re-parse every test file
    AND (via the consumer fallback) every app file: on a whole-tree diff — 427
    modules against ~1500 files — that is hundreds of thousands of AST parses,
    and the plan step hit the lane's 10-minute ceiling and was cancelled, so
    nothing downstream got a gate at all. Each file is now parsed once.

    Two reference forms are trusted:
    - import statements (import X / from X import Y)
    - bare module-path strings used as call arguments (patch targets) or
      assignment values (module-path constants like CONV_SERVICE = "app...").
    Bare strings in ANY other position (assert operands, docstrings, fixture
    data) are not references — matching them pulls in test files that never
    exercise the module (the detector's own unit test poisoned the matrix
    this way twice).
    """
    refs: set[str] = set()
    try:
        tree = ast.parse(path.read_text())
    except (SyntaxError, UnicodeDecodeError):
        return frozenset()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                refs.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            refs.add(node.module)
            for alias in node.names:
                refs.add(f"{node.module}.{alias.name}")
        elif isinstance(node, ast.Call):
            for arg in node.args:
                _collect_module_strings(refs, arg)
            for keyword in node.keywords:
                _collect_module_strings(refs, keyword.value)
        elif isinstance(node, ast.Assign):
            _collect_module_strings(refs, node.value)
    return frozenset(refs)


def _collect_module_strings(refs: set[str], node: ast.AST) -> None:
    """Add bare module-path strings from call args / assignment values.

    Recurses through list/tuple literals (parametrize argument lists hold
    patch targets as tuples).
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        candidate = node.value.strip()
        if _is_bare_module_path(candidate):
            refs.add(candidate)
    elif isinstance(node, (ast.List, ast.Tuple)):
        for element in node.elts:
            _collect_module_strings(refs, element)


def _is_bare_module_path(candidate: str) -> bool:
    """Return True for ``app.some.module`` / ``app.some.module.thing`` and nothing else.

    Rejects strings that embed a module name in surrounding syntax (quotes,
    parens, spaces) — those are fixture data, not references.
    """
    if not candidate.startswith("app."):
        return False
    if any(char in candidate for char in "\"'(), "):
        return False
    return all(part.isidentifier() for part in candidate.split("."))


def _matches(module: str, module_py: str, refs: frozenset[str]) -> bool:
    """Whether ``refs`` reference ``module`` exactly or as a prefix."""
    return module in refs or module_py in refs or any(ref.startswith(f"{module}.") for ref in refs)


@cache
def _py_files(root: Path) -> tuple[Path, ...]:
    """Sorted *.py under root, walked once — the rglob itself was repeated per module."""
    return tuple(sorted(root.rglob("*.py")))


# "app.services.feature_" "flags" is one string to Python.
_ADJACENT_LITERALS = re.compile(rb"""(["'])\s*(?:\\\n\s*)?[rRuU]?\1""")


@cache
def _contents(path: Path) -> bytes:
    """Return the file's bytes with adjacent string literals joined."""
    return _ADJACENT_LITERALS.sub(b"", path.read_bytes())


def _references(path: Path, module: str) -> bool:
    """Say whether the file references the module; it is parsed only when it spells the module's name.

    Parsing every test and app file to place one changed module took 20 s of a push.
    """
    return module.rpartition(".")[2].encode() in _contents(path) and _matches(
        module, f"{module}.py", _module_refs(path)
    )


@cache
def _importers_of(module: str) -> tuple[str, ...]:
    """App modules that import ``module`` (one level of consumer following)."""
    importers: set[str] = set()
    for path in _py_files(APP_DIR):
        if _references(path, module):
            relative = path.relative_to(APP_DIR).with_suffix("")
            importers.add(f"app.{relative.as_posix().replace('/', '.')}")
    return tuple(sorted(importers))


def _test_files_for(
    module_rel: str, tests_dir: Path = TESTS_DIR, _seen: set[str] | None = None
) -> list[str]:
    """Test files (repo-root-relative) referencing the module, unit tier first.

    Ordered rather than filtered here: ``with_unit_mirror`` decides which
    tiers the lane runs. Unit sorts first because it is hermetic; the contract
    tier needs USE_REAL_SERVICES=1 and live Postgres/Redis, which the lane now
    inherits from its job the way every other lane does.
    """
    module = f"app.{module_rel.replace('/', '.')}"
    if _seen is None:
        _seen = set()
    # The consumer fallback below walks the importer graph, which has cycles:
    # two modules that import each other (or a module that imports itself)
    # recurse A -> B -> A -> ... until the interpreter gives up. A module with
    # no direct test hit would therefore crash the plan step with a
    # RecursionError instead of reporting "no test file". Track the modules
    # already on this traversal's path and stop at a revisit — the revisit
    # adds no test file the first visit did not already collect.
    if module in _seen:
        return []
    _seen.add(module)
    hits: list[str] = []
    for path in _py_files(tests_dir):
        # Only actual test files qualify: conftest.py defines fixtures and
        # helper modules (store.py, llm.py, ...) support them — running one
        # as the module's test file would prove nothing and mask the real
        # gap.
        if not path.name.startswith("test_"):
            continue
        # Match the module exactly or as a prefix — patch targets routinely
        # carry a function suffix (app.x.y.module.get_conversations).
        if _references(path, module):
            hits.append(str(path))
    if not hits:
        # No test references the module directly — follow its CONSUMERS one
        # level: modules that import it exercise it, so their test files
        # cover it. (a store module is only reached through
        # its engine, whose real-tier tests drive every store line.)
        consumers = _importers_of(module)
        for consumer in consumers:
            hits.extend(_test_files_for(consumer.replace("app.", "", 1), tests_dir, _seen))
    hits.sort(key=lambda p: (not p.startswith(str(tests_dir / "unit")), p))
    return hits


def with_unit_mirror(
    module_rel: str, hits: Sequence[str], repo_root: Path = TESTS_DIR.parent
) -> list[str]:
    """Every test file for a module, its unit mirror first — the gate's full set.

    The mirror used to short-circuit the scan instead of joining it: a module
    that had one was measured against ONLY that file, and a module without one
    against whichever hit sorted first. Either way the rest were discarded, so
    mutants covered only by a discarded file were reported as "no covering
    test" — informational, failing nothing. ``app/agents/tools/executor_tool.py``
    is the extreme case: measured against the file the sort picked, all 65 of
    its mutants land in that bucket and the gate reports OK having killed
    nothing; measured against every referencing file, 24 real survivors appear
    on lines the PR changed.
    """
    mirror = f"tests/unit/{Path(module_rel).parent}/test_{Path(module_rel).stem}.py"
    ordered = [hit.removeprefix("apps/api/") for hit in hits]
    # Unit tier only. Every selected file is re-run once PER MUTANT, so an e2e
    # file in this list is paid for tens of times: app/workers/tasks/
    # workflow_tasks.py picked up tests/e2e/test_workflow_execution.py, which
    # compiles real graphs, and the module collapsed from 9.43 to 0.11
    # mutations/second — all 35 mutants hit mutmut's per-mutant timeout and the
    # run proved nothing. This is the instrument's documented scope (see the
    # hermetic-fence note in scripts/ci/mutation.py module); the slower tiers are
    # already run properly, once, by test-python.
    #
    # Kept as a filter rather than a cap: dropping the slow tiers is what makes
    # the run finish, and dropping *arbitrary* files is what re-introduces the
    # false-green this function exists to prevent — so every unit file stays.
    #
    # The contract tier stays too. It is the ONLY tier that exercises a
    # repository's query shapes against real Postgres, it runs in ~2s per
    # repository, and dropping it was how every changed repository method
    # reported "no covering test" while the gate passed (users.py, 19 lines,
    # on one PR). The cost this filter guards against is e2e graph compilation,
    # which contracts never do.
    fast_tiers = ("tests/unit/", "tests/contracts/")
    unit_only = [hit for hit in ordered if hit.startswith(fast_tiers)]
    # A module whose only coverage is integration/e2e keeps it: measuring it
    # slowly beats not measuring it, and reporting "no test file" would be a lie.
    ordered = unit_only or ordered
    if (repo_root / mirror).exists():
        ordered = [mirror, *(hit for hit in ordered if hit != mirror)]
    return ordered


def scope(module_rel: str) -> int:
    """Print the compact JSON line scope for ONE module, for mutation.py.

    This is the same computation the matrix does per module, exposed as a CLI
    so the local runner and the CI lane cannot drift into two different ideas
    of "changed". A module with no diff against the base scopes to the WHOLE
    file: running the gate on untouched code is a legitimate thing to ask for,
    and answering it with an empty scope would be the silent pass this exists
    to prevent.
    """
    path = f"apps/api/{module_rel}"
    if skips_excluded(module_rel):
        print(EXCLUDED_SCOPE)
        return 0
    merge_base = _merge_base()
    if not merge_base:
        print(NO_BASE_ERROR, file=sys.stderr)
        return 1
    ranges = _changed_line_ranges(path, merge_base)
    if not ranges:
        line_count = len(Path(path).read_text(encoding="utf-8").splitlines())
        print(
            f"mutation: {module_rel} has no diff vs {merge_base[:12]} — "
            f"scoping the whole file ({line_count} lines)",
            file=sys.stderr,
        )
        ranges = [[1, max(line_count, 1)]]
    print(json.dumps(ranges, separators=(",", ":")))
    return 0


def main() -> int:
    if len(sys.argv) > 2 and sys.argv[1] == "--scope":
        return scope(sys.argv[2].removeprefix("apps/api/"))
    changed = [line.strip() for line in sys.stdin if line.strip()]
    merge_base = _merge_base()
    # The base is the single input that decides the entire matrix, and nothing
    # in the lane used to print it. PR #1202 packed 119 modules into 6 shards
    # for an 11-module diff because it was still targeting master rather than
    # the branch it is stacked on, and the only way to find that out was to
    # read a shard's module list and diff the two branches by hand.
    print(
        f"mutation gate: diffing against {_base_ref()} "
        f"(merge-base {merge_base[:12] or 'unresolved'})",
        file=sys.stderr,
    )
    matrix: list[dict[str, object]] = []
    failures: list[str] = []
    for module in changed:
        rel = module.removeprefix("apps/api/")
        if skips_excluded(rel):
            continue
        if not merge_base:
            # Every module's line scope would be empty, and an empty scope passes unearned.
            print(NO_BASE_ERROR, file=sys.stderr)
            return 1
        # A comment-only diff has zero possible mutants — checked before the
        # test-file lookup, and regardless of whether a test file exists.
        # This isn't just about the "no test file" failure: even a module
        # WITH a test file pays a real cost here — mutmut's `# pragma: no
        # mutate` line-scoping only suppresses mutants ON that exact line,
        # so a single-line comment change inside a large, weakly-covered
        # function still leaves the rest of that function's body fully
        # mutable and can run mutmut's full per-mutant test battery across
        # it. That's how a one-line noqa removal produced 157 mutants and
        # blew the per-module timeout in practice. Enforcing test coverage —
        # or even attempting it — for a diff that changed no code proves
        # nothing either way, so skip it before the expensive test-file
        # search and the mutation run even start. Printed, never silent.
        if merge_base and _is_comment_only_change(module, merge_base):
            print(
                f"::notice::mutation gate: {rel}'s diff vs {merge_base[:12]} is "
                "comment/docstring-only (no mutable code changed) — skipping",
                file=sys.stderr,
            )
            continue
        rel_py = rel.removeprefix("app/")
        rel_py = rel_py.removesuffix(".py")
        testfiles = with_unit_mirror(rel_py, _test_files_for(rel_py))
        if testfiles:
            entry = _entry(rel, testfiles, merge_base)
            # A diff that only DELETES lines adds nothing to mutate, the same
            # way a comment-only one does — and it has to be dropped HERE.
            # `mutation.py module` refuses an empty scope (exit 2) because an
            # empty scope classifies every survivor as out-of-scope and exits 0,
            # so passing this module on would fail the shard for a module with
            # no work in it. Printed, never silent.
            if merge_base and not entry["changed_lines"]:
                print(
                    f"::notice::mutation gate: {rel}'s diff vs {merge_base[:12]} only "
                    "deletes lines (nothing added to mutate) — skipping",
                    file=sys.stderr,
                )
                continue
            if not touches_function(
                Path(module).read_text(encoding="utf-8"), _changed_line_ranges(module, merge_base)
            ):
                print(
                    f"::notice::mutation gate: {rel}'s diff vs {merge_base[:12]} changes no "
                    "line inside a function (mutmut mutates nothing else) — skipping",
                    file=sys.stderr,
                )
                continue
            matrix.append(entry)
            continue
        unit_mirror = f"tests/unit/{Path(rel_py).parent}/test_{Path(rel_py).stem}.py"
        failures.append(
            f"changed module {rel} has no test file anywhere (looked for {unit_mirror} "
            "and AST importers/patch targets). Changed code must ship tests: add "
            f"apps/api/{unit_mirror} or any test that imports the module. To try it locally "
            f"against a test file you name, run `python3 scripts/ci/mutation.py module {rel} "
            "<tests/...py>`; that does not satisfy this check."
        )
    if failures:
        for failure in failures:
            print(f"::error::mutation gate: {failure}", file=sys.stderr)
        return 1
    print(json.dumps(matrix))
    return 0


def _entry(module_rel: str, testfiles: list[str], merge_base: str) -> dict[str, object]:
    """Return the module matrix entry with the PR's changed line ranges for this file.

    The gate is diff-driven: a survivor only fails the lane when its mutation
    lands on a line the PR changed. Mutants on untouched lines are noted, not
    failures — otherwise a 1-line import fix would demand full-module test
    coverage.
    """
    path = f"apps/api/{module_rel}"
    ranges = _changed_line_ranges(path, merge_base)
    by_line = estimate_mutants(Path(path).read_text(encoding="utf-8"), ranges) if ranges else {}
    return {
        "module": module_rel,
        "testfiles": testfiles,
        "changed_lines": ranges,
        "mutants": sum(by_line.values()),
        "mutant_lines": sorted([line, count] for line, count in by_line.items()),
    }


def touches_function(source: str, ranges: Sequence[Sequence[int]]) -> bool:
    """Whether a changed line falls inside a function, from its def line to its last."""
    return any(
        start <= (function.end_lineno or function.lineno) and end >= function.lineno
        for function in ast.walk(ast.parse(source))
        if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef)
        for start, end in ranges
    )


def estimate_mutants(source: str, ranges: Sequence[Sequence[int]]) -> dict[int, int]:
    """Count the mutable nodes inside functions that start on each changed line."""
    changed = {line for start, end in ranges for line in range(start, end + 1)}
    counted: set[ast.AST] = set()
    for function in ast.walk(ast.parse(source)):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        counted.update(
            node
            for node in ast.walk(function)
            if isinstance(node, MUTABLE_NODES) and getattr(node, "lineno", 0) in changed
        )
    by_line: dict[int, int] = {}
    for node in counted:
        line = getattr(node, "lineno", 0)
        by_line[line] = by_line.get(line, 0) + 1
    return by_line


def _is_untracked(path: str) -> bool:
    return (
        subprocess.run(
            ["git", "ls-files", "--error-unmatch", "--", path], capture_output=True, check=False
        ).returncode
        != 0
    )


@cache
def _renamed_from(revisions: tuple[str, ...]) -> dict[str, str]:
    """Map each path this diff renamed to the path it had on the base."""
    try:
        out = subprocess.check_output(
            ["git", "diff", "-z", "--find-renames", "--name-status", "--diff-filter=R", *revisions],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except subprocess.CalledProcessError as exc:
        print(
            f"::error::mutation gate: could not list renames against {revisions[0]}: {exc}",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc
    # -z: NUL-separated status, old path, new path, so no path is quoted or split.
    fields = out.split("\0")[:-1]
    return {fields[i + 2]: fields[i + 1] for i in range(0, len(fields), 3)}


def _changed_line_ranges(path: str, merge_base: str) -> list[list[int]]:
    """PR-changed line ranges for a file, from the merge-base diff (unified=0).

    Returns [] when ``merge_base`` is empty (local runs — see ``_merge_base``).
    In CI the diff MUST succeed — empty ranges would silently pass every
    survivor, so a git failure there is a hard lane error.
    """
    if not merge_base:
        return []
    # Off CI the working tree counts, uncommitted and untracked, as in `changes.sh
    # files`: a local run checks what is about to be committed. CI's tree is the commit.
    in_ci = bool(os.environ.get("GITHUB_ACTIONS"))
    if not in_ci and _is_untracked(path):
        line_count = len(Path(path).read_text().splitlines())
        return [[1, line_count]] if line_count else []
    revisions = (merge_base, "HEAD") if in_ci else (merge_base,)
    # A moved module diffs against its old path, or every line would read as added.
    source = _renamed_from(revisions).get(path)
    pathspec = [source, path] if source else [path]
    try:
        out = subprocess.check_output(
            ["git", "diff", "--unified=0", "--find-renames", *revisions, "--", *pathspec],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except subprocess.CalledProcessError as exc:
        print(
            f"::error::mutation gate: could not diff {path} against {merge_base}: {exc}",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc
    ranges: list[list[int]] = []
    for line in out.splitlines():
        if not line.startswith("@@"):
            continue
        match = re.search(r"\+(\d+)(?:,(\d+))?", line)
        if not match:
            continue
        start = int(match.group(1))
        # A missing count is git's shorthand for exactly one line (`@@ +446 @@`).
        # An EXPLICIT zero is the opposite: `@@ -447 +446,0 @@` is a pure
        # deletion, which adds nothing and so leaves nothing to mutate. The old
        # `max(count, 1)` collapsed the two, and the range it invented —
        # [446, 446] — points at the line that happened to follow the deleted
        # one: unchanged code the PR never touched. Every consumer believed it.
        # On #1175 the gate failed conversation_service.py for "1 changed line
        # no test reaches (line 446)" against a line the diff only deleted
        # above, and mutmut's covered_lines scope carried the same phantom.
        count = int(match.group(2)) if match.group(2) is not None else 1
        if count == 0:
            continue
        ranges.append([start, start + count - 1])
    return ranges


if __name__ == "__main__":
    raise SystemExit(main())
