"""The one way GAIA asks the user something: a question (ask_user), kept as a wait of the run's owner.

A question is open in the conversation it was asked in until it is answered or its owner starts
a new run; a chat's also ends once QUESTION_TTL passes. An answer given anywhere but the asking chat (a
reply in the bot chat it was sent to, the event it waited on) resumes its owner's run here,
on the thread that asked.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, Literal

from app.agents.prompts.wait_prompts import (
    ASK_AGAIN_BRIEF,
    ASKED_BACK_BRIEF,
    SHOWN_MESSAGE,
    SHOWN_WITH_THE_QUESTION,
    UNANSWERED_BRIEF,
    question_answered_brief,
)
from app.config.oauth_config import get_integration_by_id
from app.constants.waits import (
    PICK_AHEAD_LEAST,
    PICK_AHEAD_MOST,
    PICK_AHEAD_SHARE,
    WaitCondition,
    WaiterKind,
)
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.waits import wait_repository
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.agent_config import AgentConfigurableView
from app.models.ask_file_models import MadeFile
from app.models.task_ask_models import (
    AskMail,
    AskOption,
    AskStep,
    KeptAsk,
    KeptAskUpdate,
    LinkAnswer,
    StepBy,
)
from app.models.task_models import TaskAnswer, TaskDocument
from app.models.typed_answer import TypedAnswer
from app.models.user_models import AuthenticatedUser
from app.models.wait_models import WaitDocument, WaitKey, WaitUpdate
from app.services.analytics_service import capture
from app.services.hil.utils import untrusted_fence
from app.services.tasks.answered import keep_last_answer
from app.services.wait_service import waiter_of
from app.utils.general_utils import clip_text
from app.utils.timezone import age_since
from shared.py.analytics import UserId
from shared.py.analytics.catalog.agents import QuestionAnswered, QuestionAsked

QUESTION = WaitCondition.QUESTION_ANSWERED
#: An answer up to this long is read in its step's own line.
_ANSWER_LINE_MAX_CHARS: Final = 60
#: The first line of a reply of GAIA's, as the line of its step.
_LINE_MAX_CHARS: Final = 110
#: The newest things said about a task's questions that its next ones show; one asked every day has hundreds.
_SAID_KEPT: Final = 6
#: What closed an open question: the user's reply, the event it waited on, or a new run of its owner.
ClosedBy = Literal["reply", "event", "new_run", "task_over"]


async def ask_question(
    run: AgentConfigurableView,
    user_id: str,
    question: str,
    *,
    about: str,
    choices: Sequence[str] = (),
    connects_integration: str | None = None,
) -> WaitDocument | None:
    """Keep the run's owner waiting on its question, with what it is about and the answers it offers; None for a run speaking for nobody."""
    waiter = waiter_of(run)
    if waiter is None or not run.conversation_id:
        return None
    kind, waiter_id = waiter
    return await _keep(
        WaitKey(
            user_id=user_id,
            condition=QUESTION,
            subject_id=run.conversation_id,
            waiter=kind,
            waiter_id=waiter_id,
        ),
        WaitUpdate(
            subject_name=question,
            stream_id=run.stream_id,
            about=about,
            choices=list(choices),
            connects_integration=connects_integration,
        ),
    )


@unit_of_work
async def give_until(asked: WaitDocument, answer_by: datetime) -> None:
    """Record when an answer to a task's question is no use any more; GAIA picks for a silent user once before that.

    asked is as it was kept, so a question asked again still says whether that pick was made.
    """
    if asked.waiter is not WaiterKind.TASK:
        return
    was_picked = asked.answer_by is not None and asked.pick_at is None
    now = datetime.now(UTC)
    ahead = max((answer_by - now) / PICK_AHEAD_SHARE, PICK_AHEAD_LEAST)
    pick_at = answer_by - min(ahead, PICK_AHEAD_MOST)
    await wait_repository.give_until(
        asked, answer_by, None if was_picked or pick_at <= now else pick_at
    )


@dataclass(frozen=True, slots=True)
class InShort:
    """A question as a task's page lists it."""

    question: str
    #: What came up; None when the question says it all.
    happened: str | None = None
    #: What GAIA has so far, as markdown.
    found: str | None = None
    heard: AskMail | None = None
    options: Sequence[AskOption] = ()
    #: How long the thing takes, when the answer is a time for it.
    takes_minutes: int | None = None


