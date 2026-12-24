"""speed.py tells a step that got slower from one slow run, says so once, and closes it when it recovers."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import subprocess
from typing import Any, cast

from github_fake import REPO, FakeGitHub, Reply, Request
from lib import ci_speed, slack
from lib.ci_speed import Run
from lib.github import Json
import pytest
import speed
import yaml

STEP = "merge queue: lint / Run checks"
START = datetime(2026, 12, 1, tzinfo=UTC)


def _runs(*seconds: float, key: str = STEP) -> list[Run]:
    return [
        Run(f"https://ci/{n}", f"sha{n}", {key: float(value)}) for n, value in enumerate(seconds)
    ]


USUAL = (100.0,) * 10


@pytest.mark.parametrize(
    ("latest", "slower"),
    [
        ((150, 160, 170), True),
        # One or two slow machines are not a slowdown.
        ((100, 160, 170), False),
        ((160, 170, 100), False),
        # 40 s longer is not worth a message, however large a share it is.
        ((140, 140, 140), False),
    ],
)
def test_a_step_is_slower_after_three_slow_runs_in_a_row(
    latest: tuple[float, ...], slower: bool
) -> None:
    found = ci_speed.slowdowns(_runs(*USUAL, *latest), {})

    assert [slow.key for slow in found] == ([STEP] if slower else [])


def test_a_long_step_needs_more_than_the_fixed_seconds() -> None:
    assert ci_speed.slowdowns(_runs(*(400,) * 10, 500, 500, 500), {}) == []


def test_the_slowdown_names_the_runs_around_the_change() -> None:
    [slow] = ci_speed.slowdowns(_runs(*USUAL, 150, 160, 170), {})

    assert (slow.usual, slow.now) == (100, 160)
    assert slow.last_normal is not None
    assert (slow.last_normal.sha, slow.first_slow.sha) == ("sha9", "sha10")


def test_a_slowdown_older_than_the_runs_compared_blames_nothing_recent() -> None:
    whole = ci_speed.step_key(ci_speed.QUEUE, ci_speed.WHOLE_RUN, "")

    [slow] = ci_speed.slowdowns(_runs(*(1000,) * 10, key=whole), {})

    assert (slow.last_normal, slow.first_slow.sha) == (None, "sha0")
    assert "Last normal run: none of those compared" in ci_speed.issue_body(slow, [])


def test_a_new_step_has_no_usual_time_yet() -> None:
    assert ci_speed.slowdowns(_runs(10, 10, 10, 200, 200, 200), {}) == []


def test_a_job_is_not_reported_beside_the_step_that_slowed_it() -> None:
    runs = [
        Run("", str(n), {"merge queue: lint": s + 20, STEP: s})
        for n, s in enumerate((*USUAL, 200.0, 200.0, 200.0))
    ]

    assert [slow.key for slow in ci_speed.slowdowns(runs, {})] == [STEP]


def test_a_slow_creep_is_caught_by_the_budget() -> None:
    whole = ci_speed.step_key(ci_speed.QUEUE, ci_speed.WHOLE_RUN, "")
    budget = ci_speed.BUDGET_SECONDS[whole]
    creep = [budget - 100 + 10 * n for n in range(14)]

    [slow] = ci_speed.slowdowns(_runs(*creep, key=whole), {})

    assert slow.usual == budget
    # Still over budget is not recovered, however close.
    assert not ci_speed.recovered(whole, budget, _runs(*creep, key=whole))


def test_a_time_a_person_accepted_is_the_new_usual() -> None:
    runs = _runs(*USUAL, 150, 160, 170)

    assert ci_speed.slowdowns(runs, {STEP: 160.0}) == []
    assert ci_speed.slowdowns(_runs(*USUAL, 300, 300, 300), {STEP: 160.0})


@pytest.mark.parametrize(
    ("latest", "back"),
    [((100, 105, 110), True), ((160, 100, 100), False), ((130, 130, 130), False)],
)
def test_a_step_recovers_after_three_usual_runs(latest: tuple[float, ...], back: bool) -> None:
    assert ci_speed.recovered(STEP, 100, _runs(170, *latest)) is back


def test_a_step_that_no_longer_exists_has_recovered() -> None:
    assert ci_speed.recovered(STEP, 100, _runs(1, 1, key="merge queue: other"))


def test_an_issue_carries_its_numbers_and_loses_them_quietly() -> None:
    [slow] = ci_speed.slowdowns(_runs(*USUAL, 150, 160, 170), {})

    assert ci_speed.recorded(ci_speed.issue_body(slow, ["x"])) == {"usual": 100, "now": 160}
    assert ci_speed.recorded("somebody rewrote this") is None


@pytest.fixture
def posted(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    messages: list[str] = []
    monkeypatch.setenv("SLACK_WEBHOOK", "https://hooks.example")
    monkeypatch.setattr(slack, "post", lambda _webhook, text: messages.append(text))
    return messages


def _stamp(seconds: float) -> str:
    return (START + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _serve(
    fake: FakeGitHub, seconds: Sequence[float], issues: list[dict[str, Any]], branch: str
) -> int:
    """Serve one green run per step time, oldest first, and return the newest run's id."""
    runs = [
        {
            "id": n + 1,
            "html_url": f"https://ci/{n + 1}",
            "head_sha": f"sha{n + 1}",
            "head_branch": branch,
            "conclusion": "success",
            "created_at": _stamp(n * 3600),
            "run_started_at": _stamp(n * 3600),
        }
        for n in range(len(seconds))
    ]

    def jobs(request: Request) -> Reply:
        n = int(request.path.split("/")[-2]) - 1
        begin, end = _stamp(n * 3600), _stamp(n * 3600 + seconds[n])
        step = {
            "name": "Run checks",
            "conclusion": "success",
            "started_at": begin,
            "completed_at": end,
        }
        job = {
            "name": "lint",
            "conclusion": "success",
            "started_at": begin,
            "completed_at": end,
            "steps": [step],
        }
        return Reply(200, {"jobs": [job, {"name": "red", "conclusion": "failure"}]})

    fake.on("GET", r"/workflows/ci\.yml/runs", Reply(200, {"workflow_runs": runs[::-1]}))
    fake.on("GET", rf"/actions/runs/{len(runs)}$", Reply(200, runs[-1]))
    fake.on("GET", r"/actions/runs/\d+/jobs", responder=jobs)
    fake.on("GET", r"/issues$", Reply(200, issues))
    fake.on("POST", r"/issues$", Reply(201, {"html_url": "https://issues/7"}))
    fake.on("PATCH", r"/issues/7$", Reply(200, {}))
    fake.on("POST", r"/workflows/ci-speed-fix\.yml/dispatches$", Reply(204, None))
    commit = {"commit": {"message": "feat: heavier lint (#12)\n\nbody"}}
    fake.on("GET", r"/compare/", Reply(200, {"commits": [commit]}))
    fake.on("GET", r"/commits/sha\d+/pulls$", Reply(200, []))
    return len(runs)


