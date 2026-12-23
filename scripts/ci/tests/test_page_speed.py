"""analytics.py page-speed: Slack hears about it only when real visitors' pages got clearly slower.

Slack is a real local HTTP server; only PostHog's transport is faked, so the
query itself is proven by running the workflow, not here.
"""

from __future__ import annotations

from collections.abc import Sequence
import json
import re

from http_stub import serve
import pytest
from test_csp_soak import analytics

Row = tuple[str, str, float, float]


def _loads(
    area: str, country: str, count: int, before: float, now: float, now_count: int | None = None
) -> list[Row]:
    """Rows for one country: count loads in the weeks before, now_count (or as many) this week."""
    recent = count if now_count is None else now_count
    return [(area, country, 20.0, before)] * count + [(area, country, 2.0, now)] * recent


def _run(monkeypatch: pytest.MonkeyPatch, rows: Sequence[Row]) -> tuple[int, list[str], str]:
    asked: list[str] = []

    def request(
        _method: str, _path: str, body: dict[str, dict[str, dict[str, str]]], **_: object
    ) -> object:
        asked.append(body["query"]["values"]["app_paths"])
        return {"results": [list(row) for row in rows]}

    def client(_scopes: Sequence[str]) -> object:
        posthog = analytics.PostHog("https://us.posthog.com", 201142, "phx_test")
        monkeypatch.setattr(posthog, "_request", request)
        return posthog

    posts: list[tuple[str, bytes]] = []
    with serve({"/slack": (200, {}, "ok")}, posts) as base:
        monkeypatch.setenv("SLACK_WEBHOOK", f"{base}/slack")
        monkeypatch.setattr(analytics, "client_from_env", client)
        code = int(analytics.main(["page-speed"]))
    return code, [str(json.loads(body)["text"]) for _, body in posts], asked[0]


def test_a_slower_app_is_posted_and_the_steady_website_is_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    code, posts, _ = _run(
        monkeypatch,
        _loads("app", "US", 90, 2000, 3000)
        + _loads("app", "IN", 30, 4000, 6000)
        + _loads("site", "US", 300, 2000, 2100),
    )
    assert code == 1
    [text] = posts
    assert "• App pages: 2.0 s before, 3.0 s now" in text
    assert "Website pages" not in text


def test_more_visitors_from_a_slow_country_is_not_a_slower_site(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    code, posts, _ = _run(
        monkeypatch,
        _loads("site", "CN", 30, 9000, 9000, now_count=900)
        + _loads("site", "US", 900, 1500, 1500, now_count=30),
    )
    assert (code, posts) == (0, [])


def test_small_countries_count_together(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [row for c in ("DE", "GB", "KR", "KE") for row in _loads("site", c, 10, 2000, 4000)]
    code, posts, _ = _run(monkeypatch, rows)
    assert code == 1
    assert "• Website pages: 2.0 s before, 4.0 s now" in posts[0]


def test_a_changed_mix_of_small_countries_is_not_a_slower_site(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    code, posts, _ = _run(
        monkeypatch,
        _loads("site", "DE", 29, 1000, 1000, now_count=5)
        + _loads("site", "KE", 5, 9000, 9000, now_count=29),
    )
    assert (code, posts) == (0, [])


def test_a_large_change_to_a_fast_page_is_not_noticeable(monkeypatch: pytest.MonkeyPatch) -> None:
    code, posts, _ = _run(monkeypatch, _loads("site", "US", 300, 600, 900))
    assert (code, posts) == (0, [])


def test_an_area_with_too_few_visitors_says_so_and_does_not_alert(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, posts, _ = _run(
        monkeypatch, _loads("app", "US", 10, 2000, 9000) + _loads("site", "US", 300, 2000, 2000)
    )
    assert (code, posts) == (0, [])
    assert "App pages: too few visitors were timed" in capsys.readouterr().out


def test_no_load_times_at_all_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, posts, _ = _run(monkeypatch, [])
    assert (code, posts) == (1, [])
    assert "is it still collecting them" in capsys.readouterr().err


def test_app_pages_are_the_apps_own_route_folders(monkeypatch: pytest.MonkeyPatch) -> None:
    _, _, app_paths = _run(monkeypatch, [])
    assert all(
        re.match(app_paths, path) for path in ("/c", "/c/123", "/tasks", "/settings/account")
    )
    assert not any(
        re.match(app_paths, path) for path in ("/", "/compare", "/pricing", "/fr/pricing")
    )