async def list_in_short(asked: WaitDocument, shown: InShort) -> None:
    """Have a task's page show an open question with what came up and what GAIA has; a chat has no such page."""
    if asked.waiter is not WaiterKind.TASK:
        return
    await task_ask_repository.keep(
        KeptAsk(
            user_id=asked.user_id,
            task_id=asked.waiter_id,
            happened=shown.happened,
            question=shown.question,
            found=shown.found,
            mail=shown.heard,
            options=list(shown.options),
            takes_minutes=shown.takes_minutes,
        )
    )


@unit_of_work
async def show_with_question(task: TaskDocument, files: list[MadeFile]) -> None:
    """Have a task's page show what its run made beside the question the run stopped at, when it asks one."""
    question = await open_question_of(task.user_id, WaiterKind.TASK, task.id) if files else None
    if question is None:
        return
    await _kept_with(question)
    await task_ask_repository.update(
        task.id, user_id=task.user_id, update=KeptAskUpdate(files=files)
    )


async def keep_reply(asked: WaitDocument, reply: str) -> None:
    """Have a task's page show GAIA's reply to what the user asked back, once its question is listed."""
    line = clip_text(reply.split("\n", 1)[0], _LINE_MAX_CHARS)
    said = AskStep(by=StepBy.GAIA, did=line, text=reply, at=datetime.now(UTC), is_talk=True)
    await _remember(asked, said)


async def _remember(asked: WaitDocument, step: AskStep) -> None:
    """Keep what was said about a task's question for the story its page shows, when it has one kept."""
    kept = await task_ask_repository.get(asked.waiter_id, user_id=asked.user_id)
    if kept is not None:
        await task_ask_repository.update(
            asked.waiter_id,
            user_id=asked.user_id,
            update=KeptAskUpdate(answered=[*kept.answered, step][-_SAID_KEPT:]),
        )


async def ask_for_task(
    task: TaskDocument,
    conversation_id: str,
    question: str,
    *,
    about: str,
    choices: Sequence[str] = (),
) -> WaitDocument:
    """Keep a task waiting on a question its own code asks; no agent's thread goes on with the answer."""
    return await _keep(
        WaitKey(
            user_id=task.user_id,
            condition=QUESTION,
            subject_id=conversation_id,
            waiter=WaiterKind.TASK,
            waiter_id=task.id,
        ),
        WaitUpdate(subject_name=question, stream_id=None, about=about, choices=list(choices)),
    )


async def _keep(key: WaitKey, asked: WaitUpdate) -> WaitDocument:
    kept = await wait_repository.keep(key, asked)
    capture(UserId(key.user_id), QuestionAsked(waiter=key.waiter.value))
    return kept


async def questions_asked_in(user_id: str, conversation_id: str) -> list[WaitDocument]:
    """Return the questions asked in the conversation that a message in it can still answer, oldest first."""
    asked = await wait_repository.find_met(user_id, QUESTION, conversation_id)
    return sorted(_still_talked_about(asked), key=lambda wait: wait.created_at)


async def open_question_of(user_id: str, waiter: WaiterKind, waiter_id: str) -> WaitDocument | None:
    """Return the question the waiter's last run left open, without closing it."""
    asked = await wait_repository.find_waiting(user_id, QUESTION, waiter, waiter_id)
    return asked[0] if asked else None


async def questions_sent_to(user_id: str, reply_to: str) -> list[WaitDocument]:
    """Return the questions sent to this bot chat that a message in it can still answer, oldest first."""
    return _still_talked_about(
        await wait_repository.find_open(user_id, QUESTION, reply_to=reply_to)
    )


def _still_talked_about(asked: Sequence[WaitDocument]) -> list[WaitDocument]:
    """Leave out what was asked days ago: a plain "yes" is to something newer, and its task still shows it."""
    now = datetime.now(UTC)
    return [wait for wait in asked if wait.holds(now)]


async def take_question_of(
    user_id: str, waiter: WaiterKind, waiter_id: str, via: ClosedBy
) -> WaitDocument | None:
    """Close the question the waiter's last run left open and return it; None when none is open."""
    asked = await wait_repository.find_waiting(user_id, QUESTION, waiter, waiter_id)
    closed = [wait for wait in asked if await close_question(wait, via)]
    return closed[0] if closed else None