@pytest.fixture(autouse=True)
def _repo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)


def _check(run_id: int) -> int:
    return speed.main(["speed.py", "check", "--run-id", str(run_id)])


def _issue(state: str = "open", reason: str | None = None) -> dict[str, Any]:
    return {
        "number": 7,
        "title": ci_speed.issue_title(STEP),
        "state": state,
        "state_reason": reason,
        "body": '<!-- ci-speed {"usual": 100, "now": 160} -->',
    }


def test_a_slowdown_opens_one_issue_and_posts_what_landed(
    api: FakeGitHub, posted: list[str]
) -> None:
    assert _check(_serve(api, (*USUAL, 160, 160, 160), [], "gitea-mq/batch/9")) == 0

    created, started = [cast("Json", r.body) for r in api.requests if r.method == "POST"]
    assert started == {"ref": "master", "inputs": {"issue": "7"}}
    assert created["title"] == "slower: merge queue: lint / Run checks"
    assert created["labels"] == ["ci-slower"]
    [message] = posted
    assert "1 min 40 s before, 2 min 40 s now (<https://issues/7|issue>)" in message
    assert "landed then: feat: heavier lint (#12)" in message
    assert any(r.path.endswith("/compare/sha10...sha11") for r in api.requests)


def test_a_slowdown_already_tracked_is_not_said_again(api: FakeGitHub, posted: list[str]) -> None:
    assert _check(_serve(api, (*USUAL, 160, 160, 160), [_issue()], "gitea-mq/batch/9")) == 0

    assert posted == []
    assert [r.method for r in api.requests if r.method != "GET"] == []


