"""analytics.py why-left: totals reach Slack only on days with answers, and not the public log.

Slack is a real local HTTP server; only PostHog's transport is faked, so the
query itself is proven by running the workflow, not here.
"""

from __future__ import annotations

from collections.abc import Sequence
import json

from http_stub import serve
import pytest
from test_csp_soak import analytics


def _run(monkeypatch: pytest.MonkeyPatch, rows: Sequence[tuple[str, int]]) -> tuple[int, list[str]]:
    def client(_scopes: Sequence[str]) -> object:
        posthog = analytics.PostHog("https://us.posthog.com", 201142, "phx_test")
        monkeypatch.setattr(
            posthog, "_request", lambda *_a, **_k: {"results": [list(row) for row in rows]}
        )
        return posthog

    posts: list[tuple[str, bytes]] = []
    with serve({"/slack": (200, {}, "ok")}, posts) as base:
        monkeypatch.setenv("SLACK_WEBHOOK", f"{base}/slack")
        monkeypatch.setattr(analytics, "client_from_env", client)
        code = int(analytics.main(["why-left"]))
    return code, [str(json.loads(body)["text"]) for _, body in posts]


def test_a_day_with_answers_posts_the_totals_and_keeps_them_out_of_the_log(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    code, posts = _run(monkeypatch, [("payment_failed", 1), ("too_expensive", 7)])

    assert code == 0
    [text] = posts
    assert text.index("• it costs too much: 7") < text.index("• the payment didn't go through: 1")
    assert "costs too much" not in capfd.readouterr().out


def test_a_day_without_answers_posts_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run(monkeypatch, []) == (0, [])


def test_every_answer_the_app_can_record_has_a_line() -> None:
    events = json.loads(analytics.CATALOG_JSON.read_text(encoding="utf-8"))["events"]
    [event] = [event for event in events if event["event"] == analytics.why_left.EVENT]
    reasons = event["properties"]["$defs"]["WhyLeftReason"]["enum"]
    assert set(analytics.why_left.LABELS) == set(reasons)
