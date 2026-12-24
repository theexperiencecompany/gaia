"""Writing a task's playbook from its runs, on real Postgres: when, from what, and what is refused.

Real: the runs, the task and the playbook as stored, the builder and every check. Substituted: the
model (it answers as told) and the tools' registry.

Not exercised: whether a real model writes a good one. That is the bench's to say.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import re
from unittest.mock import AsyncMock, patch

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import ValidationError
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.agents.llm.exceptions import MalformedStructuredOutputError
from app.constants.tasks import RunCause, TaskAssignee, TriggerKind, TriggerSetter
from app.db.repositories.playbooks import playbook_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.playbook_models import (
    PlaybookDocument,
    PlaybookRefusal,
    PlaybookRunOutcome,
    PlaybookRunStatus,
)
from app.models.task_models import TaskDocument, TaskRunDocument, TaskTriggerDocument, TaskUpdate
from app.models.user_models import AuthenticatedUser
from app.models.workflow_execution_models import RecordedCall, RunEndReason, RunMode
from app.services import checked_call
from app.services.workflow.playbook import covering, learner, parser
from app.services.workflow.playbook.answer import LearnedPlaybook
from app.services.workflow.playbook.learner import learn_from
from app.services.workflow.playbook.metrics import PlaybookLearning

ME = "6812f0b3c9a14e2b7d5a9e01"
TASK = "task_orders"
WORDS = "hash-of-the-words"
MORNING = datetime(2026, 12, 1, 9, tzinfo=UTC)
READS = {"FETCH_ORDERS"}
WHO = {"arg": "text", "value": "$user.name at $user.email"}


def _step(call: str, **fields: object) -> dict[str, object]:
    """Answer with one recorded call, every field there as the provider holds it to."""
    none: dict[str, object] = {"id": "", "vary": [], "when": None, "for_each": None}
    return {"call": call, **none, "max_items": None, **fields}


FETCH = _step(
    "run1.FETCH_ORDERS#1",
    id="orders",
    vary=[{"arg": "since", "value": {"time": "$today", "format": "%Y-%m-%d"}}],
)
ADD = _step(
    "run1.ADD_ROW#1",
    vary=[{"arg": "order", "value": "$item.id"}],
    for_each="$steps.orders.found",
    max_items=20,
)
TELL = _step(
    "run1.SEND_NOTE#1",
    vary=[{"arg": "text", "value": {"ask": "Which orders came in"}}],
    when="$steps.orders.found",
)


def _call(tool: str, args: dict[str, object], result: str) -> RecordedCall:
    return RecordedCall(tool_name=tool, args=args, result_digest=result)


def _day(day: int, orders: int) -> list[RecordedCall]:
    """Return one morning's calls: the new orders, a row for each, and a note when there were any."""
    ids = [f"o{day}{n}" for n in range(orders)]
    found = ", ".join(f'{{"id": "{each}", "name": "New order {each}"}}' for each in ids)
    since = f"{MORNING + timedelta(days=day):%Y-%m-%d}"
    return [
        _call("FETCH_ORDERS", {"since": since}, f'{{"found": [{found}], "until": "c{day}"}}'),
        *(_call("ADD_ROW", {"order": each, "sheet": "s1"}, '{"ok": true}') for each in ids),
        *([_call("SEND_NOTE", {"text": f"{orders} new"}, '{"ok": true}')] if orders else []),
    ]


def _tool(name: str, *args: str) -> BaseTool:
    async def _never(**_: object) -> str:
        raise RuntimeError(f"{name} is not to run while a playbook is written")

    schema = {"type": "object", "properties": {arg: {} for arg in args}, "required": list(args)}
    return StructuredTool.from_function(
        coroutine=_never, name=name, description=name, args_schema=schema
    )


@dataclass
class Model:
    """Answers as told, one after the other, and keeps what it was asked."""

    says: list[dict[str, object] | MalformedStructuredOutputError] = field(default_factory=list)
    asked: list[str] = field(default_factory=list)
    labels: set[str] = field(default_factory=set)

    async def answer(
        self, schema: type[LearnedPlaybook], prompt: str, *, label: str, **_: object
    ) -> object:
        self.asked.append(prompt)
        self.labels.add(label)
        said = self.says.pop(0)
        if isinstance(said, MalformedStructuredOutputError):
            raise said
        return schema.model_validate(
            {"is_worth_it": True, "why": "same every day", "description": "New orders"} | said
        )


