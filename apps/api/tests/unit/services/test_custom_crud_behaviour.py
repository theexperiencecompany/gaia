"""Behaviour tests for custom_crud's creator-side insert, update and delete."""

from collections.abc import Generator
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from app.constants.log_tags import LogTag
from app.constants.public_pages import PublicPageDomain
from app.models.integration_models import UpdateCustomIntegrationRequest
from app.models.mcp_config import MCPConfig
from app.services.integrations.custom_crud import (
    _delete_owned_integration,
    update_custom_integration,
)
from tests.connector_factories import make_connector_doc, make_connector_spec

pytestmark = pytest.mark.unit

_MODULE = "app.services.integrations.custom_crud"


@contextmanager
def _delete_seams(invalidate: AsyncMock) -> Generator[MagicMock]:
    with (
        patch(f"{_MODULE}.integration_repository.delete_custom", AsyncMock(return_value=True)),
        patch(
            f"{_MODULE}.user_integration_repository.user_ids_with_integration",
            AsyncMock(return_value=[]),
        ),
        patch(
            f"{_MODULE}.user_integration_repository.user_ids_keeping_connector",
            AsyncMock(return_value=[]),
        ),
        patch(f"{_MODULE}.drop_local_sessions", AsyncMock()),
        patch(f"{_MODULE}.invalidate_mcp_tools_cache", invalidate),
        patch(f"{_MODULE}.cleanup_integration_catalog", AsyncMock()),
        patch(f"{_MODULE}.log") as mock_log,
    ):
        yield mock_log


@contextmanager
def _marketplace_seams(deleted: bool) -> Generator[list[tuple[object, ...]]]:
    """Record, in order, what a creator-side delete does to the marketplace."""
    calls: list[tuple[object, ...]] = []

    def record(name: str, result: object = None) -> AsyncMock:
        async def call(*args: object) -> object:
            calls.append((name, *args))
            return result

        return AsyncMock(side_effect=call)

    with (
        _delete_seams(AsyncMock()),
        patch(f"{_MODULE}.integration_repository.delete_custom", record("delete", deleted)),
        patch(f"{_MODULE}.remove_public_integration", AsyncMock()),
        patch(f"{_MODULE}.invalidate_public_pages", record("invalidate_public_pages")),
    ):
        yield calls


