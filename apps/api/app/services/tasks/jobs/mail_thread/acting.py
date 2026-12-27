"""Carrying out what was decided about a followed thread, and planning its next look."""

from dataclasses import dataclass
from datetime import datetime

from app.agents.prompts.mail_thread_prompts import MAIL_THREAD_LEFT_OVER
from app.constants.mail_threads import BRIEF_IS_NEAR, MEETING_MINUTES
from app.constants.task_work import TaskCompleter, WaitingOn
from app.constants.tasks import TaskDelivery
from app.constants.waits import WaiterKind
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.put_off_asks import put_off_ask_repository
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.mail_thread_models import MailDecision, MailThread, ThreadState
from app.models.outbox_models import Owed
from app.models.task_ask_models import AskDraft, KeptAsk
from app.models.task_models import TaskAnswer, TaskDocument, TaskUpdate
from app.models.task_record_models import TaskRecord
from app.services.hil.utils import untrusted_fence
from app.services.question_service import close_question, open_question_of
from app.services.tasks.engine.closing import close
from app.services.tasks.engine.next_look import gaias_check, look_at, stop_looking
from app.services.tasks.jobs.mail_thread.asking import ask
from app.services.tasks.jobs.mail_thread.drafts import (
    DraftResult,
    change_draft,
    draft_as_read,
)
from app.services.tasks.jobs.mail_thread.facts import (
    GOING_OUT,
    MailFacts,
    thread_of,
    written_out,
)
from app.services.tasks.jobs.mail_thread.new_mail import follow_new_mail, listen_for_new_mail
from app.services.tasks.jobs.mail_thread.sending import send_if_trusted
from app.services.tasks.jobs.mail_thread.standing import DraftStanding
from app.services.tasks.jobs.mail_thread.states import FLAGS
from app.services.tasks.jobs.mail_thread.timing import closes_at, nudge_at
from app.services.tasks.jobs.mail_thread.wording import (
    choices_of,
    mail_that_came_in,
    proven_facts,
    still_fits,
)
from app.services.tasks.jobs.shape import JobRun, Writer
from app.services.tasks.record import keep_record
from app.utils.general_utils import clip_text

#: How much of the thread the agent is given beside its work.
_THREAD_LEFT_OVER_MAX_CHARS = 12_000
_REWRITTEN = "GAIA rewrote this before it went out. Read it again first."
#: States in which the user owes nothing, so what GAIA asked them no longer matters.
_NOTHING_OWED = frozenset({ThreadState.DONE, ThreadState.WAITING_FOR_REPLY})


async def act(wake: JobRun, facts: MailFacts, decision: MailDecision, writer: Writer) -> str:
    """Change the draft, then keep, plan, ask and tell all together.

    Nothing of it is done once the user said yes to the mail they were shown: it goes out as they
    read it, and its own message starts the next look.
    """
    if await task_ask_repository.is_going_out(wake.task.user_id, wake.task.id):
        return GOING_OUT
    if facts.standing is DraftStanding.SENT:
        await follow_new_mail(wake.task, facts.kept, wake.zone_name)
    draft = await change_draft(facts, decision, writer, thread_id=thread_of(wake.task))
    is_brief_near = facts.next_brief is not None and facts.next_brief - wake.now <= BRIEF_IS_NEAR
    await _settle(wake, _Look(facts, decision, draft, is_brief_near))
    return decision.now_true.strip()


@dataclass(frozen=True, slots=True)
class _Look:
    """One look: what was read, what was decided, and what was done outside."""

    facts: MailFacts
    decision: MailDecision
    draft: DraftResult
    #: The next brief comes so soon that it tells the user all there is.
    is_brief_near: bool

    @property
    def work(self) -> str:
        """Return what is left for the agent; empty when nothing is."""
        return "\n".join(
            part for part in (self.decision.work.strip(), self.draft.needs_a_yes) if part
        )

    @property
    def nudged_for(self) -> str | None:
        """Return the user's message that a nudge has been written for, this look's included."""
        if self.facts.nudge_due:
            return self.facts.newest.id
        return self.facts.kept.nudged_for if self.facts.kept is not None else None

    @property
    def changed_the_draft(self) -> bool:
        """Whether Gmail holds another draft of GAIA's than when the look began, or none."""
        before = self.facts.kept.draft if self.facts.kept is not None else None
        now = self.draft.saved
        return (before and before.draft_message_id) != (now and now.draft_message_id)

    @property
    def asked_for(self) -> str | None:
        """Return the message the user was last asked something about, before this look."""
        return self.facts.kept.asked_for if self.facts.kept is not None else None

    @property
    def is_waited_for(self) -> bool:
        """Whether the user asked for this look, or answered what it needed."""
        return self.facts.was_asked_for or bool(self.facts.answers)

    @property
    def is_told_now(self) -> bool:
        """Whether the user hears of it at once; a nudge that came due is no news to them."""
        is_urgent_news = self.facts.is_news and not self.is_brief_near
        return self.decision.tell_now and (self.is_waited_for or is_urgent_news)