@pytest.fixture
def model() -> Iterator[Model]:
    here = Model()
    tools = {
        "FETCH_ORDERS": _tool("FETCH_ORDERS", "since"),
        "ADD_ROW": _tool("ADD_ROW", "order", "sheet"),
        "SEND_NOTE": _tool("SEND_NOTE", "text"),
    }
    registry = AsyncMock()
    registry.get_tool_dict = lambda: tools

    async def _reads(resolved: object) -> bool:
        return resolved in READS

    async def _resolve(_user: str, name: str) -> str:
        return name

    with (
        patch.object(checked_call, "ainvoke_structured", here.answer),
        patch.object(parser, "get_tool_registry", AsyncMock(return_value=registry)),
        patch.object(covering, "resolve_tool", _resolve),
        patch.object(covering, "reads_only", _reads),
    ):
        yield here


@pytest.fixture(autouse=True)
def counted() -> Iterator[list[PlaybookLearning | PlaybookRefusal]]:
    """Return what was counted: each outcome, and what a refusal was about first."""
    came_of_it: list[PlaybookLearning | PlaybookRefusal] = []
    with patch.object(learner, "record_learning", lambda *told: came_of_it.extend(told)):
        yield came_of_it


@pytest.fixture(autouse=True)
async def task(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    await make_user(ME)
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("UPDATE users SET name = 'Mina Osei', email = 'mina@shop.example' WHERE id = :id"),
            {"id": ME},
        )
    await task_repository.create(
        TaskDocument(
            id=TASK,
            user_id=ME,
            title="Add new orders to the sheet",
            body="Tell me when there are any.",
            assignee=TaskAssignee.GAIA,
        )
    )


async def _ran(
    day: int, orders: int = 2, *, changed: dict[str, object] | None = None
) -> TaskRunDocument:
    """Keep one run of the task, a day after the one before it."""
    started = MORNING + timedelta(days=day)
    run = TaskRunDocument.model_validate(
        {
            "id": f"run_{day}",
            "user_id": ME,
            "task_id": TASK,
            "cause": RunCause.SCHEDULE,
            "status": "success",
            "started_at": started,
            "completed_at": started + timedelta(minutes=2),
            "trace": _day(day, orders),
            "task_hash": WORDS,
            **(changed or {}),
        }
    )
    return await task_run_repository.create(run)


async def _three() -> TaskRunDocument:
    """Two mornings with orders and one, the oldest, with none."""
    await _ran(1, orders=0)
    await _ran(2, orders=1)
    return await _ran(3, orders=2)


async def _stored() -> PlaybookDocument | None:
    return await playbook_repository.get_for_task(TASK, ME)


async def test_the_third_good_run_has_its_playbook_written(
    model: Model, counted: list[PlaybookLearning | PlaybookRefusal]
) -> None:
    model.says = [{"steps": [FETCH, ADD, TELL]}]

    written = await learn_from(await _three())

    assert written is not None and written == await _stored()
    assert (written.task_hash, written.authored_run_id, written.revision) == (WORDS, "run_3", 1)
    assert [step.to_document() for step in written.steps] == [
        {
            "id": "orders",
            "tool": "FETCH_ORDERS",
            "args": {"since": {"$time": "$today", "format": "%Y-%m-%d"}},
        },
        {
            "id": "run1_ADD_ROW_1",
            "tool": "ADD_ROW",
            "args": {"order": "$item.id", "sheet": "s1"},
            "for_each": "$steps.orders.found",
            "max_items": 20,
        },
        {
            "id": "run1_SEND_NOTE_1",
            "tool": "SEND_NOTE",
            "when": "$steps.orders.found",
            "args": {"text": {"$ask": "Which orders came in"}},
        },
    ]
    assert counted == [PlaybookLearning.WRITTEN]


async def test_the_model_sees_the_users_words_and_each_run_newest_first(model: Model) -> None:
    model.says = [{"steps": [FETCH, ADD, TELL]}]
    await learn_from(await _three())
    (prompt,) = model.asked
    assert "Add new orders to the sheet\nTell me when there are any." in prompt
    assert "nothing: it starts on a clock or when the user asks" in prompt
    newest, middle, oldest = (
        prompt.index(day) for day in ("2026-12-04", "2026-12-03", "2026-12-02")
    )
    assert prompt.index("RUN1") < newest < prompt.index("RUN2") < middle < oldest


