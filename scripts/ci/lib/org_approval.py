"""org_approval.py — detect newly added lint/type/security ignores and verify org-member PR approval.

Ratchet baselines (baselines.py) and inline/config suppressions are the two ways a PR can
silence a check instead of fixing the violation. Requiring a real GitHub ``APPROVED`` review
from a human member of the repository's organization (``author_association`` in
``OWNER`` / ``MEMBER`` and ``user.type == "User"``) closes both paths at once: neither an
agent nor an outside collaborator can self-approve via a code comment. GitHub refuses a review
from the PR's own author, so a repository admin may instead comment APPROVE_COMMAND on any PR,
their own included. Agents share an admin's login, and CLAUDE.md forbids them to post it.

Stdlib only (runs in lint-node on bare python3 without the project venv).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
import io
from itertools import count
import json
import os
from pathlib import Path
import re
import subprocess
import tokenize
import tomllib
from typing import cast

from lib.github import GitHub, GitHubError, Json, field_of, text_of

ORG_MEMBER_ASSOCIATIONS = frozenset({"OWNER", "MEMBER"})
DECISIVE_REVIEW_STATES = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})
APPROVE_COMMAND = "/approve-ignores"
COMMENTS_PER_PAGE = 100
PR_SUBJECT_RE = re.compile(r"\(#(\d+)\)\s*$")

_TS_SUFFIXES = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".css"})
_INLINE_SUFFIXES = _TS_SUFFIXES | {".py"}
_IGNORED_FIXTURE_MARKERS = ("/fixtures/",)

_PY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("file-noqa", re.compile(r"#\s*(?:ruff|flake8):\s*noqa\b")),
    ("ty-ignore", re.compile(r"#\s*ty:\s*ignore\b")),
    ("type-ignore", re.compile(r"#\s*type:\s*ignore\b")),
    ("noqa", re.compile(r"#\s*noqa\b")),
    ("nosec", re.compile(r"#\s*nosec\b")),
    ("allowlist-secret", re.compile(r"#\s*pragma:\s*allowlist\s+secret\b", re.IGNORECASE)),
    ("nosonar", re.compile(r"#\s*NOSONAR\b")),
    ("nosemgrep", re.compile(r"#\s*nosemgrep\b")),
)

_TS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("biome-ignore", re.compile(r"\bbiome-ignore(?:-[a-z]+)?\b")),
    ("ts-ignore", re.compile(r"@ts-(?:expect-error|ignore|nocheck)\b")),
    ("eslint-disable", re.compile(r"\beslint-disable(?:-[a-z-]+)?\b")),
    ("oxlint-disable", re.compile(r"\boxlint-disable(?:-[a-z-]+)?\b")),
    ("evlog-map-disable", re.compile(r"\bevlog-map-disable(?:-[a-z-]+)?\b")),
    ("nosemgrep", re.compile(r"\bnosemgrep\b")),
    ("allowlist-secret", re.compile(r"\bpragma:\s*allowlist\s+secret\b", re.IGNORECASE)),
)

_QUOTED_SPAN_RE = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'')
_TRIVY_ID_RE = re.compile(r"^\s*-\s*id:\s*(\S+)")


@dataclass(frozen=True)
class IgnoreEscape:
    """One newly added suppression or config ignore entry against base."""

    path: str
    line: int
    kind: str
    detail: str

    def message(self) -> str:
        return f"new {self.kind} ignore `{self.detail}`"


@dataclass(frozen=True)
class _CommentHit:
    kind: str
    line: int
    text: str

    @property
    def key(self) -> tuple[str, str]:
        return self.kind, self.text


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, check=True
    ).stdout


def _git_show(root: Path, rev: str, rel_path: str) -> str | None:
    proc = subprocess.run(
        ["git", "show", f"{rev}:{rel_path}"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout if proc.returncode == 0 else None


def _changed_files(root: Path, base: str) -> list[str]:
    """Files added, modified, copied or renamed between base and the working tree."""
    out = _git(root, "diff", "--name-only", "--diff-filter=AMCR", base)
    # Include untracked files too so local runs see newly created files before `git add`.
    untracked = _git(root, "ls-files", "--others", "--exclude-standard")
    seen: set[str] = set()
    files: list[str] = []
    for raw in (*out.splitlines(), *untracked.splitlines()):
        rel = raw.strip()
        if rel and rel not in seen and (root / rel).is_file():
            seen.add(rel)
            files.append(rel)
    return sorted(files)


def _scan_python_ignores(source: str) -> list[_CommentHit]:
    """Extract inline ignore directives from real Python comments (never strings/docstrings)."""
    hits: list[_CommentHit] = []
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return hits
    for tok in tokens:
        if tok.type != tokenize.COMMENT:
            continue
        comment = tok.string.strip()
        for kind, pattern in _PY_PATTERNS:
            if pattern.search(comment):
                hits.append(_CommentHit(kind, tok.start[0], comment))
                break
    return hits


def _scan_ts_line(
    raw_line: str, lineno: int, in_template: bool, in_block: bool
) -> tuple[list[tuple[int, str]], bool, bool]:
    """Scan one TS/JS/CSS line for comment spans, carrying template and block-comment state."""
    comments: list[tuple[int, str]] = []
    line = _QUOTED_SPAN_RE.sub(lambda m: " " * len(m.group()), raw_line)
    i, n = 0, len(line)
    while i < n:
        if in_block:
            end = line.find("*/", i)
            if end == -1:
                comments.append((lineno, line[i:].strip()))
                break
            comments.append((lineno, line[i:end].strip()))
            in_block, i = False, end + 2
        elif line[i] == "\\":
            i += 2
        elif in_template:
            in_template = line[i] != "`"
            i += 1
        elif line[i] == "`":
            in_template, i = True, i + 1
        elif line.startswith("//", i):
            comments.append((lineno, line[i:].strip()))
            break
        elif line.startswith("/*", i):
            end = line.find("*/", i + 2)
            if end == -1:
                comments.append((lineno, line[i + 2 :].strip()))
                in_block = True
                break
            comments.append((lineno, line[i + 2 : end].strip()))
            i = end + 2
        else:
            i += 1
    return comments, in_template, in_block


def _extract_ts_comments(source: str) -> list[tuple[int, str]]:
    """Return (lineno, comment_text) pairs for ``//`` and ``/* ... */`` comments in TS/JS/CSS."""
    comments: list[tuple[int, str]] = []
    in_template = False
    in_block = False
    for lineno, raw_line in enumerate(source.splitlines(), start=1):
        line_comments, in_template, in_block = _scan_ts_line(
            raw_line, lineno, in_template, in_block
        )
        comments.extend(line_comments)
    return comments


