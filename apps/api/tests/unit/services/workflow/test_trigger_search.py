"""Trigger search enriches each semantic hit with the user's connection."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.constants.catalog import TRIGGERS_NAMESPACE
from app.models.trigger_config import TriggerSearchResult
from app.services.workflow.trigger_search import TriggerSearchService

EVENT_CREATED = "calendar_event_created"
EVENT_SOON = "calendar_event_starting_soon"


def _hit(slug: str, integration_id: str) -> SimpleNamespace:
    return SimpleNamespace(
        value={
            "event": slug,
            "name": f"{slug} name",
            "description": f"{slug} fires",
            "integration_id": integration_id,
            "integration_name": integration_id.title(),
            "embedding_text": "ignored",
        }
    )


async def _search(
    hits: list[SimpleNamespace], status: AsyncMock, *, limit: int = 15
) -> tuple[list[TriggerSearchResult], AsyncMock]:
    store = SimpleNamespace(asearch=AsyncMock(return_value=hits))
    with (
        patch(
            "app.services.workflow.trigger_search.get_catalog_store",
            new_callable=AsyncMock,
            return_value=store,
        ),
        patch("app.services.oauth.oauth_service.check_integration_status", new=status),
    ):
        results = await TriggerSearchService.search("new meeting", "u1", limit=limit)
    return results, store.asearch


class TestSearch:
    async def test_each_hit_carries_its_connection(self) -> None:
        status = AsyncMock(return_value=True)

        results, asearch = await _search([_hit(EVENT_CREATED, "googlecalendar")], status, limit=3)

        asearch.assert_awaited_once_with((TRIGGERS_NAMESPACE,), query="new meeting", limit=3)
        assert results == [
            TriggerSearchResult(
                event=EVENT_CREATED,
                name=f"{EVENT_CREATED} name",
                description=f"{EVENT_CREATED} fires",
                integration_id="googlecalendar",
                integration_name="Googlecalendar",
                is_connected=True,
            )
        ]

    async def test_the_connection_is_checked_once_per_integration(self) -> None:
        connected = {"googlecalendar": True, "gmail": False}
        status = AsyncMock(side_effect=lambda integration_id, _user: connected[integration_id])

        results, _ = await _search(
            [
                _hit(EVENT_CREATED, "googlecalendar"),
                _hit("gmail_new_message", "gmail"),
                _hit(EVENT_SOON, "googlecalendar"),
            ],
            status,
        )

        assert [r.is_connected for r in results] == [True, False, True]
        assert [c.args for c in status.await_args_list] == [
            ("googlecalendar", "u1"),
            ("gmail", "u1"),
        ]

    async def test_a_failed_connection_check_reads_as_not_connected(self) -> None:
        status = AsyncMock(side_effect=RuntimeError("db down"))

        results, _ = await _search([_hit(EVENT_CREATED, "googlecalendar")], status)

        assert [r.is_connected for r in results] == [False]