async def test_the_runs_are_shown_whole_on_the_users_clock_inside_a_fence(
    model: Model, pg_engine: AsyncEngine
) -> None:
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("UPDATE users SET timezone = 'Asia/Kolkata' WHERE id = :id"), {"id": ME}
        )
    model.says = [{"is_worth_it": False, "steps": []}]
    skill = _call("read", {"path": "/workspace/skills/orders/skill.md"}, "how orders work")
    notes = _call("read", {"path": "/workspace/notes.md"}, "x" * 700)
    # Another app's tool may call a list its path.
    moved = _call("PING", {"path": ["a", "b"]}, '{"ok": true}')
    await _ran(1, changed={"trace": [_call("PING", {}, '{"ok": true}')]})
    await _ran(2, changed={"trace": [_call("PING", {}, '{"ok": true}')]})
    await learn_from(await _ran(3, changed={"trace": [skill, moved, notes, *_day(3, 0)]}))

    (prompt,) = model.asked
    shown = prompt[prompt.index("THE TASK, in") :].splitlines()
    fence = shown[7]
    ping = '{"call": "run%s.PING#1", "tool": "PING", "args": {}, "returned": {"ok": "bool"}, "begins": "{\\"ok\\": true}"}'
    assert re.fullmatch(r"<<[0-9a-f]+>>", fence)
    assert shown == [
        "THE TASK, in the user's words",
        "Add new orders to the sheet",
        "Tell me when there are any.",
        "",
        "THE EVENT gives a run: nothing: it starts on a clock or when the user asks",
        "",
        "THE RUNS",
        fence,
        "RUN1, begun Friday 2026-12-04 14:30",
        ping.replace('"args": {}', '"args": {"path": ["a", "b"]}') % 1,
        '{"call": "run1.read#1", "tool": "read", "args": {"path": "/workspace/notes.md"}, '
        '"returned": "str", "begins": "' + "x" * 600 + '\\u2026"}',
        '{"call": "run1.FETCH_ORDERS#1", "tool": "FETCH_ORDERS", "args": {"since": "2026-12-04"}, '
        '"returned": {"found": "empty list", "until": "str"}, '
        '"begins": "{\\"found\\": [], \\"until\\": \\"c3\\"}"}',
        "",
        "RUN2, begun Thursday 2026-12-03 14:30",
        ping % 2,
        "",
        "RUN3, begun Wednesday 2026-12-02 14:30",
        ping % 3,
        fence,
    ]


async def test_an_event_that_starts_the_task_is_what_a_step_may_read(model: Model) -> None:
    await task_trigger_repository.create(
        TaskTriggerDocument(
            id="on_mail",
            user_id=ME,
            task_id=TASK,
            kind=TriggerKind.EVENT,
            set_by=TriggerSetter.USER,
            trigger_name="gmail_new_message",
        )
    )

    def telling(value: str) -> dict[str, object]:
        return {"steps": [FETCH, ADD, {**TELL, "vary": [{"arg": "text", "value": value}]}]}

    model.says = [
        telling("$trigger.trigger_data"),
        telling("$trigger.subject"),
        telling("$trigger.trigger_data.colour"),
        telling("$trigger.trigger_data.preview.body"),
    ]
    with patch.object(learner, "PLAYBOOK_LEARN_ATTEMPTS", 4):
        written = await learn_from(await _three())

    assert written is not None
    assert (
        "gives a run: $trigger.trigger_data.attachment_list, $trigger.trigger_data."
        in (model.asked[0])
    )
    for asked, refused in zip(
        model.asked[1:],
        ("$trigger.trigger_data", "$trigger.subject", "$trigger.trigger_data.colour"),
        strict=True,
    ):
        assert (
            f"does not hold:\n- run1_SEND_NOTE_1: {refused} is not a field of what starts this task\n"
            in asked
        )


@pytest.mark.parametrize("field", ["$user.name", "$user.email"])
async def test_an_owner_without_a_name_or_an_address_has_none_to_send(
    model: Model, field: str
) -> None:
    told = {**TELL, "vary": [{"arg": "text", "value": field}]}
    model.says = [{"steps": [FETCH, ADD, told]}, {"is_worth_it": False, "steps": []}]
    nobody = AuthenticatedUser(user_id=ME)
    with patch.object(learner, "require_owner", AsyncMock(return_value=nobody)):
        await learn_from(await _three())

    assert f"run1: {field} is empty for this user" in model.asked[1]


