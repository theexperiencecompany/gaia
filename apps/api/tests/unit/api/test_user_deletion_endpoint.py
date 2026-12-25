"""POST, GET and DELETE /user/deletion: the word that confirms, the flag that hides it, and who may not leave."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, call, patch

from fastapi import FastAPI, Request
from httpx import AsyncClient
import pytest

from app.api.v1.dependencies.oauth_dependencies import get_account_holder
from app.api.v1.endpoints.user_deletion import (
    delete_account,
    get_account_deletion,
    restore_deleted_account,
)
from app.constants.account_deletion import DeletionSurface
from app.constants.auth import InstanceRole
from app.models.payment_models import PlanType, UserSubscriptionStatus
from app.models.user_models import AccountDeletionState
from app.schemas.account_deletion import DeleteAccountRequest, DeletionEnds
from app.services.account_deletion import lifecycle
from tests.conftest import FAKE_USER
from tests.helpers import captured_wide_event

URL = "/api/v1/user/deletion"
ERASED = datetime(2027, 1, 7, 9, tzinfo=UTC)
CONFIRMED = {"confirm": "DELETE"}

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def ends() -> Iterator[AsyncMock]:
    with patch(
        "app.api.v1.endpoints.user_deletion.deletion_ends",
        AsyncMock(return_value=DeletionEnds(subscription=True, apps=False)),
    ) as read:
        yield read


@pytest.fixture
def flag() -> Iterator[AsyncMock]:
    with patch.object(lifecycle, "is_enabled", AsyncMock(return_value=True)) as enabled:
        yield enabled


@pytest.fixture
def opened() -> Iterator[AsyncMock]:
    plan = UserSubscriptionStatus(user_id=FAKE_USER.user_id, plan_type=PlanType.PRO)
    with (
        patch.object(lifecycle, "_open_deletion", AsyncMock(return_value=ERASED)) as open_deletion,
        patch.object(
            lifecycle.payment_service,
            "get_user_subscription_status",
            AsyncMock(return_value=plan),
        ),
    ):
        yield open_deletion


@pytest.fixture
def sign_in(test_app: FastAPI) -> Iterator[Callable[..., None]]:
    """Sign in as the test user with fields changed, until the test ends."""
    before = test_app.dependency_overrides[get_account_holder]

    def as_user(**changes: object) -> None:
        user = FAKE_USER.model_copy(update=changes)
        test_app.dependency_overrides[get_account_holder] = lambda: user

    yield as_user
    test_app.dependency_overrides[get_account_holder] = before


@pytest.mark.usefixtures("flag")
class TestDeleting:
    @pytest.mark.parametrize(
        ("client_type", "surface"),
        [({}, DeletionSurface.WEB), ({"X-Client-Type": "mobile"}, DeletionSurface.PHONE)],
    )
    async def test_the_account_is_locked_and_the_date_answered(
        self,
        client_type: dict[str, str],
        surface: DeletionSurface,
        client: AsyncClient,
        opened: AsyncMock,
    ) -> None:
        response = await client.post(URL, json=CONFIRMED, headers=client_type)

        assert response.status_code == 200
        assert response.json() == {"erase_after": "2027-01-07T09:00:00Z"}
        opened.assert_awaited_once_with(FAKE_USER.user_id, surface, PlanType.PRO)

    @pytest.mark.parametrize("body", [{}, {"confirm": "delete"}, {"confirm": True}])
    async def test_nothing_happens_without_the_exact_word(
        self, body: dict[str, object], client: AsyncClient, opened: AsyncMock
    ) -> None:
        assert (await client.post(URL, json=body)).status_code == 422
        opened.assert_not_awaited()

    async def test_asking_again_answers_the_first_date(
        self, sign_in: Callable[..., None], client: AsyncClient, opened: AsyncMock
    ) -> None:
        sign_in(deletion=AccountDeletionState(erase_after=ERASED))
        response = await client.post(URL, json=CONFIRMED)
        assert response.json() == {"erase_after": "2027-01-07T09:00:00Z"}
        opened.assert_not_awaited()

    async def test_the_administrator_cannot_delete_the_account_the_instance_needs(
        self, sign_in: Callable[..., None], client: AsyncClient, opened: AsyncMock
    ) -> None:
        sign_in(role=InstanceRole.ADMIN)
        response = await client.post(URL, json=CONFIRMED)
        assert (response.status_code, response.json()["code"]) == (409, "cannot_remove_admin")
        assert (await client.get(URL)).json()["available"] is False
        opened.assert_not_awaited()


async def test_switched_off_it_is_neither_offered_nor_possible(
    flag: AsyncMock, client: AsyncClient, opened: AsyncMock
) -> None:
    flag.return_value = False
    assert (await client.get(URL)).json() == {
        "available": False,
        "grace_days": 14,
        "ends": {
            "subscription": True,
            "pro_until": None,
            "apps": False,
            "apple_subscription": False,
        },
        "erase_after": None,
    }
    response = await client.post(URL, json=CONFIRMED)
    assert (response.status_code, response.json()["code"]) == (
        404,
        "account_deletion_unavailable",
    )
    opened.assert_not_awaited()


async def test_the_status_offers_deletion_until_it_is_asked_for_then_names_the_date(
    flag: AsyncMock, ends: AsyncMock
) -> None:
    offered = await get_account_deletion(FAKE_USER)
    locked = FAKE_USER.model_copy(update={"deletion": AccountDeletionState(erase_after=ERASED)})
    waiting = await get_account_deletion(locked)

    assert (offered.available, offered.erase_after) == (True, None)
    assert (waiting.available, waiting.erase_after) == (False, ERASED)
    flag.assert_awaited_once()
    assert ends.await_args_list == [call(FAKE_USER.user_id)] * 2


@pytest.mark.usefixtures("flag", "opened")
async def test_every_call_names_the_account_in_the_log() -> None:
    on_the_web = Request({"type": "http", "headers": []})
    calls: list[tuple[str, Callable[[], Awaitable[object]]]] = [
        ("account_deletion_status", lambda: get_account_deletion(FAKE_USER)),
        (
            "delete_account",
            lambda: delete_account(DeleteAccountRequest(confirm="DELETE"), on_the_web, FAKE_USER),
        ),
        ("restore_account", lambda: restore_deleted_account(FAKE_USER)),
    ]
    with patch("app.api.v1.endpoints.user_deletion.restore_account", AsyncMock()):
        for operation, ask in calls:
            async with captured_wide_event() as live:
                await ask()
                event = dict(live)
            assert (event["operation"], event["user"]) == (operation, {"id": FAKE_USER.user_id})


async def test_a_locked_account_can_be_restored_with_the_flag_off(
    flag: AsyncMock, sign_in: Callable[..., None], client: AsyncClient
) -> None:
    flag.return_value = False
    sign_in(deletion=AccountDeletionState(erase_after=ERASED))
    with patch("app.api.v1.endpoints.user_deletion.restore_account", AsyncMock()) as restore:
        assert (await client.delete(URL)).status_code == 204
    restore.assert_awaited_once_with(FAKE_USER.user_id)


async def test_nobody_signed_in_deletes_nothing(unauthed_client: AsyncClient) -> None:
    assert (await unauthed_client.post(URL, json=CONFIRMED)).status_code == 401
    assert (await unauthed_client.delete(URL)).status_code == 401
