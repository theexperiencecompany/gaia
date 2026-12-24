"""A task's own link, and asking apps for their events: what gets in, what is refused, what is let go."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
import hashlib
import hmac
import json
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import ME, World
from tests.helpers import last_await

from app.constants.tasks import STRIPE_SIGNATURE_MAX_AGE, TaskNeed, WebhookSigning
from app.db.repositories.task_triggers import task_trigger_repository
from app.models.outbox_models import TaskListenerSync
from app.models.task_models import WebhookLink
from app.schemas.tasks import EventTriggerInput, TaskCreateRequest, WebhookTriggerInput
from app.services.tasks import listeners, making, reading, writing
from app.services.tasks.engine.calling import call_link
from app.services.tasks.engine.circumstances import app_connected
from app.services.tasks.listeners import sync_listener
from app.services.workflow.trigger_service import TriggerService
from app.utils.errors import AppError
from app.utils.exceptions import TriggerRegistrationError

SECRET = "correct horse battery"
PR = {"kind": "event", "trigger_name": "github_pr_event", "config": {"repos": ["acme/app"]}}


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    here = World(pg_engine, datetime(2027, 1, 4, 0, 30, tzinfo=UTC))
    await here.move_to(here.zone)
    return here


async def _link(world: World, **how: object) -> tuple[str, str]:
    """Give a new task a link; return the task and the link's token."""
    task = await world.make({"kind": "webhook", **how})
    webhook = (await world.trigger(task)).webhook
    assert webhook is not None
    return task, webhook.path_token


async def _call(world: World, token: str, said: object, **headers: str) -> bool:
    named = {name.replace("_", "-"): value for name, value in headers.items()}
    body = said if isinstance(said, bytes) else json.dumps(said).encode()
    return await call_link(token, named, body, world.now)


async def _read(world: World, task: str) -> list[object]:
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text("SELECT payload FROM task_events WHERE task_id = :id ORDER BY received_at, id"),
            {"id": task},
        )
        return [row[0] for row in rows]


def _signed(body: bytes, secret: str = SECRET) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def test_a_call_starts_the_task_with_what_it_said(world: World) -> None:
    task, token = await _link(world)
    assert await _call(world, token, {"order": 7})
    await world.live_through(timedelta(minutes=2))
    [run] = await world.runs(task)
    assert run.cause.value == "webhook"


async def test_anything_can_be_sent_and_none_of_it_breaks(world: World) -> None:
    task, token = await _link(world)
    for said in (b"", b"plain words", b"[1, 2]", b"\xff\xfe\x00bad", b"null", b'{"a": "\\u0000"}'):
        assert await _call(world, token, said)
        world.now += timedelta(seconds=1)
    assert await _read(world, task) == [
        {"body": ""},
        {"body": "plain words"},
        {"body": [1, 2]},
        {"body": "\N{REPLACEMENT CHARACTER}\N{REPLACEMENT CHARACTER}bad"},
        {"body": None},
        {"a": "\N{REPLACEMENT CHARACTER}"},
    ]


async def test_a_link_says_when_it_was_last_called(world: World) -> None:
    task, token = await _link(world)
    _, never = await _link(world)

    await _call(world, token, {})

    webhook = (await world.trigger(task)).webhook
    assert webhook is not None and webhook.last_received_at == world.now
    async with world.db.connect() as connection:
        called = await connection.execute(
            text("SELECT path_token FROM task_webhooks WHERE last_received_at IS NOT NULL")
        )
        assert called.scalars().all() == [token]
    assert never != token


async def test_a_delivery_sent_again_counts_once_but_two_presses_of_a_button_count_twice(
    world: World,
) -> None:
    task, token = await _link(world)
    again = await asyncio.gather(
        *(_call(world, token, {}, x_github_delivery="d1") for _ in range(4))
    )
    assert sum(again) == 1
    assert await _call(world, token, {"pressed": True})
    assert await _call(world, token, {"pressed": True})
    assert len(await _read(world, task)) == 3


async def test_a_link_that_is_not_one_and_a_deleted_tasks_link_say_the_same(world: World) -> None:
    task, token = await _link(world)
    await writing.delete_task(ME, task)
    for unknown in (token, "nope", ""):
        with pytest.raises(AppError, match="Nothing listens here"):
            await _call(world, unknown, {})


async def test_a_switched_off_or_finished_task_accepts_the_call_and_does_nothing(
    world: World,
) -> None:
    task, token = await _link(world)
    await world.change(task, is_paused=True)
    assert not await _call(world, token, {})
    await world.change(task, is_paused=False, is_done=True)
    assert not await _call(world, token, {})
    assert await _read(world, task) == []


@pytest.mark.parametrize("given", ["", "wrong", SECRET.upper(), f"{SECRET} "])
async def test_a_wrong_secret_is_refused(world: World, given: str) -> None:
    _, token = await _link(world, signing="secret", secret=SECRET)
    with pytest.raises(AppError, match="signed"):
        await _call(world, token, {}, x_gaia_secret=given)
    assert await _call(world, token, {}, x_gaia_secret=SECRET)