async def test_everything_that_does_not_hold_is_named_at_once(
    model: Model, counted: list[PlaybookLearning | PlaybookRefusal]
) -> None:
    model.says = [{"steps": [{**FETCH, "vary": []}, ADD]}, {"is_worth_it": False, "steps": []}]

    assert await learn_from(await _three()) is None

    always = "since would always be '2026-12-04', but the run sent"
    assert (
        "Your last answer does not hold:\n"
        f"- orders: run2: {always} '2026-12-03': it changes per run, so put it in vary\n"
        f"- orders: run3: {always} '2026-12-02': it changes per run, so put it in vary\n"
        "- steps: SEND_NOTE changed something in 2 of 3 runs and no step does it\n"
        "Answer again, whole"
    ) in model.asked[1]
    assert counted == [
        PlaybookLearning.REFUSED,
        PlaybookRefusal.RUN_NOT_COVERED,
        PlaybookLearning.NOT_WORTH_IT,
    ]


async def test_a_task_without_a_body_is_shown_by_its_title(model: Model) -> None:
    await task_repository.update(TASK, user_id=ME, update=TaskUpdate(body=None))
    model.says = [{"is_worth_it": False, "steps": []}]

    await learn_from(await _three())

    assert "in the user's words\nAdd new orders to the sheet\n\nTHE EVENT" in model.asked[0]


async def test_a_word_of_the_task_that_one_run_sent_need_not_vary(model: Model) -> None:
    """The run's search found the word "orders" too, which alone would make it that day's."""
    for day in (1, 2, 3):
        found, *adds, note = _day(day, 1)
        if day == 2:
            found = _call("FETCH_ORDERS", found.args, found.result_digest.replace("c2", "2 orders"))
            adds = [_call("ADD_ROW", {**adds[0].args, "sheet": "orders"}, '{"ok": true}')]
        last = await _ran(day, changed={"trace": [found, *adds, note]})
    model.says = [{"steps": [FETCH, ADD, TELL]}, {"is_worth_it": False, "steps": []}]

    assert await learn_from(last) is not None


async def test_a_field_no_run_returned_is_refused_by_what_the_step_did_return(model: Model) -> None:
    told = {**TELL, "vary": [{"arg": "text", "value": "$steps.orders.total"}]}
    model.says = [{"steps": [FETCH, ADD, told]}, {"is_worth_it": False, "steps": []}]

    await learn_from(await _three())

    assert "- steps[2].args.text: " in model.asked[1]


async def test_an_answer_that_cannot_be_read_goes_back_with_what_was_wrong(model: Model) -> None:
    with pytest.raises(ValidationError) as wrong:
        LearnedPlaybook.model_validate({"is_worth_it": True, "steps": []})
    malformed = MalformedStructuredOutputError("no answer", llm_output='{"is_worth')
    malformed.__cause__ = wrong.value
    model.says = [malformed, {"steps": [FETCH, ADD, TELL]}]

    assert await learn_from(await _three()) is not None

    assert model.asked[1].endswith(
        "Your last answer could not be used "
        "(why: Field required; description: Field required). It was:\n"
        '{"is_worth\nAnswer again, whole.'
    )


async def test_it_is_all_done_as_the_tasks_owner(model: Model) -> None:
    """Whose task is read, whose tools are looked up, whose record the call is on, and as whom."""
    model.says = [{"steps": [FETCH, ADD, {**TELL, "vary": [WHO]}]}, {"steps": [FETCH, ADD, TELL]}]
    with (
        patch.object(task_repository, "get", wraps=task_repository.get) as read,
        patch.object(covering, "resolve_tool", wraps=covering.resolve_tool) as looked_up,
        patch.object(checked_call, "metered_config", wraps=checked_call.metered_config) as metered,
        patch.object(checked_call, "log") as log,
    ):
        assert await learn_from(await _three()) is not None

    read.assert_awaited_once_with(TASK, user_id=ME)
    assert {call.args[0] for call in looked_up.call_args_list} == {ME}
    assert {call.args for call in metered.call_args_list} == {(ME,)}
    assert model.labels == {"playbook_learn"}
    (rejected,) = log.warning.call_args_list
    assert (rejected.kwargs["area"], rejected.kwargs["call"]) == ("playbook", "learn")
    # The owner's name and address are what $user reads while a playbook is held to a run.
    assert (
        "text would be 'Mina Osei at mina@shop.example', but the run sent '2 new'"
        in (model.asked[1])
    )


