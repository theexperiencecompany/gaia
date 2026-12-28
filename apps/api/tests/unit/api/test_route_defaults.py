"""What a list route asks its service for when the client sends only what is required."""

from collections.abc import Awaitable, Callable, Mapping
import contextlib
from typing import NamedTuple
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from starlette.requests import Request

from app.api.v1.endpoints import (
    calendar,
    conversations,
    memory,
    notification,
    reminders,
    skills,
    support,
    usage,
)
from app.models.user_models import AuthenticatedUser
from tests.helpers import last_await

USER = AuthenticatedUser(user_id="u1", timezone="UTC")
REQUEST = Request(
    {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [],
        "query_string": b"",
        "client": ("127.0.0.1", 1),
    }
)


class _Route(NamedTuple):
    handler: Callable[..., Awaitable[object]]
    sent: Mapping[str, object]
    service: str
    asked: Mapping[str, object]


ROUTES = [
    _Route(
        calendar.get_events,
        {"user_id": "u1"},
        "calendar.calendar_service.get_calendar_events",
        {"max_results": 100, "fetch_all": False},
    ),
    _Route(
        conversations.get_conversations_endpoint,
        {"user": USER},
        "conversations.get_conversations",
        {"page": 1, "limit": 10},
    ),
    _Route(
        memory.list_memories,
        {"user": USER},
        "memory.memory_engine.list_memories",
        {"page": 1, "page_size": 20},
    ),
    _Route(
        memory.search_memories,
        {"user": USER, "q": "tea"},
        "memory.memory_engine.recall",
        {"limit": 20},
    ),
    _Route(
        reminders.list_reminders_endpoint,
        {"user": USER},
        "reminders.reminder_scheduler.list_user_reminders",
        {"limit": 100, "skip": 0},
    ),
    _Route(
        skills.list_skills_endpoint,
        {"user_id": "u1"},
        "skills.list_skills",
        {"enabled_only": False},
    ),
    _Route(
        support.get_my_support_requests,
        {"request": REQUEST, "user_id": "u1"},
        "support.get_user_support_requests",
        {"page": 1, "per_page": 10},
    ),
]


@pytest.mark.parametrize("route", ROUTES, ids=lambda route: route.service)
async def test_a_list_route_asks_for_its_documented_page(route: _Route) -> None:
    service = AsyncMock()
    with (
        patch(f"app.api.v1.endpoints.{route.service}", service),
        contextlib.suppress(Exception),  # only the request matters; a mock is no valid answer
    ):
        await route.handler(**route.sent)

    service.assert_awaited_once()
    assert {name: last_await(service).kwargs[name] for name in route.asked} == route.asked


async def test_notifications_default_to_the_first_fifty() -> None:
    with patch.object(notification, "notification_service") as service:
        service.get_user_notifications = AsyncMock(return_value=[])
        service.get_user_notifications_count = AsyncMock(return_value=0)
        page = await notification.get_notifications(current_user=USER)

    assert (page.limit, page.offset) == (50, 0)


async def test_a_repo_is_searched_on_its_main_branch() -> None:
    with patch.object(skills, "discover_skills_from_repo", AsyncMock(return_value=[])) as search:
        await skills.discover_skills_from_github(repo="owner/repo", user_id="u1")

    search.assert_awaited_once_with("owner/repo", "main")


async def test_usage_history_covers_a_week_and_activity_a_year() -> None:
    with (
        patch.object(usage, "usage_service") as service,
        patch.object(usage, "get_activity", AsyncMock()) as activity,
    ):
        service.get_usage_history = AsyncMock(return_value=[])
        await usage.get_usage_history(user_id="u1")
        await usage.get_usage_activity(user_id="u1", user=USER)

    service.get_usage_history.assert_awaited_once_with("u1", None, 7)
    assert last_await(activity).args[1] == 365


async def test_a_client_holding_nothing_streams_the_conversation_from_the_start() -> None:
    with (
        patch.object(conversations, "require_owned_conversation", AsyncMock()),
        patch.object(conversations, "runtime_ports"),
        patch.object(conversations, "follow_screen", MagicMock()) as follow,
        patch.object(conversations, "event_lines", MagicMock()),
        contextlib.suppress(Exception),  # the mocked stream is never read
    ):
        await conversations.conversation_events_endpoint(
            request=REQUEST, conversation_id="c1", user=USER
        )

    assert follow.call_args.args[1:] == ("c1", "u1", 0)
