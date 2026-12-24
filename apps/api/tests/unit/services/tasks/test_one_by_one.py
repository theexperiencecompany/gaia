"""Working through what is due: one that breaks is told of and holds up none of the rest."""

from dataclasses import dataclass
from datetime import UTC, datetime

from app.services.tasks.engine.one_by_one import one_by_one
from tests.helpers import captured_wide_event

NOW = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)


@dataclass(frozen=True)
class _Due:
    id: str


async def test_one_that_breaks_holds_up_none_of_the_rest() -> None:
    done: list[str] = []

    async def ring(item: _Due, now: datetime) -> bool:
        assert now == NOW
        if item.id == "broken":
            raise ValueError("no such chat")
        done.append(item.id)
        return item.id != "not due after all"

    due = [_Due(each) for each in ("a", "broken", "not due after all", "b")]
    async with captured_wide_event() as event:
        assert await one_by_one(due, ring, NOW) == 2
    assert done == ["a", "not due after all", "b"]
    (told,) = event["errors"]
    assert {key: told[key] for key in ("msg", "work", "due_id", "error", "error_type")} == {
        "msg": "tasks.due_work_failed",
        "work": "ring",
        "due_id": "broken",
        "error": "no such chat",
        "error_type": "ValueError",
    }
