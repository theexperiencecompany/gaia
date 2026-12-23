"""The skips a gate has kept from running its job: a count column and one child row per recent skip.

A skip is one UPDATE of the count and one INSERT, so two skips at once are both counted. The
gate itself stays one JSONB value, written whole; reads put the count and the newest skips
back into it, and a write never carries them.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import (
    ColumnElement,
    Delete,
    Insert,
    case,
    cast,
    delete,
    func,
    insert,
    literal,
    null,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by
from sqlalchemy.orm import InstrumentedAttribute

from app.constants.trigger_gates import GATE_RECENT_SKIPS_KEPT
from app.db.tables.automation import WorkflowGateSkipRow
from app.db.tables.productivity import TodoTriggerSubscriptionGateSkipRow
from app.db.typed_sql import typed_sql
from app.models.trigger_gate_models import GateSkipRecord, TriggerGate

#: The gate members that live in the count column and the skip rows, never in the stored gate.
SKIP_MEMBERS = frozenset({"recent_skips", "skipped_count"})
_JSON_EMPTY_ARRAY = cast(literal("[]"), JSONB)


def stored_gate(gate: TriggerGate | None) -> object:
    """Return the gate as its JSONB column stores it, without its skips; SQL NULL when there is none."""
    if gate is None:
        return null()
    # pragma: no mutate start — a stored gate holds only text, flags and StrEnums, which dump alike in every mode
    return gate.model_dump(mode="json", exclude=set(SKIP_MEMBERS))
    # pragma: no mutate end


def starts_fresh(gate: TriggerGate | None) -> bool:
    """Whether writing gate leaves it no skips: it is gone, or a new gate carrying none."""
    return gate is None or gate.skipped_count == 0


@dataclass(frozen=True)
class GateSkipLog:
    """One gate owner's skip rows; keys are the skip table's columns that name the owner."""

    table: type[WorkflowGateSkipRow | TodoTriggerSubscriptionGateSkipRow]
    keys: tuple[InstrumentedAttribute[str], ...]

    def _of(self, owner: Sequence[object]) -> list[ColumnElement[bool]]:
        return [key == value for key, value in zip(self.keys, owner, strict=True)]

    def _newest(self, owner: Sequence[object]) -> ColumnElement[object]:
        skip = self.table
        pairs = (
            ("event", skip.event),
            ("at", skip.at),
            ("certainty", skip.certainty),
        )
        flat = [part for pair in pairs for part in pair]
        return typed_sql(
            select(
                func.coalesce(
                    func.jsonb_agg(aggregate_order_by(func.jsonb_build_object(*flat), skip.id)),
                    _JSON_EMPTY_ARRAY,
                )
            )
            .where(*self._of(owner))
            .scalar_subquery()
        )

    def composed(
        self,
        gate: InstrumentedAttribute[object],
        count: InstrumentedAttribute[int],
        owner: Sequence[object],
    ) -> ColumnElement[object]:
        """Return the stored gate with its count and newest skips put back, NULL when there is no gate."""
        members = func.jsonb_build_object(
            "skipped_count", count, "recent_skips", self._newest(owner)
        )
        return typed_sql(case((gate.is_(None), None), else_=gate.op("||")(members)))

    def rows(self, owner: Sequence[str], gate: TriggerGate | None) -> list[dict[str, object]]:
        """Return the skip rows a gate carries, oldest first."""
        if gate is None:
            return []
        named = dict(zip((key.key for key in self.keys), owner, strict=True))
        return [{**named, **skip.model_dump()} for skip in gate.recent_skips]

    def insert_all(self, owner: Sequence[str], gate: TriggerGate | None) -> Insert | None:
        """Return the INSERT of a gate's own skips, None when it carries none."""
        rows = self.rows(owner, gate)
        return insert(self.table).values(rows) if rows else None

    def insert_one(self, owner: Sequence[str], skip: GateSkipRecord) -> Insert:
        """Return the INSERT of one skip."""
        named = dict(zip((key.key for key in self.keys), owner, strict=True))
        return insert(self.table).values({**named, **skip.model_dump()})

    def trim(self, owner: Sequence[str]) -> Delete:
        """Return the DELETE of every skip but the newest GATE_RECENT_SKIPS_KEPT."""
        newest = (
            select(self.table.id)
            .where(*self._of(owner))
            .order_by(self.table.id.desc())
            .limit(GATE_RECENT_SKIPS_KEPT)
        )
        return delete(self.table).where(*self._of(owner), self.table.id.not_in(newest))

    def clear(self, owner: Sequence[str]) -> Delete:
        """Return the DELETE of every skip of one owner."""
        return delete(self.table).where(*self._of(owner))


WORKFLOW_SKIPS = GateSkipLog(WorkflowGateSkipRow, (WorkflowGateSkipRow.workflow_id,))
WATCH_SKIPS = GateSkipLog(
    TodoTriggerSubscriptionGateSkipRow,
    (
        TodoTriggerSubscriptionGateSkipRow.todo_id,
        TodoTriggerSubscriptionGateSkipRow.subscription_id,
    ),
)