def _scan_ts_ignores(source: str) -> list[_CommentHit]:
    hits: list[_CommentHit] = []
    for lineno, text in _extract_ts_comments(source):
        for kind, pattern in _TS_PATTERNS:
            if pattern.search(text):
                hits.append(_CommentHit(kind, lineno, text))
                break
    return hits


def _pair_hits(
    base_hits: Sequence[_CommentHit], head_hits: Sequence[_CommentHit]
) -> tuple[list[_CommentHit], list[_CommentHit]]:
    """Pair one file's head ignores with its base ones; return the head and base hits left over.

    The same text pairs first, then the same kind, so an edited ignore is not new; each base hit
    pairs once.
    """
    base_left = list(base_hits)
    unpaired: list[_CommentHit] = []
    for hit in head_hits:
        twin = next((b for b in base_left if b.key == hit.key), None)
        if twin is None:
            unpaired.append(hit)
        else:
            base_left.remove(twin)
    added: list[_CommentHit] = []
    for hit in unpaired:
        same_kind = next((b for b in base_left if b.kind == hit.kind), None)
        if same_kind is None:
            added.append(hit)
        else:
            base_left.remove(same_kind)
    return added, base_left


def _find_line(source: str, needle: str) -> int:
    for idx, line in enumerate(source.splitlines(), start=1):
        if needle in line:
            return idx
    return 1


def _toml_table(doc: dict[str, object], *keys: str) -> dict[str, object]:
    cur: object = doc
    for key in keys:
        if not isinstance(cur, dict):
            return {}
        cur = cur.get(key)
    return cast("dict[str, object]", cur) if isinstance(cur, dict) else {}


