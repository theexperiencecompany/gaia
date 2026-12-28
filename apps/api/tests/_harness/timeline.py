"""The timeline in memory: what the code under test told it, for tests that run without Postgres."""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from unittest.mock import patch

from app.constants.timeline import Kind, Result
from app.db.postgresql import Base
from app.db.repositories.timeline_entries import timeline_entries_repository
from app.models.timeline_models import Attempt, Outcome


@dataclass
class Told:
    """One entry: whose it is, what started it, and how it ended (None while it is open)."""

    user_id: str
    attempt: Attempt
    outcome: Outcome | None = None


@dataclass
class RecordedTimeline:
    """Stands in for the repository's writes, by the same names; nothing it is asked to end needs to exist."""

    told: list[Told] = field(default_factory=list)

    def of(self, kind: Kind) -> list[Told]:
        """Return what was told of one kind, in order."""
        return [entry for entry in self.told if entry.attempt.what is kind]

    async def start(self, user_id: str, attempt: Attempt) -> None:
        self.told.append(Told(user_id, attempt))

    async def tell(self, user_id: str, attempt: Attempt, outcome: Outcome) -> None:
        self.told.append(Told(user_id, attempt, outcome))

    async def end(self, user_id: str, key: str, outcome: Outcome) -> None:
        for entry in self.told:
            if (entry.user_id, entry.attempt.key) == (user_id, key):
                entry.outcome = outcome

    async def end_open(self, user_id: str, what: Kind, on_id: str, outcome: Outcome) -> int:
        ended = [
            entry
            for entry in self.of(what)
            if (entry.user_id, entry.attempt.on_id, entry.outcome) == (user_id, on_id, None)
        ]
        for entry in ended:
            entry.outcome = outcome
        return len(ended)

    async def postpone(self, user_id: str, key: str, ends_by: datetime, last: Outcome) -> int:
        return 0

    async def end_delivered(self, conversation_id: str, through_seq: int) -> int:
        return 0

    async def fail_newest_message(
        self, platform: str, platform_user_id: str, outcome: Outcome
    ) -> int:
        return 0

    async def caused(self, user_id: str, key: str, whats: Sequence[Kind]) -> bool:
        return any(
            entry.attempt.cause == key
            and entry.attempt.what in whats
            and (entry.outcome is None or entry.outcome.result is not Result.FAILED)
            for entry in self.told
        )

    async def told_as(self, thing: type[Base], thing_id: str) -> None:
        return None


@contextmanager
def recorded_timeline() -> Generator[RecordedTimeline]:
    """Send every timeline write of the block to memory."""
    recorded = RecordedTimeline()
    writes = [name for name in vars(RecordedTimeline) if hasattr(timeline_entries_repository, name)]
    with patch.multiple(
        timeline_entries_repository,
        **{name: getattr(recorded, name) for name in writes if not name.startswith("_")},
    ):
        yield recorded