@unit_of_work
async def _settle(wake: JobRun, look: _Look) -> None:
    """Store the look whole; a task closed, or a draft said yes to, while it went on keeps nothing of it."""
    task = await task_repository.lock(wake.task.id, user_id=wake.task.user_id)
    if task is None or task.completed_at is not None:
        return
    if not look.changed_the_draft and await task_ask_repository.is_going_out(task.user_id, task.id):
        return
    newest = look.facts.newest.id
    is_told = look.is_told_now and task.delivery is not TaskDelivery.SILENT
    asked = await _ask(task, look, wake.now, is_told_now=is_told)
    await task_repository.keep_mail_thread(
        task.id,
        MailThread(
            last_message_id=newest,
            draft=look.draft.saved,
            nudged_for=look.nudged_for,
            asked_for=newest if asked else look.asked_for,
        ),
    )
    await _keep_ask(task, look, asked)
    if look.draft.written is not None:
        await send_if_trusted(task)
    await listen_for_new_mail(task, look.draft.saved)
    await keep_record(
        task, TaskRecord(now_true=look.decision.now_true, log=look.decision.log), wake.now
    )
    if is_told:
        await _owe_the_news(task, wake, look, asked)
    if look.work:
        await _leave_to_agent(task, wake, look)
    if look.decision.state is ThreadState.DONE and not look.work:
        await close(task, TaskCompleter.GAIA, wake.now)
    else:
        await _plan(task, wake, look)


async def _ask(task: TaskDocument, look: _Look, now: datetime, *, is_told_now: bool) -> str:
    """Put the look's question to the user once a message, and return it; one that no longer matters is dropped."""
    facts, decision = look.facts, look.decision
    still_open = await open_question_of(task.user_id, WaiterKind.TASK, task.id)
    if still_open is not None and still_open.stream_id is not None and still_open.holds(now):
        # The agent asked it, about work of its own that waits for the answer.
        return ""
    asked = decision.question.strip()
    was_asked = look.asked_for == facts.newest.id and not facts.answers
    if asked and not was_asked and decision.state is not ThreadState.DONE:
        await ask(task, asked, is_told_now=is_told_now, choices=choices_of(decision))
        return asked
    if still_open is not None and decision.state in _NOTHING_OWED:
        await close_question(still_open, "new_run")
    return ""


def _can_pick_a_time(look: _Look, mail: AskDraft | None) -> bool:
    return mail is None and bool(look.decision.times_offered) and look.facts.free is not None


@unit_of_work
async def _keep_ask(task: TaskDocument, look: _Look, asked: str) -> None:
    """Keep what the user is shown of the thread while something on it waits for them, and drop it once nothing does."""
    decision = look.decision
    before = await task_ask_repository.get(task.id, user_id=task.user_id)
    # The yes was to a draft this look changed in the meantime, so it no longer counts.
    is_overtaken = before is not None and before.send_at is not None
    if look.facts.is_news:
        # What the user put off comes back sooner when the thread moved.
        await put_off_ask_repository.delete(task.id, user_id=task.user_id)
    mail = _mail_that_waits(look, before)
    is_still_asked = look.facts.open_question is not None and decision.state not in _NOTHING_OWED
    is_over = mail is None and before is not None and before.draft is not None
    if is_over or is_overtaken or not (mail or asked or is_still_asked):
        await task_ask_repository.delete(task.id, user_id=task.user_id)
    happened = decision.happened.strip()
    question = (decision.send_question if mail else decision.question).strip()
    if not (mail or asked or is_still_asked) or not (happened and question):
        # A question that stays open and is not put again keeps the words it had.
        return
    await task_ask_repository.keep(
        KeptAsk(
            user_id=task.user_id,
            task_id=task.id,
            happened=happened,
            question=question,
            because=decision.because.strip() or None,
            mail=mail_that_came_in(decision, look.facts),
            facts=proven_facts(decision, look.facts, mail=mail.body if mail else None),
            draft=mail,
            # Somebody waits for a time, so any that the user is free at can be the answer.
            takes_minutes=MEETING_MINUTES if _can_pick_a_time(look, mail) else None,
            commits=mail is not None and decision.commits,
            reply_kind=decision.reply_kind if mail is not None else None,
            problem=_REWRITTEN if mail and is_overtaken else None,
        )
    )


