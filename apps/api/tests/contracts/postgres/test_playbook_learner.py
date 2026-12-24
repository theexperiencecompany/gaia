"""Writing a task's playbook from its runs, on real Postgres: when, from what, and what is refused.

Real: the runs, the task and the playbook as stored, the builder and every check. Substituted: the
model (it answers as told) and the tools' registry.

Not exercised: whether a real model writes a good one. That is the bench's to say.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from langchain_core.tools import BaseTool, StructuredTool
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.tasks import RunCause, TaskAssignee
from app.db.repositories.playbooks import playbook_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.tasks import task_repository
from app.models.playbook_models import PlaybookDocument, PlaybookRunOutcome, PlaybookRunStatus
from app.models.task_models import TaskDocument, TaskRunDocument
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

    says: list[dict[str, object]] = field(default_factory=list)
    asked: list[str] = field(default_factory=list)

    async def answer(self, schema: type[LearnedPlaybook], prompt: str, **_: object) -> object:
        self.asked.append(prompt)
        return schema.model_validate(
            {"is_worth_it": True, "why": "same every day", "description": "New orders"}
            | self.says.pop(0)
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
def counted() -> Iterator[list[PlaybookLearning]]:
    came_of_it: list[PlaybookLearning] = []
    with patch.object(learner, "record_learning", lambda outcome, *_: came_of_it.append(outcome)):
        yield came_of_it


@pytest.fixture(autouse=True)
async def task(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    await make_user(ME)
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
    model: Model, counted: list[PlaybookLearning]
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
    counted: list[PlaybookLearning],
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
    assert counted == [PlaybookLearning.REFUSED, PlaybookLearning.WRITTEN]


async def test_three_quiet_mornings_do_not_show_what_is_done_with_a_find(model: Model) -> None:
    quiet = [_call("FETCH_ORDERS", {"since": "2026-12-04"}, '{"found": [], "count": 0}')]
    model.says = [{"steps": [FETCH]}, {"is_worth_it": False, "steps": []}]
    last = [await _ran(day, changed={"trace": quiet}) for day in (1, 2, 3)][-1]
    assert await learn_from(last) is None
    assert "FETCH_ORDERS found nothing in any of these runs" in model.asked[1]


async def test_after_three_answers_that_do_not_hold_the_task_stays_with_the_agent(
    model: Model, counted: list[PlaybookLearning]
) -> None:
    model.says = [{"steps": [FETCH, TELL]}] * 3
    assert await learn_from(await _three()) is None
    assert await _stored() is None
    assert counted == [*[PlaybookLearning.REFUSED] * 3, PlaybookLearning.GAVE_UP]


async def test_runs_that_differ_each_time_are_left_alone_until_there_are_twice_as_many(
    model: Model, counted: list[PlaybookLearning]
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