class TestDeleteOwnedIntegration:
    async def test_tools_cache_invalidation_failure_is_warned_and_delete_still_succeeds(
        self,
    ) -> None:
        doc = MagicMock(is_public=False, category="custom")
        doc.mcp_config = None
        invalidate = AsyncMock(side_effect=RuntimeError("cache down"))

        with _delete_seams(invalidate) as mock_log:
            deleted = await _delete_owned_integration(doc, "user-1", "int-1")

        assert deleted is True
        mock_log.warning.assert_called_once_with(
            f"{LogTag.INTEGRATION} Failed to invalidate the MCP tools cache",
            error="cache down",
            error_type="RuntimeError",
            integration_id="int-1",
        )

    async def test_deleting_a_published_integration_clears_the_marketplace_once_it_is_gone(
        self,
    ) -> None:
        doc = MagicMock(is_public=True, category="custom")
        doc.mcp_config = None

        with _marketplace_seams(deleted=True) as calls:
            await _delete_owned_integration(doc, "user-1", "int-1")

        assert calls == [
            ("delete", "int-1", "user-1"),
            ("invalidate_public_pages", PublicPageDomain.INTEGRATIONS),
        ]

    async def test_deleting_a_private_integration_leaves_the_marketplace_alone(self) -> None:
        doc = MagicMock(is_public=False, category="custom")
        doc.mcp_config = None

        with _marketplace_seams(deleted=True) as calls:
            await _delete_owned_integration(doc, "user-1", "int-1")

        assert calls == [("delete", "int-1", "user-1")]

    async def test_deleting_a_connector_spares_the_adopters_who_approved_it(self) -> None:
        doc = make_connector_doc("conn-1", "owner", make_connector_spec("cli"))

        async def keeping(integration_id: str, owner_id: str) -> list[str]:
            return ["adopter"] if (integration_id, owner_id) == ("conn-1", "owner") else []

        retire, remove, bust, forget = (
            AsyncMock(return_value=True),
            AsyncMock(return_value=True),
            AsyncMock(),
            AsyncMock(),
        )
        with (
            _delete_seams(AsyncMock()),
            patch(f"{_MODULE}.integration_repository.retire_custom", retire),
            patch(
                f"{_MODULE}.user_integration_repository.user_ids_keeping_connector",
                AsyncMock(side_effect=keeping),
            ),
            patch(
                f"{_MODULE}.user_integration_repository.user_ids_with_integration",
                AsyncMock(return_value=["owner", "adopter", "leaver"]),
            ),
            patch(f"{_MODULE}.integration_repository.delete_abandoned", AsyncMock()),
            patch(f"{_MODULE}.mcp_credentials_repository.delete_for_integration", forget),
            patch(f"{_MODULE}.remove_user_integration", remove),
            patch(f"{_MODULE}.invalidate_user_integration_caches", bust),
        ):
            deleted = await _delete_owned_integration(doc, "owner", "conn-1")

        assert deleted is True
        retire.assert_awaited_once_with("conn-1", "owner")
        assert [c.args for c in remove.await_args_list] == [
            ("owner", "conn-1"),
            ("leaver", "conn-1"),
        ]
        assert forget.await_args_list == remove.await_args_list
        assert [c.args for c in bust.await_args_list] == [("owner",), ("adopter",), ("leaver",)]

    @pytest.mark.parametrize(
        ("retired", "public", "cleared"),
        [
            pytest.param(True, True, [call(PublicPageDomain.INTEGRATIONS)], id="published"),
            pytest.param(True, False, [], id="private"),
            pytest.param(False, True, [], id="not the caller's to retire"),
        ],
    )
    async def test_retiring_a_connector_others_keep_clears_the_marketplace_only_when_it_was_listed(
        self, retired: bool, public: bool, cleared: list[object]
    ) -> None:
        doc = make_connector_doc("conn-1", "owner", make_connector_spec("cli"))
        doc.is_public = public
        unlink, clear = AsyncMock(return_value=True), AsyncMock()
        with (
            _delete_seams(AsyncMock()),
            patch(
                f"{_MODULE}.integration_repository.retire_custom", AsyncMock(return_value=retired)
            ),
            patch(
                f"{_MODULE}.user_integration_repository.user_ids_keeping_connector",
                AsyncMock(return_value=["adopter"]),
            ),
            patch(
                f"{_MODULE}.user_integration_repository.user_ids_with_integration",
                AsyncMock(return_value=["adopter", "leaver"]),
            ),
            patch(f"{_MODULE}._unlink_member", unlink),
            patch(f"{_MODULE}.remove_public_integration", AsyncMock()),
            patch(f"{_MODULE}.invalidate_public_pages", clear),
            patch(f"{_MODULE}.invalidate_user_integration_caches", AsyncMock()),
        ):
            deleted = await _delete_owned_integration(doc, "owner", "conn-1")

        assert deleted is retired
        assert clear.await_args_list == cleared
        assert unlink.await_args_list == ([call("leaver", "conn-1")] if retired else [])

    async def test_a_delete_that_removed_nothing_leaves_the_marketplace_alone(self) -> None:
        doc = MagicMock(is_public=True, category="custom")
        doc.mcp_config = None

        with _marketplace_seams(deleted=False) as calls:
            deleted = await _delete_owned_integration(doc, "user-1", "int-1")

        assert deleted is False
        assert calls == [("delete", "int-1", "user-1")]