@pytest.mark.parametrize("runs", [1, 2, 4, 5])
async def test_it_is_not_asked_after_any_other_number_of_runs(model: Model, runs: int) -> None:
    last = [await _ran(day) for day in range(1, runs + 1)][-1]
    assert await learn_from(last) is None
    assert model.asked == []


@pytest.mark.parametrize(
    "changed",
    [
        {"task_hash": "other words"},
        {"task_hash": None},
        {"status": "failed", "end_reason": RunEndReason.AGENT_ERROR},
        {"run_mode": RunMode.REPLAY},
        {"trace": []},
    ],
    ids=["other words", "no words", "failed", "replayed", "no calls"],
)
async def test_only_good_runs_of_the_agents_for_the_same_words_count(
    model: Model, changed: dict[str, object]
) -> None:
    await _ran(1)
    await _ran(2, changed=changed)
    assert await learn_from(await _ran(3)) is None
    assert model.asked == []


@pytest.mark.parametrize(
    ("steps", "problem"),
    [
        (
            [FETCH, TELL],
            "steps: ADD_ROW changed something in 2 of 3 runs and no step does it",
        ),
        (
            [FETCH, ADD, {**TELL, "when": None}],
            "run1_SEND_NOTE_1: run3: never called SEND_NOTE. Give the step a when",
        ),
        (
            [FETCH, ADD, {**TELL, "when": "$steps.orders.until"}],
            "run1_SEND_NOTE_1: run3: its when holds, but the run did not make SEND_NOTE",
        ),
        (
            [FETCH, ADD, {**TELL, "vary": [{"arg": "text", "value": "$steps.orders.found.1.id"}]}],
            "run1_SEND_NOTE_1: run2: ",
        ),
        (
            [
                FETCH,
                ADD,
                {**TELL, "vary": [{"arg": "text", "value": "$trigger.trigger_data.sender"}]},
            ],
            "$trigger.trigger_data.sender is not a field of what starts this task",
        ),
        ([{**FETCH, "call": "run1.FETCH_ORDERS#9"}], "is not in this run's record"),
        (
            [
                {
                    **FETCH,
                    "vary": [{"arg": "since", "value": {"time": "$today - 1d", "format": None}}],
                },
                ADD,
                TELL,
            ],
            "orders: run1: since would be '2026-12-03', but the run sent '2026-12-04'",
        ),
        (
            [{**FETCH, "vary": []}, ADD, TELL],
            "orders: run2: since would always be '2026-12-04', but the run sent '2026-12-03'",
        ),
        (
            [FETCH, {**ADD, "vary": [{"arg": "order", "value": "$item.name"}]}, TELL],
            "run1_ADD_ROW_1: run1: order would be 'New order o30', but the run sent 'o30'",
        ),
        (
            [
                FETCH,
                _step(
                    "run1.ADD_ROW#1", vary=[{"arg": "order", "value": "$steps.orders.found.0.id"}]
                ),
                TELL,
            ],
            "run1_ADD_ROW_1: run3: never called ADD_ROW",
        ),
        ([FETCH, {**ADD, "max_items": 900}], "steps[1]: "),
        (
            [
                FETCH,
                ADD,
                TELL,
                {"id": "which", "pick": "Which?", "options": "of $steps.orders.found"},
            ],
            "steps[3]: ",
        ),
    ],
    ids=[
        "left out",
        "not every run",
        "when is wrong",
        "not there one day",
        "no such event",
        "made up",
        "a day early",
        "one run's day",
        "another field",
        "only the first",
        "too many",
        "a woven list",
    ],
)
async def test_an_answer_that_does_not_hold_for_the_runs_goes_back_by_name(
    model: Model,
    counted: list[PlaybookLearning | PlaybookRefusal],
    steps: list[dict[str, object]],
    problem: str,
) -> None:
    model.says = [{"steps": steps}, {"steps": [FETCH, ADD, TELL]}]

    written = await learn_from(await _three())

    assert written is not None and len(written.steps) == 3
    first, second = model.asked
    assert problem not in first
    assert problem in second
    assert second.startswith(first)
    assert [came for came in counted if isinstance(came, PlaybookLearning)] == [
        PlaybookLearning.REFUSED,
        PlaybookLearning.WRITTEN,
    ]


