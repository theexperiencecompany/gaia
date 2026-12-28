"""database.py slow-queries: which queries it reports, and what a run does with them."""

from __future__ import annotations

import http.client
import json
from urllib.parse import parse_qs, urlsplit

import database
from http_stub import Routes, serve
from lib import slow_queries
from lib.slow_queries import QueryStats, costly_message, costly_queries, stats_from_api
import pytest

MINUTE_MS = 60_000


def _stats(name: str, *, runs: int = 1000, total_ms: float = MINUTE_MS) -> QueryStats:
    return QueryStats(fingerprint=name, sql=f"select {name}", runs=runs, total_ms=total_ms)


def _named(day: list[QueryStats], week: list[QueryStats]) -> list[str]:
    return [costly.stats.fingerprint for costly in costly_queries(day, week)]


REST = _stats("rest", runs=100_000, total_ms=5 * MINUTE_MS)
WEEK_REST = _stats("rest", runs=700_000, total_ms=35 * MINUTE_MS)


def test_a_new_query_taking_a_tenth_of_the_day_is_costly() -> None:
    """The nightly cleanup on 2026-12-22: 32 runs, half of the day's query time."""
    assert _named([REST, _stats("cleanup", runs=32, total_ms=5 * MINUTE_MS)], [WEEK_REST]) == [
        "cleanup"
    ]


def test_a_query_that_was_always_this_heavy_is_not_reported_again() -> None:
    day = [REST, _stats("search")]
    week = [WEEK_REST, _stats("search", runs=7000, total_ms=7 * MINUTE_MS)]

    assert _named(day, week) == []


def test_a_light_query_three_times_slower_than_its_week_is_costly() -> None:
    day = [REST, _stats("list", runs=300, total_ms=30_000)]
    week = [WEEK_REST, _stats("list", runs=2100, total_ms=2100 * 33)]

    assert _named(day, week) == ["list"]


@pytest.mark.parametrize(
    ("runs", "total_ms", "usual_average_ms"),
    [
        pytest.param(1000, 30_000, 1, id="slower, but too fast to notice"),
        pytest.param(100, 10_000, 10, id="slower, but too little time in all"),
        pytest.param(300, 30_000, 40, id="not slow enough against its week"),
    ],
)
def test_a_slowdown_nobody_would_feel_is_not_reported(
    runs: int, total_ms: float, usual_average_ms: float
) -> None:
    week = [WEEK_REST, _stats("list", runs=100, total_ms=100 * usual_average_ms)]

    assert _named([REST, _stats("list", runs=runs, total_ms=total_ms)], week) == []


def test_someones_one_off_analysis_is_not_reported() -> None:
    day = [REST, _stats("analysis", runs=slow_queries.MIN_RUNS - 1, total_ms=5 * MINUTE_MS)]

    assert _named(day, [WEEK_REST]) == []


def test_a_quiet_day_does_not_make_a_small_query_heavy() -> None:
    assert _named([_stats("only", total_ms=slow_queries.HEAVY_MS - 1)], [WEEK_REST]) == []


def test_the_costliest_comes_first_with_its_share_and_its_usual() -> None:
    day = [_stats("new", total_ms=2 * MINUTE_MS), _stats("grown", total_ms=6 * MINUTE_MS)]
    week = [WEEK_REST, _stats("grown", runs=7000, total_ms=MINUTE_MS)]

    message = costly_message(costly_queries(day, week))

    assert message.index("select grown") < message.index("select new")
    assert (
        "*75% of the day's query time*, 360 ms a run, 1,000 runs (usually 3% and 9 ms)" in message
    )
    assert "*25% of the day's query time*, 120 ms a run, 1,000 runs (new this week)" in message
    assert "queries samples gaia main grown --keyspace" in message


def _row(name: str, runs: int, total_ms: float) -> dict[str, object]:
    return {
        "fingerprint": name,
        "normalized_sql": f"select {name}",
        "query_count": runs,
        "sum_total_duration_millis": total_ms,
    }