@unit_of_work
async def close_question(question: WaitDocument, via: ClosedBy) -> bool:
    """Close this question once; False when its answer, or its expiry, came first."""
    uow = current_unit()
    closed = await wait_repository.take(question)
    if closed is None:
        return False
    waited = datetime.now(UTC) - closed.created_at
    answered = QuestionAnswered(
        via=via, waiter=closed.waiter.value, waited_minutes=int(waited.total_seconds()) // 60
    )

    async def _capture() -> None:
        capture(UserId(question.user_id), answered)

    uow.after_commit(_capture)
    return True


async def resume_with_answer(
    question: WaitDocument, answer: str, via: ClosedBy, *, typed: str | None = None
) -> bool:
    """Close the question and continue its owner's run with the answer; False when it was already closed.

    A task runs again on the thread that asked; a chat's executor hears it in the chat that asked,
    whichever chat the user answered in. typed is the user's own message, which may let the run act
    unasked; answer may be the offered choice it was matched to, in GAIA's words.
    """
    if question.waiter is WaiterKind.TASK:
        return await _answer_task(question, answer, via, typed)
    if not await close_question(question, via):
        return False
    from app.agents.core.background.executor_runner import (  # noqa: PLC0415 -- the executor runner reaches this module through the task tools, so a top-level import is circular
        deliver_to_executor,
    )

    await deliver_to_executor(
        question.waiter_id,
        AuthenticatedUser(user_id=question.user_id),
        question_answered_brief(question.subject_name, answer),
    )
    return True


def _as_they_read_it(question: str, shown: KeptAsk | None) -> str:
    """Return a question with GAIA's lines that stood beside it, which say what a bare "Yes" allows.

    Never the message it is about: that is somebody else's text, and permission is read from this.
    """
    if shown is None:
        return question
    beside = [shown.happened, shown.because]
    if shown.mail is not None:
        app = get_integration_by_id(shown.mail.app)
        where = app.name if app is not None else shown.mail.app
        beside.append(
            f"{shown.mail.from_name} asked this in {where} and waits for the answer there"
        )
    lines = [line.rstrip(".") + "." for line in beside if line and line not in question]
    return " ".join([*lines, question])


def _answered(question: str, answer: str, at: datetime) -> AskStep:
    """Return an answer as a step of its task's story: in the line when it is short, else behind it."""
    is_short = _fits_a_line(answer)
    return AskStep(
        by=StepBy.YOU,
        did=f"answered “{answer}”" if is_short else "answered",
        text=question if is_short else f"{question}\n\n{answer}",
        at=at,
    )


def _asked_back(words: str, at: datetime) -> AskStep:
    is_short = _fits_a_line(words)
    return AskStep(
        by=StepBy.YOU,
        did=f"asked “{words}”" if is_short else "asked something back",
        text=None if is_short else words,
        at=at,
        is_talk=True,
    )


def _fits_a_line(words: str) -> bool:
    return len(words) <= _ANSWER_LINE_MAX_CHARS and "\n" not in words


def _shown_with(kept: KeptAsk) -> str:
    """Return what a task's page showed with its question, whole."""
    parts = [SHOWN_WITH_THE_QUESTION, kept.happened, kept.because]
    if (mail := kept.mail) is not None:
        parts.append(
            SHOWN_MESSAGE.format(
                name=mail.from_name, app=mail.app, body=mail.body, fence=untrusted_fence()
            )
        )
    parts.append(kept.found)
    parts.extend(
        f"{option.name}: {', '.join(f'{fact.label} {fact.value}' for fact in option.facts)}"
        for option in kept.options
    )
    return "\n\n".join(part for part in parts if part)


@unit_of_work
async def _answer_task(
    question: WaitDocument, answer: str, via: ClosedBy, typed: str | None
) -> bool:
    """Close a task's question and keep its answer for the run that goes on, both or neither."""
    # A question no agent asked has no thread to go on with, so its background goes along.
    has_thread = question.stream_id is not None
    kept = await task_ask_repository.get(question.waiter_id, user_id=question.user_id)
    if not await close_question(question, via):
        return False
    now = datetime.now(UTC)
    await _remember(question, _answered(question.subject_name, typed or answer, now))
    if via == "reply" and question.answer_at is None:
        # One held for a moment was kept as it was given.
        await keep_last_answer(
            question.user_id, question.waiter_id, LinkAnswer.SAY, [question.id], answer
        )
    about = kept if kept is not None and kept.question in question.subject_name else None
    return await task_event_repository.answer(
        question.user_id,
        question.waiter_id,
        f"question:{question.id}:{question.created_at.isoformat()}",
        TaskAnswer(
            note=question_answered_brief(question.subject_name, answer),
            conversation_id=question.subject_id if has_thread else None,
            shown=_shown_with(about) if about is not None and not has_thread else None,
            answered=(
                TypedAnswer(question=_as_they_read_it(question.subject_name, about), words=typed)
                if typed is not None
                else None
            ),
        ),
        now,
    )


