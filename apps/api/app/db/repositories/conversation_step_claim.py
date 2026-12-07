"""The step's claim on a conversation head: who holds it, the last epoch handed out, and the comms phase it writes.

Taking the step locks the head (SELECT ... FOR UPDATE), checks the last epoch handed out is the
one the claimer read, and hands out the next; every other write of the step is an UPDATE guarded
on the holder's epoch.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select, type_coerce, update as sql_update
from sqlalchemy.dialects.postgresql import JSONB

from app.db.repositories.conversation_entries import EMPTY_LOG_STATE, current_state
from app.db.repositories.conversations import ConversationRepository, head_is
from app.db.tables.conversations import ConversationRow
from app.db.unit_of_work import unit_of_work
from app.models.conversation_log_models import CommsPhase, ConversationState

_Head = ConversationRow
_EMPTY_STATE = EMPTY_LOG_STATE.model_dump(mode="json")


@dataclass(frozen=True)
class TakenFrom:
    """What take_runner replaced: the epoch that held the step, None when it was free."""

    holder: int | None


class StepClaimRepository(ConversationRepository):
    """Epoch-fenced writes of the step's holder and of the comms phase it owns."""

    async def take_runner(
        self, conversation_id: str, *, user_id: str, runner_epoch: int, alive_key: str
    ) -> TakenFrom | None:
        """Hand the step to epoch runner_epoch + 1, only while runner_epoch is still the last one handed out; None when it is not."""
        async with unit_of_work():
            rows = await self._rows(
                select(_Head.runner_epoch, _Head.runner_held_epoch)
                .where(*head_is(conversation_id, user_id))
                .with_for_update()
            )
            if not rows or rows[0]["runner_epoch"] != runner_epoch:
                return None
            epoch = runner_epoch + 1
            await self._rowcount(
                sql_update(_Head)
                .where(*head_is(conversation_id, user_id))
                .values(runner_epoch=epoch, runner_held_epoch=epoch, runner_alive_key=alive_key)
            )
        return TakenFrom(holder=rows[0]["runner_held_epoch"])

    async def release_runner(self, conversation_id: str, *, user_id: str, epoch: int) -> bool:
        """Clear the step's holder, only while epoch holds it and nothing waking is unsettled."""
        released = await self._scalars(
            sql_update(_Head)
            .where(
                *head_is(conversation_id, user_id),
                _Head.runner_held_epoch == epoch,
                func.coalesce(func.jsonb_array_length(_Head.state["unsettled_waking"]), 0) == 0,
            )
            .values(runner_held_epoch=None, runner_alive_key=None)
            .returning(_Head.conversation_id)
        )
        return bool(released)

    async def set_log_comms(
        self, conversation_id: str, *, user_id: str, epoch: int, phase: CommsPhase
    ) -> ConversationState | None:
        """Write the comms phase while epoch holds the step, returning the state; None when it does not."""
        state = (
            type_coerce(_EMPTY_STATE, JSONB)
            .concat(func.coalesce(_Head.state, type_coerce({}, JSONB)))
            .concat(type_coerce({"comms": phase.value}, JSONB))
        )
        rows = await self._rows(
            sql_update(_Head)
            .where(*head_is(conversation_id, user_id), _Head.runner_held_epoch == epoch)
            .values(state=state)
            .returning(_Head.log_head, _Head.state)
        )
        if not rows:
            return None
        return current_state(
            ConversationState.model_validate(rows[0]["state"]), int(rows[0]["log_head"] or 0)
        )
