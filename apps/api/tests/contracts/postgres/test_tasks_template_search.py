"""The chat agent looking for a ready-made task to copy, on what people really published."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import captured_wide_event

from app.agents.tools.template_tools import search_task_templates
from app.config.settings import settings
from app.schemas.tasks import TaskCreateRequest
from app.services.tasks import templates, writing
from app.services.tasks.templates import publish

ME = "6812f0b3c9a14e2b7d5a9b01"
NEW = "6812f0b3c9a14e2b7d5a9b0f"
SITE = "https://gaia.example"


@pytest.fixture(autouse=True)
async def _me(pg_engine: AsyncEngine, make_user: MakeUser, monkeypatch: pytest.MonkeyPatch) -> None:
    await make_user(ME)
    monkeypatch.setattr(settings, "FRONTEND_URL", SITE)


async def _publish(title: str, body: str, *apps: str) -> str:
    request = TaskCreateRequest.model_validate(
        {"title": title, "body": body, "assignee": "gaia", "app_ids": apps}
    )
    task = await writing.create_task(ME, request, "Asia/Kolkata")
    return (await publish(ME, task.id)).slug


async def test_a_template_is_found_by_its_words_with_the_page_to_copy_it_from() -> None:
    slug = await _publish("Morning mail", "Sum up\n\nmy inbox", "gmail")
    await _publish("Standup notes", "Write what I did", "slack")

    async with captured_wide_event() as event:
        found = await search_task_templates.ainvoke({"query": "Inbox summary"})

    assert found == {
        "templates": [
            {
                "title": "Morning mail",
                "summary": "Sum up my inbox",
                "apps": ["Gmail"],
                "url": f"{SITE}/use-cases/{slug}",
            }
        ],
        "explore_url": f"{SITE}/workflows",
    }
    assert event["tool"] == {"name": "search_task_templates", "result_count": 1}


async def test_no_more_are_offered_than_a_reply_can_carry() -> None:
    for number in range(6):
        await _publish(f"Digest {number}", "Sum up my inbox")

    found = await search_task_templates.ainvoke({"query": "digest"})

    assert len(found["templates"]) == 5


async def test_a_word_is_never_found_across_the_end_of_the_title() -> None:
    await _publish("Check in", "Box office news")

    found = await search_task_templates.ainvoke({"query": "inbox"})

    assert found["templates"] == []


async def test_when_nothing_fits_there_is_still_the_page_of_all_of_them() -> None:
    await _publish("Morning mail", "Sum up my inbox")

    found = await search_task_templates.ainvoke({"query": "water my plants"})

    assert found == {"templates": [], "explore_url": f"{SITE}/workflows"}


async def test_an_empty_page_starts_with_what_works_with_the_users_own_apps(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    for title, apps in {
        "Water the plants": [],
        "Sort my mail": ["gmail"],
        "Chase replies": ["gmail"],
        "Close old issues": ["github"],
        "Standup from Slack": ["slack"],
        "Mail to Slack": ["gmail", "slack"],
    }.items():
        slug = await _publish(title, "Do it", *apps)
        async with pg_engine.begin() as db:
            await db.execute(
                text(
                    "UPDATE task_templates SET is_featured = true, user_id = NULL WHERE slug = :slug"
                ),
                {"slug": slug},
            )
    await _publish("Somebody's own", "Do it", "gmail")

    async def ideas_of(user_id: str) -> list[str]:
        with patch.object(
            templates, "get_connected_integration_ids", AsyncMock(return_value={"gmail", "github"})
        ):
            return [idea.title for idea in await templates.ideas_for(user_id)]

    # One for each app first, then one that needs none; never one for an app that is not there.
    await make_user(NEW)
    assert await ideas_of(NEW) == ["Close old issues", "Chase replies", "Water the plants"]
    # Whoever gave GAIA something to do before knows how it goes.
    assert await ideas_of(ME) == []
