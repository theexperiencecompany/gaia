"""The approval ledger on real Postgres: live-row dedup, its compare-and-set transitions and its reads."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from typing import NotRequired, Protocol, TypedDict, Unpack
from unittest.mock import AsyncMock

from pydantic import ValidationError
import pytest
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser, await_lock_wait
from tests.helpers import ensure_postgres_conversation
import time_machine

from app.constants.hil import CONNECTED_APP_OWNER, LedgerOwner
import app.db.repositories.approval_ledger as ledger_module
from app.db.repositories.approval_ledger import ApprovalLedgerRepository, new_approval_id
from app.db.repositories.errors import AlreadyExistsError, RepositoryError
from app.db.tables.conversations import ApprovalLedgerRow
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.hil_models import ApprovalProposal
from app.models.typed_answer import TypedAnswer
from shared.py.approvals import ActionResult, ApprovalOutcome
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

ledger = ApprovalLedgerRepository()
LEASE = timedelta(minutes=2)


@pytest.fixture
async def user_id(make_user: MakeUser) -> str:
    return await make_user(new_object_id())


class MakeConversation(Protocol):
    async def __call__(self, owner: str | None = None) -> str: ...


@pytest.fixture
def make_conversation(pg_engine: AsyncEngine, user_id: str) -> MakeConversation:
    async def insert(owner: str | None = None) -> str:
        conversation_id = f"conv-{new_object_id()}"
        await ensure_postgres_conversation(pg_engine, conversation_id, owner or user_id)
        return conversation_id

    return insert


@pytest.fixture
async def conversation_id(make_conversation: MakeConversation) -> str:
    return await make_conversation()


class _Owner(TypedDict):
    owner_run_type: NotRequired[LedgerOwner]
    owner_id: NotRequired[str]


def _proposal(
    conversation_id: str,
    user_id: str,
    fingerprint: str = "fp",
    tool_name: str = "GMAIL_SEND_EMAIL",
    **owner: Unpack[_Owner],
) -> ApprovalProposal:
    return ApprovalProposal(
        conversation_id=conversation_id,
        user_id=user_id,
        fingerprint=fingerprint,
        tool_name=tool_name,
        args={"to": "a@b.c", "nested": {"n": 1}},
        summary="Send it",
        **owner,
    )


async def _register(
    conversation_id: str,
    user_id: str,
    fingerprint: str = "fp",
    tool_name: str = "GMAIL_SEND_EMAIL",
    **owner: Unpack[_Owner],
) -> str:
    return await ledger.register(
        _proposal(conversation_id, user_id, fingerprint, tool_name, **owner), new_approval_id()
    )


async def _rows(pg_engine: AsyncEngine, conversation_id: str) -> int:
    async with pg_engine.connect() as connection:
        counted = await connection.execute(
            text("SELECT count(*) FROM approval_ledger WHERE conversation_id = :c"),
            {"c": conversation_id},
        )
        return int(counted.scalar_one())


async def _set(pg_engine: AsyncEngine, approval_id: str, **values: object) -> None:
    async with pg_engine.begin() as connection:
        await connection.execute(
            update(ApprovalLedgerRow)
            .where(ApprovalLedgerRow.approval_id == approval_id)
            .values(**values)
        )


async def _holding(unit: asyncio.Task[str], holding: asyncio.Event) -> None:
    """Wait until the racing unit holds its row; raise its error if it failed before that."""
    held = asyncio.create_task(holding.wait())
    await asyncio.wait({unit, held}, return_when=asyncio.FIRST_COMPLETED)
    held.cancel()
    if unit.done():
        unit.result()


async def _approved(conversation_id: str, user_id: str, fingerprint: str = "fp") -> str:
    approval_id = await _register(conversation_id, user_id, fingerprint)
    assert await ledger.settle(approval_id, ApprovalOutcome.APPROVED)
    return approval_id


class TestWaitingFromRun:
    async def test_a_runs_undecided_approval_is_found_and_no_other(
        self, conversation_id: str, user_id: str, make_conversation: MakeConversation
    ) -> None:
        mine = await ledger.register(
            _proposal(conversation_id, user_id).model_copy(
                update={"proposing_run_id": "run-1", "about": "WHOOP"}
            ),
            new_approval_id(),
        )
        await ledger.register(
            _proposal(conversation_id, user_id, "fp-2").model_copy(
                update={"proposing_run_id": "run-2"}
            ),
            new_approval_id(),
        )
        elsewhere = await make_conversation()
        await ledger.register(
            _proposal(elsewhere, user_id).model_copy(update={"proposing_run_id": "run-1"}),
            new_approval_id(),
        )

        found = await ledger.find_waiting_from_run(conversation_id, "run-1")
        assert found is not None
        assert (found.approval_id, found.about) == (mine, "WHOOP")

        assert await ledger.settle(mine, ApprovalOutcome.APPROVED)
        assert await ledger.find_waiting_from_run(conversation_id, "run-1") is None


class TestRegister:
    async def test_a_new_call_is_stored_pending_with_its_whole_envelope(
        self, conversation_id: str, user_id: str
    ) -> None:
        approval_id = new_approval_id()
        before = datetime.now(UTC)

        assert (
            await ledger.register(_proposal(conversation_id, user_id), approval_id) == approval_id
        )

        row = await ledger.get_by_approval_id(approval_id)
        assert row is not None
        assert (row.outcome, row.action, row.delivering_since, row.v) == (None, None, None, 0)
        assert row.args == {"to": "a@b.c", "nested": {"n": 1}}
        assert row.created_at is not None and row.created_at >= before

    async def test_a_live_duplicate_returns_the_first_id_and_stores_nothing(
        self, pg_engine: AsyncEngine, conversation_id: str, user_id: str
    ) -> None:
        first = await _register(conversation_id, user_id)

        assert await _register(conversation_id, user_id) == first
        assert await _rows(pg_engine, conversation_id) == 1

    async def test_an_approved_call_not_yet_started_still_holds_its_fingerprint(
        self, conversation_id: str, user_id: str
    ) -> None:
        approved = await _approved(conversation_id, user_id)

        assert await _register(conversation_id, user_id) == approved

    @pytest.mark.parametrize(
        "outcome",
        [ApprovalOutcome.WITHDRAWN, ApprovalOutcome.DENIED, ApprovalOutcome.EXPIRED],
    )
    async def test_an_ended_fingerprint_registers_fresh(
        self, conversation_id: str, user_id: str, outcome: ApprovalOutcome
    ) -> None:
        first = await _register(conversation_id, user_id)
        await ledger.settle(first, outcome)

        assert await _register(conversation_id, user_id) != first

    async def test_a_started_action_frees_its_fingerprint(
        self, conversation_id: str, user_id: str
    ) -> None:
        approved = await _approved(conversation_id, user_id)
        assert await ledger.claim_executing(approved)

        assert await _register(conversation_id, user_id) != approved

    async def test_the_same_call_in_another_conversation_is_its_own_row(
        self, make_conversation: MakeConversation, user_id: str
    ) -> None:
        here, there = await make_conversation(), await make_conversation()

        assert await _register(here, user_id) != await _register(there, user_id)

    async def test_a_reused_approval_id_is_refused_not_mistaken_for_a_duplicate(
        self, pg_engine: AsyncEngine, conversation_id: str, user_id: str
    ) -> None:
        taken = await _register(conversation_id, user_id, "first")

        with pytest.raises(AlreadyExistsError):
            await ledger.register(_proposal(conversation_id, user_id, "second"), taken)

        assert await _rows(pg_engine, conversation_id) == 1

    async def test_a_conflict_whose_live_row_ended_before_the_read_is_an_error(
        self, monkeypatch: pytest.MonkeyPatch, conversation_id: str, user_id: str
    ) -> None:
        await _register(conversation_id, user_id)
        monkeypatch.setattr(ledger, "find_live", AsyncMock(return_value=None))

        with pytest.raises(RepositoryError, match="conflicted with a live row that ended"):
            await _register(conversation_id, user_id)

    async def test_racing_registers_of_one_call_converge_on_one_live_row(
        self, pg_engine: AsyncEngine, conversation_id: str, user_id: str
    ) -> None:
        ids = await asyncio.gather(*(_register(conversation_id, user_id) for _ in range(8)))

        assert len(set(ids)) == 1
        assert await _rows(pg_engine, conversation_id) == 1

    async def test_a_register_waits_on_a_racing_unit_and_reads_its_row_once_committed(
        self, pg_engine: AsyncEngine, conversation_id: str, user_id: str
    ) -> None:
        holding = asyncio.Event()

        @unit_of_work
        async def first_call() -> str:
            approval_id = await _register(conversation_id, user_id)
            holding.set()
            await await_lock_wait(pg_engine)
            return approval_id

        first = asyncio.create_task(first_call())
        await _holding(first, holding)
        second = await _register(conversation_id, user_id)

        assert second == await first
        assert await _rows(pg_engine, conversation_id) == 1

    async def test_a_register_keeps_its_own_row_when_the_racing_unit_rolls_back(
        self, pg_engine: AsyncEngine, conversation_id: str, user_id: str
    ) -> None:
        holding = asyncio.Event()

        @unit_of_work
        async def rolled_back_call() -> str:
            approval_id = await _register(conversation_id, user_id)
            holding.set()
            await await_lock_wait(pg_engine)
            current_unit().discard()
            return approval_id

        first = asyncio.create_task(rolled_back_call())
        await _holding(first, holding)
        second = await _register(conversation_id, user_id)

        assert second != await first
        assert await ledger.get_by_approval_id(second) is not None
        assert await _rows(pg_engine, conversation_id) == 1


class TestSettle:
    async def test_a_pending_row_takes_its_outcome_once_and_bumps_its_version(
        self, conversation_id: str, user_id: str
    ) -> None:
        approval_id = await _register(conversation_id, user_id)

        assert await ledger.settle(approval_id, ApprovalOutcome.DENIED) is True
        assert await ledger.settle(approval_id, ApprovalOutcome.APPROVED) is False

        row = await ledger.get_by_approval_id(approval_id)
        assert row is not None and (row.outcome, row.v, row.decided_at) == (
            ApprovalOutcome.DENIED,
            1,
            None,
        )

    @pytest.mark.parametrize("outcome", list(ApprovalOutcome))
    async def test_a_typed_answer_is_kept_only_for_a_run_that_goes_on_and_until_that_is_over(
        self, conversation_id: str, user_id: str, outcome: ApprovalOutcome
    ) -> None:
        both = TypedAnswer(question="Which of them?", words="Yes, both")
        proposal = _proposal(conversation_id, user_id).model_copy(update={"answered": both})
        approval_id = await ledger.register(proposal, new_approval_id())

        async def _kept() -> TypedAnswer | None:
            row = await ledger.get_by_approval_id(approval_id)
            assert row is not None
            return row.answered

        assert await _kept() == both
        await ledger.settle(approval_id, outcome)
        assert await _kept() == (both if outcome is ApprovalOutcome.APPROVED else None)
        await ledger.forget_answer(approval_id)
        assert await _kept() is None

    async def test_racing_settles_admit_one(self, conversation_id: str, user_id: str) -> None:
        approval_id = await _register(conversation_id, user_id)

        won = await asyncio.gather(
            *(ledger.settle(approval_id, ApprovalOutcome.APPROVED) for _ in range(6))
        )

        assert sorted(won) == [False] * 5 + [True]

    @pytest.mark.parametrize(
        ("decided_by", "feedback"), [("u1", None), (None, "make it shorter"), ("u1", "shorter")]
    )
    async def test_a_decision_stamp_rides_with_decided_at(
        self, conversation_id: str, user_id: str, decided_by: str | None, feedback: str | None
    ) -> None:
        approval_id = await _register(conversation_id, user_id)

        await ledger.settle(
            approval_id, ApprovalOutcome.APPROVED, decided_by=decided_by, feedback=feedback
        )

        row = await ledger.get_by_approval_id(approval_id)
        assert row is not None
        assert (row.decided_by, row.feedback) == (decided_by, feedback)
        assert row.decided_at is not None


class TestAmendArgs:
    async def test_a_pending_rows_args_become_the_edit_and_bump_version(
        self, conversation_id: str, user_id: str
    ) -> None:
        approval_id = await _register(conversation_id, user_id)

        assert await ledger.amend_args(approval_id, {"title": "Evening digest"}) is True

        row = await ledger.get_by_approval_id(approval_id)
        assert row is not None
        assert (row.args, row.v, row.outcome) == ({"title": "Evening digest"}, 1, None)

    async def test_a_decided_row_keeps_its_args_and_says_so(
        self, conversation_id: str, user_id: str
    ) -> None:
        approval_id = await _approved(conversation_id, user_id)

        assert await ledger.amend_args(approval_id, {"title": "Evening digest"}) is False

        row = await ledger.get_by_approval_id(approval_id)
        assert row is not None
        assert (row.args, row.v) == ({"to": "a@b.c", "nested": {"n": 1}}, 1)


class TestExecution:
    async def test_racing_claims_start_an_approved_action_once(
        self, conversation_id: str, user_id: str
    ) -> None:
        approval_id = await _approved(conversation_id, user_id)

        won = await asyncio.gather(*(ledger.claim_executing(approval_id) for _ in range(6)))

        assert sorted(won) == [False] * 5 + [True]
        row = await ledger.get_by_approval_id(approval_id)
        assert row is not None
        assert row.action is ActionResult.EXECUTING and row.executing_started_at is not None
        assert row.v == 2

    async def test_a_pending_or_denied_row_cannot_start(
        self, conversation_id: str, user_id: str
    ) -> None:
        pending = await _register(conversation_id, user_id, "pending")
        denied = await _register(conversation_id, user_id, "denied")
        await ledger.settle(denied, ApprovalOutcome.DENIED)

        assert await ledger.claim_executing(pending) is False
        assert await ledger.claim_executing(denied) is False

    async def test_an_executing_action_finishes_once(
        self, conversation_id: str, user_id: str
    ) -> None:
        approval_id = await _approved(conversation_id, user_id)
        assert await ledger.finish_action(approval_id, ActionResult.EXECUTED) is False
        await ledger.claim_executing(approval_id)

        assert await ledger.finish_action(approval_id, ActionResult.EXECUTED) is True
        assert await ledger.finish_action(approval_id, ActionResult.UNKNOWN) is False

        row = await ledger.get_by_approval_id(approval_id)
        assert row is not None and (row.action, row.v) == (ActionResult.EXECUTED, 3)

    async def test_stalled_actions_list_oldest_first_and_scope_to_a_conversation(
        self, pg_engine: AsyncEngine, make_conversation: MakeConversation, user_id: str
    ) -> None:
        here, there = await make_conversation(), await make_conversation()
        now = datetime.now(UTC)
        stalled: dict[str, str] = {}
        for conversation, fingerprint, started in (
            (here, "newer", now - timedelta(minutes=5)),
            (here, "older", now - timedelta(minutes=9)),
            (there, "elsewhere", now - timedelta(minutes=7)),
            (here, "fresh", now),
        ):
            approval_id = await _approved(conversation, user_id, fingerprint)
            await ledger.claim_executing(approval_id)
            await _set(pg_engine, approval_id, executing_started_at=started)
            stalled[fingerprint] = approval_id
        cutoff = now - timedelta(minutes=1)

        scoped = await ledger.list_stalled_executing(cutoff, here)
        everywhere = await ledger.list_stalled_executing(cutoff)

        assert [row.fingerprint for row in scoped] == ["older", "newer"]
        assert [row.fingerprint for row in everywhere] == ["older", "elsewhere", "newer"]

    async def test_a_finished_action_is_no_longer_stalled(
        self, pg_engine: AsyncEngine, conversation_id: str, user_id: str
    ) -> None:
        approval_id = await _approved(conversation_id, user_id)
        await ledger.claim_executing(approval_id)
        await ledger.finish_action(approval_id, ActionResult.EXECUTED)
        await _set(pg_engine, approval_id, executing_started_at=datetime.now(UTC) - LEASE)

        assert await ledger.list_stalled_executing(datetime.now(UTC)) == []

    async def test_an_action_claimed_exactly_at_the_cutoff_is_not_yet_stalled(
        self, pg_engine: AsyncEngine, conversation_id: str, user_id: str
    ) -> None:
        approval_id = await _approved(conversation_id, user_id)
        await ledger.claim_executing(approval_id)
        cutoff = datetime.now(UTC)
        await _set(pg_engine, approval_id, executing_started_at=cutoff)

        assert await ledger.list_stalled_executing(cutoff) == []


class TestDelivery:
    async def test_racing_claims_take_one_hand_off(
        self, conversation_id: str, user_id: str
    ) -> None:
        approval_id = await _register(conversation_id, user_id)
        now = datetime.now(UTC)

        leased = await asyncio.gather(
            *(ledger.claim_delivery(approval_id, now, LEASE) for _ in range(6))
        )

        winners = [row for row in leased if row is not None]
        assert len(winners) == 1 and winners[0].delivering_since == now

    async def test_a_lapsed_hand_off_is_taken_over_and_the_old_finish_leaves_it(
        self, conversation_id: str, user_id: str
    ) -> None:
        approval_id = await _register(conversation_id, user_id)
        first = datetime.now(UTC) - LEASE * 2
        assert await ledger.claim_delivery(approval_id, first, LEASE) is not None
        now = datetime.now(UTC)
        assert await ledger.claim_delivery(approval_id, now, LEASE) is not None

        await ledger.finish_delivery(approval_id, first)
        row = await ledger.get_by_approval_id(approval_id)
        assert row is not None and row.delivering_since == now

        await ledger.finish_delivery(approval_id, now)
        row = await ledger.get_by_approval_id(approval_id)
        assert row is not None and row.delivering_since is None

    async def test_a_hand_off_in_its_lease_or_a_settled_row_handed_off_is_not_ours(
        self, conversation_id: str, user_id: str
    ) -> None:
        held = await _register(conversation_id, user_id, "held")
        now = datetime.now(UTC)
        await ledger.claim_delivery(held, now, LEASE)
        handed_off = await _register(conversation_id, user_id, "handed-off")
        await ledger.settle(handed_off, ApprovalOutcome.DENIED)

        assert await ledger.claim_delivery(held, now + LEASE / 2, LEASE) is None
        assert await ledger.claim_delivery(handed_off, now, LEASE) is None

    async def test_stale_hand_offs_list_oldest_first(
        self, conversation_id: str, user_id: str
    ) -> None:
        now = datetime.now(UTC)
        for fingerprint, since in (
            ("newer", now - timedelta(minutes=5)),
            ("older", now - timedelta(minutes=8)),
            ("fresh", now),
        ):
            approval_id = await _register(conversation_id, user_id, fingerprint)
            await ledger.claim_delivery(approval_id, since, LEASE)

        stale = await ledger.list_stale_deliveries(now - LEASE)

        assert [row.fingerprint for row in stale] == ["older", "newer"]

    async def test_a_hand_off_that_began_exactly_a_lease_ago_is_still_in_its_lease(
        self, conversation_id: str, user_id: str
    ) -> None:
        approval_id = await _register(conversation_id, user_id)
        now = datetime.now(UTC)
        await ledger.claim_delivery(approval_id, now - LEASE, LEASE)

        assert await ledger.claim_delivery(approval_id, now, LEASE) is None

    async def test_a_hand_off_that_began_exactly_at_the_cutoff_is_not_yet_stale(
        self, conversation_id: str, user_id: str
    ) -> None:
        approval_id = await _register(conversation_id, user_id)
        cutoff = datetime.now(UTC)
        await ledger.claim_delivery(approval_id, cutoff, LEASE)

        assert await ledger.list_stale_deliveries(cutoff) == []


class TestReads:
    async def test_find_live_ignores_ended_rows(self, conversation_id: str, user_id: str) -> None:
        ended = await _register(conversation_id, user_id)
        await ledger.settle(ended, ApprovalOutcome.WITHDRAWN)
        assert await ledger.find_live("fp", conversation_id) is None

        live = await _register(conversation_id, user_id)
        found = await ledger.find_live("fp", conversation_id)
        assert found is not None and found.approval_id == live

    async def test_find_live_never_returns_another_calls_approved_row(
        self, make_conversation: MakeConversation, user_id: str
    ) -> None:
        here, there = await make_conversation(), await make_conversation()
        await _approved(there, user_id, "fp")
        await _approved(here, user_id, "other")

        assert await ledger.find_live("fp", here) is None

    async def test_pending_for_user_is_that_users_undecided_rows_oldest_first(
        self,
        make_user: MakeUser,
        make_conversation: MakeConversation,
        conversation_id: str,
        user_id: str,
    ) -> None:
        first = await _register(conversation_id, user_id, "a")
        second = await _register(conversation_id, user_id, "b")
        decided = await _register(conversation_id, user_id, "c")
        await ledger.settle(decided, ApprovalOutcome.APPROVED)
        stranger = await make_user(new_object_id())
        await _register(await make_conversation(stranger), stranger, "a")

        pending = await ledger.list_pending_for_user(user_id)

        assert [row.approval_id for row in pending] == [first, second]

    async def test_latest_ended_is_the_newest_ask_of_that_call_in_a_named_outcome(
        self, pg_engine: AsyncEngine, conversation_id: str, user_id: str
    ) -> None:
        denied = await _register(conversation_id, user_id)
        await ledger.settle(denied, ApprovalOutcome.DENIED)
        expired = await _register(conversation_id, user_id)
        await ledger.settle(expired, ApprovalOutcome.EXPIRED)
        withdrawn = await _register(conversation_id, user_id)
        await ledger.settle(withdrawn, ApprovalOutcome.WITHDRAWN)
        await _register(conversation_id, user_id)
        now = datetime.now(UTC)
        for minutes, approval_id in enumerate((denied, expired, withdrawn)):
            await _set(pg_engine, approval_id, created_at=now + timedelta(minutes=minutes))
        refusing = (ApprovalOutcome.DENIED, ApprovalOutcome.EXPIRED)

        latest = await ledger.find_latest_ended("fp", conversation_id, refusing)
        only_denied = await ledger.find_latest_ended(
            "fp", conversation_id, [ApprovalOutcome.DENIED]
        )

        assert latest is not None and latest.approval_id == expired
        assert only_denied is not None and only_denied.approval_id == denied

    async def test_asks_of_another_call_or_chat_or_never_ended_are_not_the_latest_ended(
        self, make_conversation: MakeConversation, conversation_id: str, user_id: str
    ) -> None:
        other_call = await _register(conversation_id, user_id, "other")
        await ledger.settle(other_call, ApprovalOutcome.DENIED)
        other_chat = await _register(await make_conversation(), user_id)
        await ledger.settle(other_chat, ApprovalOutcome.DENIED)
        await _register(conversation_id, user_id)

        assert (
            await ledger.find_latest_ended("fp", conversation_id, [ApprovalOutcome.DENIED]) is None
        )

    async def test_pending_for_owner_is_that_owners_undecided_asks_oldest_first(
        self, pg_engine: AsyncEngine, conversation_id: str, user_id: str
    ) -> None:
        def app(fingerprint: str, grant_id: str = "grant-1") -> Awaitable[str]:
            return _register(
                conversation_id,
                user_id,
                fingerprint,
                owner_run_type=CONNECTED_APP_OWNER,
                owner_id=grant_id,
            )

        later = await app("a")
        earlier = await app("b")
        now = datetime.now(UTC)
        await _set(pg_engine, later, created_at=now + timedelta(minutes=1))
        await _set(pg_engine, earlier, created_at=now)
        decided = await app("c")
        await ledger.settle(decided, ApprovalOutcome.APPROVED)
        await app("d", grant_id="grant-2")
        await _register(conversation_id, user_id, "e", owner_run_type="todo", owner_id="grant-1")

        pending = await ledger.list_pending_for_owner(user_id, CONNECTED_APP_OWNER, "grant-1")

        assert [row.approval_id for row in pending] == [earlier, later]
        assert (
            await ledger.list_pending_for_owner(new_object_id(), CONNECTED_APP_OWNER, "grant-1")
            == []
        )

    async def test_amended_is_an_approval_with_a_change_that_never_ran(
        self, make_conversation: MakeConversation, conversation_id: str, user_id: str
    ) -> None:
        amended = await _register(conversation_id, user_id, "amended")
        await ledger.settle(amended, ApprovalOutcome.APPROVED, feedback="shorter")
        plain = await _approved(conversation_id, user_id, "plain")
        ran = await _register(conversation_id, user_id, "ran")
        await ledger.settle(ran, ApprovalOutcome.APPROVED, feedback="shorter")
        await ledger.claim_executing(ran)
        elsewhere = await make_conversation()

        found = await ledger.find_amended(amended, conversation_id)
        assert found is not None and found.feedback == "shorter"
        assert await ledger.find_amended(amended, elsewhere) is None
        assert await ledger.find_amended(plain, conversation_id) is None
        assert await ledger.find_amended(ran, conversation_id) is None

    async def test_an_owner_kind_without_its_id_is_refused(
        self, pg_engine: AsyncEngine, conversation_id: str, user_id: str
    ) -> None:
        with pytest.raises(ValidationError, match="owner_run_type and owner_id are set together"):
            await _register(conversation_id, user_id, "a", owner_run_type="todo")

        assert await _rows(pg_engine, conversation_id) == 0

    async def test_rows_by_owner_are_one_query_since_a_time_oldest_first(
        self, pg_engine: AsyncEngine, conversation_id: str, user_id: str
    ) -> None:
        first = await _register(conversation_id, user_id, "a", owner_run_type="todo", owner_id="t1")
        second = await _register(
            conversation_id, user_id, "b", owner_run_type="todo", owner_id="t2"
        )
        await _register(conversation_id, user_id, "c", owner_run_type="todo", owner_id="t3")
        await _register(conversation_id, user_id, "d", owner_run_type="workflow", owner_id="t1")
        old = await _register(conversation_id, user_id, "e", owner_run_type="todo", owner_id="t1")
        since = datetime.now(UTC) - timedelta(days=1)
        await _set(pg_engine, old, created_at=since - timedelta(hours=1))

        rows = await ledger.list_by_owners("todo", ["t1", "t2"], created_since=since)

        assert [row.approval_id for row in rows] == [first, second]
        assert await ledger.list_by_owners("todo", [], created_since=since) == []

    async def test_recent_tool_outcomes_are_decided_rows_newest_first_within_the_window(
        self, pg_engine: AsyncEngine, conversation_id: str, user_id: str
    ) -> None:
        now = datetime.now(UTC)
        decided: list[str] = []
        for fingerprint, days_ago in (("a", 3), ("b", 1), ("c", 2), ("stale", 40)):
            approval_id = await _register(conversation_id, user_id, fingerprint)
            await ledger.settle(approval_id, ApprovalOutcome.APPROVED, decided_by=user_id)
            await _set(pg_engine, approval_id, decided_at=now - timedelta(days=days_ago))
            decided.append(approval_id)
        await _register(conversation_id, user_id, "undecided")
        other_tool = await _register(conversation_id, user_id, "other-tool", tool_name="SLACK_SEND")
        await ledger.settle(other_tool, ApprovalOutcome.APPROVED, decided_by=user_id)

        outcomes = await ledger.recent_tool_outcomes(user_id, "GMAIL_SEND_EMAIL")
        two = await ledger.recent_tool_outcomes(user_id, "GMAIL_SEND_EMAIL", limit=2)

        assert [row.fingerprint for row in outcomes] == ["b", "c", "a"]
        assert [row.fingerprint for row in two] == ["b", "c"]

    async def test_a_denial_in_another_conversation_is_not_this_ones_reject_memory(
        self, make_conversation: MakeConversation, conversation_id: str, user_id: str
    ) -> None:
        elsewhere = await make_conversation()
        denied = await _register(elsewhere, user_id)
        await ledger.settle(denied, ApprovalOutcome.DENIED)

        assert (
            await ledger.find_latest_ended("fp", conversation_id, [ApprovalOutcome.DENIED]) is None
        )

    async def test_a_denied_call_with_feedback_is_not_an_amended_approval(
        self, conversation_id: str, user_id: str
    ) -> None:
        denied = await _register(conversation_id, user_id)
        await ledger.settle(denied, ApprovalOutcome.DENIED, feedback="no")

        assert await ledger.find_amended(denied, conversation_id) is None

    async def test_rows_by_owner_include_one_created_exactly_at_the_cutoff(
        self, pg_engine: AsyncEngine, conversation_id: str, user_id: str
    ) -> None:
        approval_id = await _register(
            conversation_id, user_id, "a", owner_run_type="todo", owner_id="t1"
        )
        since = datetime.now(UTC)
        await _set(pg_engine, approval_id, created_at=since)

        rows = await ledger.list_by_owners("todo", ["t1"], created_since=since)

        assert [row.approval_id for row in rows] == [approval_id]

    async def test_a_decision_exactly_at_the_window_edge_still_counts(
        self, pg_engine: AsyncEngine, conversation_id: str, user_id: str
    ) -> None:
        now = datetime.now(UTC)
        approval_id = await _register(conversation_id, user_id)
        await ledger.settle(approval_id, ApprovalOutcome.APPROVED, decided_by=user_id)
        await _set(pg_engine, approval_id, decided_at=now - timedelta(days=30))

        with time_machine.travel(now, tick=False):
            outcomes = await ledger.recent_tool_outcomes(user_id, "GMAIL_SEND_EMAIL")

        assert [row.approval_id for row in outcomes] == [approval_id]


class TestListCap:
    @pytest.fixture(autouse=True)
    def _cap_of_two(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(ledger_module, "_LIST_LIMIT", 2)

    async def test_stale_hand_offs_stop_at_the_cap(
        self, conversation_id: str, user_id: str
    ) -> None:
        long_ago = datetime.now(UTC) - timedelta(hours=1)
        for fingerprint in "abc":
            approval_id = await _register(conversation_id, user_id, fingerprint)
            await ledger.claim_delivery(approval_id, long_ago, LEASE)

        assert len(await ledger.list_stale_deliveries(datetime.now(UTC))) == 2

    async def test_stalled_actions_stop_at_the_cap(
        self, conversation_id: str, user_id: str
    ) -> None:
        for fingerprint in "abc":
            approval_id = await _approved(conversation_id, user_id, fingerprint)
            await ledger.claim_executing(approval_id)

        assert len(await ledger.list_stalled_executing(datetime.now(UTC))) == 2

    async def test_pending_rows_of_a_user_stop_at_the_cap(
        self, conversation_id: str, user_id: str
    ) -> None:
        for fingerprint in "abc":
            await _register(conversation_id, user_id, fingerprint)

        assert len(await ledger.list_pending_for_user(user_id)) == 2

    async def test_rows_by_owner_stop_at_the_cap(self, conversation_id: str, user_id: str) -> None:
        for fingerprint in "abc":
            await _register(
                conversation_id, user_id, fingerprint, owner_run_type="todo", owner_id="t1"
            )

        rows = await ledger.list_by_owners(
            "todo", ["t1"], created_since=datetime.now(UTC) - timedelta(days=1)
        )

        assert len(rows) == 2


class TestAddressedToABotChat:
    async def test_a_pending_approval_is_found_by_the_bot_chat_it_was_sent_to_oldest_first(
        self, user_id: str, conversation_id: str, make_conversation: MakeConversation
    ) -> None:
        other_chat = await make_conversation()
        first = await _register(conversation_id, user_id, "first")
        second = await _register(other_chat, user_id, "second")
        elsewhere = await _register(conversation_id, user_id, "elsewhere")
        unsent = await _register(conversation_id, user_id, "unsent")
        assert await ledger.address(second, f"telegram:{user_id}")
        assert await ledger.address(first, f"telegram:{user_id}")
        assert await ledger.address(elsewhere, f"slack:{user_id}")

        found = await ledger.list_addressed(user_id, f"telegram:{user_id}")

        assert [row.approval_id for row in found] == [first, second]
        assert unsent not in {row.approval_id for row in found}
        assert await ledger.list_addressed(new_object_id(), f"telegram:{user_id}") == []

    async def test_the_list_is_bounded(
        self, user_id: str, conversation_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(ledger_module, "_LIST_LIMIT", 1)
        for fingerprint in ("one", "two"):
            await ledger.address(
                await _register(conversation_id, user_id, fingerprint), f"telegram:{user_id}"
            )

        assert len(await ledger.list_addressed(user_id, f"telegram:{user_id}")) == 1

    async def test_a_decided_approval_cannot_be_addressed_and_leaves_the_list(
        self, user_id: str, conversation_id: str
    ) -> None:
        approval_id = await _register(conversation_id, user_id)
        assert await ledger.address(approval_id, f"telegram:{user_id}")

        assert await ledger.settle(approval_id, ApprovalOutcome.DENIED)

        assert await ledger.list_addressed(user_id, f"telegram:{user_id}") == []
        assert await ledger.address(approval_id, f"slack:{user_id}") is False
