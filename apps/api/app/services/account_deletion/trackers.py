"""Delete one person from the two services that watch how GAIA is used: PostHog and Langfuse."""

from http import HTTPStatus

import httpx
from langfuse.api import AsyncLangfuseAPI

from app.config.langfuse import langfuse_configured
from app.config.settings import settings

TRACKER_TIMEOUT_SECONDS = 30
AUTHORIZATION = "Authorization"
LANGFUSE_PAGE_SIZE = 100


async def forget_posthog_person(user_id: str) -> None:
    """Delete the person with their events and recordings; PostHog removes them in the background.

    Raises when events are captured but the key that can delete them is missing: skipping would
    report an erasure that left them there.
    """
    if not settings.POSTHOG_PROJECT_TOKEN:
        return
    if not (settings.POSTHOG_PERSONAL_API_KEY and settings.POSTHOG_PROJECT_ID):
        raise RuntimeError(
            "PostHog captures events but cannot delete them: set POSTHOG_PERSONAL_API_KEY"
            " (person:write) and POSTHOG_PROJECT_ID"
        )
    async with httpx.AsyncClient(
        base_url=settings.POSTHOG_API_HOST, timeout=TRACKER_TIMEOUT_SECONDS
    ) as client:
        response = await client.post(
            f"/api/projects/{settings.POSTHOG_PROJECT_ID}/persons/bulk_delete/",
            headers={AUTHORIZATION: f"Bearer {settings.POSTHOG_PERSONAL_API_KEY}"},
            json={"distinct_ids": [user_id], "delete_events": True, "delete_recordings": True},
        )
    if response.status_code != HTTPStatus.NOT_FOUND:
        response.raise_for_status()


async def forget_langfuse_traces(user_id: str) -> None:
    """Delete every trace of the person's runs; Langfuse removes them in the background."""
    host = settings.LANGFUSE_HOST
    if not host or not langfuse_configured():
        return
    async with httpx.AsyncClient(timeout=TRACKER_TIMEOUT_SECONDS) as http:
        traces = AsyncLangfuseAPI(
            base_url=host,
            username=settings.LANGFUSE_PUBLIC_KEY,
            password=settings.LANGFUSE_SECRET_KEY,
            httpx_client=http,
        ).trace
        found: list[str] = []
        page = total_pages = 1
        # Deletion is queued, so a deleted trace may still be listed: read every page first.
        while page <= total_pages:
            listed = await traces.list(user_id=user_id, page=page, limit=LANGFUSE_PAGE_SIZE)
            found.extend(trace.id for trace in listed.data)
            total_pages = listed.meta.total_pages
            page += 1
        for start in range(0, len(found), LANGFUSE_PAGE_SIZE):
            await traces.delete_multiple(trace_ids=found[start : start + LANGFUSE_PAGE_SIZE])
