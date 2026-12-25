"""E2E: a task's run is offered Gmail's send tool, and it sends unasked only on the user's own words.

GAIA words tasks after what it reads, and that wording used to stand for the user's
when auto mode asks whether they authorized a call.

Real: the engine's run of a task, both graphs on the Postgres checkpointer, the execute proxy, the
approval gate, its judge's code and the ledger. Substituted: both graphs' model (scripted to send),
Gmail's send tool (recording), and JEV, which here says the user asked for whatever it is shown:
so what holds a send back is whether anything of theirs is shown to it.

Not exercised: a real LLM, Composio, Gmail.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.constants.tasks import TaskAssignee
from app.constants.waits import WaitCondition
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.users import user_repository
from app.db.repositories.waits import wait_repository
from app.models.chat_models import ConversationSource
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.task_models import TaskAnswer, TaskExtras
from app.models.typed_answer import TypedAnswer
from app.models.user_models import AuthenticatedUser
from app.schemas.tasks import TaskCreateRequest, TaskUpdateRequest
from app.services.hil import ledger_decide
from app.services.hil.their_words import ByGaia
from app.services.question_service import resume_with_answer
from app.services.tasks import writing
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.gated_apps import (
    Calls,
    a_chat,
    a_daily_task,
    judged,
    made_in,
    offered,
    run_calling,
)
from tests.e2e._harness.graph_run import ToolCall, call
from tests.e2e._harness.scripts import FLOWCHART, WAITING, prompt_reading, redeem
from tests.e2e._harness.step_stack import OpenStack
from tests.e2e._harness.task_runs import run_task, run_what_is_due

SEND = "GMAIL_SEND_EMAIL"
OFFICE = "office@harbour.example"
TITLE = f"Email {OFFICE} to ask for the spare key"
EMAIL = {"recipient_email": OFFICE, "subject": "Spare key", "body": "Could I have the key?"}

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.usefixtures("pg_engine", "paying", "worker_pool"),
]

#: Runs the task with an agent that writes to the office at once, and returns whether that went out.
Sends = Callable[[str], Awaitable[bool]]


@pytest.fixture(autouse=True)
async def sent(real_tool_registry: Any) -> AsyncIterator[Calls]:
    """Offer Gmail's send tool, under a judge that says the user asked for whatever it is shown."""
    # Even that judge knows that a mail does not stay with the user.
    with judged("authorized", contained=0.0):
        async with offered(SEND) as calls:
            yield calls


@pytest.fixture
def sends(open_stack: OpenStack, owner: AuthenticatedUser, sent: Calls) -> Sends:
    async def _sends(task_id: str) -> bool:
        before = len(sent)
        await run_calling(task_id, SEND, EMAIL, open_stack=open_stack, owner=owner)
        pending = await approval_ledger_repository.list_pending_for_user(owner.user_id)
        is_sent = len(sent) > before
        assert is_sent is not any(
            (ask.tool_name, ask.owner_id) == (SEND, task_id) for ask in pending
        )
        return is_sent

    return _sends


@pytest.mark.parametrize(
    ("typed", "source", "is_sent"),
    [
        (None, ConversationSource.BACKGROUND, False),
        # What it is titled, GAIA wrote: all they ever typed was this.
        (None, ConversationSource.WEB, False),
        (f"write to {OFFICE} about the spare key tomorrow", ConversationSource.WEB, True),
    ],
    ids=["made on its own", "nothing typed", "typed"],
)
async def test_a_task_gaia_words_sends_only_on_what_the_user_typed(
    typed: str | None,
    source: ConversationSource,
    is_sent: bool,
    owner: AuthenticatedUser,
    sends: Sends,
) -> None:
    chat = await a_chat(owner, typed, source)
    assert await sends(await a_daily_task(owner, TITLE, made_in(chat))) is is_sent


