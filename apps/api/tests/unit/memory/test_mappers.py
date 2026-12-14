"""episode_to_model: a journal day's rows become the public schema with every line intact."""

from datetime import date
from types import SimpleNamespace
from typing import cast

from app.db.tables.memory import MemoryEpisode as MemoryEpisodeRecord
from app.memory.mappers import episode_to_model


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
