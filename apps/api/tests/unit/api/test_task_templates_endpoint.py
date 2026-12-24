"""Explore's endpoints: the page asked for by default, and who did what on the request's own log."""

from collections.abc import Awaitable, Callable
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.v1.endpoints import task_templates
from tests.helpers import captured_wide_event, last_await

pytestmark = pytest.mark.unit

ME = "6812f0b3c9a14e2b7d5a9b01"


async def test_the_first_page_is_five_and_twenty_from_the_start() -> None:
    page = AsyncMock()
    with patch.object(task_templates.templates, "list_templates", page):
        answer = await task_templates.list_task_templates(MagicMock())

    assert answer is page.return_value
    assert last_await(page).kwargs == {
        "is_featured": None,
        "integration_id": None,
        "limit": 25,
        "offset": 0,
    }


@pytest.mark.parametrize(
    ("ask", "about", "logged"),
    [
        (
            lambda: task_templates.copy_task_template("morning-mail", ME, "UTC"),
            "task_template",
            {"operation": "copy", "reference": "morning-mail"},
        ),
        (
            lambda: task_templates.publish_task("t-1", ME),
            "user_task",
            {"operation": "publish", "id": "t-1"},
        ),
        (
            lambda: task_templates.unpublish_task("t-1", ME),
            "user_task",
            {"operation": "unpublish", "id": "t-1"},
        ),
    ],
    ids=["copy", "publish", "unpublish"],
)
async def test_a_change_to_explore_is_logged_with_who_made_it(
    ask: Callable[[], Awaitable[object]], about: str, logged: dict[str, str]
) -> None:
    done = AsyncMock()
    with (
        patch.object(task_templates, "templates", done),
        patch.object(task_templates, "reading", done),
        patch.object(task_templates, "invalidate_public_pages", AsyncMock()),
        patch.object(task_templates, "capture"),
    ):
        async with captured_wide_event() as event:
            await ask()

    assert (event["user"], event[about]) == ({"id": ME}, logged)
