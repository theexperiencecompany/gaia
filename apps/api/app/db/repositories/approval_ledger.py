"""Repository for the executor-free approval ledger (approval_ledger table).

One row per gated call envelope. Uncached: rows are decision state read at low volume, and
every transition is a conditional UPDATE the entity cache could only misrepresent. A pending
row leaves by the decision the conversation log took for it, and delivering_since leases that
decision's hand-off.

Dedup is atomic: a partial unique index on (conversation_id, fingerprint) over live rows makes
a concurrent second insert do nothing, and that caller reads the winner's id. Query-first alone
would double-insert under races and an approve-all would double-execute.
"""

from collections.abc import Collection, Mapping
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import ColumnElement, and_, func, inspect, or_, select, update as sql_update

from app.constants.hil import GMAIL_SENDING_TOOLS, HELD_ANSWER_LOST_AFTER, LedgerOwner
from app.constants.tasks import SEND_HOLD, TASK_APPROVALS_AT_ONCE, MailTrouble
from app.db.repositories.errors import RepositoryError
from app.db.repositories.postgres_base import ASCENDING, DESCENDING, PostgresRepository
from app.db.tables.conversations import APPROVAL_LIVE, ApprovalLedgerRow, ConversationRow
from app.db.tables.tasks import TaskEventRow
from app.db.unit_of_work import unit_of_work
from app.models.hil_models import ApprovalLedgerDocument, ApprovalProposal, MailEnd
from app.models.task_models import TaskCarryingOut
from shared.py.approvals import ActionResult, ApprovalOutcome

#: The most rows one list read returns.
_LIST_LIMIT = 200
#: The most of what was decided before that is read, newest first: a whole round of mails and what came before it.
_HISTORY_LIMIT = 2 * TASK_APPROVALS_AT_ONCE
_OLDEST_FIRST = [("created_at", ASCENDING)]
_NEWEST_FIRST = [("created_at", DESCENDING)]
_BUMP_VERSION: dict[str, object] = {"v": ApprovalLedgerRow.v + 1}
#: A mail that reached nobody and that nothing was done about. The partial index's predicate.
_UNDELIVERED = and_(
    ApprovalLedgerRow.undelivered_at.is_not(None),
    ApprovalLedgerRow.undelivered_settled_at.is_(None),
)


def new_approval_id() -> str:
    """Return a fresh approval id: the log asks under it before the ledger holds its row."""
    return f"ap_{uuid4().hex[:12]}"


#: The columns rows are read by.
_CHAT = inspect(ConversationRow).columns
_EVENT = inspect(TaskEventRow).columns
#: Where a stored answer names the call it allows: TaskAnswer.approval_id.
_ALLOWS = "approval_id"


