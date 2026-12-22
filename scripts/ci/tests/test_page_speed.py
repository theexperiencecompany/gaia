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

Row = tuple[str, str, int, float, int, float]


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
        [
            ("app", "US", 300, 3000, 900, 2000),
            ("app", "IN", 100, 5000, 900, 4000),
            ("site", "US", 900, 2100, 900, 2000),
        ],
    )
    assert code == 1
    [text] = posts
    assert "• App pages: 2.5 s before, 3.5 s now" in text
    assert "Website pages" not in text


def test_more_visitors_from_a_slow_country_is_not_a_slower_site(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    code, posts, _ = _run(
        monkeypatch,
        [("site", "CN", 9000, 9000, 100, 9000), ("site", "US", 100, 1500, 9000, 1500)],
    )
    assert (code, posts) == (0, [])


def test_a_large_change_to_a_fast_page_is_not_noticeable(monkeypatch: pytest.MonkeyPatch) -> None:
    code, posts, _ = _run(monkeypatch, [("site", "US", 900, 900, 900, 600)])
    assert (code, posts) == (0, [])


def test_no_load_times_at_all_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, posts, _ = _run(monkeypatch, [])
    assert (code, posts) == (1, [])
    assert "is it still collecting them" in capsys.readouterr().err


def test_app_pages_are_the_apps_own_route_folders(monkeypatch: pytest.MonkeyPatch) -> None:
    _, _, app_paths = _run(monkeypatch, [])
    assert all(
        re.match(app_paths, path) for path in ("/c", "/c/123", "/todos", "/settings/account")
    )
    assert not any(
        re.match(app_paths, path) for path in ("/", "/compare", "/pricing", "/fr/pricing")
    )