def _str_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _ruff_ignores(doc: dict[str, object]) -> set[tuple[str, str]]:
    entries: set[tuple[str, str]] = set()
    ruff_lint = _toml_table(doc, "tool", "ruff", "lint")
    for field in ("ignore", "extend-ignore"):
        for code in _str_list(ruff_lint.get(field)):
            entries.add(("ruff-config-ignore", f"{field}:{code}"))
    for glob_pat, codes in _toml_table(doc, "tool", "ruff", "lint", "per-file-ignores").items():
        for code in _str_list(codes):
            entries.add(("ruff-per-file-ignore", f"{glob_pat}:{code}"))
    ruff = _toml_table(doc, "tool", "ruff")
    for excl in _str_list(ruff.get("extend-exclude")) + _str_list(ruff.get("exclude")):
        entries.add(("ruff-exclude", excl))
    return entries


def _ty_ignores(doc: dict[str, object]) -> set[tuple[str, str]]:
    entries: set[tuple[str, str]] = set()
    for rule, level in _toml_table(doc, "tool", "ty", "rules").items():
        if level in ("ignore", "warn"):
            entries.add(("ty-config-ignore", f"{rule}={level}"))
    for excl in _str_list(_toml_table(doc, "tool", "ty", "src").get("exclude")):
        entries.add(("ty-exclude", excl))
    overrides = _toml_table(doc, "tool", "ty").get("overrides")
    for idx, override in enumerate(overrides) if isinstance(overrides, list) else ():
        if not isinstance(override, dict):
            continue
        rules = override.get("rules")
        if not isinstance(rules, dict):
            continue
        scope = ",".join(_str_list(override.get("include"))) or f"override[{idx}]"
        for rule, level in cast("dict[str, object]", rules).items():
            if level in ("ignore", "warn"):
                entries.add(("ty-override-ignore", f"{scope}:{rule}={level}"))
    return entries


def _bandit_ignores(doc: dict[str, object]) -> set[tuple[str, str]]:
    bandit = _toml_table(doc, "tool", "bandit")
    return {("bandit-skip", s) for s in _str_list(bandit.get("skips"))} | {
        ("bandit-exclude", e) for e in _str_list(bandit.get("exclude_dirs"))
    }


def _pyproject_ignore_set(source: str) -> set[tuple[str, str]]:
    """Return normalized (kind, entry) tuples representing lint/type/security ignores in pyproject.toml."""
    try:
        doc = tomllib.loads(source)
    except tomllib.TOMLDecodeError:
        return set()
    return _ruff_ignores(doc) | _ty_ignores(doc) | _bandit_ignores(doc)


def _biome_rules_off(rules: object, prefix: str = "") -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    if not isinstance(rules, dict):
        return out
    for key, val in rules.items():
        name = f"{prefix}.{key}" if prefix else str(key)
        if val == "off":
            out.add(("biome-rule-off", name))
        elif isinstance(val, dict):
            if val.get("level") == "off":
                out.add(("biome-rule-off", name))
            else:
                out |= _biome_rules_off(val, name)
    return out


def _biome_override_ignores(overrides: object) -> set[tuple[str, str]]:
    if not isinstance(overrides, list):
        return set()
    entries: set[tuple[str, str]] = set()
    for idx, ov in enumerate(overrides):
        if not isinstance(ov, dict):
            continue
        raw_linter = ov.get("linter")
        if not isinstance(raw_linter, dict):
            continue
        ov_linter = cast("dict[str, object]", raw_linter)
        scope = ",".join(_str_list(ov.get("includes"))) or f"override[{idx}]"
        if ov_linter.get("enabled") is False:
            entries.add(("biome-override-disabled", f"{scope}:linter.enabled=false"))
        entries |= _biome_rules_off(ov_linter.get("rules"), prefix=scope)
    return entries


def _biome_ignore_set(source: str) -> set[tuple[str, str]]:
    try:
        doc = json.loads(source)
    except json.JSONDecodeError:
        return set()
    if not isinstance(doc, dict):
        return set()
    entries: set[tuple[str, str]] = set()
    linter = doc.get("linter")
    if isinstance(linter, dict):
        if linter.get("enabled") is False:
            entries.add(("biome-linter-disabled", "linter.enabled=false"))
        entries |= _biome_rules_off(linter.get("rules"))
    files = doc.get("files")
    if isinstance(files, dict):
        entries |= {
            ("biome-file-exclude", p) for p in _str_list(files.get("includes")) if p.startswith("!")
        }
    return entries | _biome_override_ignores(doc.get("overrides"))


