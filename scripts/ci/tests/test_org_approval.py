"""Tests for org-member GitHub review enforcement on baselines and lint/type/security ignores."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from typing import Any
from urllib.parse import parse_qs, urlsplit

from lib.org_approval import approved_org_reviewers, approving_commenters, find_new_ignores
import pytest

CI = Path(__file__).resolve().parent.parent
SCRIPT = CI / "baselines.py"

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
    "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
    "HOME": "/tmp",
}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, env=GIT_ENV, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "scripts/ci/baselines").mkdir(parents=True)
    (root / "scripts/ci/baselines/api-shape-twins.txt").write_text("a.ts:A=AModel\n")
    (root / "app.py").write_text(
        "def existing():\n"
        "    x = 1  # noqa: F841 already on base\n"
        '    doc = "# noqa: F401 inside string"\n'
        "    return x, doc\n"
    )
    (root / "web.ts").write_text(
        'export const msg = "// biome-ignore lint/suspicious/noExplicitAny: string";\n'
        "// biome-ignore lint/suspicious/noExplicitAny: existing on base\n"
        "export const existing: any = 1;\n"
    )
    (root / "pyproject.toml").write_text(
        '[tool.ruff.lint]\nignore = ["E501"]\n\n[tool.ty.rules]\nunused-ignore-comment = "error"\n'
    )
    (root / "biome.json").write_text(
        json.dumps({"linter": {"rules": {"suspicious": {"noExplicitAny": "error"}}}})
    )
    (root / ".trivyignore.yaml").write_text("vulnerabilities:\n  - id: CVE-2026-0001\n")
    (root / "config").mkdir()
    (root / "config/pnpm-audit-allowlist.json").write_text(
        json.dumps({"allow": [{"id": "GHSA-0001", "reason": "existing", "expires": "2027-01-01"}]})
    )
    _git(root, "init", "-q", "-b", "master")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    return root


class _MockGitHub:
    def __init__(
        self,
        reviews_by_pr: dict[int, list[dict[str, Any]]],
        comments_by_pr: dict[int, list[dict[str, Any]]] | None = None,
        admins: frozenset[str] = frozenset(),
        *,
        queued_prs: list[dict[str, Any]] | None = None,
    ) -> None:
        self.reviews_by_pr = reviews_by_pr
        self.comments_by_pr = comments_by_pr or {}
        self.admins = admins
        self.queued_prs = queued_prs or []
        parent = self

        def _pull_subresource(num: int, kind: str) -> list[dict[str, Any]]:
            pr = next((item for item in parent.queued_prs if item["number"] == num), None)
            if kind == "files":
                return [{"filename": f} for f in (pr.get("files", ()) if pr else ())]
            if kind == "commits":
                return [{"commit": {"message": m}} for m in (pr.get("commits", ()) if pr else ())]
            return parent.reviews_by_pr.get(num, [])

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> object:
                parts = self.path.partition("?")[0].split("/")
                if parts[-1] == "pulls" and parts[-3] == "commits":
                    return []
                if parts[-1] == "issues":
                    return [
                        {"number": pr["number"], "title": pr["title"], "pull_request": {}}
                        for pr in parent.queued_prs
                    ]
                if parts[-3] == "pulls":
                    return _pull_subresource(int(parts[-2]), parts[-1])
                if parts[-3] == "issues":
                    page = int(parse_qs(urlsplit(self.path).query)["page"][0])
                    comments = parent.comments_by_pr.get(int(parts[-2]), [])
                    return comments[(page - 1) * 100 : page * 100]
                return {"permission": "admin" if parts[-2] in parent.admins else "write"}

            def do_GET(self) -> None:
                body = json.dumps(self._answer()).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object, **kwargs: object) -> None:
                _ = (args, kwargs)

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def test_python_and_ts_inline_ignore_detection_ignores_strings_and_moved_lines(repo: Path) -> None:
    # Moving existing ignore + adding strings that look like ignores must produce zero escapes.
    (repo / "app.py").write_text(
        "def moved():\n"
        '    s = "# ty: ignore[invalid-argument-type] # nosec"\n'
        "    x = 1  # noqa: F841 already on base\n"
        "    return x, s\n"
    )
    (repo / "web.ts").write_text(
        'export const a = "/* @ts-expect-error */ // eslint-disable";\n'
        "export const b = `// biome-ignore lint/a/b: template`;\n"
        "// biome-ignore lint/suspicious/noExplicitAny: existing on base\n"
        "export const existing: any = 2;\n"
    )
    assert find_new_ignores(repo, "master") == []

    # Adding genuine new comment ignores is caught at exact line numbers.
    (repo / "app.py").write_text(
        (repo / "app.py").read_text() + "y = 2  # ty: ignore[invalid-assignment] sneaky\n"
    )
    (repo / "web.ts").write_text(
        (repo / "web.ts").read_text() + "// @ts-expect-error bypass\nexport const z = 1;\n"
    )
    escapes = find_new_ignores(repo, "master")
    assert [(e.path, e.kind, e.line) for e in escapes] == [
        ("app.py", "ty-ignore", 5),
        ("web.ts", "ts-ignore", 5),
    ]


def test_an_ignore_moved_unchanged_to_another_file_is_not_new(repo: Path) -> None:
    (repo / "app.py").write_text("def existing():\n    return 1\n")
    (repo / "moved.py").write_text("x = 1  # noqa: F841 already on base\n")
    assert find_new_ignores(repo, "master") == []


def test_an_ignore_moved_out_of_a_deleted_file_is_not_new(repo: Path) -> None:
    (repo / "app.py").unlink()
    (repo / "moved.py").write_text("x = 1  # noqa: F841 already on base\n")
    assert find_new_ignores(repo, "master") == []


def test_a_deleted_or_renamed_image_is_not_read_as_text(repo: Path) -> None:
    (repo / "cover.webp").write_bytes(b"RIFF\x00\xa1\xff")
    (repo / "old.png").write_bytes(b"\x89PNG\xff")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "images")
    _git(repo, "mv", "cover.webp", "cover-new.webp")
    _git(repo, "rm", "-q", "old.png")
    assert find_new_ignores(repo, "HEAD") == []


def test_an_ignore_changed_on_its_way_to_another_file_is_new(repo: Path) -> None:
    (repo / "app.py").write_text("def existing():\n    return 1\n")
    (repo / "moved.py").write_text("x = 1  # noqa: E501 different\n")
    escapes = find_new_ignores(repo, "master")
    assert [(e.path, e.kind, e.line) for e in escapes] == [("moved.py", "noqa", 1)]


def test_an_ignore_already_paired_in_its_own_file_cannot_also_excuse_a_move(repo: Path) -> None:
    (repo / "app.py").write_text("def existing():\n    x = 1  # noqa: S101 replaced\n")
    (repo / "moved.py").write_text("x = 1  # noqa: F841 already on base\n")
    escapes = find_new_ignores(repo, "master")
    assert [(e.path, e.kind, e.line) for e in escapes] == [("moved.py", "noqa", 1)]


def test_an_ignore_changed_past_its_shown_text_is_new(repo: Path) -> None:
    long = "# noqa: F841 " + "x" * 100
    (repo / "app.py").write_text(f"def existing():\n    x = 1  {long}\n")
    _git(repo, "commit", "-qam", "long ignore")
    (repo / "app.py").write_text("def existing():\n    return 1\n")
    (repo / "moved.py").write_text(f"x = 1  {long},S307\n")
    escapes = find_new_ignores(repo, "master")
    assert [(e.path, e.kind, e.line) for e in escapes] == [("moved.py", "noqa", 1)]


def test_config_level_ignores_are_detected(repo: Path) -> None:
    (repo / "pyproject.toml").write_text(
        '[tool.ruff.lint]\nignore = ["E501", "S101"]\n\n'
        '[tool.ty.rules]\nunused-ignore-comment = "error"\ninvalid-assignment = "ignore"\n'
    )
    (repo / "biome.json").write_text(
        json.dumps(
            {
                "linter": {
                    "rules": {
                        "suspicious": {"noExplicitAny": "off"},
                    }
                }
            }
        )
    )
    (repo / ".trivyignore.yaml").write_text(
        "vulnerabilities:\n  - id: CVE-2026-0001\n  - id: CVE-2026-9999\n"
    )
    (repo / "config/pnpm-audit-allowlist.json").write_text(
        json.dumps(
            {
                "allow": [
                    {"id": "GHSA-0001", "reason": "existing", "expires": "2027-01-01"},
                    {"id": "GHSA-9999", "reason": "new", "expires": "2027-01-01"},
                ]
            }
        )
    )
    escapes = find_new_ignores(repo, "master")
    found = {(e.path, e.kind, e.detail) for e in escapes}
    assert ("pyproject.toml", "ruff-config-ignore", "ignore:S101") in found
    assert ("pyproject.toml", "ty-config-ignore", "invalid-assignment=ignore") in found
    assert ("biome.json", "biome-rule-off", "suspicious.noExplicitAny") in found
    assert (".trivyignore.yaml", "trivy-ignore", "CVE-2026-9999") in found
    assert ("config/pnpm-audit-allowlist.json", "audit-allowlist", "GHSA-9999") in found


def test_approved_org_reviewers_enforces_human_org_membership_and_latest_state() -> None:
    reviews: list[dict[str, object]] = [
        # Outside collaborator approval must NOT count.
        {
            "user": {"login": "contractor", "type": "User"},
            "author_association": "COLLABORATOR",
            "state": "APPROVED",
        },
        # Bot approval must NOT count even if marked MEMBER.
        {
            "user": {"login": "bot[bot]", "type": "Bot"},
            "author_association": "MEMBER",
            "state": "APPROVED",
        },
        # Org member approves then dismisses -> NOT approved.
        {
            "user": {"login": "alice", "type": "User"},
            "author_association": "MEMBER",
            "state": "APPROVED",
        },
        {
            "user": {"login": "alice", "type": "User"},
            "author_association": "MEMBER",
            "state": "DISMISSED",
        },
        # Org owner approves then leaves a follow-up comment -> STILL approved.
        {
            "user": {"login": "founder", "type": "User"},
            "author_association": "OWNER",
            "state": "APPROVED",
        },
        {
            "user": {"login": "founder", "type": "User"},
            "author_association": "OWNER",
            "state": "COMMENTED",
        },
    ]
    assert approved_org_reviewers(reviews) == ["founder"]


def test_ci_requires_live_org_approval_for_comment_approved_baseline_and_new_ignores(
    repo: Path,
) -> None:
    # Even with the written comment, CI must reject without a live GitHub org-member APPROVED review.
    (repo / "scripts/ci/baselines/api-shape-twins.txt").write_text(
        "a.ts:A=AModel\n"
        "# growth approved by aryanranderiya on 2026-12-28: test reason\n"
        "b.ts:B=BModel\n"
    )
    (repo / "app.py").write_text((repo / "app.py").read_text() + "z = 1  # noqa: F841 sneaky\n")

    mock_gh = _MockGitHub(
        {
            42: [
                {
                    "user": {"login": "outside", "type": "User"},
                    "author_association": "COLLABORATOR",
                    "state": "APPROVED",
                }
            ],
            43: [
                {
                    "user": {"login": "sankalpaacharya", "type": "User"},
                    "author_association": "MEMBER",
                    "state": "APPROVED",
                }
            ],
        }
    )
    try:
        base_env = {
            **os.environ,
            "GITHUB_ACTIONS": "true",
            "GITHUB_EVENT_NAME": "pull_request",
            "GITHUB_REPOSITORY": "theexperiencecompany/gaia",
            "GITHUB_API_URL": mock_gh.url,
            "GH_TOKEN": "test-token",
        }
        # PR 42 only has outside collaborator approval -> FAIL.
        denied = subprocess.run(
            [sys.executable, str(SCRIPT), "growth", "--base", "master", "--root", str(repo)],
            env={**base_env, "PR_NUMBER": "42"},
            capture_output=True,
            text=True,
            check=False,
        )
        assert denied.returncode == 1, denied.stdout + denied.stderr
        assert "requires an APPROVED GitHub review" in denied.stdout
        assert "new noqa ignore" in denied.stdout

        # PR 43 has real org-member approval -> PASS.
        granted = subprocess.run(
            [sys.executable, str(SCRIPT), "growth", "--base", "master", "--root", str(repo)],
            env={**base_env, "PR_NUMBER": "43"},
            capture_output=True,
            text=True,
            check=False,
        )
        assert granted.returncode == 0, granted.stdout + granted.stderr
        assert "approved by `theexperiencecompany` org member(s): sankalpaacharya" in granted.stdout
    finally:
        mock_gh.close()


def _comment(login: str, body: str, *, kind: str = "User", edited: bool = False) -> dict[str, Any]:
    return {
        "user": {"login": login, "type": kind},
        "body": body,
        "created_at": "2026-12-28T19:00:00Z",
        "updated_at": "2026-12-28T19:05:00Z" if edited else "2026-12-28T19:00:00Z",
    }


def test_only_the_exact_unedited_command_from_a_person_approves() -> None:
    comments = [
        _comment("founder", " /approve-ignores\n"),
        _comment("quoting", "comment `/approve-ignores` to approve"),
        _comment("bot[bot]", "/approve-ignores", kind="Bot"),
        # Someone else with write access can edit an admin's comment into an approval.
        _comment("edited", "/approve-ignores", edited=True),
    ]
    assert approving_commenters(comments) == ["founder"]


@pytest.mark.parametrize(("author", "code"), [("founder", 0), ("writer", 1)])
def test_an_admin_approves_their_own_pr_by_comment_and_a_writer_cannot(
    repo: Path, author: str, code: int
) -> None:
    (repo / "app.py").write_text((repo / "app.py").read_text() + "z = 1  # noqa: F841 sneaky\n")
    # The approval is on the second page of a long thread.
    thread = [*[_comment("someone", "hi")] * 100, _comment(author, "/approve-ignores")]
    mock_gh = _MockGitHub({}, {42: thread}, frozenset({"founder"}))
    try:
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "growth", "--base", "master", "--root", str(repo)],
            env={
                **os.environ,
                "GITHUB_ACTIONS": "true",
                "GITHUB_EVENT_NAME": "pull_request",
                "GITHUB_REPOSITORY": "theexperiencecompany/gaia",
                "GITHUB_API_URL": mock_gh.url,
                "GH_TOKEN": "test-token",
                "PR_NUMBER": "42",
            },
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        mock_gh.close()
    assert proc.returncode == code, proc.stdout + proc.stderr
    assert ("org member(s): founder" if code == 0 else "/approve-ignores") in proc.stdout


def test_rebased_gitea_mq_batch_resolves_admin_approved_pr_and_rejects_unapproved(
    repo: Path,
) -> None:
    """gitea-mq tests rebased commits without (#N) suffixes or original head SHAs."""
    _git(repo, "checkout", "-qb", "gitea-mq/batch/407")
    (repo / "app.py").write_text((repo / "app.py").read_text() + "z = 1  # noqa: F841 ok\n")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-qm", "feat(obs): rebased commit without pr number")

    queued = [
        {
            "number": 3100,
            "title": "feat(obs): rebased commit without pr number",
            "files": ["app.py"],
            "commits": ["feat(obs): rebased commit without pr number"],
        }
    ]
    base_env = {
        **os.environ,
        "GITHUB_ACTIONS": "true",
        "GITHUB_EVENT_NAME": "push",
        "CI_EVENT": "merge_group",
        "GITHUB_REPOSITORY": "theexperiencecompany/gaia",
        "GH_TOKEN": "test-token",
        "HEAD_SHA": "deadbeef1234",
        "PR_NUMBER": "",
    }
    base_env.pop("GITHUB_EVENT_PATH", None)

    # Approved via admin /approve-ignores comment -> PASS.
    approved_gh = _MockGitHub(
        {},
        {3100: [_comment("founder", "/approve-ignores")]},
        frozenset({"founder"}),
        queued_prs=queued,
    )
    try:
        ok = subprocess.run(
            [sys.executable, str(SCRIPT), "growth", "--base", "master", "--root", str(repo)],
            env={**base_env, "GITHUB_API_URL": approved_gh.url},
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        approved_gh.close()
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "org member(s): founder" in ok.stdout

    # Same rebased batch without approval -> FAIL CLOSED.
    unapproved_gh = _MockGitHub({}, {3100: []}, frozenset({"founder"}), queued_prs=queued)
    try:
        denied = subprocess.run(
            [sys.executable, str(SCRIPT), "growth", "--base", "master", "--root", str(repo)],
            env={**base_env, "GITHUB_API_URL": unapproved_gh.url},
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        unapproved_gh.close()
    assert denied.returncode == 1, denied.stdout + denied.stderr
    assert "#3100" in denied.stdout

    # Multi-PR batch: an unrelated squashed commit carrying (#3102) on another file must not
    # shadow PR #3100's approval for app.py.
    (repo / "other.py").write_text("x = 1\n")
    _git(repo, "add", "other.py")
    _git(repo, "commit", "-qm", "fix(voice): unrelated squashed pr (#3102)")
    multi_gh = _MockGitHub(
        {},
        {3100: [_comment("founder", "/approve-ignores")], 3102: []},
        frozenset({"founder"}),
        queued_prs=[
            {
                "number": 3099,
                "title": "unrelated title",
                "files": ["app.py"],
                "commits": [""],
            },
            *queued,
            {
                "number": 3102,
                "title": "fix(voice): unrelated squashed pr",
                "files": ["other.py"],
                "commits": ["fix(voice): unrelated squashed pr"],
            },
        ],
    )
    try:
        multi_ok = subprocess.run(
            [sys.executable, str(SCRIPT), "growth", "--base", "master", "--root", str(repo)],
            env={**base_env, "GITHUB_API_URL": multi_gh.url},
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        multi_gh.close()
    assert multi_ok.returncode == 0, multi_ok.stdout + multi_ok.stderr
    assert "org member(s): founder" in multi_ok.stdout