def test_a_query_that_only_failed_has_no_time_to_compare() -> None:
    assert [s.fingerprint for s in stats_from_api([_row("ok", 1, 5.0), _row("bad", 3, 0)])] == [
        "ok"
    ]


@pytest.fixture
def secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLANETSCALE_SERVICE_TOKEN_ID", "id")
    monkeypatch.setenv("PLANETSCALE_SERVICE_TOKEN", "secret")
    monkeypatch.setenv("SLACK_WEBHOOK", "https://hooks.example/x")


def _run(
    monkeypatch: pytest.MonkeyPatch, day: list[dict[str, object]], week: list[dict[str, object]]
) -> tuple[int, list[str], list[str]]:
    """Run the command for 2026-12-22 against a stub API; return its exit code, requests and Slack posts."""
    window = "from=2026-12-{}T00%3A00%3A00%2B00%3A00&to=2026-12-{}T00%3A00%3A00%2B00%3A00"
    rest = "&per_page=100&sort=totalTime&dir=desc&q=tag%3Ausername%3Agaia_app"
    routes: Routes = {
        f"{database.INSIGHTS}?{window.format(*days)}{rest}": (200, {}, json.dumps({"data": rows}))
        for days, rows in ((("22", "23"), day), (("15", "22"), week))
    }
    asked: list[str] = []
    posted: list[str] = []
    monkeypatch.setattr(
        database.slack, "post", lambda _webhook, text, *, echo: posted.append(f"{echo}:{text}")
    )
    with serve(routes, gets=asked) as url:
        monkeypatch.setattr(database, "API_HOST", urlsplit(url).netloc)
        monkeypatch.setattr(database.http.client, "HTTPSConnection", http.client.HTTPConnection)
        code = database.main(["slow-queries", "--day", "2026-12-22"])
    return code, asked, posted


def test_a_costly_query_is_posted_out_of_the_public_log_and_fails_the_run(
    monkeypatch: pytest.MonkeyPatch, secrets: None, capsys: pytest.CaptureFixture[str]
) -> None:
    code, asked, posted = _run(
        monkeypatch, [_row("cleanup", 32, 300_000.0)], [_row("rest", 9, 9000.0)]
    )

    assert code == 1
    assert [parse_qs(urlsplit(path).query)["from"][0][:10] for path in asked] == [
        "2026-12-22",
        "2026-12-15",
    ]
    [message] = posted
    assert message.startswith("False:*A database query got costly yesterday*")
    assert "select cleanup" in message
    assert "select cleanup" not in capsys.readouterr().out


def test_an_ordinary_day_posts_nothing(monkeypatch: pytest.MonkeyPatch, secrets: None) -> None:
    code, _, posted = _run(monkeypatch, [_row("rest", 100, 900.0)], [_row("rest", 700, 6300.0)])

    assert (code, posted) == (0, [])


def test_no_statistics_is_a_failure_not_a_quiet_day(
    monkeypatch: pytest.MonkeyPatch, secrets: None, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, posted = _run(monkeypatch, [], [_row("rest", 700, 6300.0)])

    assert (code, posted) == (1, [])
    assert "no query statistics" in capsys.readouterr().err


@pytest.mark.parametrize(
    "missing", ["PLANETSCALE_SERVICE_TOKEN_ID", "PLANETSCALE_SERVICE_TOKEN", "SLACK_WEBHOOK"]
)
def test_a_missing_secret_is_named(
    monkeypatch: pytest.MonkeyPatch,
    secrets: None,
    capsys: pytest.CaptureFixture[str],
    missing: str,
) -> None:
    monkeypatch.delenv(missing)

    assert database.main(["slow-queries"]) == 1
    assert missing in capsys.readouterr().err


def test_a_refused_token_is_an_error_not_a_quiet_day(
    monkeypatch: pytest.MonkeyPatch, secrets: None
) -> None:
    with serve({}) as url:
        monkeypatch.setattr(database, "API_HOST", urlsplit(url).netloc)
        monkeypatch.setattr(database.http.client, "HTTPSConnection", http.client.HTTPConnection)
        with pytest.raises(RuntimeError, match="PlanetScale answered 404"):
            database.main(["slow-queries"])
