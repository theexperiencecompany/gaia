"""Amending a stored entry in place: the step's fenced fill of a reply or message, and the user's one reaction.

Each amend reads the entry it rewrites under a row lock in the transaction that writes it, so a
fill, a reaction and a pin landing at once each build on the others instead of overwriting them.
"""

from app.db.unit_of_work import unit_of_work
from app.models.conversation_log_models import (
    LoggedEntry,
    Reaction,
    Reply,
    StepClaim,
    UserMessage,
)
from app.services.conversation.log_store_base import LogStoreBase, not_found
from app.services.conversation.ports import ClaimLost, EntryRejected
from app.services.conversation.reducer import amend_refusal
from app.utils.errors import ConversationEntryNotFoundError


class LogAmends(LogStoreBase):
    """Replace a stored entry at its next revision, never changing the conversation's state."""

    async def amend(self, claim: StepClaim, entry: Reply | UserMessage) -> LoggedEntry:
        """Replace the stored entry with entry's id in place at its next revision, fenced; never a state change."""
        conversation_id, user_id = claim.conversation_id, claim.user_id
        async with unit_of_work():
            # The head first, as an append locks it, then the entry.
            held = await self._repository.hold_step(
                conversation_id, user_id=user_id, epoch=claim.epoch
            )
            stored = await self._repository.entry_for_update(
                conversation_id, user_id=user_id, entry_id=entry.id
            )
            if stored is None and not await self._repository.exists(
                conversation_id, user_id=user_id
            ):
                raise not_found(conversation_id)
            if (
                stored is None
                or not isinstance(previous := stored.entry, Reply | UserMessage)
                or type(previous) is not type(entry)
            ):
                raise _no_entry(entry.kind, entry.id, conversation_id)
            if (refusal := amend_refusal(previous, entry)) is not None:
                raise EntryRejected(refusal)
            if not held:
                raise ClaimLost
            # A pin is the user's, set beside the step: a fill never takes it back.
            revised = entry.model_copy(
                update={"revision": previous.revision + 1, "pinned": previous.pinned}
            )
            amended = stored.model_copy(update={"entry": revised})
            await self._repository.write_content(conversation_id, user_id=user_id, amended=amended)
        return amended

    async def react_once(
        self, conversation_id: str, user_id: str, message_id: str, reaction: Reaction
    ) -> LoggedEntry | None:
        """Put reaction on the user message while it has none; None when it already had one."""
        async with unit_of_work():
            found = await self._repository.entry_for_update(
                conversation_id, user_id=user_id, entry_id=message_id
            )
            if found is None or not isinstance(message := found.entry, UserMessage):
                raise _no_entry("user message", message_id, conversation_id)
            if message.reaction is not None:
                return None
            revised = message.model_copy(
                update={"reaction": reaction, "revision": message.revision + 1}
            )
            amended = found.model_copy(update={"entry": revised})
            await self._repository.write_content(conversation_id, user_id=user_id, amended=amended)
        return amended


def _no_entry(kind: str, entry_id: str, conversation_id: str) -> ConversationEntryNotFoundError:
    return ConversationEntryNotFoundError(
        message=f"no {kind} entry {entry_id} in conversation {conversation_id}",
        meta={"conversation_id": conversation_id, "entry_id": entry_id},
    )
