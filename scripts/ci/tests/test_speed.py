"""speed.py tells a step that got slower from one slow run, says so once, and closes it when it recovers."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
import json
from typing import Any, cast

from github_fake import REPO, FakeGitHub, Reply, Request
from lib import ci_speed, slack
from lib.ci_speed import Run
from lib.github import Json
import pytest
import speed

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


@pytest.mark.parametrize(
    ("key", "usual", "slowest_healthy"),
    [
        ("merge queue: verify-contracts / Run this job's checks through nx", 5, 279),
        ("merge queue: verify-python / Run this job's checks through nx", 85, 326),
        ("deploy: build-images / docker-apps (voice-agent) / Build and push the image", 7, 126),
    ],
)
def test_a_step_timed_by_what_changed_is_slower_only_past_its_limit(
    key: str, usual: float, slowest_healthy: float
) -> None:
    healthy = _runs(*(usual,) * 10, *(slowest_healthy,) * 3, key=key)
    limit = ci_speed.BUDGET_SECONDS[key]
    over = _runs(*(usual,) * 10, *(limit + 1,) * 3, key=key)

    assert ci_speed.slowdowns(healthy, {}) == []
    assert [(slow.key, slow.usual) for slow in ci_speed.slowdowns(over, {})] == [(key, limit)]


def test_the_job_of_a_limited_step_is_not_compared_with_its_own_average() -> None:
    job, step = (
        "merge queue: verify-python",
        "merge queue: verify-python / Run this job's checks through nx",
    )
    other = f"{job} / Set up job"
    runs = [
        Run("", str(n), {job: s + 20, step: s, other: setup})
        for n, (s, setup) in enumerate((*((85.0, 30.0),) * 10, *((300.0, 90.0),) * 3))
    ]

    assert [slow.key for slow in ci_speed.slowdowns(runs, {})] == [other]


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

    [created] = [cast("Json", r.body) for r in api.requests if r.method == "POST"]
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
    expected_budget = ci_speed.duration(ci_speed.BUDGET_SECONDS[ci_speed.SHIPPED_TO_MERGED])
    assert f"{ci_speed.SHIPPED_TO_MERGED}: {expected_budget} before, 40 min now" in message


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


def test_sharded_jobs_collapse_to_max_shard() -> None:
    assert ci_speed.normalize_job_name("web-e2e-screen (1/3)") == "web-e2e-screen (max shard)"
    assert ci_speed.normalize_job_name("web-e2e-screen (3/3)") == "web-e2e-screen (max shard)"
    assert ci_speed.normalize_job_name("test-python (unit-a)") == "test-python (max slice)"
    assert (
        ci_speed.normalize_job_name("mutation (shard 1/3 (11 modules))") == "mutation (max shard)"
    )
    assert (
        ci_speed.normalize_job_name("desktop-build / Package desktop (linux)")
        == "desktop-build (max os)"
    )
    assert ci_speed.normalize_job_name("lint-python") == "lint-python"


def test_tighten_suggestions_flags_budgets_with_20_percent_headroom() -> None:
    whole_q = ci_speed.step_key(ci_speed.QUEUE, ci_speed.WHOLE_RUN, "")
    lint_q = ci_speed.step_key(ci_speed.QUEUE, "lint-python", "")
    runs_by_kind = {
        ci_speed.QUEUE: [
            Run("", f"sha{i}", {whole_q: 240.0, lint_q: 170.0})
            for i in range(ci_speed.TIGHTEN_MIN_SAMPLES)
        ]
    }

    suggestions = ci_speed.tighten_suggestions(runs_by_kind)

    assert [s.key for s in suggestions] == [whole_q]
    assert suggestions[0].suggested == 300.0
    assert suggestions[0].suggested < ci_speed.BUDGET_SECONDS[whole_q]


def test_weekly_scorecard_message_includes_percentiles_slowest_and_suggestions() -> None:
    whole_q = ci_speed.step_key(ci_speed.QUEUE, ci_speed.WHOLE_RUN, "")
    runner_q = ci_speed.step_key(ci_speed.QUEUE, ci_speed.RUNNER_TIME, "")
    lane_q = ci_speed.step_key(ci_speed.QUEUE, "web-build / cf-build", "")
    runs_by_kind = {
        ci_speed.QUEUE: [
            Run("", f"sha{i}", {whole_q: 240.0, runner_q: 1800.0, lane_q: 210.0})
            for i in range(ci_speed.TIGHTEN_MIN_SAMPLES)
        ]
    }
    suggestions = ci_speed.tighten_suggestions(runs_by_kind)

    message = ci_speed.weekly_scorecard_message(runs_by_kind, suggestions)

    assert "Weekly CI Speed Scorecard" in message
    assert "Merge queue: p50 4 min, p90 4 min" in message
    assert "web-build / cf-build: 3 min 30 s" in message
    assert "Ceilings ready to tighten" in message
    assert f"{whole_q}: " in message


def test_hard_budget_cannot_be_silently_overridden_by_not_planned() -> None:
    whole = ci_speed.step_key(ci_speed.QUEUE, ci_speed.WHOLE_RUN, "")
    budget = ci_speed.BUDGET_SECONDS[whole]
    runs = _runs(*(budget + 30,) * ci_speed.STREAK, key=whole)

    [slow] = ci_speed.slowdowns(runs, {whole: budget + 600})

    assert slow.usual == budget


def test_timings_records_fleet_metrics_and_collapses_shards() -> None:
    run: Json = {"run_started_at": _stamp(0)}
    jobs: list[Json] = [
        {
            "name": "web-e2e-screen (1/3)",
            "conclusion": "success",
            "created_at": _stamp(0),
            "started_at": _stamp(5),
            "completed_at": _stamp(105),
            "steps": [
                {
                    "name": "Install the Node packages",
                    "conclusion": "success",
                    "started_at": _stamp(5),
                    "completed_at": _stamp(35),
                }
            ],
        },
        {
            "name": "web-e2e-screen (2/3)",
            "conclusion": "success",
            "created_at": _stamp(0),
            "started_at": _stamp(12),
            "completed_at": _stamp(152),
            "steps": [
                {
                    "name": "Install the Node packages",
                    "conclusion": "success",
                    "started_at": _stamp(12),
                    "completed_at": _stamp(42),
                }
            ],
        },
    ]

    timings = speed._timings(ci_speed.QUEUE, run, jobs)

    assert timings["merge queue: web-e2e-screen (max shard)"] == 140.0
    assert timings[ci_speed.step_key(ci_speed.QUEUE, ci_speed.RUNNER_TIME, "")] == 240.0
    assert timings[ci_speed.step_key(ci_speed.QUEUE, ci_speed.SETUP_TIME, "")] == 60.0
    assert timings[ci_speed.step_key(ci_speed.QUEUE, ci_speed.MAX_QUEUE_WAIT, "")] == 12.0