async def test_three_quiet_mornings_do_not_show_what_is_done_with_a_find(model: Model) -> None:
    quiet = [_call("FETCH_ORDERS", {"since": "2026-12-04"}, '{"found": [], "count": 0}')]
    model.says = [{"steps": [FETCH]}, {"is_worth_it": False, "steps": []}]
    last = [await _ran(day, changed={"trace": quiet}) for day in (1, 2, 3)][-1]
    assert await learn_from(last) is None
    assert "FETCH_ORDERS found nothing in any of these runs" in model.asked[1]


async def test_after_three_answers_that_do_not_hold_the_task_stays_with_the_agent(
    model: Model, counted: list[PlaybookLearning | PlaybookRefusal]
) -> None:
    model.says = [{"steps": [FETCH, TELL]}] * 3
    assert await learn_from(await _three()) is None
    assert await _stored() is None
    refused = [PlaybookLearning.REFUSED, PlaybookRefusal.DROPS_ACTION]
    assert counted == [*refused * 3, PlaybookLearning.GAVE_UP]


async def test_runs_that_differ_each_time_are_left_alone_until_there_are_twice_as_many(
    model: Model, counted: list[PlaybookLearning | PlaybookRefusal]
) -> None:
    model.says = [{"is_worth_it": False, "steps": []}, {"steps": [FETCH, ADD, TELL]}]
    assert await learn_from(await _three()) is None
    assert await _stored() is None
    for day in (4, 5):
        assert await learn_from(await _ran(day)) is None
    assert len(model.asked) == 1
    written = await learn_from(await _ran(6))
    assert written is not None and written.authored_run_id == "run_6"
    assert counted == [PlaybookLearning.NOT_WORTH_IT, PlaybookLearning.WRITTEN]


async def test_a_broken_one_is_written_anew_from_the_newest_runs(model: Model) -> None:
    model.says = [{"steps": [FETCH, ADD, TELL]}] * 2
    await learn_from(await _three())
    assert await learn_from(await _ran(4)) is None  # it works, so nothing is written

    broke = PlaybookRunOutcome(PlaybookRunStatus.FAILED, reason="ADD_ROW wants a tab now")
    await playbook_repository.record_run_outcome(TASK, ME, broke)
    again = await learn_from(await _ran(5, changed={"run_mode": RunMode.REPLAY_FALLBACK}))

    assert again is not None
    assert (again.revision, again.authored_run_id, again.breaks) == (2, "run_5", 1)
    assert again.last_run_status is PlaybookRunStatus.NOT_RUN
    assert "stopped being right: ADD_ROW wants a tab now" in model.asked[1]
    assert "$steps.orders.found" in model.asked[1]


async def test_a_broken_one_without_a_reason_says_so(model: Model) -> None:
    model.says = [{"steps": [FETCH, ADD, TELL]}] * 2
    await learn_from(await _three())
    await playbook_repository.record_run_outcome(
        TASK, ME, PlaybookRunOutcome(PlaybookRunStatus.FAILED)
    )

    await learn_from(await _ran(5, changed={"run_mode": RunMode.REPLAY_FALLBACK}))

    assert "stopped being right: no reason was recorded\n" in model.asked[1]


async def test_a_run_after_the_ones_that_count_does_not_ask_again(model: Model) -> None:
    model.says = [{"is_worth_it": False, "steps": []}]
    await learn_from(await _three())

    assert await learn_from(await _ran(4, changed={"run_mode": RunMode.REPLAY})) is None

    assert len(model.asked) == 1


async def test_it_is_written_from_the_newest_three_however_many_there_are(model: Model) -> None:
    model.says = [{"steps": [FETCH, ADD, TELL]}]
    last = [await _ran(day) for day in range(1, 7)][-1]

    assert await learn_from(last) is not None

    assert "RUN3, begun" in model.asked[0] and "RUN4, begun" not in model.asked[0]


async def test_a_run_that_typed_a_password_is_never_written_down(model: Model) -> None:
    await _ran(1)
    await _ran(2)
    login = {"login": {"value": "hunter2", "site": "shop.example"}}
    opened = _call("browser_open", {"url": "https://shop.example", "secrets": login}, "{}")
    assert await learn_from(await _ran(3, changed={"trace": [opened, *_day(3, 2)]})) is None
    assert model.asked == []


async def test_a_task_that_is_gone_has_nothing_written(model: Model) -> None:
    last = await _three()
    await task_repository.delete(TASK, user_id=ME)
    assert await learn_from(last) is None
    assert model.asked == []
