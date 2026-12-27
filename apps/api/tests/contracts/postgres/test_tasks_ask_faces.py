"""The faces beside the names on an ask: found by the addresses it names, for its owner, and only while it asks."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import ME, World
from tests.helpers import last_await

from app.db.repositories.task_asks import task_ask_repository
from app.models.search_models import URLResponse
from app.models.task_ask_models import AskDraft, AskMail, KeptAsk
from app.services.tasks import ask_faces, reading
from app.services.tasks.ask_faces import faces_for
from app.utils.errors import AppError

PRIYA, BEA = "priya@northwind.example", "bea@northwind.example"
PHOTO = "https://photos.example/priya.jpg"


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, datetime.now(UTC))


async def _asks(world: World, *to: str) -> str:
    task = await world.make(title="Priya's question")
    await task_ask_repository.keep(
        KeptAsk(
            user_id=ME,
            task_id=task,
            happened="Priya asks if the logo files are included.",
            question="Send this?",
            mail=AskMail(
                from_name="Priya Shah", from_address=PRIYA, said="Are they?", body="Are they?"
            ),
            draft=AskDraft(
                to_name="Priya Shah",
                call_name="Priya",
                to=list(to),
                subject="Re: Logo",
                body="Yes.",
            ),
        )
    )
    return task


async def _found(task: str, **known: str | None) -> tuple[dict[str, str], list[str]]:
    profiles = {
        PRIYA: URLResponse(url=PRIYA, favicon=known.get("priya")),
        BEA: URLResponse(url=BEA, favicon=known.get("bea")),
    }
    with patch.object(
        ask_faces, "fetch_email_profiles", AsyncMock(return_value=profiles)
    ) as looked_up:
        faces = (await faces_for(ME, task)).faces
    user, addresses = last_await(looked_up).args
    assert user == ME
    return faces, addresses


async def test_each_person_is_looked_up_once_and_one_with_no_picture_is_left_out(
    world: World,
) -> None:
    faces, addresses = await _found(await _asks(world, PRIYA, BEA), priya=PHOTO)

    assert addresses == [PRIYA, BEA]
    assert faces == {PRIYA: PHOTO}


async def test_the_one_who_wrote_is_known_by_their_address_in_the_story(world: World) -> None:
    shown = await reading.get_task(ME, await _asks(world, PRIYA))

    assert shown.ask is not None
    assert [(step.name, step.address) for step in shown.ask.story] == [("Priya Shah", PRIYA)]


async def test_past_a_few_people_nobody_is_looked_up(world: World) -> None:
    task = await _asks(world, *(f"someone{n}@x.example" for n in range(6)))
    with patch.object(ask_faces, "fetch_email_profiles", AsyncMock()) as looked_up:
        assert (await faces_for(ME, task)).faces == {}
    looked_up.assert_not_awaited()


async def test_a_task_that_asks_nothing_has_no_faces(world: World) -> None:
    with pytest.raises(AppError):
        await faces_for(ME, await world.make())