async def test_github_must_have_signed_this_very_body(world: World) -> None:
    _, token = await _link(world, signing="github", secret=SECRET)
    body = b'{"action": "opened"}'
    good = f"sha256={_signed(body)}"
    assert await _call(world, token, body, x_hub_signature_256=good)
    for bad in ("", good[:-1], f"sha256={_signed(body, 'other')}", _signed(body), "sha256=é"):
        with pytest.raises(AppError, match="signed"):
            await _call(world, token, body, x_hub_signature_256=bad)
    with pytest.raises(AppError, match="signed"):
        await _call(world, token, b'{"action": "closed"}', x_hub_signature_256=good)


async def test_stripes_signature_cannot_be_played_back_later(world: World) -> None:
    _, token = await _link(world, signing="stripe", secret=SECRET)
    body = b'{"id": "evt_1"}'
    at = str(int(world.now.timestamp()))
    signature = f"t={at},v0=old,v1={_signed(at.encode() + b'.' + body)}"
    assert await _call(world, token, body, stripe_signature=signature)
    assert not await _call(world, token, body, stripe_signature=signature)
    world.now += STRIPE_SIGNATURE_MAX_AGE
    assert not await _call(world, token, body, stripe_signature=signature)
    world.now += timedelta(seconds=1)
    wrong = ("", "t=,v1=", "t=x,v1=y", "v1=only", "t=99999999999999999999,v1=a", "t=²,v1=a")
    for bad in (signature, *wrong):
        with pytest.raises(AppError, match="signed"):
            await _call(world, token, body, stripe_signature=bad)


@pytest.mark.parametrize("signing", ["secret", "github", "stripe"])
async def test_a_call_that_is_not_signed_at_all_is_refused(world: World, signing: str) -> None:
    _, token = await _link(world, signing=signing, secret=SECRET)

    with pytest.raises(AppError, match="signed"):
        await _call(world, token, {})


async def test_a_signed_link_whose_secret_is_lost_fails_by_name_instead_of_letting_all_in(
    world: World,
) -> None:
    task, token = await _link(world, signing="secret", secret=SECRET)
    trigger = await world.trigger(task)
    unsealed = WebhookLink(
        trigger_id=trigger.id, user_id=ME, signing=WebhookSigning.SECRET, secret_encrypted=None
    )

    with (
        patch.object(task_trigger_repository, "by_link", AsyncMock(return_value=unsealed)),
        pytest.raises(RuntimeError, match=f"^webhook {trigger.id} is signed but keeps no secret$"),
    ):
        await _call(world, token, {}, x_gaia_secret=SECRET)


async def test_the_secret_is_stored_encrypted_and_never_shown(world: World) -> None:
    task, _ = await _link(world, signing="secret", secret=SECRET)
    async with world.db.connect() as connection:
        stored = await connection.scalar(text("SELECT secret_encrypted FROM task_webhooks"))
    assert stored is not None
    assert SECRET not in stored
    assert SECRET not in (await world.trigger(task)).model_dump_json()


async def test_a_signed_link_needs_a_secret(world: World) -> None:
    with pytest.raises(AppError, match="secret"):
        await world.make({"kind": "webhook", "signing": "github"})


async def _change_link(world: World, task: str, **how: object) -> None:
    await writing.replace_trigger(
        ME,
        task,
        (await world.trigger(task)).id,
        WebhookTriggerInput.model_validate({"kind": "webhook", **how}),
        world.zone,
    )


async def test_a_link_pasted_into_stripe_first_takes_the_secret_stripe_gives_back(
    world: World,
) -> None:
    task, token = await _link(world)
    assert await _call(world, token, {})
    await _change_link(world, task, signing="secret", secret=SECRET)
    assert await _call(world, token, {}, x_gaia_secret=SECRET)
    with pytest.raises(AppError, match="signed"):
        await _call(world, token, {})
    await _change_link(world, task, signing="none")
    assert await _call(world, token, {})


async def test_changing_when_a_signed_link_stops_keeps_its_secret(world: World) -> None:
    task, token = await _link(world, signing="secret", secret=SECRET)
    await _change_link(world, task, signing="secret", max_fires=5)
    assert (await world.trigger(task)).max_fires == 5
    assert await _call(world, token, {}, x_gaia_secret=SECRET)


async def test_another_signature_needs_its_own_secret(world: World) -> None:
    task, token = await _link(world, signing="secret", secret=SECRET)
    with pytest.raises(AppError, match="secret"):
        await _change_link(world, task, signing="stripe")
    assert await _call(world, token, {}, x_gaia_secret=SECRET)


# ---- asking apps ----


@pytest.fixture
def apps() -> Iterator[AsyncMock]:
    """Stand in for the apps: each request for events gets an instance, each release is recorded."""
    asked = AsyncMock()
    asked.side_effect = lambda *_: [f"ti_{asked.await_count}"]
    asked.let_go = AsyncMock(return_value=True)
    asked.missing = []

    async def _missing(_: str, needed: Sequence[str]) -> list[str]:
        return [app for app in needed if app in asked.missing]

    with (
        patch.object(TriggerService, "register_triggers", asked),
        patch.object(TriggerService, "unregister_triggers", asked.let_go),
        patch.object(listeners, "confirm_disconnected", _missing),
    ):
        yield asked