def _mail_that_waits(look: _Look, before: KeptAsk | None) -> AskDraft | None:
    """Return the mail of GAIA's that goes out on the user's yes: the one just written, or one that still fits."""
    if look.draft.written is not None:
        return look.draft.written
    if look.draft.saved is None or not still_fits(look.decision, look.facts):
        return None
    shown_before = before.draft if before is not None else None
    return shown_before or draft_as_read(look.facts)


async def _leave_to_agent(task: TaskDocument, wake: JobRun, look: _Look) -> None:
    """Start a run of GAIA's agent on what is left, once for each message or answer that asks for it."""
    fence = untrusted_fence()
    thread = clip_text(written_out(look.facts.messages), _THREAD_LEFT_OVER_MAX_CHARS)
    [asks_for_it, answered] = (
        (wake.events[0].id, TaskAnswer.model_validate(wake.events[0].payload).answered)
        if look.facts.answers
        else (look.facts.newest.id, None)
    )
    await task_event_repository.answer(
        task.user_id,
        task.id,
        f"left_over:{asks_for_it}",
        TaskAnswer(
            note=MAIL_THREAD_LEFT_OVER.format(
                work=look.work,
                facts=f"{look.decision.now_true.strip()}\n{fence}\n{thread}\n{fence}",
            ),
            answered=answered,
            is_left_over=True,
            can_wait=not (look.is_told_now or look.is_waited_for),
        ),
        wake.now,
    )


async def _owe_the_news(task: TaskDocument, wake: JobRun, look: _Look, asked: str) -> None:
    """Owe the user the look's message, with the question it asked them as its last line."""
    message = "\n\n".join(part for part in (look.decision.message.strip(), asked) if part)
    about = look.facts.newest.id if look.facts.is_news else wake.occasion
    await outbox_repository.add(
        [Owed(payload=wake.message(message, about=about), key=f"{task.id}:{about}")],
        user_id=task.user_id,
    )


@unit_of_work
async def _plan(task: TaskDocument, wake: JobRun, look: _Look) -> None:
    """Say what the thread waits for, when it is looked at again and when it is let go."""
    decision = look.decision
    due = None if decision.state in _NOTHING_OWED else decision.act_by
    nudge = await _next_look(task, wake, look)
    update = TaskUpdate(
        flags=[FLAGS[decision.state]] if decision.state in FLAGS else [],
        waiting_on=WaitingOn.EVENT,
        waiting_for=decision.waiting_for.strip() or None,
        expires_at=closes_at(decision.state, wake.now, wake.zone, act_by=due, nudge=nudge),
    )
    if due != task.due_on:
        update = TaskUpdate(
            **update.model_dump(exclude_unset=True),
            due_on=due,
            due_time=None,
            due_timezone=wake.zone_name if due is not None else None,
        )
    await task_repository.update(task.id, user_id=task.user_id, update=update)


@unit_of_work
async def _next_look(task: TaskDocument, wake: JobRun, look: _Look) -> datetime | None:
    """Plan the one nudge an unanswered message of the user's gets, else no look; return when it is."""
    newest = look.facts.newest
    triggers = (await task_trigger_repository.for_tasks(task.user_id, [task.id])).get(task.id, [])
    planned = gaias_check(triggers)
    planned_at = planned.next_fire_at if planned is not None else None
    is_waiting = look.decision.state is ThreadState.WAITING_FOR_REPLY and newest.is_own
    if not is_waiting or look.nudged_for == newest.id:
        await stop_looking(task, triggers)
        return None
    if planned_at is not None and not look.facts.is_news:
        # A follow-up time the user asked for stands until the thread moves.
        return planned_at
    nudge = nudge_at(newest.at, wake.now, wake.zone)
    await look_at(task, nudge, triggers)
    return nudge
