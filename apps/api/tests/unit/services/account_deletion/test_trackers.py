"""Deleting a person from PostHog and Langfuse, against stand-in servers at the HTTP boundary."""

from __future__ import annotations

from base64 import b64encode
import json

import httpx
import pytest
import respx

from app.config.settings import settings
from app.services.account_deletion.trackers import (
    TRACKER_TIMEOUT_SECONDS,
    forget_langfuse_traces,
    forget_posthog_person,
)

UID = "507f1f77bcf86cd799439011"
LANGFUSE = "https://langfuse.test"
BULK_DELETE = "https://us.posthog.com/api/projects/201142/persons/bulk_delete/"

pytestmark = pytest.mark.unit


@pytest.fixture
def posthog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "POSTHOG_PROJECT_TOKEN", "phc_capture")
    monkeypatch.setattr(settings, "POSTHOG_PERSONAL_API_KEY", "phx_delete")
    monkeypatch.setattr(settings, "POSTHOG_PROJECT_ID", "201142")


@pytest.fixture
def langfuse(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "LANGFUSE_PUBLIC_KEY", "pk")
    monkeypatch.setattr(settings, "LANGFUSE_SECRET_KEY", "sk")
    monkeypatch.setattr(settings, "LANGFUSE_HOST", LANGFUSE)


@pytest.mark.usefixtures("posthog")
class TestPostHog:
    @respx.mock
    async def test_the_person_goes_with_their_events_and_recordings(self) -> None:
        route = respx.post(BULK_DELETE).respond(202, json={"persons_deleted": 0})

        await forget_posthog_person(UID)

        request = route.calls.last.request
        assert set(request.extensions["timeout"].values()) == {TRACKER_TIMEOUT_SECONDS}
        assert request.headers["Authorization"] == "Bearer phx_delete"
        assert json.loads(request.content) == {
            "distinct_ids": [UID],
            "delete_events": True,
            "delete_recordings": True,
        }

    @respx.mock
    @pytest.mark.parametrize("status", [401, 403, 429, 500])
    async def test_a_refusal_fails_the_step(self, status: int) -> None:
        respx.post(BULK_DELETE).respond(status)

        with pytest.raises(httpx.HTTPStatusError):
            await forget_posthog_person(UID)

    @pytest.mark.parametrize("missing", ["POSTHOG_PERSONAL_API_KEY", "POSTHOG_PROJECT_ID"])
    async def test_a_missing_key_fails_rather_than_leaving_the_events(
        self, missing: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, missing, None)

        with pytest.raises(RuntimeError) as stopped:
            await forget_posthog_person(UID)

        assert str(stopped.value) == (
            "PostHog captures events but cannot delete them: set POSTHOG_PERSONAL_API_KEY"
            " (person:write) and POSTHOG_PROJECT_ID"
        )

    @respx.mock
    async def test_an_instance_that_captures_nothing_has_nothing_to_delete(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "POSTHOG_PROJECT_TOKEN", None)
        monkeypatch.setattr(settings, "POSTHOG_PERSONAL_API_KEY", None)

        await forget_posthog_person(UID)


def _page(ids: list[str], page: int, pages: int) -> httpx.Response:
    traces = [
        {
            "id": trace_id,
            "timestamp": "2026-11-01T00:00:00Z",
            "public": False,
            "environment": "production",
            "htmlPath": "/t",
            "latency": 1.0,
            "totalCost": 0.0,
            "observations": [],
            "scores": [],
            "tags": [],
        }
        for trace_id in ids
    ]
    meta = {"page": page, "limit": 100, "totalItems": 150, "totalPages": pages}
    return httpx.Response(200, json={"data": traces, "meta": meta})


@pytest.mark.usefixtures("langfuse")
class TestLangfuse:
    @respx.mock
    async def test_every_page_of_traces_is_deleted_in_batches(self) -> None:
        ids = [f"t{n}" for n in range(150)]
        listing = respx.get(f"{LANGFUSE}/api/public/traces").mock(
            side_effect=[_page(ids[:100], 1, 2), _page(ids[100:], 2, 2)]
        )
        deletion = respx.delete(f"{LANGFUSE}/api/public/traces").respond(
            200, json={"message": "queued"}
        )

        await forget_langfuse_traces(UID)

        asked = [call.request for call in listing.calls]
        assert [dict(request.url.params) for request in asked] == [
            {"userId": UID, "page": page, "limit": "100"} for page in ("1", "2")
        ]
        keys = b64encode(b"pk:sk").decode()
        for request in asked:
            assert request.headers["Authorization"] == f"Basic {keys}"
            assert set(request.extensions["timeout"].values()) == {TRACKER_TIMEOUT_SECONDS}
        batches = [json.loads(call.request.content)["traceIds"] for call in deletion.calls]
        assert batches == [ids[:100], ids[100:]]

    @respx.mock
    async def test_a_person_with_no_traces_deletes_none(self) -> None:
        respx.get(f"{LANGFUSE}/api/public/traces").mock(return_value=_page([], 1, 0))
        deletion = respx.delete(f"{LANGFUSE}/api/public/traces")

        await forget_langfuse_traces(UID)

        assert not deletion.called

    @respx.mock
    async def test_an_unreachable_langfuse_fails_the_step(self) -> None:
        respx.get(f"{LANGFUSE}/api/public/traces").respond(503)

        with pytest.raises(Exception, match="503"):
            await forget_langfuse_traces(UID)

    @respx.mock
    @pytest.mark.parametrize("missing", ["LANGFUSE_HOST", "LANGFUSE_SECRET_KEY"])
    async def test_an_instance_without_langfuse_asks_nothing(
        self, missing: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, missing, None)

        await forget_langfuse_traces(UID)
