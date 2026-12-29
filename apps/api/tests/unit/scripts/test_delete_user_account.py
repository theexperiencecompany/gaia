"""The operator's erasure script: who it may touch, and what it reports. The erasing is erase_account's."""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.engine import make_url

from app.config.settings import settings
from app.models.payment_models import SubscriptionDocument
from app.models.user_models import UserDocument
from app.scripts import delete_user_account as script
from app.services.account_deletion.erase import ErasureIncompleteError

UID = "67689b80006f6eec3f6f6df8"
AT = datetime(2026, 6, 1, tzinfo=UTC)

pytestmark = pytest.mark.unit


def _args(**overrides: object) -> argparse.Namespace:
    given: dict[str, object] = {
        "email": "User@Example.COM ",
        "execute": True,
        "uid": UID,
        "confirm_email": " user@example.com",
    }
    return argparse.Namespace(**{**given, **overrides})


@pytest.fixture
def found() -> Iterator[AsyncMock]:
    with (
        patch.object(
            script.user_repository,
            "get_by_email",
            AsyncMock(
                return_value=UserDocument(
                    id=UID,
                    email="user@example.com",
                    name="U",
                    platform_links={"telegram": {"id": "tg-1"}},
                )
            ),
        ) as get_by_email,
        patch.object(
            script.user_repository,
            "count_rows_deleted_with",
            AsyncMock(return_value={"users": 1, "notes": 0}),
        ),
        patch.object(script.conversation_repository, "ids_for_user", AsyncMock(return_value=["c"])),
        patch.object(
            script.e2b_sandbox_repository, "sandbox_ids_for_user", AsyncMock(return_value=["sbx"])
        ),
        patch.object(
            script.subscription_repository,
            "list_for_user",
            AsyncMock(
                return_value=[
                    SubscriptionDocument(
                        dodo_subscription_id=name, user_id=UID, status=status, created_at=AT
                    )
                    for name, status in (("sub_1", "on_hold"), ("sub_0", "expired"))
                ]
            ),
        ),
        patch.object(script, "boot_process"),
    ):
        yield get_by_email


@pytest.fixture
def erased() -> Iterator[AsyncMock]:
    with patch.object(script, "erase_account", AsyncMock()) as erase:
        yield erase


async def test_a_dry_run_shows_what_would_go_and_erases_nothing(
    found: AsyncMock, erased: AsyncMock, capsys: pytest.CaptureFixture[str]
) -> None:
    assert await script._run(_args(execute=False, uid=None, confirm_email=None)) == 0

    for read in (
        script.user_repository.count_rows_deleted_with,
        script.conversation_repository.ids_for_user,
        script.e2b_sandbox_repository.sandbox_ids_for_user,
        script.subscription_repository.list_for_user,
    ):
        assert isinstance(read, AsyncMock)
        assert {asked.args for asked in read.await_args_list} == {(UID,)}

    found.assert_awaited_once_with("user@example.com")
    erased.assert_not_awaited()
    target = make_url(settings.POSTGRES_URL)
    assert capsys.readouterr().out.splitlines() == [
        f"database: {target.host}/{target.database}",
        f"user: user@example.com  uid={UID}  name=U",
        "",
        "=== mode: DRY-RUN ===",
        "",
        "billing: [('dodo', 'sub_1', 'on_hold')]",
        "postgres: {'users': 1}",
        "conversations: 1",
        "e2b sandboxes: ['sbx']",
        "chat accounts: ['telegram']",
        "steps: subscription, composio, chat_accounts, sandbox, deleted_chats, files,"
        " screenshots, checkpoints, juicefs, emails,"
        " posthog, langfuse, redis, workos, postgres",
        "",
        "DRY-RUN complete. To delete, rerun with:",
        f"  --execute --uid {UID} --confirm-email user@example.com",
    ]


@pytest.mark.usefixtures("found")
async def test_the_operator_is_warned_that_apple_keeps_charging(
    capsys: pytest.CaptureFixture[str],
) -> None:
    apple = SubscriptionDocument.model_validate(
        {"apple_original_transaction_id": "2000000001", "user_id": UID, "status": "active"}
    )
    user = UserDocument(id=UID, email="user@example.com", name="U")
    with patch.object(
        script.subscription_repository, "list_for_user", AsyncMock(return_value=[apple])
    ):
        await script._print_inventory(user)
    assert capsys.readouterr().out.splitlines()[:2] == [
        "billing: [('apple', '2000000001', 'active')]",
        "  WARNING: Apple keeps charging until the buyer cancels with Apple; tell them first",
    ]


@pytest.mark.usefixtures("found")
async def test_what_a_person_does_not_have_reads_none(
    capsys: pytest.CaptureFixture[str],
) -> None:
    bare = UserDocument(id=UID, email="user@example.com", name="U")
    with (
        patch.object(script.user_repository, "count_rows_deleted_with", AsyncMock(return_value={})),
        patch.object(script.subscription_repository, "list_for_user", AsyncMock(return_value=[])),
    ):
        await script._print_inventory(bare)
    lines = capsys.readouterr().out.splitlines()
    assert {"billing: none", "postgres: none", "chat accounts: none"} <= set(lines)


@pytest.mark.parametrize(
    ("overrides", "refusal"),
    [
        ({"uid": "0" * 24}, "does not match resolved uid"),
        ({"uid": None}, "does not match resolved uid"),
        ({"confirm_email": "other@example.com"}, "--confirm-email does not match"),
        ({"confirm_email": None}, "--confirm-email does not match"),
    ],
)
@pytest.mark.usefixtures("found")
async def test_execute_refuses_anyone_but_the_person_named_twice(
    overrides: dict[str, object], refusal: str, erased: AsyncMock
) -> None:
    with pytest.raises(SystemExit, match=refusal):
        await script._run(_args(**overrides))

    erased.assert_not_awaited()


async def test_an_unknown_email_aborts(found: AsyncMock, erased: AsyncMock) -> None:
    found.return_value = None

    with pytest.raises(SystemExit, match="no user has this email"):
        await script._run(_args())

    erased.assert_not_awaited()


async def test_a_failed_step_is_named_and_fails_the_run(
    found: AsyncMock, erased: AsyncMock, capsys: pytest.CaptureFixture[str]
) -> None:
    erased.side_effect = ErasureIncompleteError({"posthog": RuntimeError("no key")})

    assert await script._run(_args()) == 1

    erased.assert_awaited_once_with(found.return_value)
    assert capsys.readouterr().out.splitlines()[-3:] == [
        "",
        "FAILED STEPS (the account is still there; run this again):",
        "  - posthog: RuntimeError: no key",
    ]


@pytest.mark.usefixtures("found", "erased")
@pytest.mark.parametrize(
    ("left", "code", "said"), [({"users": 1}, 1, "{'users': 1}"), ({}, 0, "none")]
)
async def test_rows_that_survive_fail_the_run(
    left: dict[str, int], code: int, said: str, capsys: pytest.CaptureFixture[str]
) -> None:
    counted = AsyncMock(return_value=left)
    with patch.object(script.user_repository, "count_rows_deleted_with", counted):
        assert await script._run(_args()) == code

    assert {call.args for call in counted.await_args_list} == {(UID,)}
    assert capsys.readouterr().out.splitlines()[-2:] == ["", f"erased; postgres rows left: {said}"]
