"""baselines.py growth: a ratchet baseline only grows on a founder's written approval.

Driven as a subprocess against a throwaway git repo, the way the lint-node
lane runs it: the base is a real commit and the head is the working tree.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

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

TWINS = "scripts/ci/baselines/api-shape-twins.txt"
SQUIRREL = "scripts/ci/baselines/squirrel-live.txt"
PLR = "tools/lints/plr_complexity_baseline.txt"
LINT = "tools/lints/no_silent_fallback.py"
DUMPS = "tools/lints/tool_dump_boundary.py"
APPROVAL = (
    "# growth approved by founder on 2026-11-18: the twin is fixed by the brief-card refactor"
)

BASE_FILES = {
    TWINS: "# api-schema-types twins. This file only ever shrinks.\n\na.ts:A=AModel\nb.ts:B=BModel\n",
    SQUIRREL: "# squirrel findings\nscore:Content=85\n/home\tcontent/keyword-stuffing\tgaia\n",
    PLR: "# plr baseline\napps/api/app/a.py\tPLR0913\tdeferred-until=2026-12-01; old reason\n",
    LINT: 'ALLOWLIST: frozenset[str] = frozenset(\n    {\n        "app/a.py::probe",\n    }\n)\n',
    DUMPS: 'ALLOWLIST: dict[str, int] = {\n    "app/tool.py::run": 2,\n}\n',
}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, env=GIT_ENV, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for rel, text in BASE_FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    _git(root, "init", "-q", "-b", "master")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    return root


def _edit(repo: Path, rel: str, old: str, new: str) -> None:
    path = repo / rel
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new, 1))


def _run(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "growth", "--base", "master", "--root", str(repo)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_unchanged_baselines_pass(repo: Path) -> None:
    result = _run(repo)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "no baseline grew" in result.stdout


def test_new_line_fails_at_its_line(repo: Path) -> None:
    _edit(repo, TWINS, "b.ts:B=BModel\n", "b.ts:B=BModel\nc.ts:C=CModel\n")

    result = _run(repo)

    assert result.returncode == 1
    assert f"::error file={TWINS},line=5::new baseline entry `c.ts:C=CModel`" in result.stdout


def test_removed_line_passes(repo: Path) -> None:
    _edit(repo, TWINS, "a.ts:A=AModel\n", "")

    assert _run(repo).returncode == 0


def test_swapping_one_entry_for_another_still_fails(repo: Path) -> None:
    _edit(repo, TWINS, "a.ts:A=AModel\n", "z.ts:Z=ZModel\n")

    result = _run(repo)

    assert result.returncode == 1
    assert "z.ts:Z=ZModel" in result.stdout


def test_approval_written_in_this_change_covers_the_run_below_it(repo: Path) -> None:
    _edit(
        repo,
        TWINS,
        "b.ts:B=BModel\n",
        f"b.ts:B=BModel\n\n{APPROVAL}\nc.ts:C=CModel\nd.ts:D=DModel\n",
    )

    result = _run(repo)

    assert result.returncode == 0, result.stdout


def test_approval_does_not_reach_past_a_blank_line(repo: Path) -> None:
    _edit(
        repo,
        TWINS,
        "b.ts:B=BModel\n",
        f"b.ts:B=BModel\n\n{APPROVAL}\nc.ts:C=CModel\n\nd.ts:D=DModel\n",
    )

    result = _run(repo)

    assert result.returncode == 1
    assert "d.ts:D=DModel" in result.stdout
    assert "c.ts:C=CModel" not in result.stdout


def test_an_approval_already_on_the_base_does_not_approve_new_growth(repo: Path) -> None:
    _edit(repo, TWINS, "a.ts:A=AModel\n", f"{APPROVAL}\na.ts:A=AModel\n")
    _git(repo, "commit", "-qam", "approved earlier growth")
    _edit(repo, TWINS, "a.ts:A=AModel\n", "a.ts:A=AModel\nab.ts:AB=ABModel\n")

    result = _run(repo)

    assert result.returncode == 1
    assert "ab.ts:AB=ABModel" in result.stdout


def test_an_approval_without_a_reason_is_not_an_approval(repo: Path) -> None:
    _edit(
        repo,
        TWINS,
        "b.ts:B=BModel\n",
        "b.ts:B=BModel\n# growth approved by founder on 2026-11-18:\nc.ts:C=CModel\n",
    )

    assert _run(repo).returncode == 1


def test_an_approval_with_an_impossible_date_fails_loud(repo: Path) -> None:
    bad = "# growth approved by founder on 2026-13-40: reason"
    _edit(repo, TWINS, "b.ts:B=BModel\n", f"b.ts:B=BModel\n{bad}\nc.ts:C=CModel\n")

    result = _run(repo)

    assert result.returncode != 0
    assert "no valid date" in result.stderr


@pytest.mark.parametrize(
    ("new_floor", "grew"),
    [("score:Content=80", True), ("score:Content=90", False)],
)
def test_squirrel_score_is_a_floor(repo: Path, new_floor: str, grew: bool) -> None:
    _edit(repo, SQUIRREL, "score:Content=85", new_floor)

    result = _run(repo)

    assert (result.returncode == 1) is grew
    if grew:
        assert "`score:Content=85` -> `score:Content=80`" in result.stdout


def test_renewing_a_deferral_is_not_growth(repo: Path) -> None:
    _edit(repo, PLR, "2026-12-01; old reason", "2027-02-01; renewed: the refactor is scheduled")

    assert _run(repo).returncode == 0


def test_new_allowlist_element_fails_and_an_approval_above_it_passes(repo: Path) -> None:
    _edit(
        repo,
        LINT,
        '        "app/a.py::probe",\n',
        '        "app/a.py::probe",\n        "app/b.py::probe",\n',
    )
    unapproved = _run(repo)
    _edit(
        repo,
        LINT,
        '        "app/b.py::probe",\n',
        f'        {APPROVAL}\n        "app/b.py::probe",\n',
    )
    approved = _run(repo)

    assert unapproved.returncode == 1
    assert (
        f"::error file={LINT},line=4::new baseline entry `'app/b.py::probe'`" in unapproved.stdout
    )
    assert approved.returncode == 0, approved.stdout


@pytest.mark.parametrize(("count", "grew"), [("3", True), ("1", False)])
def test_allowlist_count_is_a_ceiling(repo: Path, count: str, grew: bool) -> None:
    _edit(repo, DUMPS, '"app/tool.py::run": 2', f'"app/tool.py::run": {count}')

    assert (_run(repo).returncode == 1) is grew


def test_a_new_gate_seeding_its_own_baseline_is_not_growth(repo: Path) -> None:
    seeded = repo / "scripts/ci/baselines/new-gate.txt"
    seeded.write_text("# new gate\nx.ts\ny.ts\n")
    _edit(repo, DUMPS, "}\n", '}\n\nNEW_ALLOWLIST: frozenset[str] = frozenset({"x"})\n')

    assert _run(repo).returncode == 0


def test_raising_workflow_timeout_fails_until_approved(repo: Path) -> None:
    wf = repo / ".github/workflows/ci.yml"
    wf.parent.mkdir(parents=True, exist_ok=True)
    wf.write_text("jobs:\n  lint:\n    runs-on: ubuntu-24.04\n    timeout-minutes: 10\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "add workflow")

    # Tightening passes without approval.
    _edit(repo, ".github/workflows/ci.yml", "timeout-minutes: 10", "timeout-minutes: 8")
    assert _run(repo).returncode == 0

    # Raising fails without approval.
    _edit(repo, ".github/workflows/ci.yml", "timeout-minutes: 8", "timeout-minutes: 15")
    raised = _run(repo)
    assert raised.returncode == 1
    assert "lint: timeout-minutes=10` -> `lint: timeout-minutes=15`" in raised.stdout

    # Raising passes with founder approval directly above.
    _edit(
        repo,
        ".github/workflows/ci.yml",
        "    timeout-minutes: 15",
        f"    {APPROVAL}\n    timeout-minutes: 15",
    )
    assert _run(repo).returncode == 0


def test_raising_speed_budget_fails_while_adding_new_budget_passes(repo: Path) -> None:
    speed_lib = repo / "scripts/ci/lib/ci_speed.py"
    speed_lib.parent.mkdir(parents=True, exist_ok=True)
    speed_lib.write_text('BUDGET_SECONDS = {\n    "queue: whole": 10 * 60,\n}\n')
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "add speed budget")

    # Adding a new budget entry tightens monitoring and passes.
    _edit(
        repo,
        "scripts/ci/lib/ci_speed.py",
        '    "queue: whole": 10 * 60,\n',
        '    "queue: whole": 10 * 60,\n    "pr: whole": 5 * 60,\n',
    )
    assert _run(repo).returncode == 0

    # Raising an existing budget fails without approval.
    _edit(repo, "scripts/ci/lib/ci_speed.py", "10 * 60", "12 * 60")
    raised = _run(repo)
    assert raised.returncode == 1
    assert "600` -> `'queue: whole': 720`" in raised.stdout


def test_raising_or_removing_memory_budget_fails_while_tightening_passes(repo: Path) -> None:
    mem_lib = repo / "scripts/ci/lib/memory_budgets.py"
    mem_lib.parent.mkdir(parents=True, exist_ok=True)
    mem_lib.write_text(
        'MEMORY_BUDGETS = {\n    "api:boot_rss_mb": 220,\n    "voice:boot_rss_mb": 120,\n}\n'
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "add memory budgets")

    # Tightening an existing ceiling and adding a new ceiling both pass without approval.
    _edit(
        repo,
        "scripts/ci/lib/memory_budgets.py",
        '    "api:boot_rss_mb": 220,\n    "voice:boot_rss_mb": 120,\n',
        '    "api:boot_rss_mb": 200,\n    "voice:boot_rss_mb": 120,\n    "api:soak_rss_mb": 300,\n',
    )
    assert _run(repo).returncode == 0

    # Raising an existing ceiling fails without approval.
    _edit(
        repo, "scripts/ci/lib/memory_budgets.py", '"api:boot_rss_mb": 200', '"api:boot_rss_mb": 250'
    )
    raised = _run(repo)
    assert raised.returncode == 1
    assert "'api:boot_rss_mb': 220` -> `'api:boot_rss_mb': 250`" in raised.stdout

    # Founder approval directly above the raised entry allows it.
    _edit(
        repo,
        "scripts/ci/lib/memory_budgets.py",
        '    "api:boot_rss_mb": 250,',
        f'    {APPROVAL}\n    "api:boot_rss_mb": 250,',
    )
    assert _run(repo).returncode == 0

    # Removing an existing memory ceiling without approval fails.
    _edit(
        repo,
        "scripts/ci/lib/memory_budgets.py",
        f'    {APPROVAL}\n    "api:boot_rss_mb": 250,\n    "voice:boot_rss_mb": 120,\n',
        '    "api:boot_rss_mb": 200,\n',
    )
    removed = _run(repo)
    assert removed.returncode == 1
    assert "baseline budget removed `'voice:boot_rss_mb': 120`" in removed.stdout


def test_web_perf_budgets_and_banlists_are_ratcheted(repo: Path) -> None:
    web_lib = repo / "scripts/ci/lib/web_perf_budgets.py"
    web_lib.parent.mkdir(parents=True, exist_ok=True)
    web_lib.write_text(
        'WEB_JS_BUDGETS_KB = {\n    "en/c": 760,\n}\n'
        'WEB_CSS_BUDGETS_KB = {\n    "en/c": 78,\n}\n'
        'WEB_RUNTIME_BUDGETS = {\n    "typing_layouts_max": 30,\n}\n'
        'WEB_DEV_BUDGETS = {\n    "dev_node_max_old_space_mb": 1024,\n}\n'
        'WEB_FORBIDDEN_APP_SOURCES = (\n    ("mermaid", r"mermaid/"),\n)\n'
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "add web perf budgets")

    # Tightening a budget and adding a newly banned dep both pass without approval.
    _edit(repo, "scripts/ci/lib/web_perf_budgets.py", '"en/c": 760,', '"en/c": 720,')
    _edit(
        repo,
        "scripts/ci/lib/web_perf_budgets.py",
        '    ("mermaid", r"mermaid/"),\n',
        '    ("mermaid", r"mermaid/"),\n    ("recharts", r"recharts/"),\n',
    )
    assert _run(repo).returncode == 0

    # Raising JS budget fails without approval.
    _edit(repo, "scripts/ci/lib/web_perf_budgets.py", '"en/c": 720,', '"en/c": 800,')
    raised_js = _run(repo)
    assert raised_js.returncode == 1
    assert "'en/c': 760` -> `'en/c': 800`" in raised_js.stdout
    _edit(repo, "scripts/ci/lib/web_perf_budgets.py", '"en/c": 800,', '"en/c": 720,')

    # Raising CSS budget fails without approval.
    _edit(repo, "scripts/ci/lib/web_perf_budgets.py", '"en/c": 78,', '"en/c": 95,')
    raised_css = _run(repo)
    assert raised_css.returncode == 1
    assert "'en/c': 78` -> `'en/c': 95`" in raised_css.stdout
    _edit(repo, "scripts/ci/lib/web_perf_budgets.py", '"en/c": 95,', '"en/c": 78,')

    # Raising runtime or dev RAM budget fails without approval.
    _edit(
        repo,
        "scripts/ci/lib/web_perf_budgets.py",
        '"typing_layouts_max": 30,',
        '"typing_layouts_max": 50,',
    )
    assert _run(repo).returncode == 1
    _edit(
        repo,
        "scripts/ci/lib/web_perf_budgets.py",
        '"typing_layouts_max": 50,',
        '"typing_layouts_max": 30,',
    )

    _edit(
        repo,
        "scripts/ci/lib/web_perf_budgets.py",
        '"dev_node_max_old_space_mb": 1024,',
        '"dev_node_max_old_space_mb": 2048,',
    )
    assert _run(repo).returncode == 1
    _edit(
        repo,
        "scripts/ci/lib/web_perf_budgets.py",
        '"dev_node_max_old_space_mb": 2048,',
        '"dev_node_max_old_space_mb": 1024,',
    )

    # Removing a banned dependency fails without approval.
    _edit(repo, "scripts/ci/lib/web_perf_budgets.py", '    ("mermaid", r"mermaid/"),\n', "")
    removed_ban = _run(repo)
    assert removed_ban.returncode == 1
    assert "baseline budget removed `'mermaid'`" in removed_ban.stdout
