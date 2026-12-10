"""Fold a bot DM's legacy session row onto its canonical session key.

One DM can end up under two session keys: the old literal :dm suffix
workflow delivery wrote, or (Discord/Slack) an inbound DM keyed by its
channel id, which differs from the user id backend delivery keys by. Either
way the chat forks into a second conversation carrying none of the history.

Shared by the offline migration (merge_legacy_dm_bot_sessions) and the lazy
per-user merge the chat path runs when a bot flags a message as a DM — a
DM-channel key is indistinguishable from a guild/channel key until then.
Message histories are NOT merged; the losing conversation stays in the database,
unreferenced.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.errors import AlreadyExistsError
from app.db.unit_of_work import unit_of_work
from app.models.bot_models import BotSessionDocument

#: The recency of a session that was never stamped: older than any real use.


class MergeAction(StrEnum):
    RENAME = "rename"
    REPOINT = "repoint"
    DROP = "drop"


@dataclass(frozen=True, slots=True)
class SessionMerge:
    """One legacy row's resolution, decided before anything is written."""

    legacy_key: str
    canonical_key: str
    action: MergeAction
    #: The conversation the canonical key points at once this is applied.
    surviving_conversation_id: str
    #: The conversation left unreferenced, or ``None`` when nothing is displaced.
    orphaned_conversation_id: str | None
    reason: str


def last_used(session: BotSessionDocument) -> datetime:
    """Return when the row was last used, for the newer-wins comparison; an unsaved row by its creation."""
    return session.updated_at or session.created_at


def dm_channel_of(canonical_key: str) -> str:
    """Return the canonical key's channel component — everything after the last colon.

    build_session_key lays the key out as platform:user:channel, so the
    channel is the final segment. No maxsplit: taking [-1] makes every split
    bound produce the same answer, and a bound that changes nothing reads as if
    it were load-bearing.
    """
    return canonical_key.split(":")[-1]


def plan_merge(
    legacy: BotSessionDocument, canonical: BotSessionDocument | None, canonical_key: str
) -> SessionMerge | None:
    """Decide what to do with one legacy row, or None when it is not actionable."""
    if not (legacy.session_key and legacy.platform_user_id):
        return None
    if not legacy.conversation_id:
        return None
    if canonical_key == legacy.session_key:
        return None

    if canonical is None:
        return SessionMerge(
            legacy_key=legacy.session_key,
            canonical_key=canonical_key,
            action=MergeAction.RENAME,
            surviving_conversation_id=legacy.conversation_id,
            orphaned_conversation_id=None,
            reason="no session on the canonical key; the legacy row keeps its conversation",
        )

    if last_used(legacy) > last_used(canonical):
        return SessionMerge(
            legacy_key=legacy.session_key,
            canonical_key=canonical_key,
            action=MergeAction.REPOINT,
            surviving_conversation_id=legacy.conversation_id,
            orphaned_conversation_id=canonical.conversation_id,
            reason="the legacy session was used more recently",
        )

    return SessionMerge(
        legacy_key=legacy.session_key,
        canonical_key=canonical_key,
        action=MergeAction.DROP,
        surviving_conversation_id=canonical.conversation_id,
        orphaned_conversation_id=legacy.conversation_id,
        reason="the canonical session was used more recently",
    )


async def apply_merge(merge: SessionMerge) -> bool:
    """Write one planned merge. False when the world moved between plan and write.

    A RENAME can hit AlreadyExistsError if something else claims the canonical
    key first; a REPOINT's canonical row can vanish before the write lands.
    Either way, nothing is deleted — the next flagged message just replans.
    """
    if merge.action is MergeAction.RENAME:
        try:
            return await bot_session_repository.rename_session_key(
                session_key=merge.legacy_key,
                new_session_key=merge.canonical_key,
                channel_id=dm_channel_of(merge.canonical_key),
            )
        except AlreadyExistsError:
            return False
    return await _repoint_then_drop_legacy(merge)


@unit_of_work
async def _repoint_then_drop_legacy(merge: SessionMerge) -> bool:
    """Repoint the canonical session when the merge says so, then drop the legacy row, together."""
    if (
        merge.action is MergeAction.REPOINT
        and not await bot_session_repository.repoint_conversation(
            session_key=merge.canonical_key,
            conversation_id=merge.surviving_conversation_id,
        )
    ):
        # Deleting the legacy row now would strand its (newer) conversation
        # with no session pointing at it.
        return False
    return await bot_session_repository.delete_by_session_key(merge.legacy_key) > 0
