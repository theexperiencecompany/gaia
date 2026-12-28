"""Deleting an account end to end on real Postgres and Redis: ask, lock, restore, erase, and every failure.

The erasure's own steps run for real against Postgres and Redis. What lies outside this machine is
a stand-in at its client: Dodo, Composio, E2B, the file stores, the mount, Resend, PostHog,
Langfuse, WorkOS and the checkpointer.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import json
from unittest.mock import AsyncMock, patch

from dodopayments import DodoPayments
import pytest
from redis.asyncio import Redis
import respx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.test_account_erasure_stores import (
    DODO,
    dodo_subscription,
    person_to_erase,
)
from tests.helpers import ensure_postgres_conversation, present

from app.constants.account_deletion import DeletionSurface, SummaryFeature
from app.constants.auth import ACCOUNT_DELETION_GRACE_DAYS
from app.constants.error_codes import ACCOUNT_ERASURE_STARTED
from app.constants.integrations import IntegrationStatus
from app.db.repositories.account_deletions import account_deletion_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.repositories.users import user_repository
from app.db.tables.timeline import TimelineEntryRow
from app.models.integration_models import UserIntegrationDocument
from app.models.outbox_models import (
    AccountDeletionTask,
    AccountDeletionWork,
)
from app.models.payment_models import PlanType, SubscriptionStatus
from app.models.user_models import (
    AuthenticatedUser,
    UserDocument,
)
from app.models.webhook_models import DodoSubscriptionData
from app.schemas.account_deletion import DeletionEnds
from app.scripts.delete_user_account import rows_to_delete
from app.services.account_deletion import erase, lifecycle
from app.services.account_deletion.effects import run_deletion_work
from app.services.account_deletion.ends import deletion_ends
from app.services.account_deletion.erase import STEPS, ErasureIncompleteError, erase_account
from app.services.account_deletion.job import erase_due_accounts
from app.services.account_deletion.metrics import ErasureOutcome
from app.services.payments.dodo_snapshot import dodo_snapshot
from app.services.payments.payment_service import DodoPaymentService, payment_service
from app.services.payments.subscription_events import (
    SubscriptionEvent,
    SubscriptionEventKind,
    apply_subscription_event,
)
from app.utils.auth_utils import build_user_context
from app.utils.errors import AppError
from shared.py.ids import new_object_id


@dataclass
class Outside:
    """Every stand-in for a store that is not Postgres or Redis, by the step that empties it."""

    calls: dict[str, AsyncMock] = field(default_factory=dict)


#: The function each outside step ends in, patched where the erasure looks it up.
_SEAMS = {
    "subscription": "cancel_all_for_deletion",
    "files": "delete_owner_blobs",
    "checkpoints": "delete_checkpoint_threads",
    "juicefs": "delete_user_workspace",
    "posthog": "forget_posthog_person",
    "langfuse": "forget_langfuse_traces",
    "emails": "forget_recipient",
}


@pytest.fixture
def outside() -> Iterator[Outside]:
    stands = Outside({step: AsyncMock() for step in _SEAMS})
    login = AsyncMock()
    login.list_users.return_value.data = []
    with patch.multiple(erase, **{name: stands.calls[step] for step, name in _SEAMS.items()}):
        with (
            patch.object(erase, "get_async_workos_client") as workos,
            patch.object(erase, "resolve_provider", AsyncMock(return_value=None)),
            patch.object(erase.payment_service, "get_payment_history", AsyncMock(return_value=[])),
            patch.object(lifecycle, "is_enabled", AsyncMock(return_value=True)),
        ):
            workos.return_value.user_management = login
            stands.calls["workos"] = login.list_users
            yield stands


async def _signed_in(user_id: str) -> AuthenticatedUser:
    return build_user_context(present(await user_repository.get(user_id)), auth_provider="workos")


async def _ask(user: UserDocument) -> datetime:
    return await lifecycle.request_deletion(await _signed_in(user.id), DeletionSurface.WEB)


async def _let_the_days_pass(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE account_deletions SET erase_after = now(), run_after = now()")
        )


async def _set_subscription(
    engine: AsyncEngine, user_id: str, status: SubscriptionStatus, paid_until: datetime
) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE subscriptions SET status = :status, next_billing_date = :paid_until"
                " WHERE user_id = :id"
            ),
            {"status": status.value, "paid_until": paid_until, "id": user_id},
        )


async def _summaries(engine: AsyncEngine) -> list[dict[str, object]]:
    async with engine.connect() as connection:
        found = await connection.execute(text("SELECT * FROM deleted_account_summaries"))
        return [dict(row) for row in found.mappings()]


async def _outbox_tasks(engine: AsyncEngine, user_id: str) -> list[str]:
    async with engine.connect() as connection:
        found = await connection.execute(
            text("SELECT payload ->> 'task' FROM outbox WHERE user_id = :id ORDER BY 1"),
            {"id": user_id},
        )
        return [str(task) for task in found.scalars()]


@pytest.mark.usefixtures("outside")
class TestAsking:
    async def test_asking_locks_at_once_and_owes_everything_that_must_end(
        self, pg_engine: AsyncEngine
    ) -> None:
        user = await person_to_erase(pg_engine)
        before = datetime.now(UTC)

        erase_after = await _ask(user)

        days = timedelta(days=ACCOUNT_DELETION_GRACE_DAYS)
        assert before + days <= erase_after <= datetime.now(UTC) + days
        assert present((await _signed_in(user.id)).deletion).erase_after == erase_after
        assert await _outbox_tasks(pg_engine, user.id) == [
            "disconnect_apps",
            "end_subscription",
            "stop_work",
            "tell_owner",
            "unlink_chats",
        ]

    async def test_asking_twice_answers_one_date_and_owes_nothing_twice(
        self, pg_engine: AsyncEngine
    ) -> None:
        user = await person_to_erase(pg_engine)
        unlocked = await _signed_in(user.id)

        first = await lifecycle.request_deletion(unlocked, DeletionSurface.WEB)
        # The same stale session again, as two quick taps on two devices would send it.
        second = await lifecycle.request_deletion(unlocked, DeletionSurface.PHONE)

        assert first == second
        assert len(await _outbox_tasks(pg_engine, user.id)) == len(AccountDeletionTask)

    async def test_restoring_unlocks_and_keeps_every_row(self, pg_engine: AsyncEngine) -> None:
        user = await person_to_erase(pg_engine)
        before = await rows_to_delete(user.id)
        await _ask(user)

        await lifecycle.restore_account(user.id)
        await _let_the_days_pass(pg_engine)

        assert (await _signed_in(user.id)).deletion is None
        assert await erase_due_accounts() == {}
        after = await rows_to_delete(user.id)
        # The timeline grew: it says the deletion was asked for and taken back.
        assert after.pop(TimelineEntryRow.__tablename__) > before.pop(
            TimelineEntryRow.__tablename__
        )
        assert {t: n for t, n in after.items() if t in before} == before

    async def test_what_it_ends_reads_the_same_after_it_has_ended(
        self, pg_engine: AsyncEngine
    ) -> None:
        user = await person_to_erase(pg_engine)
        assert await deletion_ends(user.id) == DeletionEnds(subscription=False, apps=False)
        await user_integration_repository.create(
            UserIntegrationDocument(
                user_id=user.id, integration_id="gmail", status=IntegrationStatus.CONNECTED
            )
        )
        paid_until = datetime.now(UTC) + timedelta(days=5)
        await _set_subscription(pg_engine, user.id, SubscriptionStatus.ACTIVE, paid_until)
        had = DeletionEnds(subscription=True, pro_until=paid_until, apps=True)
        assert await deletion_ends(user.id) == had

        await _ask(user)
        await user_integration_repository.delete_for_user(user.id, "gmail")
        assert await deletion_ends(user.id) == had

    @pytest.mark.parametrize(
        ("status", "paid_for"),
        [
            # The days ran out, and Dodo's word that they did has or has not reached us yet.
            (SubscriptionStatus.EXPIRED, timedelta(days=-1)),
            (SubscriptionStatus.ACTIVE, timedelta(seconds=-1)),
            # Held for a failed payment, so ended when they asked.
            (SubscriptionStatus.CANCELLED, timedelta(days=9)),
        ],
    )
    async def test_no_pro_is_promised_once_no_paid_days_are_left(
        self, status: SubscriptionStatus, paid_for: timedelta, pg_engine: AsyncEngine
    ) -> None:
        user = await person_to_erase(pg_engine)
        later = datetime.now(UTC) + timedelta(days=3)
        await _set_subscription(pg_engine, user.id, SubscriptionStatus.ACTIVE, later)
        await _ask(user)

        await _set_subscription(pg_engine, user.id, status, datetime.now(UTC) + paid_for)

        assert await deletion_ends(user.id) == DeletionEnds(subscription=True, apps=False)

    async def test_restoring_is_refused_once_erasing_started(self, pg_engine: AsyncEngine) -> None:
        user = await person_to_erase(pg_engine)
        await _ask(user)
        await _let_the_days_pass(pg_engine)
        await account_deletion_repository.claim_due(timedelta(minutes=30))

        with pytest.raises(AppError) as refused:
            await lifecycle.restore_account(user.id)

        assert (refused.value.status_code, refused.value.code) == (409, ACCOUNT_ERASURE_STARTED)
        assert (await _signed_in(user.id)).deletion is not None


class TestErasing:
    async def test_only_the_anonymous_row_is_left(
        self, pg_engine: AsyncEngine, redis: Redis, outside: Outside
    ) -> None:
        gone, kept = await person_to_erase(pg_engine), await person_to_erase(pg_engine)
        kept_before = await rows_to_delete(kept.id)
        await _ask(gone)
        await redis.set(f"budget:{gone.id}:daily", "1")
        await redis.set(f"budget:{kept.id}:daily", "1")
        await _let_the_days_pass(pg_engine)

        assert await erase_due_accounts() == {ErasureOutcome.ERASED: 1}

        assert await rows_to_delete(gone.id) == {}
        assert await redis.keys(f"*{gone.id}*") == []
        assert await redis.exists(f"budget:{kept.id}:daily")
        assert await rows_to_delete(kept.id) == kept_before
        [summary] = await _summaries(pg_engine)
        assert (summary["plan"], summary["first_used_feature"]) == ("free", SummaryFeature.NONE)
        # Two people live in this database: too few to name a profession or a region.
        assert (summary["profession"], summary["region"]) == ("other", "other")
        written = " ".join(str(value) for value in summary.values())
        assert gone.id not in written and gone.email not in written
        for step, stand in outside.calls.items():
            assert stand.await_count == 1, step

    async def test_nothing_is_erased_while_dodo_could_still_charge(
        self, pg_engine: AsyncEngine, outside: Outside
    ) -> None:
        user = await person_to_erase(pg_engine)
        await _ask(user)
        await _let_the_days_pass(pg_engine)
        before = await rows_to_delete(user.id)
        outside.calls["subscription"].side_effect = RuntimeError("Dodo refused")

        assert await erase_due_accounts() == {ErasureOutcome.RETRYING: 1}

        assert await rows_to_delete(user.id) == before
        for step, stand in outside.calls.items():
            assert stand.await_count == (step == "subscription"), step

    @pytest.mark.parametrize(
        "step", [*(name for name in _SEAMS if name != "subscription"), "workos"]
    )
    async def test_a_step_that_fails_keeps_the_account_and_the_next_run_finishes(
        self, step: str, pg_engine: AsyncEngine, outside: Outside
    ) -> None:
        user = await person_to_erase(pg_engine)
        await _ask(user)
        await _let_the_days_pass(pg_engine)
        outside.calls[step].side_effect = RuntimeError("away")

        assert await erase_due_accounts() == {ErasureOutcome.RETRYING: 1}

        waiting = present(await account_deletion_repository.get(user.id))
        assert waiting.attempts == 1
        async with pg_engine.connect() as connection:
            error = (
                await connection.execute(text("SELECT last_error FROM account_deletions"))
            ).scalar_one()
        assert f"{step}: RuntimeError: away" in str(error)
        assert await _summaries(pg_engine) == []
        for other, stand in outside.calls.items():
            assert stand.await_count == 1, f"{other} was not tried after {step} failed"

        outside.calls[step].side_effect = None
        await _let_the_days_pass(pg_engine)
        assert await erase_due_accounts() == {ErasureOutcome.ERASED: 1}
        assert await rows_to_delete(user.id) == {}
        assert len(await _summaries(pg_engine)) == 1

    async def test_a_third_failed_run_is_reported_as_stuck(
        self, pg_engine: AsyncEngine, outside: Outside
    ) -> None:
        user = await person_to_erase(pg_engine)
        await _ask(user)
        outside.calls["posthog"].side_effect = RuntimeError("no key")

        ended = []
        for _ in range(3):
            await _let_the_days_pass(pg_engine)
            ended.append(await erase_due_accounts())

        assert ended == [
            {ErasureOutcome.RETRYING: 1},
            {ErasureOutcome.RETRYING: 1},
            {ErasureOutcome.STUCK: 1},
        ]

    @pytest.mark.usefixtures("outside")
    async def test_two_runs_on_one_account_leave_one_summary(self, pg_engine: AsyncEngine) -> None:
        user = await person_to_erase(pg_engine)

        await erase_account(user)
        await erase_account(user)

        assert len(await _summaries(pg_engine)) == 1

    async def test_an_operator_sees_which_steps_failed(
        self, pg_engine: AsyncEngine, outside: Outside
    ) -> None:
        user = await person_to_erase(pg_engine)
        outside.calls["files"].side_effect = RuntimeError("away")
        outside.calls["langfuse"].side_effect = RuntimeError("away")

        with pytest.raises(ErasureIncompleteError) as incomplete:
            await erase_account(user)

        assert set(incomplete.value.failures) == {"files", "langfuse"}
        assert await user_repository.get(user.id) is not None

    def test_the_login_goes_after_every_other_store(self) -> None:
        assert STEPS[-1].name == "workos"


pytestmark = pytest.mark.usefixtures("pg_engine")


async def test_the_chats_still_at_work_are_the_persons_own(pg_engine: AsyncEngine) -> None:
    user, someone_else = [await person_to_erase(pg_engine, subscribed=False) for _ in range(2)]
    await ensure_postgres_conversation(pg_engine, new_object_id(), user.id)
    [busy, _idle] = await conversation_repository.ids_for_user(user.id)
    [theirs] = await conversation_repository.ids_for_user(someone_else.id)
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE conversations SET state = CAST(:state AS jsonb)"
                " WHERE conversation_id = ANY(:ids)"
            ),
            {"state": json.dumps({"work": [{"task_id": "t"}]}), "ids": [busy, theirs]},
        )

    assert await conversation_repository.working_ids_for_user(user.id) == [busy]


async def test_a_restore_brings_the_paid_days_back_and_not_the_renewal(
    pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    dodo = DodoPayments(bearer_token="dodo", base_url=DODO)
    monkeypatch.setattr(payment_service, "client", dodo, raising=False)
    user = await person_to_erase(pg_engine)
    paid_until = (datetime.now(UTC) + timedelta(days=40)).replace(microsecond=0)
    await _set_subscription(pg_engine, user.id, SubscriptionStatus.ACTIVE, paid_until)
    # Dodo reports a cancel for later as cancelled already; Pro lasts to the date all the same.
    stopped = dodo_subscription(
        user,
        "cancelled",
        cancel_at_next_billing_date=True,
        next_billing_date=paid_until.isoformat(),
    )
    holder = build_user_context(user, auth_provider="workos")
    with respx.mock as servers, patch.object(lifecycle, "is_enabled", AsyncMock(return_value=True)):
        asked = servers.patch(f"{DODO}/subscriptions/sub_{user.id}").respond(200, json=stopped)
        await lifecycle.request_deletion(holder, DeletionSurface.WEB)
        waiting = present(await account_deletion_repository.get(user.id))
        await run_deletion_work(
            AccountDeletionWork(
                user_id=user.id,
                requested_at=waiting.requested_at,
                task=AccountDeletionTask.END_SUBSCRIPTION,
            )
        )
        assert json.loads(asked.calls.last.request.content) == {"cancel_at_next_billing_date": True}
    assert (await deletion_ends(user.id)).pro_until == paid_until

    await lifecycle.restore_account(user.id)

    # The class's own method: the test session replaces the shared instance's with a free plan.
    plan = await DodoPaymentService.get_user_subscription_status(payment_service, user.id)
    assert plan.plan_type is PlanType.PRO
    assert plan.subscription is not None
    assert plan.subscription.cancel_at_next_billing_date is True
    assert plan.subscription.next_billing_date == paid_until

    await apply_subscription_event(
        SubscriptionEvent(
            kind=SubscriptionEventKind.EXPIRED,
            occurred_at=datetime.now(UTC),
            data=dodo_snapshot(
                DodoSubscriptionData.model_validate(dodo_subscription(user, "expired"))
            ),
        )
    )
    after = await DodoPaymentService.get_user_subscription_status(payment_service, user.id)
    assert after.plan_type is PlanType.FREE
