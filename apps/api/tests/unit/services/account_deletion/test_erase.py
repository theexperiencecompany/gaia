"""Erasing one account: what each step asks of its store, what stops it, and what replaces the rows."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
import time_machine
from workos.exceptions import NotFoundException

from app.constants.providers import CredentialProviderName
from app.models.payment_models import PlanType
from app.models.user_models import (
    OnboardingPreferences,
    OnboardingSubdocument,
    PlatformLinkRecord,
    UserDocument,
)
from app.services.account_deletion import erase
from app.services.account_deletion.erase import (
    BILLING_STEP,
    STEPS,
    ErasureIncompleteError,
    Step,
    erase_account,
)
from app.services.account_deletion.summary import LeavingAccount
from shared.py.analytics.catalog.onboarding import HeardFrom
from tests.helpers import last_await

UID = "507f1f77bcf86cd799439011"
NOW = datetime(2026, 12, 24, 9, tzinfo=UTC)
ASKED = datetime(2026, 12, 10, 9, tzinfo=UTC)
USER = UserDocument(
    id=UID,
    email="mira@example.com",
    name="Mira",
    timezone="Asia/Kolkata",
    picture="https://files.test/me.png",
    platform_links={"telegram": PlatformLinkRecord(id="tg-1")},
    onboarding=OnboardingSubdocument(
        completed=True,
        preferences=OnboardingPreferences(profession="founder", heard_from=HeardFrom.PODCAST),
    ),
)
_STEP = {step.name: step.run for step in STEPS}

pytestmark = pytest.mark.unit


async def _scan(keys: list[str]) -> AsyncIterator[str]:
    for key in keys:
        yield key


@pytest.fixture
def redis() -> Iterator[MagicMock]:
    client = MagicMock(delete=AsyncMock())
    client.scan_iter.side_effect = lambda **_: _scan([f"budget:{UID}", f"user:{UID}"])
    with patch.object(erase, "redis_cache", SimpleNamespace(client=client)):
        yield client


@pytest.fixture
def rows() -> Iterator[SimpleNamespace]:
    """Stand in for every repository the last transaction reads or empties."""
    seams = SimpleNamespace(
        users=SimpleNamespace(lock=AsyncMock(return_value=True), delete=AsyncMock()),
        support=SimpleNamespace(delete_for_requester=AsyncMock(return_value=1)),
        summaries=SimpleNamespace(
            create=AsyncMock(),
            usage_of=AsyncMock(return_value="usage"),
            accounts_sharing=AsyncMock(return_value="shared"),
        ),
        subscriptions=SimpleNamespace(list_for_user=AsyncMock(return_value=["sub"])),
        spent=SimpleNamespace(spend_all_of=AsyncMock()),
        reports=SimpleNamespace(delete_by_reporter=AsyncMock()),
        integrations=SimpleNamespace(delete_private_of=AsyncMock()),
        emails=SimpleNamespace(delete_emails_naming=AsyncMock()),
        deletions=SimpleNamespace(get=AsyncMock(return_value=None)),
        apps=SimpleNamespace(
            list_for_user=AsyncMock(return_value=[SimpleNamespace(integration_id="gmail")])
        ),
        cancel=AsyncMock(),
        payments=AsyncMock(return_value=["payment"]),
    )
    with (
        patch.multiple(
            erase,
            user_repository=seams.users,
            support_request_repository=seams.support,
            deleted_account_summary_repository=seams.summaries,
            subscription_repository=seams.subscriptions,
            spent_apple_purchase_repository=seams.spent,
            link_report_repository=seams.reports,
            integration_repository=seams.integrations,
            outbox_repository=seams.emails,
            account_deletion_repository=seams.deletions,
            user_integration_repository=seams.apps,
            cancel_all_for_deletion=seams.cancel,
        ),
        patch.object(erase.payment_service, "get_payment_history", seams.payments),
        patch.object(erase, "summarise", MagicMock(return_value="summary")) as seams.summarise,
        time_machine.travel(NOW, tick=False),
    ):
        yield seams


async def test_no_step_runs_while_dodo_could_still_charge(rows: SimpleNamespace) -> None:
    rows.cancel.side_effect = RuntimeError("dodo is down")
    step = AsyncMock()
    with (
        patch.object(erase, "STEPS", (Step("files", step),)),
        pytest.raises(ErasureIncompleteError) as stopped,
    ):
        await erase_account(USER)

    assert str(stopped.value) == f"{BILLING_STEP}: RuntimeError: dodo is down"
    rows.cancel.assert_awaited_once_with(UID)
    step.assert_not_awaited()
    rows.users.delete.assert_not_awaited()


async def test_a_failed_step_keeps_the_rows_and_the_others_still_run(rows: SimpleNamespace) -> None:
    first, second, third = AsyncMock(), AsyncMock(), AsyncMock()
    first.side_effect, third.side_effect = RuntimeError("away"), ValueError("bad")
    steps = (Step("files", first), Step("sandbox", second), Step("workos", third))
    with (
        patch.object(erase, "STEPS", steps),
        patch.object(erase, "log") as log,
        pytest.raises(ErasureIncompleteError) as stopped,
    ):
        await erase_account(USER)

    assert str(stopped.value) == "files: RuntimeError: away; workos: ValueError: bad"
    second.assert_awaited_once_with(USER)
    rows.users.lock.assert_not_awaited()
    assert log.warning.call_args_list[0].kwargs == {
        "step": "files",
        "user": {"id": UID},
        "error": "away",
        "error_type": "RuntimeError",
    }
    assert "Account erasure step failed" in log.warning.call_args_list[0].args[0]


async def test_the_rows_give_way_to_one_summary(rows: SimpleNamespace, redis: MagicMock) -> None:
    asked = SimpleNamespace(requested_at=ASKED, plan=PlanType.PRO, connected_apps=["slack"])
    rows.deletions.get.return_value = asked
    with patch.object(erase, "STEPS", ()):
        await erase_account(USER)

    rows.payments.assert_awaited_once_with(UID, limit=erase.PAYMENTS_READ)
    rows.support.delete_for_requester.assert_awaited_once_with(user_id=UID, email=USER.email)
    rows.summaries.usage_of.assert_awaited_once_with(UID, ASKED)
    rows.summaries.accounts_sharing.assert_awaited_once_with(
        profession="founder",
        region=erase.region_of("Asia/Kolkata").value,
        heard_from=HeardFrom.PODCAST,
    )
    leaving = LeavingAccount(
        user=USER,
        left_at=ASKED,
        plan=PlanType.PRO,
        connected_apps=["slack"],
        contacted_support=True,
    )
    rows.summarise.assert_called_once_with(leaving, "usage", "shared", ["sub"], ["payment"])
    rows.summaries.create.assert_awaited_once_with("summary")
    for emptied in (
        rows.users.lock,
        rows.deletions.get,
        rows.subscriptions.list_for_user,
        rows.spent.spend_all_of,
        rows.reports.delete_by_reporter,
        rows.integrations.delete_private_of,
        rows.users.delete,
    ):
        emptied.assert_awaited_once_with(UID)
    rows.emails.delete_emails_naming.assert_awaited_once_with(UID, USER.email)
    # Again at the very end: reading the account wrote keys naming it.
    redis.delete.assert_awaited_once()


@pytest.mark.usefixtures("redis")
@pytest.mark.parametrize(
    ("subscriptions", "plan", "requests"), [([], PlanType.FREE, 0), (["sub"], PlanType.PRO, 2)]
)
async def test_an_account_an_operator_erases_is_summed_up_as_it_is_now(
    subscriptions: list[str], plan: PlanType, requests: int, rows: SimpleNamespace
) -> None:
    rows.subscriptions.list_for_user.return_value = subscriptions
    rows.support.delete_for_requester.return_value = requests
    unanswered = USER.model_copy(update={"onboarding": None})
    with patch.object(erase, "STEPS", ()):
        await erase_account(unanswered)

    assert rows.summarise.call_args.args[0] == LeavingAccount(
        user=unanswered,
        left_at=NOW,
        plan=plan,
        connected_apps=["gmail"],
        contacted_support=requests > 0,
    )
    rows.apps.list_for_user.assert_awaited_once_with(UID)
    assert rows.subscriptions.list_for_user.await_args_list == [call(UID), call(UID)]
    assert last_await(rows.summaries.accounts_sharing).kwargs == {
        "profession": erase.profession_of(None).value,
        "region": erase.region_of("Asia/Kolkata").value,
        "heard_from": None,
    }


@pytest.mark.usefixtures("redis")
async def test_an_account_another_run_erased_writes_no_second_summary(
    rows: SimpleNamespace,
) -> None:
    rows.users.lock.return_value = False
    with patch.object(erase, "STEPS", ()):
        await erase_account(USER)
    rows.summaries.create.assert_not_awaited()
    rows.spent.spend_all_of.assert_not_awaited()
    rows.users.delete.assert_not_awaited()


async def test_redis_keys_go_in_batches_with_the_chat_accounts_own(redis: MagicMock) -> None:
    with patch.object(erase, "REDIS_BATCH", 2):
        await _STEP["redis"](USER)

    redis.scan_iter.assert_called_once_with(match=f"*{UID}*", count=2)
    assert redis.delete.await_args_list == [
        call(f"budget:{UID}", f"user:{UID}"),
        call(erase.bot_user_cache_key("telegram", "tg-1")),
    ]


async def test_every_kind_of_file_is_deleted() -> None:
    urls = {
        "file_repository.urls_for_user": ["f"],
        "support_request_repository.attachment_urls_for_user": ["a"],
        "conversation_repository.image_urls_for_user": ["i"],
    }
    stands = [
        patch(f"app.services.account_deletion.erase.{name}", AsyncMock(return_value=found))
        for name, found in urls.items()
    ]
    with (
        stands[0] as files,
        stands[1] as attachments,
        stands[2] as images,
        patch.object(erase, "delete_owner_blobs", AsyncMock()) as deleted,
    ):
        await _STEP["files"](USER)
        await _STEP["files"](USER.model_copy(update={"picture": None}))

    assert deleted.await_args_list == [
        call(UID, {USER.picture, "f", "a", "i"}),
        call(UID, {"f", "a", "i"}),
    ]
    for read in (files, attachments, images):
        assert read.await_args_list == [call(UID), call(UID)]


@pytest.mark.parametrize(
    ("step", "seam", "asked"),
    [
        ("juicefs", "delete_user_workspace", UID),
        ("posthog", "forget_posthog_person", UID),
        ("langfuse", "forget_langfuse_traces", UID),
    ],
)
async def test_a_store_is_asked_to_forget_the_person(step: str, seam: str, asked: str) -> None:
    with patch.object(erase, seam, AsyncMock()) as forget:
        await _STEP[step](USER)
    forget.assert_awaited_once_with(asked)


async def test_every_chat_thread_is_deleted() -> None:
    with (
        patch.object(
            erase.conversation_repository, "ids_for_user", AsyncMock(return_value=["c1", "c2"])
        ) as ids,
        patch.object(erase, "delete_checkpoint_threads", AsyncMock()) as deleted,
    ):
        await _STEP["checkpoints"](USER)
    ids.assert_awaited_once_with(UID)
    deleted.assert_awaited_once_with(["c1", "c2"])


async def test_every_chat_account_is_unlinked() -> None:
    with patch.object(erase.PlatformLinkService, "unlink_account", AsyncMock()) as unlink:
        await _STEP["chat_accounts"](USER)
    unlink.assert_awaited_once_with(UID, "telegram")


def _provider(name: CredentialProviderName, key: str | None) -> AsyncMock:
    """Stand in for the credential store: the key saved in Settings or the environment, or none."""

    async def resolve(asked: CredentialProviderName) -> SimpleNamespace | None:
        assert asked is name
        return None if key is None else SimpleNamespace(api_key=key)

    return AsyncMock(side_effect=resolve)


@pytest.mark.parametrize(("key", "local"), [("saved", False), (None, True)])
async def test_every_sandbox_is_killed_in_e2b_and_on_this_machine(
    key: str | None, local: bool
) -> None:
    mine = SimpleNamespace(kill=AsyncMock())
    memoryless = SimpleNamespace(kill=AsyncMock())
    deployment = SimpleNamespace(local_code_sandbox=local)
    with (
        patch.object(
            erase.e2b_sandbox_repository, "sandbox_ids_for_user", AsyncMock(return_value=["a", "b"])
        ) as ids,
        patch.object(erase.AsyncSandbox, "kill", AsyncMock()) as kill,
        patch.object(erase, "resolve_provider", _provider(CredentialProviderName.E2B, key)),
        patch.object(erase, "get_local_sandbox", return_value=mine) as found,
        patch.object(erase, "MemorylessDockerSandbox", return_value=memoryless) as beside,
        patch.object(
            erase, "settings", SimpleNamespace(E2B_DOMAIN="e2b.test", deployment=deployment)
        ),
    ):
        await _STEP["sandbox"](USER)
    ids.assert_awaited_once_with(UID)
    assert kill.await_args_list == [
        call(sandbox, api_key=key, domain="e2b.test") for sandbox in ("a", "b")
    ]
    assert mine.kill.await_count == int(local)
    assert memoryless.kill.await_count == int(local)
    assert found.call_args_list == beside.call_args_list == ([call(UID)] if local else [])


@pytest.mark.parametrize("configured", [True, False])
async def test_composio_is_asked_only_where_it_is_set_up(configured: bool) -> None:
    value = "set" if configured else None
    composio = MagicMock(delete_every_connected_account=AsyncMock())
    with (
        patch.object(erase, "resolve_provider", _provider(CredentialProviderName.COMPOSIO, value)),
        patch.object(erase, "get_composio_service", return_value=composio),
    ):
        await _STEP["composio"](USER)
    asked = composio.delete_every_connected_account.await_args_list
    assert asked == ([call(UID)] if configured else [])


async def test_the_email_providers_forget_the_address_and_every_email_that_named_it() -> None:
    with (
        patch.object(
            erase.outbox_repository, "email_keys_naming", AsyncMock(return_value=["k1", "k2"])
        ) as named,
        patch.object(erase, "forget_recipient", AsyncMock()) as forget,
    ):
        await _STEP["emails"](USER)
    named.assert_awaited_once_with(UID, USER.email)
    forget.assert_awaited_once_with(USER.email, ["k1", "k2"])


@pytest.mark.parametrize("local_auth", [True, False])
async def test_every_login_goes_and_one_already_gone_is_done(local_auth: bool) -> None:
    logins = MagicMock(
        list_users=AsyncMock(
            return_value=SimpleNamespace(data=[SimpleNamespace(id="w1"), SimpleNamespace(id="w2")])
        ),
        delete_user=AsyncMock(
            side_effect=[NotFoundException(MagicMock(status_code=404), {}), None]
        ),
    )
    with (
        patch.object(
            erase,
            "settings",
            SimpleNamespace(deployment=SimpleNamespace(local_auth=local_auth)),
        ),
        patch.object(
            erase, "get_async_workos_client", return_value=SimpleNamespace(user_management=logins)
        ),
    ):
        await _STEP["workos"](USER)
    if local_auth:
        logins.list_users.assert_not_awaited()
        return
    logins.list_users.assert_awaited_once_with(email=USER.email)
    assert logins.delete_user.await_args_list == [call("w1"), call("w2")]