class TestUpdateCustomIntegrationClearsThePublicPages:
    @pytest.mark.parametrize(
        ("is_public", "expected"),
        [
            pytest.param(True, [PublicPageDomain.INTEGRATIONS], id="published, edited"),
            pytest.param(False, [], id="private, edited"),
        ],
    )
    async def test_an_edit_clears_them_when_the_integration_is_published(
        self, is_public: bool, expected: list[PublicPageDomain]
    ) -> None:
        with (
            patch(f"{_MODULE}.integration_repository") as repo,
            patch(
                f"{_MODULE}.user_integration_repository.user_ids_with_integration",
                AsyncMock(return_value=[]),
            ),
            patch(f"{_MODULE}.invalidate_public_pages", new_callable=AsyncMock) as invalidate_pages,
            patch(f"{_MODULE}.queue_published_review", new_callable=AsyncMock) as review,
        ):
            repo.get_custom_for_user = AsyncMock(
                return_value=MagicMock(is_public=is_public, mcp_config=None)
            )
            repo.update = AsyncMock(return_value=MagicMock(is_public=is_public))
            await update_custom_integration(
                "user-1",
                "int-1",
                UpdateCustomIntegrationRequest.model_validate({"name": "Renamed"}),
            )

        assert [c.args[0] for c in invalidate_pages.await_args_list] == expected
        # Else a harmless app could be published, then renamed to a bank.
        assert review.await_args_list == [call("int-1")] * len(expected)

    async def test_an_edit_that_stored_nothing_leaves_them_alone(self) -> None:
        with (
            patch(f"{_MODULE}.integration_repository") as repo,
            patch(
                f"{_MODULE}.user_integration_repository.user_ids_with_integration",
                AsyncMock(return_value=[]),
            ),
            patch(f"{_MODULE}.invalidate_public_pages", new_callable=AsyncMock) as invalidate_pages,
            patch(f"{_MODULE}.queue_published_review", new_callable=AsyncMock),
        ):
            repo.get_custom_for_user = AsyncMock(
                return_value=MagicMock(is_public=True, mcp_config=None)
            )
            repo.update = AsyncMock(return_value=None)
            await update_custom_integration(
                "user-1",
                "int-1",
                UpdateCustomIntegrationRequest.model_validate({"name": "Renamed"}),
            )

        invalidate_pages.assert_not_awaited()


class TestRenamingClearsTheToolRollUp:
    """The roll-up names each app beside its tools; an unchanged tool list no longer rebuilds it."""

    @pytest.mark.parametrize(
        ("edit", "stored", "cleared"),
        [
            pytest.param({"name": "Renamed"}, True, 1, id="renamed"),
            pytest.param({"description": "New words"}, True, 0, id="name untouched"),
            pytest.param({"name": "Renamed"}, False, 0, id="nothing stored"),
        ],
    )
    async def test_only_a_stored_rename_clears_it(
        self, edit: dict[str, str], stored: bool, cleared: int
    ) -> None:
        with (
            patch(f"{_MODULE}.integration_repository") as repo,
            patch(
                f"{_MODULE}.user_integration_repository.user_ids_with_integration",
                AsyncMock(return_value=[]),
            ),
            patch(f"{_MODULE}.invalidate_mcp_tools_cache", new_callable=AsyncMock) as clear,
        ):
            repo.get_custom_for_user = AsyncMock(
                return_value=MagicMock(is_public=False, mcp_config=None)
            )
            repo.update = AsyncMock(return_value=MagicMock(is_public=False) if stored else None)
            await update_custom_integration(
                "user-1", "int-1", UpdateCustomIntegrationRequest.model_validate(edit)
            )

        assert clear.await_count == cleared


class TestUpdateCustomIntegrationBustsConnectedUsersCaches:
    @pytest.mark.parametrize(
        ("request_body", "busted"),
        [
            pytest.param({"name": "Renamed"}, True, id="name"),
            pytest.param({"description": "New words"}, True, id="description"),
            pytest.param({"auth_type": "none"}, False, id="sign-in only"),
        ],
    )
    async def test_only_a_catalog_field_edit_busts_them(
        self, request_body: dict[str, str], busted: bool
    ) -> None:
        with (
            patch(f"{_MODULE}.integration_repository") as repo,
            patch(f"{_MODULE}.invalidate_integration_users_caches", AsyncMock()) as bust,
        ):
            repo.get_custom_for_user = AsyncMock(
                return_value=MagicMock(
                    is_public=False, mcp_config=MCPConfig(server_url="https://example.com")
                )
            )
            repo.update = AsyncMock(return_value=MagicMock(is_public=False))
            await update_custom_integration(
                "user-1", "int-1", UpdateCustomIntegrationRequest.model_validate(request_body)
            )

        assert bust.await_args_list == ([call("int-1")] if busted else [])
