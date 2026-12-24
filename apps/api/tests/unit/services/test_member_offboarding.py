"""Unit tests for app.services.member_offboarding — nothing runs for a removed member."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.models.scheduler_models import DeactivationReason
from app.services.member_offboarding import stop_acting_for_removed_member
from app.utils.errors import AppError
from tests.helpers import captured_wide_event, last_await

_MOD = "app.services.member_offboarding"
USER = "member-1"


@dataclass
class Seams:
    pause: AsyncMock
    disconnect_platform: AsyncMock
    revoke_links: AsyncMock
    revoke_connected_apps: AsyncMock
    finders: tuple[AsyncMock, ...]


@pytest.fixture
def seams() -> Iterator[Seams]:
    acting = [SimpleNamespace(id="report"), SimpleNamespace(id="daily-brief")]
    with (
        patch(
            f"{_MOD}.task_repository.acting_for", new_callable=AsyncMock, return_value=acting
        ) as find_tasks,
        patch(f"{_MOD}.pause_for", new_callable=AsyncMock) as pause,
        patch(f"{_MOD}.revoke_all_links_for_user", new_callable=AsyncMock) as revoke_links,
        patch(
            f"{_MOD}.revoke_all_for_removed_member", new_callable=AsyncMock
        ) as revoke_connected_apps,
        patch(
            f"{_MOD}.PlatformLinkService.get_linked_platforms",
            new_callable=AsyncMock,
            return_value={"telegram": {"platformUserId": "t-1"}, "discord": {}},
        ) as find_platforms,
        patch(f"{_MOD}.disconnect_platform_account", new_callable=AsyncMock) as disconnect,
    ):
        yield Seams(
            pause, disconnect, revoke_links, revoke_connected_apps, (find_tasks, find_platforms)
        )


@pytest.mark.unit
class TestStopActingForRemovedMember:
    async def test_everything_that_acts_for_them_is_switched_off_as_member_removed(
        self, seams: Seams
    ) -> None:
        removed_at = datetime(2026, 11, 3, 9, 30, tzinfo=UTC)
        with time_machine.travel(removed_at, tick=False):
            await stop_acting_for_removed_member(USER)

        assert [(c.args[0].id, *c.args[1:]) for c in seams.pause.await_args_list] == [
            ("report", DeactivationReason.MEMBER_REMOVED, removed_at),
            ("daily-brief", DeactivationReason.MEMBER_REMOVED, removed_at),
        ]

    async def test_every_link_they_shared_stops_opening(self, seams: Seams) -> None:
        await stop_acting_for_removed_member(USER)

        seams.revoke_links.assert_awaited_once_with(USER)

    async def test_every_connected_app_loses_its_access(self, seams: Seams) -> None:
        await stop_acting_for_removed_member(USER)

        seams.revoke_connected_apps.assert_awaited_once_with(USER)

    async def test_connected_apps_that_would_not_revoke_are_named_in_the_error(
        self, seams: Seams
    ) -> None:
        seams.revoke_connected_apps.side_effect = RuntimeError("postgres down")

        with pytest.raises(AppError) as raised:
            await stop_acting_for_removed_member(USER)

        assert raised.value.why == "Could not stop: connected_apps"
        seams.revoke_links.assert_awaited_once()

    async def test_links_that_would_not_revoke_are_named_in_the_error(self, seams: Seams) -> None:
        seams.revoke_links.side_effect = RuntimeError("db down")

        with pytest.raises(AppError) as raised:
            await stop_acting_for_removed_member(USER)

        assert raised.value.why == "Could not stop: links"

    async def test_every_bot_platform_is_unlinked(self, seams: Seams) -> None:
        await stop_acting_for_removed_member(USER)

        assert [c.args for c in seams.disconnect_platform.await_args_list] == [
            (USER, "telegram"),
            (USER, "discord"),
        ]

    async def test_one_failure_stops_nothing_else_and_is_raised_at_the_end(
        self, seams: Seams
    ) -> None:
        seams.pause.side_effect = [RuntimeError("composio down"), None]

        with pytest.raises(AppError) as raised:
            await stop_acting_for_removed_member(USER)

        assert raised.value.status_code == 503
        assert raised.value.meta == {"user_id": USER, "failed": ["task:report"]}
        assert seams.pause.await_count == 2
        assert seams.disconnect_platform.await_count == 2

    @pytest.mark.parametrize("lookup", ["tasks", "platforms"])
    async def test_a_lookup_that_fails_stops_nothing_else_and_is_named_in_the_error(
        self, seams: Seams, lookup: str
    ) -> None:
        finder = dict(zip(("tasks", "platforms"), seams.finders))
        finder[lookup].side_effect = RuntimeError("postgres down")

        with pytest.raises(AppError) as raised:
            await stop_acting_for_removed_member(USER)

        assert raised.value.why == f"Could not stop: lookup:{lookup}"
        assert raised.value.meta == {"user_id": USER, "failed": [f"lookup:{lookup}"]}
        seams.revoke_links.assert_awaited_once_with(USER)
        seams.revoke_connected_apps.assert_awaited_once_with(USER)
        assert seams.disconnect_platform.await_count == (0 if lookup == "platforms" else 2)

    async def test_a_failed_lookup_is_warned_with_its_name_and_the_member(
        self, seams: Seams
    ) -> None:
        seams.finders[0].side_effect = RuntimeError("postgres down")

        async with captured_wide_event() as event:
            with pytest.raises(AppError):
                await stop_acting_for_removed_member(USER)

        assert event["warnings"] == [
            {
                "msg": "[members] could not stop an item for a removed member",
                "user_id": USER,
                "item": "lookup:tasks",
                "error": "postgres down",
                "error_type": "RuntimeError",
            }
        ]

    async def test_only_the_removed_members_own_items_are_looked_up(self, seams: Seams) -> None:
        await stop_acting_for_removed_member(USER)

        for finder in seams.finders:
            finder.assert_awaited_once()
            assert last_await(finder).args == (USER,)

    async def test_a_clean_stop_counts_every_item(self, seams: Seams) -> None:
        async with captured_wide_event() as event:
            await stop_acting_for_removed_member(USER)

        assert event["member_offboarding"] == {"stopped": 6, "failed": 0}

    async def test_what_could_not_stop_is_warned_counted_and_named_in_the_error(
        self, seams: Seams
    ) -> None:
        seams.pause.side_effect = [RuntimeError("composio down"), None]
        seams.disconnect_platform.side_effect = [None, ConnectionError("discord down")]

        async with captured_wide_event() as event:
            with pytest.raises(AppError) as raised:
                await stop_acting_for_removed_member(USER)

        error = raised.value
        assert error.code == "member_offboarding_incomplete"
        assert error.message == (
            "The member was removed, but some of their automation is still running"
        )
        assert error.why == "Could not stop: task:report, platform:discord"
        assert (
            error.fix == "Remove the member again; each removal retries whatever is still running"
        )
        assert event["member_offboarding"] == {"stopped": 4, "failed": 2}
        assert event["warnings"] == [
            {
                "msg": "[members] could not stop an item for a removed member",
                "user_id": USER,
                "item": item,
                "error": message,
                "error_type": kind,
            }
            for item, message, kind in (
                ("task:report", "composio down", "RuntimeError"),
                ("platform:discord", "discord down", "ConnectionError"),
            )
        ]
