"""Asking an app for its events and letting it go: whom it asks, what it says when refused, and what stays."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, call, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.task_world import ME, World
from tests.helpers import captured_wide_event, last_await

from app.constants.triggers import INTEGRATION_CONNECTED_TRIGGER
from app.db.repositories.task_triggers import task_trigger_repository
from app.models.outbox_models import TaskListenerSync
from app.models.task_models import TaskTriggerDocument
from app.models.trigger_configs import SANDBOX_RUN_TRIGGER
from app.models.trigger_subscription_models import SubscriptionResolution
from app.schemas.tasks import EventTriggerInput, ScheduleTriggerInput, WatchTriggerInput
from app.services.tasks import listeners, writing
from app.services.tasks.listeners import (
    Agreed,
    Listening,
    app_of,
    forget,
    let_go,
    listen_again,
    listen_for,
    listen_through,
    sync_listener,
)
from app.services.workflow.trigger_service import TriggerService
from app.utils.errors import AppError
from app.utils.exceptions import TriggerRegistrationError
from shared.py.ids import new_object_id

TASK = "6b2d0e55d2cd566734414664"
ACCOUNT, INSTANCE = SubscriptionResolution.ACCOUNT, SubscriptionResolution.TRIGGER_ID
DAILY = ScheduleTriggerInput(cron="0 9 * * *")
PRS = {"repos": ["acme/app"]}
TITLED = [{"field_name": "title", "operator": "contains", "value": "fix"}]


def _event(name: str = "github_pr_event", **fields: object) -> EventTriggerInput:
    config = {"config": PRS} if name == "github_pr_event" else {}
    return EventTriggerInput.model_validate({"trigger_name": name, **config, **fields})


@dataclass
class Apps:
    asked: AsyncMock
    let_go: AsyncMock
    missing: AsyncMock


@pytest.fixture(autouse=True)
def apps() -> Iterator[Apps]:
    """Stand in for the apps: connected, and saying yes."""
    apps = Apps(
        AsyncMock(return_value=["ti_1"]), AsyncMock(return_value=True), AsyncMock(return_value=[])
    )
    with (
        patch.object(TriggerService, "register_triggers", apps.asked),
        patch.object(TriggerService, "unregister_triggers", apps.let_go),
        patch.object(listeners, "confirm_disconnected", apps.missing),
    ):
        yield apps


# ---- asking ----


async def test_an_app_is_asked_for_this_users_task_and_what_it_agreed_to_is_kept(
    apps: Apps,
) -> None:
    agreed = await listen_for(ME, TASK, [DAILY, _event(conditions=TITLED)])

    [kept] = agreed.values()
    assert isinstance(kept, Listening)
    assert list(agreed) == [1]
    assert (kept.integration_id, kept.resolution) == ("github", INSTANCE)
    assert (kept.provider_trigger_ids, kept.conditions[0].value) == (["ti_1"], "fix")
    apps.missing.assert_awaited_once_with(ME, ["github"])
    user, task, name, config = last_await(apps.asked).args
    assert (user, task, name) == (ME, TASK, "github_pr_event")
    assert config.trigger_data.repos == ["acme/app"]


async def test_an_app_that_sends_all_its_events_anyway_is_kept_by_its_account(apps: Apps) -> None:
    apps.asked.return_value = []

    agreed = await listen_for(ME, TASK, [_event("gmail_new_message")])

    assert agreed == {0: Listening("gmail", ACCOUNT)}
    apps.missing.assert_not_awaited()


async def test_an_app_not_connected_yet_is_asked_once_it_is(apps: Apps) -> None:
    apps.missing.return_value = ["github"]

    [kept] = (await listen_for(ME, TASK, [_event(conditions=TITLED)])).values()

    assert isinstance(kept, Listening)
    assert (kept.integration_id, kept.resolution) == ("github", INSTANCE)
    assert (kept.provider_trigger_ids, kept.conditions[0].value) == ([], "fix")
    apps.asked.assert_not_awaited()


async def test_gaias_own_events_need_no_app(apps: Apps) -> None:
    connects = [{"field_name": "integration_id", "operator": "equals", "value": "gmail"}]

    agreed = await listen_for(
        ME,
        TASK,
        [
            _event(SANDBOX_RUN_TRIGGER, config={"run_id": "r1"}),
            _event(INTEGRATION_CONNECTED_TRIGGER, conditions=connects),
        ],
    )

    run, connected = agreed[0], agreed[1]
    assert run == Listening(None, ACCOUNT)
    assert isinstance(connected, Listening)
    assert (connected.integration_id, connected.resolution) == (None, ACCOUNT)
    assert connected.conditions[0].value == "gmail"
    apps.asked.assert_not_awaited()


async def test_a_watch_is_begun_by_reading_what_it_watches() -> None:
    watch = WatchTriggerInput.model_validate(
        {
            "sentence": "tell me when the desk is under 40",
            "template": "threshold",
            "source": {
                "rung": "page",
                "label": "Desk",
                "url": "https://shop.example/desk",
                "pick": {"title": "Desk", "spots": [{"text": "$120", "path": "b"}]},
            },
            "condition": {"direction": "below", "value": 40},
            "every_minutes": 60,
        }
    )
    with patch.object(listeners, "begin_watching", AsyncMock(return_value="read")) as begun:
        assert await listen_for(ME, TASK, [watch]) == {0: "read"}
    user, asked, now = last_await(begun).args
    assert (user, asked) == (ME, watch)
    assert abs(datetime.now(UTC) - now) < timedelta(minutes=1)


@pytest.mark.parametrize(
    ("event", "why"),
    [
        (
            _event(config={"repos": "acme/app"}),
            "Check the event's settings: Input should be a valid list",
        ),
        (_event("made_up_event"), "'made_up_event' is not a subscribable trigger"),
    ],
    ids=["settings it cannot take", "no such event"],
)
async def test_an_event_that_makes_no_sense_is_refused_before_the_app_is_asked(
    apps: Apps, event: EventTriggerInput, why: str
) -> None:
    with pytest.raises(AppError) as refused:
        await listen_for(ME, TASK, [event])

    assert why in refused.value.message
    apps.asked.assert_not_awaited()


async def test_two_wrong_conditions_are_both_explained() -> None:
    wrong = [{"field_name": name, "operator": "equals", "value": "x"} for name in ("moon", "tide")]

    with pytest.raises(AppError) as refused:
        await listen_for(ME, TASK, [_event(conditions=wrong)])

    assert "moon" in refused.value.message and "tide" in refused.value.message
    assert "XX" not in refused.value.message


async def test_an_event_no_app_of_gaias_sends_is_refused_by_its_name() -> None:
    with (
        patch.object(listeners, "get_handler_by_name", lambda _name: None),
        pytest.raises(AppError) as refused,
    ):
        await listen_for(ME, TASK, [_event()])

    assert refused.value.message == "GAIA can't listen for github_pr_event"


def test_an_event_is_known_by_the_app_it_comes_from() -> None:
    assert [app_of(name) for name in ("github_pr_event", "made_up_event")] == ["github", None]


async def test_an_app_that_says_no_and_one_that_never_would_send_it_are_told_apart(
    apps: Apps,
) -> None:
    apps.asked.side_effect = [TriggerRegistrationError("no", "github_pr_event"), []]
    said = []
    for _ in range(2):
        with pytest.raises(AppError) as refused:
            await listen_for(ME, TASK, [_event()])
        said.append(refused.value.message)

    assert said == [
        "The app didn't accept this event. Check its settings",
        "The app accepted this event but would never send it",
    ]


async def test_when_one_is_refused_what_the_others_agreed_to_is_let_go(apps: Apps) -> None:
    apps.asked.side_effect = [["ti_1"], ["ti_2"], TriggerRegistrationError("no", "x")]

    with pytest.raises(AppError):
        await listen_for(ME, TASK, [_event(), DAILY, _event(), _event()])

    assert apps.let_go.await_args_list == [
        call(ME, "github_pr_event", ["ti_1"]),
        call(ME, "github_pr_event", ["ti_2"]),
    ]


async def test_only_what_an_app_agreed_to_send_has_to_be_let_go(apps: Apps) -> None:
    agreed: dict[int, Agreed] = {
        0: Listening("gmail", ACCOUNT),
        1: Listening("github", INSTANCE, [], ["ti_1"]),
    }

    await forget(ME, [_event("gmail_new_message"), _event()], agreed)

    apps.let_go.assert_awaited_once_with(ME, "github_pr_event", ["ti_1"])


# ---- what is owed to an app ----


@pytest.fixture
async def world(
    pg_engine: AsyncEngine, make_user: MakeUser, make_integration: MakeIntegration
) -> World:
    await make_user(ME)
    await make_integration("github")
    return World(pg_engine, datetime(2027, 1, 4, 3, 30, tzinfo=UTC))


async def _listener(
    world: World,
    ids: list[str],
    *,
    resolution: SubscriptionResolution = INSTANCE,
    status: str = "active",
) -> TaskTriggerDocument:
    """Give a new task a listener for pull requests that the app sends through ids."""
    task = await world.make()
    await world.listen(
        task,
        trigger_name="github_pr_event",
        integration_id="github",
        resolution=resolution.value,
        status=status,
        config=PRS,
        provider_trigger_ids=ids,
    )
    return await world.trigger(task)


async def _owed(world: World) -> list[tuple[str, dict[str, object]]]:
    async with world.db.begin() as connection:
        rows = await connection.execute(
            text("DELETE FROM outbox WHERE effect = 'task_listener' RETURNING user_id, payload")
        )
        return [(str(user), dict(payload)) for user, payload in rows]


def _sync(trigger: TaskTriggerDocument, **how: object) -> TaskListenerSync:
    return TaskListenerSync.model_validate(
        {
            "user_id": ME,
            "trigger_id": trigger.id,
            "trigger_name": "github_pr_event",
            "is_wanted": True,
            **how,
        }
    )


async def _ids(trigger: TaskTriggerDocument) -> list[str]:
    stored = await task_trigger_repository.get(trigger.id, user_id=ME)
    assert stored is not None
    return stored.provider_trigger_ids


async def test_letting_go_is_owed_for_what_the_app_sends_through_and_nothing_else(
    world: World,
) -> None:
    heard = await _listener(world, ["ti_1", "ti_2"])
    by_account = await _listener(world, [])
    daily = await world.trigger(await world.make({"kind": "schedule", "cron": "0 9 * * *"}))

    await let_go([heard, by_account, daily])

    [(user, owed)] = await _owed(world)
    assert user == ME
    assert (
        owed.items()
        >= {
            "user_id": ME,
            "trigger_id": heard.id,
            "trigger_name": "github_pr_event",
            "released": ["ti_1", "ti_2"],
            "is_wanted": False,
        }.items()
    )
    assert await _ids(heard) == []


async def test_a_request_is_owed_again_only_for_what_the_app_was_never_or_no_longer_asked(
    world: World,
) -> None:
    unasked = await _listener(world, [])
    asked = await _listener(world, ["ti_1"])
    by_account = await _listener(world, [], resolution=ACCOUNT)
    over = await _listener(world, [], status="ended")
    ended_while_heard = await _listener(world, ["ti_2"], status="ended")
    every = [unasked, asked, by_account, over, ended_while_heard]

    await listen_again(every)
    again = await _owed(world)
    await listen_through(every)
    through = await _owed(world)

    assert [(owed["trigger_id"], owed["is_wanted"]) for _, owed in again] == [(unasked.id, True)]
    assert [(owed["trigger_id"], owed["is_wanted"]) for _, owed in through] == [(asked.id, True)]


async def test_an_app_that_will_not_let_go_is_tried_again(world: World, apps: Apps) -> None:
    apps.let_go.return_value = False
    owed = _sync(await _listener(world, []), released=["ti_1"], is_wanted=False)

    with pytest.raises(TriggerRegistrationError) as refused:
        await sync_listener(owed)

    assert (str(refused.value), refused.value.trigger_name) == (
        "the app did not let go of a trigger",
        "github_pr_event",
    )
    apps.let_go.assert_awaited_once_with(ME, "github_pr_event", ["ti_1"])
    apps.asked.assert_not_awaited()


async def test_asking_through_another_account_lets_the_old_one_go_only_after(
    world: World, apps: Apps
) -> None:
    trigger = await _listener(world, ["ti_old", "ti_kept"])
    apps.asked.return_value = ["ti_new", "ti_kept"]

    await sync_listener(_sync(trigger))

    user, task, name, config = last_await(apps.asked).args
    assert (user, task, name) == (ME, trigger.task_id, "github_pr_event")
    assert config.trigger_data.repos == ["acme/app"]
    apps.let_go.assert_awaited_once_with(ME, "github_pr_event", ["ti_old"])
    assert await _ids(trigger) == ["ti_new", "ti_kept"]


async def test_a_listener_deleted_while_the_app_was_asked_is_let_go_and_said_so(
    world: World, apps: Apps
) -> None:
    trigger = await _listener(world, [])

    async def _deleted_meanwhile(*_: object) -> list[str]:
        await writing.delete_task(ME, trigger.task_id)
        return ["ti_9"]

    apps.asked.side_effect = _deleted_meanwhile
    async with captured_wide_event() as event:
        await sync_listener(_sync(trigger))

    apps.let_go.assert_awaited_once_with(ME, "github_pr_event", ["ti_9"])
    assert [(w["msg"], w["trigger_id"]) for w in event["warnings"]] == [
        ("tasks.listener_gone_while_asking", trigger.id)
    ]


async def test_nobody_elses_listener_is_asked_for(world: World, apps: Apps) -> None:
    trigger = await _listener(world, [])

    await sync_listener(_sync(trigger, user_id=new_object_id()))

    apps.asked.assert_not_awaited()