async def _listens(*triggers: Mapping[str, object]) -> str:
    request = TaskCreateRequest.model_validate(
        {"title": "Review", "assignee": "gaia", "triggers": list(triggers)}
    )
    return (await making.make_task(ME, request, "Asia/Kolkata")).id


async def _ids(task: str) -> list[list[str]]:
    found = await task_trigger_repository.for_tasks(ME, [task])
    return [trigger.provider_trigger_ids for trigger in found.get(task, [])]


async def _settle_apps(world: World) -> None:
    """Carry out what the outbox owes the apps."""
    async with world.db.begin() as connection:
        rows = await connection.execute(
            text("DELETE FROM outbox WHERE effect = 'task_listener' RETURNING payload")
        )
        owed = [TaskListenerSync.model_validate(row[0]) for row in rows]
    for each in owed:
        await sync_listener(each)


async def test_an_app_that_refuses_leaves_no_task_and_nothing_listening(
    world: World, apps: AsyncMock
) -> None:
    refused = TriggerRegistrationError("no", "github_pr_event")
    apps.side_effect = [["ti_1"], refused]
    with pytest.raises(AppError, match="didn't accept"):
        await _listens(PR, PR)
    async with world.db.connect() as connection:
        assert await connection.scalar(text("SELECT count(*) FROM tasks")) == 0
    assert last_await(apps.let_go).args[2] == ["ti_1"]


async def test_an_event_of_an_app_not_connected_yet_is_asked_for_once_it_is(
    world: World, apps: AsyncMock
) -> None:
    apps.missing = ["github"]
    task, off = await _listens(PR), await _listens(PR)
    await world.change(off, is_paused=True)
    apps.assert_not_awaited()
    assert (await reading.get_task(ME, task)).needs is TaskNeed.CONNECT
    apps.missing = []
    for _ in range(2):
        await app_connected(ME, "github", None, is_primary_live=True)
        await _settle_apps(world)
    assert (await _ids(task), await _ids(off)) == ([["ti_1"]], [[]])
    await world.change(off, is_paused=False)
    await _settle_apps(world)
    assert await _ids(off) == [["ti_2"]]


async def test_an_app_event_with_a_field_it_does_not_have_is_refused_before_asking(
    world: World, apps: AsyncMock
) -> None:
    wrong = [{"field_name": "moon_phase", "operator": "equals", "value": "full"}]
    with pytest.raises(AppError):
        await _listens({**PR, "conditions": wrong})
    with pytest.raises(AppError, match="not a subscribable"):
        await _listens({"kind": "event", "trigger_name": "made_up_event"})
    apps.assert_not_awaited()


async def test_a_finished_task_lets_its_app_go_and_a_reopened_one_asks_again(
    world: World, apps: AsyncMock
) -> None:
    task = await _listens(PR)
    assert await _ids(task) == [["ti_1"]]
    await world.change(task, is_done=True)
    assert await _ids(task) == [[]]
    await _settle_apps(world)
    assert last_await(apps.let_go).args[2] == ["ti_1"]
    await world.change(task, is_done=False)
    await _settle_apps(world)
    assert await _ids(task) == [["ti_2"]]


async def test_switching_off_keeps_the_app_listening_so_back_on_is_instant(
    world: World, apps: AsyncMock
) -> None:
    task = await _listens(PR)
    await world.change(task, is_paused=True)
    await world.change(task, is_paused=False)
    await _settle_apps(world)
    assert await _ids(task) == [["ti_1"]]
    apps.let_go.assert_not_awaited()


async def test_deleting_or_replacing_lets_the_old_one_go(world: World, apps: AsyncMock) -> None:
    task = await _listens(PR)
    trigger = await world.trigger(task)
    other = EventTriggerInput.model_validate({**PR, "config": {"repos": ["acme/web"]}})
    await making.replace_trigger(ME, task, trigger.id, other, "Asia/Kolkata")
    await _settle_apps(world)
    assert await _ids(task) == [["ti_2"]]
    await writing.delete_task(ME, task)
    await _settle_apps(world)
    assert [call.args[2] for call in apps.let_go.await_args_list] == [["ti_1"], ["ti_2"]]


async def test_a_task_deleted_while_the_app_is_asked_again_leaves_nothing_behind(
    world: World, apps: AsyncMock
) -> None:
    task = await _listens(PR)
    trigger = await world.trigger(task)
    await world.change(task, is_done=True)
    await _settle_apps(world)

    async def _deleted_meanwhile(*_: object) -> list[str]:
        await writing.delete_task(ME, task)
        return ["ti_9"]

    apps.side_effect = _deleted_meanwhile
    await sync_listener(
        TaskListenerSync(
            user_id=ME, trigger_id=trigger.id, trigger_name="github_pr_event", is_wanted=True
        )
    )
    assert last_await(apps.let_go).args[2] == ["ti_9"]
