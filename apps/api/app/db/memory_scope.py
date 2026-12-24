"""What part of memory a search looks at: days, a folder, a kind."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import ColumnElement, and_, func, or_
from sqlalchemy.orm import InstrumentedAttribute

from app.constants.memory import MemoryKind
from app.db.tables.memory import MemoryRecord


@dataclass(frozen=True)
class TimeWindow:
    """An inclusive span of the user's days, open at either end: "last week", "since the trip"."""

    since: date | None = None
    until: date | None = None

    def covers_day(self, day: InstrumentedAttribute[date]) -> list[ColumnElement[bool]]:
        """Return the filters that keep a stored day inside the window."""
        filters: list[ColumnElement[bool]] = []
        if self.since is not None:
            filters.append(day >= self.since)
        if self.until is not None:
            filters.append(day <= self.until)
        return filters

    def covers_memory(self) -> ColumnElement[bool]:
        """Return the filter that keeps a memory said, or about something that happened, in the window.

        Both count: "what did I tell you last week" is about when it was said, "what did I
        do in March" about when it happened. Days are read in UTC, as occurred dates are stored.
        """
        start = _midnight(self.since) if self.since else None
        end = _midnight(self.until + timedelta(days=1)) if self.until else None
        said: list[ColumnElement[bool]] = []
        happened: list[ColumnElement[bool]] = [MemoryRecord.occurred_start.is_not(None)]
        if start is not None:
            said.append(MemoryRecord.mentioned_at >= start)
            happened.append(
                func.coalesce(MemoryRecord.occurred_end, MemoryRecord.occurred_start) >= start
            )
        if end is not None:
            said.append(MemoryRecord.mentioned_at < end)
            happened.append(MemoryRecord.occurred_start < end)
        return or_(and_(*said), and_(*happened))


@dataclass(frozen=True)
class RecallScope:
    """The part of a user's memories one recall searches.

    Applied inside every query, never to its results: a filter on the nearest 30 finds
    nothing when the 30 nearest all sit outside it.
    """

    folder: str | None = None
    kinds: Sequence[MemoryKind] = ()
    window: TimeWindow = TimeWindow()

    def filters(self) -> list[ColumnElement[bool]]:
        """Return the filters that keep a memory inside this scope."""
        filters: list[ColumnElement[bool]] = []
        if self.folder:
            filters.append(
                (MemoryRecord.category_path == self.folder)
                | MemoryRecord.category_path.startswith(f"{self.folder}/", autoescape=True)
            )
        if self.kinds:
            filters.append(MemoryRecord.kind.in_([kind.value for kind in self.kinds]))
        if self.window != TimeWindow():
            filters.append(self.window.covers_memory())
        return filters

    def across_folders(self) -> "RecallScope":
        """Return this scope without its folder: a related memory may be filed anywhere."""
        return replace(self, folder=None)


EVERYTHING = RecallScope()


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=UTC)