def test_a_recovered_step_closes_its_issue_and_says_so(api: FakeGitHub, posted: list[str]) -> None:
    times = (*USUAL, 160, 160, 160, 100, 100, 100)
    assert _check(_serve(api, times, [_issue()], "gitea-mq/batch/9")) == 0

    [closed] = [r.body for r in api.requests if r.method == "PATCH"]
    assert closed == {"state": "closed", "state_reason": "completed"}
    assert posted == [f"*CI is back to its usual speed*\n• {STEP}"]


def test_closing_as_not_planned_accepts_the_new_time(api: FakeGitHub, posted: list[str]) -> None:
    accepted = [_issue("closed", "not_planned")]
    assert _check(_serve(api, (*USUAL, 160, 160, 160), accepted, "gitea-mq/batch/9")) == 0

    assert posted == []


def test_a_queue_run_never_closes_a_deploy_issue(api: FakeGitHub, posted: list[str]) -> None:
    deploy = _issue() | {"title": ci_speed.issue_title("deploy: lint / Run checks")}
    assert _check(_serve(api, (*USUAL, 100, 100, 100), [deploy], "gitea-mq/batch/9")) == 0

    assert posted == []


def test_prs_slow_from_shipped_to_merged_open_an_issue(api: FakeGitHub, posted: list[str]) -> None:
    """The checks took 100 s in every run; the PRs waited 40 minutes in line and for a retest."""
    run_id = _serve(api, (100,) * 13, [], "master")

    def pulls(request: Request) -> Reply:
        sha = request.path.split("/")[-2]
        backport = {"number": 1, "merge_commit_sha": "other", "merged_at": _stamp(0)}
        merged = {"number": 12, "merge_commit_sha": sha, "merged_at": _stamp(2400)}
        return Reply(200, [backport, merged])

    label = {"event": "labeled", "label": {"name": speed.SHIPPED_LABEL}}
    events = [
        {"event": "labeled", "label": {"name": "ci"}, "created_at": _stamp(-600)},
        label | {"created_at": _stamp(0)},
        # Thrown out and shipped again: the wait began with the first one.
        label | {"created_at": _stamp(1800)},
    ]
    api.on("GET", r"/commits/sha\d+/pulls$", responder=pulls)
    api.on("GET", r"/issues/12/events$", Reply(200, events))

    assert _check(run_id) == 0

    [message] = posted
    assert f"{ci_speed.SHIPPED_TO_MERGED}: 30 min before, 40 min now" in message


def test_a_branch_that_ships_nothing_is_not_compared(api: FakeGitHub, posted: list[str]) -> None:
    assert _check(_serve(api, (*USUAL, 160, 160, 160), [], "feature")) == 0

    assert posted == []


def test_a_commit_github_dropped_still_alerts(api: FakeGitHub, posted: list[str]) -> None:
    run_id = _serve(api, (*USUAL, 160, 160, 160), [], "gitea-mq/batch/9")
    api.on("GET", r"/compare/", Reply(404, {"message": "Not Found"}))

    assert _check(run_id) == 0
    assert "unknown: GitHub no longer has one of the two commits" in posted[0]


