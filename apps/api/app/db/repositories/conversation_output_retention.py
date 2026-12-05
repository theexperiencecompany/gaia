"""The retention sweep's reads and writes of conversation_entries: old entries whose tool outputs are still stored."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import datetime
import json

from pydantic import BaseModel, ConfigDict
from sqlalchemy import null, select, text, update as sql_update

from app.db.repositories.conversation_entries import ENTRIES
from app.db.repositories.conversations import ConversationRepository
from app.db.tables.conversations import OUTPUTS_TO_DROP, ConversationEntryRow
from app.db.unit_of_work import unit_of_work


class EntryCards(BaseModel):
    """An entry's tool cards as stored, with the id and revision its rewrite is conditional on."""

    model_config = ConfigDict(extra="forbid")

    id: str
    revision: int | None = None
    # Raw on purpose: a typed read would drop a card's undeclared keys from what is written back.
    tool_data: list[dict[str, object]]

    @property
    def stored_bytes(self) -> int:
        """Return the size of the entry's cards as stored JSON."""
        return len(json.dumps(self.tool_data, separators=(",", ":")).encode())


class ToolOutputRetentionRepository(ConversationRepository):
    """Finds the entries older than a cutoff the sweep has not cut, and writes their cut cards back."""

    async def list_unswept(
        self, at_before: datetime, limit: int, *, excluding: Collection[str] = ()
    ) -> list[EntryCards]:
        """Return up to limit entries committed before at_before whose cards the sweep has not cut, oldest first.

        excluding names entries this run already passed over, so a page never comes back.
        """
        rows = await self._rows(
            select(ENTRIES.id, ENTRIES.revision, ENTRIES.tool_data)
            .where(
                text(OUTPUTS_TO_DROP), ENTRIES.at < at_before, ENTRIES.id.not_in(list(excluding))
            )
            .order_by(ENTRIES.at)
            .limit(limit)
        )
        return [EntryCards.model_validate(dict(row)) for row in rows]

    async def store_cut(self, cut: Sequence[EntryCards]) -> frozenset[str]:
        """Write each entry's cut cards and mark it swept, unless it changed since it was read; return the ids written.

        Neither revision nor the head's activity time moves: no client is told to refetch.
        """
        written: set[str] = set()
        async with unit_of_work():
            for entry in cut:
                stored = await self._scalars(
                    sql_update(ConversationEntryRow)
                    .where(
                        ENTRIES.id == entry.id,
                        ENTRIES.revision.is_not_distinct_from(entry.revision),
                        ENTRIES.outputs_dropped.is_(False),
                    )
                    .values(tool_data=entry.tool_data or null(), outputs_dropped=True)
                    .returning(ENTRIES.id)
                )
                written.update(str(entry_id) for entry_id in stored)
        return frozenset(written)


tool_output_retention_repository = ToolOutputRetentionRepository()