@unit_of_work
async def reply_first(question: WaitDocument, words: str) -> bool:
    """Have GAIA reply to what the user asked back on a task's question, which stays open; False when it can't be any more."""
    if not await wait_repository.ask_back(question, words):
        return False
    now = datetime.now(UTC)
    kept = await _kept_with(question)
    await _remember(question, _asked_back(words, now))
    return await _go_on(
        question,
        f"asked_back:{question.id}:{now.isoformat()}",
        ASKED_BACK_BRIEF.format(question=question.subject_name, words=words),
        kept,
        typed=words,
    )


@unit_of_work
async def ask_again(question: WaitDocument) -> bool:
    """Close a task's question the user missed and have GAIA ask it anew with what holds now; False when it was closed."""
    kept = await _kept_with(question)
    if not await close_question(question, "new_run"):
        return False
    brief = ASK_AGAIN_BRIEF.format(
        question=question.subject_name, age=age_since(question.created_at)
    )
    return await _go_on(question, f"ask_again:{_ask_key(question)}", brief, kept)


@unit_of_work
async def pick_for_them(question: WaitDocument, answer_by: str, now: datetime) -> bool:
    """Have GAIA pick for a user who stayed silent and ask for one yes to it; False when they answered meanwhile."""
    if not await wait_repository.take_pick(question, now):
        return False
    brief = UNANSWERED_BRIEF.format(
        question=question.subject_name, age=age_since(question.created_at, now), answer_by=answer_by
    )
    return await _go_on(question, f"pick:{_ask_key(question)}", brief, await _kept_with(question))


def _ask_key(question: WaitDocument) -> str:
    return f"{question.id}:{question.created_at.isoformat()}"


async def _kept_with(question: WaitDocument) -> KeptAsk:
    """Return what a task's page shows with a question, kept now when its words were all there was."""
    kept = await task_ask_repository.get(question.waiter_id, user_id=question.user_id)
    if kept is not None and kept.question in question.subject_name:
        return kept
    bare = KeptAsk(
        user_id=question.user_id, task_id=question.waiter_id, question=question.subject_name
    )
    await task_ask_repository.keep(bare)
    return bare


async def _go_on(
    question: WaitDocument, key: str, brief: str, kept: KeptAsk, *, typed: str | None = None
) -> bool:
    """Start the task's next run on its question: on the thread that asked, or knowing what the user saw when no agent did."""
    has_thread = question.stream_id is not None
    return await task_event_repository.answer(
        question.user_id,
        question.waiter_id,
        key,
        TaskAnswer(
            note=brief,
            conversation_id=question.subject_id if has_thread else None,
            shown=None if has_thread else _shown_with(kept),
            # A fixed job would read it as an answer; only the agent can look things up and ask again.
            is_left_over=not has_thread,
            answered=(
                TypedAnswer(question=_as_they_read_it(question.subject_name, kept), words=typed)
                if typed is not None
                else None
            ),
        ),
        datetime.now(UTC),
    )


@unit_of_work
async def settle_asked_back(task_id: str, user_id: str, *, is_done: bool) -> None:
    """Close a question whose run went on without asking it again, or have it wait again when no run could reply.

    One with a run still to come is left alone.
    """
    question = await open_question_of(user_id, WaiterKind.TASK, task_id)
    if question is None or question.asked_back is None:
        return
    if await task_event_repository.is_anything_waiting(task_id):
        return
    if is_done:
        await close_question(question, "reply")
        return
    await wait_repository.give_up_asked_back(question)
    await _remember(
        question,
        AskStep(by=StepBy.GAIA, did="couldn't find that out", at=datetime.now(UTC), is_talk=True),
    )
