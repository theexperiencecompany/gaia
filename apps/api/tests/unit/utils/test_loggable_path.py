"""loggable_request_path must keep a heygaia.link slug out of the logs on every path."""

from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from starlette.testclient import TestClient

from app.utils.loggable_path import loggable_request_path


def _logged_paths() -> tuple[TestClient, list[str]]:
    """Build an app that records the loggable path of every request, routed or not."""
    app = FastAPI()
    logged: list[str] = []

    @app.middleware("http")
    async def record(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        logged.append(loggable_request_path(request))
        return response

    @app.get("/api/v1/l/{slug}/file")
    async def short_link_file(slug: str) -> dict[str, str]:
        return {"slug": slug}

    return TestClient(app), logged


def test_a_short_link_request_logs_the_slug_masked() -> None:
    client, logged = _logged_paths()

    client.get("/api/v1/l/abc123/file")

    assert logged == ["/api/v1/l/{slug}/file"]


def test_a_short_link_request_refused_before_its_route_runs_still_masks_the_slug() -> None:
    client, logged = _logged_paths()

    resp = client.post("/api/v1/l/abc123/file")

    assert resp.status_code == 405
    assert logged == ["/api/v1/l/{slug}/file"]


def test_the_unshare_route_is_not_mistaken_for_a_slug() -> None:
    client, logged = _logged_paths()

    client.post("/api/v1/l/unshare")

    assert logged == ["/api/v1/l/unshare"]


def test_the_share_state_route_is_not_mistaken_for_a_slug() -> None:
    client, logged = _logged_paths()

    client.post("/api/v1/l/state", json={"target": {"type": "briefing", "id": "b1"}})

    assert logged == ["/api/v1/l/state"]


def test_a_path_outside_short_links_logs_unchanged() -> None:
    client, logged = _logged_paths()

    client.get("/api/v1/plain/42")

    assert logged == ["/api/v1/plain/42"]


def test_a_content_origin_request_logs_the_content_id_masked() -> None:
    client, logged = _logged_paths()

    client.get("/api/v1/usercontent/c0ffee1234/thumb.jpg")

    assert logged == ["/api/v1/usercontent/{content_id}/thumb.jpg"]


def test_a_bot_link_token_is_masked() -> None:
    client, logged = _logged_paths()

    client.get("/api/v1/bot/link-token-info/secret-link-token")

    assert logged == ["/api/v1/bot/link-token-info/{token}"]


def test_a_browser_capability_code_is_masked() -> None:
    client, logged = _logged_paths()

    client.get("/api/v1/browser/replays/secret-replay-code")
    client.get("/api/v1/browser/shots/secret-shot-code/0.jpg")

    assert logged == [
        "/api/v1/browser/replays/{code}",
        "/api/v1/browser/shots/{code}/0.jpg",
    ]


def test_the_link_that_starts_a_task_is_masked() -> None:
    client, logged = _logged_paths()

    client.post("/api/v1/webhook/task/secret-task-token")

    assert logged == ["/api/v1/webhook/task/{token}"]