def _oxlint_ignore_set(source: str) -> set[tuple[str, str]]:
    try:
        doc = json.loads(source)
    except json.JSONDecodeError:
        return set()
    if not isinstance(doc, dict):
        return set()
    entries: set[tuple[str, str]] = set()
    rules = doc.get("rules")
    if isinstance(rules, dict):
        for rule, val in rules.items():
            if val == "off" or val == 0 or (isinstance(val, list) and val and val[0] in ("off", 0)):
                entries.add(("oxlint-rule-off", str(rule)))
    for pat in _str_list(doc.get("ignorePatterns")):
        entries.add(("oxlint-ignore-pattern", pat))
    return entries


def _gitleaks_toml_set(source: str) -> set[tuple[str, str]]:
    try:
        doc = tomllib.loads(source)
    except tomllib.TOMLDecodeError:
        return set()
    entries: set[tuple[str, str]] = set()
    tables: list[dict[str, object]] = []
    if isinstance(doc.get("allowlist"), dict):
        tables.append(cast("dict[str, object]", doc["allowlist"]))
    allowlists = doc.get("allowlists")
    if isinstance(allowlists, list):
        tables.extend(cast("dict[str, object]", t) for t in allowlists if isinstance(t, dict))
    for table in tables:
        for field in ("paths", "regexes", "commits", "stopwords"):
            for item in _str_list(table.get(field)):
                entries.add((f"gitleaks-{field}", item))
    return entries


def _gitleaksignore_set(source: str) -> set[tuple[str, str]]:
    return {
        ("gitleaks-fingerprint", line.strip())
        for line in source.splitlines()
        if line.strip() and not line.strip().startswith("#")
    }


def _trivyignore_set(source: str) -> set[tuple[str, str]]:
    entries: set[tuple[str, str]] = set()
    for line in source.splitlines():
        match = _TRIVY_ID_RE.match(line)
        if match:
            entries.add(("trivy-ignore", match.group(1)))
    return entries


def _audit_allowlist_set(source: str) -> set[tuple[str, str]]:
    try:
        doc = json.loads(source)
    except json.JSONDecodeError:
        return set()
    if not isinstance(doc, dict):
        return set()
    allow = doc.get("allow")
    if not isinstance(allow, list):
        return set()
    entries: set[tuple[str, str]] = set()
    for item in allow:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            entries.add(("audit-allowlist", item["id"]))
    return entries


def _diff_config_sets(
    path: str,
    head_source: str,
    base_source: str,
    extractor: Callable[[str], set[tuple[str, str]]],
) -> list[IgnoreEscape]:
    head_set = extractor(head_source)
    base_set = extractor(base_source) if base_source else set()
    escapes: list[IgnoreEscape] = []
    for kind, detail in sorted(head_set - base_set):
        needle = detail.rsplit(":", 1)[-1].split("=", 1)[0]
        escapes.append(IgnoreEscape(path, _find_line(head_source, needle), kind, detail))
    return escapes


_CONFIG_EXTRACTORS: dict[str, Callable[[str], set[tuple[str, str]]]] = {
    "biome.json": _biome_ignore_set,
    ".oxlintrc.json": _oxlint_ignore_set,
    ".gitleaks.toml": _gitleaks_toml_set,
    ".gitleaksignore": _gitleaksignore_set,
    ".trivyignore.yaml": _trivyignore_set,
    "config/pip-audit-allowlist.json": _audit_allowlist_set,
    "config/pnpm-audit-allowlist.json": _audit_allowlist_set,
}


def _config_extractor(path: str) -> Callable[[str], set[tuple[str, str]]] | None:
    return (
        _pyproject_ignore_set
        if Path(path).name == "pyproject.toml"
        else _CONFIG_EXTRACTORS.get(path)
    )


def _inline_hits(path: str, source: str) -> list[_CommentHit]:
    """Return the inline ignore comments in one source file, or none for a file kind not scanned."""
    suffix = Path(path).suffix
    if suffix == ".py":
        return _scan_python_ignores(source)
    return _scan_ts_ignores(source) if suffix in _TS_SUFFIXES else []


def _deleted_files(root: Path, base: str) -> list[str]:
    """Files deleted since base, renamed-away paths included."""
    out = _git(root, "diff", "--name-only", "--no-renames", "--diff-filter=D", base)
    return sorted(line.strip() for line in out.splitlines() if line.strip())