class ApprovalLedgerRepository(PostgresRepository[ApprovalLedgerDocument, ApprovalLedgerDocument]):
    table = ApprovalLedgerRow
    document_model = ApprovalLedgerDocument
    update_model = ApprovalLedgerDocument
    uses_object_id = True
    identity_field = "approval_id"

    async def _transition(
        self,
        approval_id: str,
        values: Mapping[str, object],
        *guard: ColumnElement[bool],
    ) -> ApprovalLedgerDocument | None:
        """UPDATE one row while guard holds, RETURNING it; None when the guard refused."""
        statement = (
            sql_update(ApprovalLedgerRow)
            .where(ApprovalLedgerRow.approval_id == approval_id, *guard)
            .values(**values)
            .returning(*self._document_columns())
        )
        return await self._one(statement)

    async def register(self, proposal: ApprovalProposal, approval_id: str) -> str:
        """Insert a PENDING row under approval_id, or return the live duplicate's id.

        Dedup consults live rows only: a terminal fingerprint re-registers fresh (revoked then
        reproposed must not collapse into a dead id). A racing insert waits on the first one's
        transaction, does nothing once it commits, and then reads the winner.
        """
        row = ApprovalLedgerDocument(approval_id=approval_id, **proposal.model_dump())
        statement = (
            self._insert_statement(row)
            .on_conflict_do_nothing(
                index_elements=[ApprovalLedgerRow.conversation_id, ApprovalLedgerRow.fingerprint],
                index_where=APPROVAL_LIVE,
            )
            .returning(*self._document_columns())
        )
        if await self._one(statement) is not None:
            return approval_id
        winner = await self.find_live(proposal.fingerprint, proposal.conversation_id)
        if winner is None:
            raise RepositoryError(
                f"approval {approval_id} conflicted with a live row that ended before it was read"
            )
        return winner.approval_id

    async def address(self, approval_id: str, reply_to: str) -> bool:
        """Record the bot chat a pending approval was sent to, where a reply decides it; False once decided."""
        addressed = await self._transition(
            approval_id, {"reply_to": reply_to}, ApprovalLedgerRow.outcome.is_(None)
        )
        return addressed is not None

    async def list_addressed(self, user_id: str, reply_to: str) -> list[ApprovalLedgerDocument]:
        """List the user's undecided approvals sent to this bot chat, oldest first."""
        return await self._find(
            ApprovalLedgerRow.user_id == user_id,
            ApprovalLedgerRow.reply_to == reply_to,
            ApprovalLedgerRow.outcome.is_(None),
            sort=_OLDEST_FIRST,
            limit=_LIST_LIMIT,
        )

    async def claim_delivery(
        self, approval_id: str, now: datetime, lease: timedelta
    ) -> ApprovalLedgerDocument | None:
        """Take the one hand-off of this approval's decision, returning the row; None when it is not ours to make.

        Ours while the row is pending with no hand-off under way, or when the last one began
        longer than lease ago and never finished. A settled row with none under way was handed off.
        """
        return await self._transition(
            approval_id,
            {"delivering_since": now},
            or_(
                ApprovalLedgerRow.outcome.is_(None) & ApprovalLedgerRow.delivering_since.is_(None),
                ApprovalLedgerRow.delivering_since < now - lease,
            ),
        )

    async def finish_delivery(self, approval_id: str, since: datetime) -> None:
        """End the hand-off begun at since; a later one that took over keeps its own."""
        await self._transition(
            approval_id,
            {"delivering_since": None},
            ApprovalLedgerRow.delivering_since == since,
        )

    async def list_stale_deliveries(self, cutoff: datetime) -> list[ApprovalLedgerDocument]:
        """List rows whose hand-off began before cutoff and never finished, oldest first."""
        return await self._find(
            ApprovalLedgerRow.delivering_since < cutoff,
            sort=[("delivering_since", ASCENDING)],
            limit=_LIST_LIMIT,
        )

    async def settle(
        self,
        approval_id: str,
        outcome: ApprovalOutcome,
        *,
        decided_by: str | None = None,
        feedback: str | None = None,
    ) -> bool:
        """Give a pending row its outcome, exactly once.

        Concurrent contenders race on the pending guard and one wins; the row version bumps for
        stale clients. A decision stamp rides in the same write as decided_at.
        """
        values: dict[str, object] = {
            "outcome": outcome.value,
            **_BUMP_VERSION,
        }
        if decided_by is not None:
            values["decided_by"] = decided_by
        if feedback is not None:
            values["feedback"] = feedback
        if outcome is not ApprovalOutcome.APPROVED:
            # What they typed before a no does not speak for the run that hears it.
            values["answered"] = None
        if decided_by is not None or feedback is not None:
            values["decided_at"] = datetime.now(UTC)  # pragma: no mutate — naive reads as local
        settled = await self._transition(approval_id, values, ApprovalLedgerRow.outcome.is_(None))
        return settled is not None

    async def forget_answer(self, approval_id: str) -> None:
        """Drop what the user had typed to the run that asked, once the run it resumes has it."""
        await self._transition(approval_id, {"answered": None})

    @unit_of_work
    async def finish_action(
        self, approval_id: str, result: ActionResult, mail: MailEnd | None = None
    ) -> bool:
        """Record what an executing action came to, exactly once, with what became of the mail it was.

        One sent in place of a mail that had reached nobody settles that one, however it went itself.
        """
        ended: dict[str, object] = {}
        if mail is not None:
            ended = {
                "sent_thread_id": mail.thread_id,
                "undelivered_at": func.now() if mail.is_undelivered else None,
                "undelivered_why": mail.why,
            }
        finished = await self._transition(
            approval_id,
            {"action": result.value, **ended, **_BUMP_VERSION},
            ApprovalLedgerRow.action == ActionResult.EXECUTING.value,
        )
        if finished is not None and finished.replaces_id is not None:
            await self.settle_undelivered([finished.replaces_id])
        return finished is not None

    async def came_back(
        self,
        user_id: str,
        *,
        thread_id: str | None,
        address: str | None,
        since: datetime,
        why: MailTrouble | None,
    ) -> ApprovalLedgerDocument | None:
        """Mark the mail a delivery failure is about as undelivered and return it; None when it is none of these.

        It is known by its thread; by its address when the notice came on another, among those since.
        """
        mine = (
            ApprovalLedgerRow.user_id == user_id,
            ApprovalLedgerRow.tool_name.in_(GMAIL_SENDING_TOOLS),
            ApprovalLedgerRow.action == ActionResult.EXECUTED.value,
        )
        sent = None
        if thread_id is not None:
            sent = await self._find_one(
                *mine, ApprovalLedgerRow.sent_thread_id == thread_id, sort=_NEWEST_FIRST
            )
        if sent is None and address is not None:
            sent = await self._find_one(
                *mine,
                ApprovalLedgerRow.executing_started_at >= since,
                ApprovalLedgerRow.summary.icontains(address, autoescape=True),
                sort=_NEWEST_FIRST,
            )
        if sent is None:
            return None
        return await self._transition(
            sent.approval_id,
            {"undelivered_at": func.now(), "undelivered_why": why, **_BUMP_VERSION},
            ApprovalLedgerRow.undelivered_at.is_(None),
        )

    async def settle_undelivered(self, approval_ids: Collection[str]) -> None:
        """Say these mails that reached nobody are dealt with."""
        await self._rowcount(
            sql_update(ApprovalLedgerRow)
            .where(ApprovalLedgerRow.approval_id.in_(sorted(approval_ids)), _UNDELIVERED)
            .values(undelivered_settled_at=func.now())
        )

    async def undelivered(self, conversation_id: str) -> list[ApprovalLedgerDocument]:
        """Return the mails of a chat that reached nobody and that nothing was done about, oldest first."""
        return await self._find(
            ApprovalLedgerRow.conversation_id == conversation_id, _UNDELIVERED, sort=_OLDEST_FIRST
        )

    async def undelivered_of_task(self, user_id: str, task_id: str) -> list[ApprovalLedgerDocument]:
        """Return those of the chats a task has."""
        chats = select(ConversationRow.conversation_id).where(
            ConversationRow.task_id == task_id, ConversationRow.user_id == user_id
        )
        return await self._find(
            ApprovalLedgerRow.user_id == user_id,
            ApprovalLedgerRow.conversation_id.in_(chats),
            _UNDELIVERED,
            sort=_OLDEST_FIRST,
        )

    async def mails_of_tasks_with_trouble(
        self, user_id: str
    ) -> dict[str, list[ApprovalLedgerDocument]]:
        """Return the mails sent for each task of the user's that has one that reached nobody, in the order they went.

        The newest there are, those that were dealt with too: a later one may stand in their place.
        """
        troubled = (
            select(ConversationRow.task_id)
            .join(ApprovalLedgerRow)
            .where(ApprovalLedgerRow.user_id == user_id, _UNDELIVERED)
        )
        rows = await self._rows(
            self._document_select()
            .add_columns(ConversationRow.task_id)
            .join(ConversationRow)
            .where(
                ApprovalLedgerRow.user_id == user_id,
                ConversationRow.task_id.in_(troubled),
                ApprovalLedgerRow.tool_name.in_(GMAIL_SENDING_TOOLS),
                ApprovalLedgerRow.action.is_not(None),
                ApprovalLedgerRow.action != ActionResult.EXECUTING.value,
            )
            .order_by(
                ApprovalLedgerRow.executing_started_at.desc(), ApprovalLedgerRow.approval_id.desc()
            )
            .limit(_HISTORY_LIMIT)
        )
        mails: dict[str, list[ApprovalLedgerDocument]] = {}
        for row in reversed(rows):
            mails.setdefault(str(row[_CHAT.task_id]), []).append(self._to_model(row))
        return mails

    async def claim_executing(self, approval_id: str) -> bool:
        """Start an approved row's action and stamp the claim time, atomically.

        Exactly one claimant wins per id; the timestamp lets the lazy reconciler tell "provider
        call in flight" from "process died holding the claim".
        """
        claimed_at = datetime.now(UTC)  # pragma: no mutate — naive reads as local
        claimed = await self._transition(
            approval_id,
            {
                "action": ActionResult.EXECUTING.value,
                "executing_started_at": claimed_at,
                **_BUMP_VERSION,
            },
            ApprovalLedgerRow.outcome == ApprovalOutcome.APPROVED.value,
            ApprovalLedgerRow.action.is_(None),
        )
        return claimed is not None

    async def list_stalled_executing(
        self, cutoff: datetime, conversation_id: str | None = None
    ) -> list[ApprovalLedgerDocument]:
        """List rows still executing whose claim predates the cutoff (presumed crashed).

        Scoped to one conversation when given: the reconciler heals its own conversation per
        decide, and a global scan on every tap scales with every conversation's stalls.
        """
        scope = (
            ()
            if conversation_id is None
            else (ApprovalLedgerRow.conversation_id == conversation_id,)
        )
        return await self._find(
            ApprovalLedgerRow.action == ActionResult.EXECUTING.value,
            ApprovalLedgerRow.executing_started_at < cutoff,
            *scope,
            sort=[("executing_started_at", ASCENDING)],
            limit=_LIST_LIMIT,
        )

    async def get_by_approval_id(self, approval_id: str) -> ApprovalLedgerDocument | None:
        """Return one row by its ap_ id, or None."""
        return await self._find_one(ApprovalLedgerRow.approval_id == approval_id)

    async def find_live(
        self, fingerprint: str, conversation_id: str
    ) -> ApprovalLedgerDocument | None:
        """Return the live row for a fingerprint, or None; the live unique index allows one."""
        statement = self._document_select().where(
            ApprovalLedgerRow.conversation_id == conversation_id,
            ApprovalLedgerRow.fingerprint == fingerprint,
            APPROVAL_LIVE,
        )
        return await self._one(statement)

    async def find_waiting_from_run(
        self, conversation_id: str, run_id: str
    ) -> ApprovalLedgerDocument | None:
        """Return an approval the run proposed that still waits on the user, or None."""
        return await self._find_one(
            ApprovalLedgerRow.conversation_id == conversation_id,
            ApprovalLedgerRow.proposing_run_id == run_id,
            ApprovalLedgerRow.outcome.is_(None),
        )

    async def list_pending_for_user(self, user_id: str) -> list[ApprovalLedgerDocument]:
        """Every approval still waiting on the user's decision, oldest first."""
        return await self._find(
            ApprovalLedgerRow.user_id == user_id,
            ApprovalLedgerRow.outcome.is_(None),
            sort=_OLDEST_FIRST,
            limit=_LIST_LIMIT,
        )

    async def pending_by_task(self, user_id: str) -> dict[str, list[ApprovalLedgerDocument]]:
        """Return the approvals each of the user's tasks waits on, oldest first, by the task their chat belongs to.

        All of them: a limit across tasks would have one with many hide what the others ask.
        """
        rows = await self._rows(
            self._document_select()
            .add_columns(ConversationRow.task_id)
            .join(ConversationRow)
            .where(
                ApprovalLedgerRow.user_id == user_id,
                ApprovalLedgerRow.outcome.is_(None),
                or_(
                    ApprovalLedgerRow.answer_at.is_(None),
                    # Its answer never got through, so it is asked again.
                    ApprovalLedgerRow.answer_at < func.now() - HELD_ANSWER_LOST_AFTER,
                ),
                ConversationRow.task_id.is_not(None),
            )
            .order_by(ApprovalLedgerRow.created_at)
        )
        pending: dict[str, list[ApprovalLedgerDocument]] = {}
        for row in rows:
            pending.setdefault(str(row[_CHAT.task_id]), []).append(self._to_model(row))
        return pending

    async def decided_by_task(
        self, user_id: str, task_ids: Collection[str]
    ) -> dict[str, list[ApprovalLedgerDocument]]:
        """Return what the user allowed or refused of each task, newest first."""
        rows = await self._rows(
            self._document_select()
            .add_columns(ConversationRow.task_id)
            .join(ConversationRow)
            .where(
                ApprovalLedgerRow.user_id == user_id,
                ApprovalLedgerRow.outcome.in_(
                    (ApprovalOutcome.APPROVED.value, ApprovalOutcome.DENIED.value)
                ),
                ConversationRow.task_id.in_(sorted(task_ids)),
            )
            .order_by(ApprovalLedgerRow.decided_at.desc())
            .limit(_HISTORY_LIMIT)
        )
        decided: dict[str, list[ApprovalLedgerDocument]] = {}
        for row in rows:
            decided.setdefault(str(row[_CHAT.task_id]), []).append(self._to_model(row))
        return decided

    async def carried_out(self, run_ids: Collection[str]) -> dict[str, TaskCarryingOut]:
        """Return how far each of these runs is with the calls the user allowed it, those with several left alone."""
        is_over = and_(
            ApprovalLedgerRow.action.is_not(None),
            ApprovalLedgerRow.action != ActionResult.EXECUTING.value,
        )
        of, done = func.count().label("of"), func.count().filter(is_over).label("done")
        are_mails = func.bool_and(ApprovalLedgerRow.tool_name.in_(GMAIL_SENDING_TOOLS)).label(
            "are_mails"
        )
        rows = await self._rows(
            select(TaskEventRow.run_id, of, done, are_mails)
            .join(
                ApprovalLedgerRow,
                ApprovalLedgerRow.approval_id == TaskEventRow.payload[_ALLOWS].astext,
            )
            .where(TaskEventRow.run_id.in_(sorted(run_ids)))
            .group_by(TaskEventRow.run_id)
            .having(func.count() > 1, func.count().filter(is_over) < func.count())
        )
        return {
            str(row[_EVENT.run_id]): TaskCarryingOut(
                done=row[done], of=row[of], are_mails=row[are_mails]
            )
            for row in rows
        }

    async def hold_answer(self, approval_ids: Collection[str]) -> datetime | None:
        """Have the user's answer to these count once the hold is over; return when, None when none still wait."""
        held = await self._all(
            sql_update(ApprovalLedgerRow)
            .where(
                ApprovalLedgerRow.approval_id.in_(approval_ids),
                ApprovalLedgerRow.outcome.is_(None),
            )
            .values(answer_at=func.now() + SEND_HOLD)
            .returning(*self._document_columns())
        )
        return held[0].answer_at if held else None

    async def held_until(
        self, approval_ids: Collection[str], answer_at: datetime
    ) -> list[ApprovalLedgerDocument]:
        """Return those of these approvals whose answer given for answer_at still stands."""
        return await self._find(
            ApprovalLedgerRow.approval_id.in_(approval_ids),
            ApprovalLedgerRow.answer_at == answer_at,
            ApprovalLedgerRow.outcome.is_(None),
            sort=_OLDEST_FIRST,
        )

    async def answered_tasks(self, user_id: str) -> set[str]:
        """Return the tasks that have an answer to one of their approvals held."""
        held = await self._scalars(
            select(ConversationRow.task_id)
            .join(ApprovalLedgerRow)
            .where(
                ApprovalLedgerRow.user_id == user_id,
                ApprovalLedgerRow.outcome.is_(None),
                ApprovalLedgerRow.answer_at >= func.now() - HELD_ANSWER_LOST_AFTER,
                ConversationRow.task_id.is_not(None),
            )
        )
        return {str(task_id) for task_id in held}

    async def take_back_answer(self, user_id: str, task_id: str) -> bool:
        """Undo the user's answers to a task's approvals that are still held; False when none is."""
        chats = select(ConversationRow.conversation_id).where(
            ConversationRow.task_id == task_id, ConversationRow.user_id == user_id
        )
        undone = await self._rowcount(
            sql_update(ApprovalLedgerRow)
            .where(
                ApprovalLedgerRow.user_id == user_id,
                ApprovalLedgerRow.conversation_id.in_(chats),
                ApprovalLedgerRow.outcome.is_(None),
                ApprovalLedgerRow.answer_at > func.now(),
            )
            .values(answer_at=None)
        )
        return undone > 0

    async def change_call(
        self,
        approval_id: str,
        *,
        args: Mapping[str, object],
        summary: str,
        draft_digest: str | None,
    ) -> None:
        """Have an undecided call do what the user made of it: their words, or without a file they left out."""
        await self._transition(
            approval_id,
            {
                "args": dict(args),
                "summary": summary,
                "approved_draft_digest": draft_digest,
                **_BUMP_VERSION,
            },
            ApprovalLedgerRow.outcome.is_(None),
        )

    async def list_for_user(self, user_id: str) -> list[ApprovalLedgerDocument]:
        """Every approval the user was asked, oldest first, whatever they answered."""
        return await self._find(ApprovalLedgerRow.user_id == user_id, sort=_OLDEST_FIRST)

    async def list_pending_for_owner(
        self, user_id: str, owner_run_type: LedgerOwner, owner_id: str
    ) -> list[ApprovalLedgerDocument]:
        """Every approval one owner of the user's still waits on, oldest first."""
        return await self._find(
            ApprovalLedgerRow.owner_run_type == owner_run_type,
            ApprovalLedgerRow.owner_id == owner_id,
            ApprovalLedgerRow.user_id == user_id,
            ApprovalLedgerRow.outcome.is_(None),
            sort=_OLDEST_FIRST,
        )

    async def list_pending_for_tool(self, tool_name: str) -> list[ApprovalLedgerDocument]:
        """Every undecided approval of one tool, across all users, oldest first."""
        return await self._find(
            ApprovalLedgerRow.tool_name == tool_name,
            ApprovalLedgerRow.outcome.is_(None),
            sort=_OLDEST_FIRST,
        )

    async def find_latest_ended(
        self, fingerprint: str, conversation_id: str, outcomes: Collection[ApprovalOutcome]
    ) -> ApprovalLedgerDocument | None:
        """Return the newest row for a fingerprint that ended in one of outcomes, or None."""
        return await self._find_one(
            ApprovalLedgerRow.conversation_id == conversation_id,
            ApprovalLedgerRow.fingerprint == fingerprint,
            ApprovalLedgerRow.outcome.in_([outcome.value for outcome in outcomes]),
            sort=_NEWEST_FIRST,
        )

    async def find_amended(
        self, approval_id: str, conversation_id: str
    ) -> ApprovalLedgerDocument | None:
        """Return the conversation's row a redo names, when the user approved it with a change.

        That stored call never runs; the redo call carries its id, which is the only link.
        """
        return await self._find_one(
            ApprovalLedgerRow.approval_id == approval_id,
            ApprovalLedgerRow.conversation_id == conversation_id,
            ApprovalLedgerRow.outcome == ApprovalOutcome.APPROVED.value,
            ApprovalLedgerRow.feedback.is_not(None),
            ApprovalLedgerRow.action.is_(None),
        )

    async def recent_tool_outcomes(
        self, user_id: str, tool_name: str, *, limit: int = 10, since_days: int = 30
    ) -> list[ApprovalLedgerDocument]:
        """Newest decided rows for one user's tool — auto mode's memory.

        Only rows with a decision timestamp: pendings were never answered, so they are not
        votes for or against anything.
        """
        cutoff = datetime.now(UTC) - timedelta(days=since_days)
        return await self._find(
            ApprovalLedgerRow.user_id == user_id,
            ApprovalLedgerRow.tool_name == tool_name,
            ApprovalLedgerRow.decided_at >= cutoff,
            sort=[("decided_at", DESCENDING)],
            limit=limit,
        )


approval_ledger_repository = ApprovalLedgerRepository()