def test_without_a_webhook_it_fails_before_opening_an_issue(
    api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("SLACK_WEBHOOK", raising=False)

    assert _check(1) == 1
    assert "SLACK_WEBHOOK is not set" in capsys.readouterr().err
    assert api.requests == []


def test_the_real_payload_is_json_slack_accepts() -> None:
    assert json.loads(json.dumps({"text": ci_speed.recovered_message([STEP])}))["text"]


def test_an_agent_that_cannot_start_does_not_cost_the_alert(
    api: FakeGitHub, posted: list[str]
) -> None:
    run = _serve(api, (*USUAL, 160, 160, 160), [], "gitea-mq/batch/9")
    api.on("POST", r"/dispatches$", Reply(403, {"message": "Resource not accessible"}))

    assert _check(run) == 0
    assert len(posted) == 1


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Build a clone of master to apply the change in, with an origin to push to."""
    origin, clone = tmp_path / "origin.git", tmp_path / "clone"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "master", str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True, capture_output=True)
    (clone / "slow.sh").write_text("sleep 60\n")
    author = ["-c", "user.name=t", "-c", "user.email=t@t"]
    for command in (
        ["add", "."],
        [*author, "commit", "-qm", "base"],
        ["push", "-q", "origin", "HEAD"],
    ):
        subprocess.run(["git", *command], cwd=clone, check=True, capture_output=True)
    monkeypatch.setattr(speed, "REPO_ROOT", clone)
    monkeypatch.setenv("PR_TOKEN", "starts-ci")
    return clone


def _finding(tmp_path: Path, change: str) -> list[str]:
    folder = tmp_path / "finding"
    folder.mkdir()
    (folder / "report.md").write_text("perf(ci): no sleep in slow.sh\n\nIt slept 60 s.\n")
    (folder / "change.patch").write_text(change)
    return ["speed.py", "propose", "--issue", "7", "--finding", str(folder)]


def test_what_the_agent_changed_becomes_a_pull_request_that_is_not_shipped(
    api: FakeGitHub, tmp_path: Path, checkout: Path
) -> None:
    api.on("POST", r"/pulls$", Reply(201, {"number": 9, "html_url": "https://pull/9"}))
    api.on("POST", r"/issues/9/labels$", Reply(200, []))
    (checkout / "slow.sh").write_text("true\n")
    change = subprocess.run(
        ["git", "diff"], cwd=checkout, capture_output=True, text=True, check=True
    )
    subprocess.run(["git", "checkout", "-q", "slow.sh"], cwd=checkout, check=True)

    assert speed.main(_finding(tmp_path, change.stdout)) == 0

    opened, labelled = [cast("Json", r.body) for r in api.requests if r.method == "POST"]
    assert (opened["title"], opened["head"]) == ("perf(ci): no sleep in slow.sh", "fix/ci-slower-7")
    assert "It slept 60 s." in str(opened["body"]) and "#7" in str(opened["body"])
    assert speed.SHIPPED_LABEL not in cast("list[str]", labelled["labels"])
    pushed = ["git", "show", "origin/fix/ci-slower-7:slow.sh"]
    assert (
        subprocess.run(pushed, cwd=checkout, capture_output=True, text=True, check=True).stdout
        == "true\n"
    )


@pytest.mark.usefixtures("checkout")
def test_an_agent_that_changed_nothing_answers_on_the_issue(
    api: FakeGitHub, tmp_path: Path
) -> None:
    api.on("POST", r"/issues/7/comments$", Reply(201, {}))

    assert speed.main(_finding(tmp_path, "")) == 0

    [comment] = [cast("Json", r.body) for r in api.requests if r.method == "POST"]
    assert "changed nothing" in str(comment["body"]) and "It slept 60 s." in str(comment["body"])


def test_the_agent_only_reads_github() -> None:
    workflow = Path(speed.REPO_ROOT) / ".github/workflows/ci-speed-fix.yml"
    job = yaml.safe_load(workflow.read_text())["jobs"]["investigate"]

    assert set(job["permissions"].values()) == {"read"}
    secrets = {
        word for word in workflow.read_text().split("  propose:")[0].split() if "secrets." in word
    }
    assert secrets == {"secrets.CLAUDE_CODE_OAUTH_TOKEN"}