async def test_work_left_over_from_a_mail_asks_before_it_sends(
    open_stack: OpenStack, owner: AuthenticatedUser, sent: Calls
) -> None:
    """A mail named the task, and code wrote what is left of it: neither is the user's word."""
    task = await writing.create_task(
        owner.user_id,
        TaskCreateRequest(title=TITLE, assignee=TaskAssignee.GAIA),
        "UTC",
        extras=TaskExtras(external_ref=ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t1")),
    )
    left = TaskAnswer(note=TITLE, is_left_over=True)
    await task_event_repository.answer(
        owner.user_id, task.id, "left_over:m1", left, datetime.now(UTC)
    )
    writes = call(
        "execute",
        {"task_description": "email the office", "tool_name": SEND, "data": EMAIL},
        call_id="tc_send",
    )
    async with open_stack(executor=[writes, "Wrote to the office."], comms=["It waits."]):
        await run_what_is_due(task.id)
    assert sent == []
    (asked,) = await approval_ledger_repository.list_pending_for_user(owner.user_id)
    assert (asked.tool_name, asked.owner_id) == (SEND, task.id)


async def test_a_title_the_user_wrote_goes_on_sending_when_gaia_renames_it_and_ends_with_the_work(
    owner: AuthenticatedUser, sends: Sends
) -> None:
    """Regression: a rename dropped what they had asked for; work reopened for new mail kept it."""
    task_id = await a_daily_task(owner, "Ask the office for the key")
    assert await sends(task_id)

    gaias = ByGaia(await a_chat(owner, None, ConversationSource.BACKGROUND))

    async def _gaia_sets(**changed: object) -> None:
        edit = TaskUpdateRequest.model_validate(changed)
        await writing.update_task(owner.user_id, task_id, edit, "UTC", by_gaia=gaias)

    await _gaia_sets(title=TITLE)
    assert await sends(task_id)
    await _gaia_sets(is_done=True)
    await _gaia_sets(is_done=False)
    assert not await sends(task_id)


async def test_a_task_gaia_made_sends_once_the_user_rewords_it_themselves(
    owner: AuthenticatedUser, sends: Sends
) -> None:
    chat = await a_chat(owner, None, ConversationSource.BACKGROUND)
    task_id = await a_daily_task(owner, "Keys", made_in(chat))
    await writing.update_task(owner.user_id, task_id, TaskUpdateRequest(title=TITLE), "UTC")
    assert await sends(task_id)


def _ended(report: str) -> ToolCall:
    """End a run the way a task's run does: with the record its notes are kept from."""
    record = {"log": report, "now_true": report}
    return call(
        "finish_task",
        {"result": report, "outcome": "schedule", "record": record},
        call_id="tc_end",
    )


async def test_an_answer_they_type_lasts_through_an_approval_and_ends_with_its_run(
    open_stack: OpenStack, owner: AuthenticatedUser, sent: Calls
) -> None:
    """It is theirs for the whole run that asked, over an approval and all, and for no other run."""
    await user_repository.set_hil_preference_fields(
        owner.user_id, tool_overrides={"create_flowchart": True}
    )
    chat = await a_chat(owner, None, ConversationSource.BACKGROUND)
    task_id = await a_daily_task(owner, "The spare key", made_in(chat))
    writes = call(
        "execute",
        {"task_description": "email the office", "tool_name": SEND, "data": EMAIL},
        call_id="tc_send",
    )
    executor = prompt_reading(
        [
            call(
                "ask_user",
                {"question": "Whom do I ask for the key?", "about": "The key"},
                call_id="tc_ask",
            ),
            # Told the answer, it first draws, which asks.
            call("retrieve_tools", {"exact_tool_names": ["create_flowchart"]}, call_id="tc_find"),
            call("create_flowchart", FLOWCHART, call_id="tc_flow"),
            _ended(WAITING),
            # Told yes, it draws, and then writes to whom they named.
            redeem(),
            writes,
            _ended("Wrote to the office."),
            # The next day's run, which nobody answered anything.
            writes,
            _ended("It waits for a yes."),
            # Asked for a playbook, as a task's second run is.
            _ended("It waits for a yes."),
        ]
    )
    async with open_stack(executor=executor, comms=["Done."] * 6):
        await run_task(owner, task_id)
        (question,) = await wait_repository.find_open(
            owner.user_id, WaitCondition.QUESTION_ANSWERED
        )
        assert await resume_with_answer(
            question, f"Email {OFFICE}", "reply", typed=f"Email {OFFICE}"
        )
        await run_what_is_due(task_id)
        assert sent == []
        (asked,) = await approval_ledger_repository.list_pending_for_user(owner.user_id)
        assert asked.answered == TypedAnswer(
            question="Whom do I ask for the key?", words=f"Email {OFFICE}"
        )
        await ledger_decide.decide_ledger(
            asked.approval_id, user_id=owner.user_id, kind="approve", via="chat"
        )
        await drain_background_runs()
        await run_what_is_due(task_id)
        assert sent == [(SEND, EMAIL)]
        settled = await approval_ledger_repository.get_by_approval_id(asked.approval_id)
        assert settled is not None and settled.answered is None

        await run_what_is_due(task_id, datetime.now(UTC) + timedelta(days=1))
    assert sent == [(SEND, EMAIL)]
    waits = await approval_ledger_repository.list_pending_for_user(owner.user_id)
    assert [ask.tool_name for ask in waits] == [SEND]


async def test_a_task_the_user_hands_to_gaia_is_theirs_to_word(
    owner: AuthenticatedUser, sends: Sends
) -> None:
    """They chose to give it away with its title in front of them, whoever had written that."""
    chat = await a_chat(owner, None, ConversationSource.BACKGROUND)
    task_id = await a_daily_task(owner, TITLE, made_in(chat))
    for assignee in (TaskAssignee.USER, TaskAssignee.GAIA):
        await writing.update_task(
            owner.user_id, task_id, TaskUpdateRequest(assignee=assignee), "UTC"
        )
    assert await sends(task_id)