def _is_fixture(path: str) -> bool:
    return any(marker in f"/{path}" for marker in _IGNORED_FIXTURE_MARKERS)


def find_new_ignores(root: Path, base: str) -> list[IgnoreEscape]:
    """Return every newly added inline or config ignore in changed files against base.

    An inline ignore removed from one file and added with the same text to another was moved.
    """
    escapes: list[IgnoreEscape] = []
    added: list[tuple[str, _CommentHit]] = []
    removed: Counter[tuple[str, str]] = Counter()
    for rel in _changed_files(root, base):
        try:
            head_source = (root / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if _is_fixture(rel):
            continue
        base_source = _git_show(root, base, rel) or ""
        if (extractor := _config_extractor(rel)) is not None:
            escapes.extend(_diff_config_sets(rel, head_source, base_source, extractor))
            continue
        new, gone = _pair_hits(_inline_hits(rel, base_source), _inline_hits(rel, head_source))
        added.extend((rel, hit) for hit in new)
        removed.update(hit.key for hit in gone)
    for rel in _deleted_files(root, base):
        if Path(rel).suffix in _INLINE_SUFFIXES and not _is_fixture(rel):
            removed.update(hit.key for hit in _inline_hits(rel, _git_show(root, base, rel) or ""))
    for rel, hit in added:
        if removed[hit.key] > 0:
            removed[hit.key] -= 1
        else:
            escapes.append(IgnoreEscape(rel, hit.line, hit.kind, hit.text[:100]))
    return sorted(escapes, key=lambda escape: (escape.path, escape.line))


def approved_org_reviewers(reviews: Sequence[Json]) -> list[str]:
    """Return sorted human org-member logins whose latest decisive PR review is APPROVED."""
    latest_state: dict[str, str] = {}
    for review in reviews:
        user = review.get("user")
        if not isinstance(user, dict):
            continue
        if user.get("type") != "User":
            continue
        login = user.get("login")
        if not isinstance(login, str) or not login:
            continue
        assoc = text_of(review, "author_association")
        if assoc not in ORG_MEMBER_ASSOCIATIONS:
            continue
        state = text_of(review, "state").upper()
        if state in DECISIVE_REVIEW_STATES:
            latest_state[login] = state
    return sorted(login for login, state in latest_state.items() if state == "APPROVED")


def approving_commenters(comments: Sequence[Json]) -> list[str]:
    """Return the humans whose comment is exactly APPROVE_COMMAND, admins or not."""
    logins: set[str] = set()
    for comment in comments:
        user = comment.get("user")
        if not isinstance(user, dict) or user.get("type") != "User":
            continue
        # Anyone with write access can edit an admin's comment, and it keeps the admin's name.
        if text_of(comment, "created_at") != text_of(comment, "updated_at"):
            continue
        if text_of(comment, "body").strip() == APPROVE_COMMAND:
            logins.add(text_of(cast("Json", user), "login"))
    return sorted(logins)


def _approving_admins(gh: GitHub, repo: str, pr: int) -> list[str]:
    comments: list[Json] = []
    for page in count(1):
        batch = gh.get_list(
            f"repos/{repo}/issues/{pr}/comments?per_page={COMMENTS_PER_PAGE}&page={page}"
        )
        comments.extend(batch)
        if len(batch) < COMMENTS_PER_PAGE:
            break
    return [
        login
        for login in approving_commenters(comments)
        if text_of(gh.get(f"repos/{repo}/collaborators/{login}/permission"), "permission")
        == "admin"
    ]


def _pr_number_from_env() -> int | None:
    raw = (os.environ.get("PR_NUMBER") or "").strip()
    if raw.isdigit():
        return int(raw)
    event_path = os.environ.get("GITHUB_EVENT_PATH") or ""
    if event_path and Path(event_path).is_file():
        try:
            payload = json.loads(Path(event_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        pr = payload.get("pull_request") if isinstance(payload, dict) else None
        if isinstance(pr, dict):
            num = pr.get("number")
            if isinstance(num, int) and not isinstance(num, bool):
                return num
    return None


def _commit_subjects(root: Path, base: str, paths: Sequence[str]) -> list[str]:
    args = ["log", "--format=%s", f"{base}..HEAD"]
    if paths:
        args.extend(["--", *sorted(set(paths))])
    try:
        return [s.strip() for s in _git(root, *args).splitlines() if s.strip()]
    except subprocess.CalledProcessError:
        return []


def _pr_numbers_from_git_log(root: Path, base: str, paths: Sequence[str]) -> list[int]:
    found: list[int] = []
    seen: set[int] = set()
    for subject in _commit_subjects(root, base, paths):
        match = PR_SUBJECT_RE.search(subject)
        if match:
            num = int(match.group(1))
            if num not in seen:
                seen.add(num)
                found.append(num)
    return found


def _pr_matches_subjects(gh: GitHub, repo: str, pr: int, title: str, subjects: set[str]) -> bool:
    if title.strip() in subjects:
        return True
    commits = gh.get_list(f"repos/{repo}/pulls/{pr}/commits?per_page={COMMENTS_PER_PAGE}")
    for item in commits:
        commit_obj = item.get("commit")
        if not isinstance(commit_obj, dict):
            continue
        lines = text_of(cast("Json", commit_obj), "message").splitlines()
        if lines and lines[0].strip() in subjects:
            return True
    return False


def _pr_numbers_from_merge_queue(
    root: Path, base: str, affected_paths: Sequence[str], gh: GitHub, repo: str
) -> list[int]:
    """Match rebased gitea-mq batch commits back to their queued PR(s) by files and subjects."""
    affected = set(affected_paths)
    if not affected:
        return []
    subjects = set(_commit_subjects(root, base, affected_paths) or _commit_subjects(root, base, ()))
    if not subjects:
        return []
    try:
        queued = gh.get_list(
            f"repos/{repo}/issues?state=open&labels=merge-queue&per_page={COMMENTS_PER_PAGE}"
        )
    except GitHubError:
        return []
    matched: list[int] = []
    for item in queued:
        if "pull_request" not in item:
            continue
        number = item.get("number")
        if not isinstance(number, int) or isinstance(number, bool):
            continue
        try:
            files = gh.get_list(f"repos/{repo}/pulls/{number}/files?per_page={COMMENTS_PER_PAGE}")
            touched = {text_of(f, "filename") for f in files}
            if not (touched & affected):
                continue
            if _pr_matches_subjects(gh, repo, number, text_of(item, "title"), subjects):
                matched.append(number)
        except GitHubError:
            continue
    return sorted(matched)


def resolve_pr_numbers(
    root: Path, base: str, affected_paths: Sequence[str], gh: GitHub, repo: str
) -> list[int]:
    """Identify the PR number(s) responsible for affected_paths on a PR or merge-queue run."""
    pr_num = _pr_number_from_env()
    if pr_num is not None:
        return [pr_num]
    from_paths = _pr_numbers_from_git_log(root, base, affected_paths)
    if from_paths:
        return from_paths
    # Match queued PRs touching affected_paths before scanning unrelated batch commits: a multi-PR
    # gitea-mq batch can hold a squashed commit with (#A) alongside a single-commit PR without (#B).
    from_queue = _pr_numbers_from_merge_queue(root, base, affected_paths, gh, repo)
    if from_queue:
        return from_queue
    from_all = _pr_numbers_from_git_log(root, base, ())
    if from_all:
        return from_all
    sha = os.environ.get("HEAD_SHA") or os.environ.get("GITHUB_SHA") or ""
    if sha:
        try:
            pulls = gh.get_list(f"repos/{repo}/commits/{sha}/pulls")
            from_sha = [
                field_of(p, "number", int) for p in pulls if isinstance(p.get("number"), int)
            ]
            if from_sha:
                return from_sha
        except GitHubError:
            pass
    return []


def verify_prs_org_approved(
    gh: GitHub, repo: str, pr_numbers: Sequence[int]
) -> tuple[bool, list[str], list[int]]:
    """Verify every PR has an org member's APPROVED review or an admin's APPROVE_COMMAND comment."""
    if not pr_numbers:
        return False, [], []
    all_approvers: set[str] = set()
    unapproved: list[int] = []
    for pr in pr_numbers:
        reviews = gh.get_list(f"repos/{repo}/pulls/{pr}/reviews?per_page=100")
        approvers = approved_org_reviewers(reviews) or _approving_admins(gh, repo, pr)
        if approvers:
            all_approvers.update(approvers)
        else:
            unapproved.append(pr)
    return (len(unapproved) == 0), sorted(all_approvers), unapproved
