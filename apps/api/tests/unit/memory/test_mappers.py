"""episode_to_model: a journal day's rows become the public schema with every line intact."""

from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import cast

from app.db.tables.memory import MemoryEpisode as MemoryEpisodeRecord
from app.memory.mappers import entry_to_note, episode_to_model
from app.models.memory_models import MemoryEntry, MemoryRelationType


def test_a_journal_day_keeps_each_entrys_time_text_and_source() -> None:
    row = SimpleNamespace(
        date=date(2026, 12, 10),
        entries=[
            SimpleNamespace(time="09:15", text="Booked the flight", source="conversation"),
            SimpleNamespace(time="17:40", text="Replied to Sam", source="email"),
        ],
        summary="A travel day",
    )

    episode = episode_to_model(cast("MemoryEpisodeRecord", row))

    assert episode.date == "2026-12-10"
    assert episode.summary == "A travel day"
    assert [(e.time, e.text, e.source) for e in episode.entries] == [
        ("09:15", "Booked the flight", "conversation"),
        ("17:40", "Replied to Sam", "email"),
    ]


def test_a_pattern_is_noted_as_noticed_never_as_said() -> None:
    said = MemoryEntry(
        id="m", content="Runs on Sundays", created_at=datetime(2026, 12, 1, tzinfo=UTC)
    )
    noticed = said.model_copy(update={"relation_type": MemoryRelationType.DERIVES})

    assert entry_to_note(said) == "Runs on Sundays [mentioned 2026-12-01]"
    assert entry_to_note(noticed) == (
        "Runs on Sundays [mentioned 2026-12-01] [a pattern noticed, never said]"
    )
